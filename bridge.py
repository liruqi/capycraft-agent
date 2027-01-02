"""NocaBridge 桥接：读取 NocaBridge 插件写出的游戏状态快照（实时战斗/目标/距离/坐骑/坐标/buff）。

数据来源（按顺序找，先找到的为准）：
  1. <wow_dir>/CustomData/noca_state.json   Nampower WriteCustomFile（原子覆盖，推荐）
  2. <wow_dir>/Imports/noca_state.txt       ExportFile 兜底（Nampower 不可用时）
反向命令（脚本 → 插件）：<wow_dir>/CustomData/noca_cmd.txt（桥接自己创建，先写 .tmp 再原子替换）

用法（排查/联调）:
  python -W ignore bridge.py status          # 打印最新快照摘要（一次）
  python -W ignore bridge.py status --json   # 打印原始 JSON
  python -W ignore bridge.py watch [秒]      # 持续打印关键字段（默认 10s）
  python -W ignore bridge.py ping            # 发 ping 并等 ack（插件未加载/文件不可写时超时返回）
  python -W ignore bridge.py set rate_in=0.05 rate_out=0.2 events_max=32
  python -W ignore bridge.py dump | off | on

farm.py / questrun.py 里的用法（mode: shadow=只对比日志，on=使用桥接数据）:
  import bridge
  br = bridge.get()
  br.poll()
  if br.fresh() and br.mode == "on":
      hp = br.hp_pct(); target = br.target_name(); ...
  for ev in br.take_events():       # combat_start / combat_end / player_hurt / player_dead / loot_opened / ...
      ...
  # mode=on 时还有战斗记录事件 clog：{"e":"clog","k":"hurt|hit|miss|death","s":"原始文字"}
  # （插件监听 CHAT_MSG_COMBAT_* 等战斗记录事件得出，farm.py 用它替代左下角战斗记录 OCR）
"""
import json
import os
import sys
import time

import cfg

_STATE_REL = os.path.join("CustomData", "noca_state.json")
_STATE_FALLBACK_REL = os.path.join("Imports", "noca_state.txt")
_CMD_REL = os.path.join("CustomData", "noca_cmd.txt")

_FORM_MAP = {
    "caster": "humanoid", "bear": "bear", "aquatic": "aquatic", "cat": "cat",
    "travel": "travel", "moonkin": "moonkin", "tree": "tree", "": "humanoid",
}


class Bridge:
    def __init__(self, enabled=None, mode=None, timeout=None, state_file=None, cmd_file=None,
                 wow_dir=None):
        if enabled is None:
            enabled = bool(cfg.get("bridge.enabled", True))
        if mode is None:
            mode = str(cfg.get("bridge.mode", "shadow") or "shadow").lower()
        if timeout is None:
            timeout = float(cfg.get("bridge.timeout_sec", 1.5) or 1.5)
        wow = wow_dir or cfg.get("paths.wow_dir") or ""
        self.enabled = bool(enabled)
        self.mode = mode if mode in ("shadow", "on", "off") else "shadow"
        self.timeout = float(timeout)
        sf = state_file or cfg.get("bridge.state_file") or ""
        if sf:
            self.state_paths = [sf if os.path.isabs(sf) else os.path.join(wow, sf)]
        else:
            self.state_paths = [os.path.join(wow, _STATE_REL), os.path.join(wow, _STATE_FALLBACK_REL)]
        cf = cmd_file or cfg.get("bridge.cmd_file") or ""
        self.cmd_path = (cf if os.path.isabs(cf) else os.path.join(wow, cf)) if cf else os.path.join(wow, _CMD_REL)

        self.snap = None
        self.src = None            # 实际读到的文件
        self.file_mtime = 0.0
        self.read_ts = 0.0         # time.monotonic()：本进程最近一次解析时间
        self.ack = None            # 最近一次命令回执 {"id","ok","op"}
        self.cmd_id = int(time.time()) % 10000000
        self._sig = None
        self._boot = None
        self._events_seen = 0
        self._new_events = []

    # ---------------- 读取 ----------------
    def _accept(self, data, path):
        self.snap = data
        self.src = path
        self.read_ts = time.monotonic()
        boot = str(data.get("boot") or "")
        if boot != self._boot:
            self._boot = boot
            self._events_seen = 0
            self._new_events = []
        evs = data.get("events") or []
        top = self._events_seen
        for e in evs:
            if not isinstance(e, dict):
                continue
            try:
                sq = int(e.get("seq") or 0)
            except Exception:
                continue
            if sq > self._events_seen:
                self._new_events.append(e)
            if sq > top:
                top = sq
        self._events_seen = top
        cmd = data.get("cmd")
        if isinstance(cmd, dict):
            self.ack = cmd

    def poll(self):
        """读快照文件（mtime/size 变了才重新解析）。返回最新快照 dict（可能过期）或 None。"""
        if not self.enabled or self.mode == "off":
            return self.snap
        for p in self.state_paths:
            try:
                st = os.stat(p)
            except OSError:
                continue
            sig = (p, int(st.st_mtime * 1000), st.st_size)
            if sig != self._sig:
                try:
                    with open(p, "r", encoding="utf-8-sig") as f:
                        data = json.loads(f.read())
                except Exception:
                    data = None
                if isinstance(data, dict) and data.get("v") == 1:
                    self._accept(data, p)
                    self._sig = sig
                else:
                    self._sig = sig      # 半截文件/格式不对：记下签名，内容再变才重读
            self.file_mtime = st.st_mtime
            break
        return self.snap

    def fresh(self, max_age=None):
        """快照是否足够新（文件 mtime 距今 ≤ timeout 秒）。"""
        if not self.enabled or self.snap is None:
            return False
        age = time.time() - (self.file_mtime or 0.0)
        return age <= (self.timeout if max_age is None else float(max_age))

    def ok(self):
        """桥接已启用、快照新鲜且模式为 on → 可以用桥接数据代替视觉/OCR。"""
        return self.enabled and self.mode == "on" and self.fresh()

    def use(self):
        """桥接可用（不管 shadow/on）：已经读过且新鲜。"""
        return self.enabled and self.mode != "off" and self.fresh()

    def age(self):
        if not self.file_mtime:
            return None
        return max(0.0, time.time() - self.file_mtime)

    # ---------------- 事件 ----------------
    def take_events(self, max_age=2.0):
        """取走新事件（按 seq 去重）。只保留相对快照时刻 t 不超过 max_age 秒的，
        避免启动时把文件里残留的历史事件当成本轮事件处理。"""
        evs = self._new_events
        self._new_events = []
        if not evs:
            return []
        t_now = float((self.snap or {}).get("t") or 0.0)
        out = []
        for e in evs:
            try:
                et = float(e.get("t") or 0.0)
            except Exception:
                et = 0.0
            if t_now <= 0.0 or (t_now - et) <= max_age:
                out.append(e)
        return out

    # ---------------- 字段读取 ----------------
    def _p(self):
        return (self.snap or {}).get("player") or {}

    def _t(self):
        return (self.snap or {}).get("target") or {}

    def caps(self):
        return (self.snap or {}).get("caps") or {}

    def in_combat(self):
        return bool(self._p().get("combat"))

    def hp_pct(self):
        v = self._p().get("hp_pct")
        return None if v is None else float(v) / 100.0

    def dead(self):
        return bool(self._p().get("dead"))

    def form_name(self):
        """映射成 farm.py 的形态词汇：humanoid / cat / bear / travel / aquatic / moonkin ..."""
        f = self._p().get("form_name")
        if f is None:
            return None
        return _FORM_MAP.get(str(f), str(f) or "unknown")

    def mounted(self):
        return bool(self._p().get("mounted"))

    def moving(self):
        return bool(self._p().get("moving"))

    def zone(self):
        return str(self._p().get("zone") or "")

    def pos(self):
        """(x, y) 地图坐标 0~100（GetPlayerMapPosition）；读不到（副本/地图未对齐）返回 None。"""
        p = self._p()
        if not p.get("geo"):
            return None
        try:
            return float(p.get("x")), float(p.get("y"))
        except Exception:
            return None

    def facing(self):
        """GetPlayerFacing() 转的角度（0=北，方向以实测校准为准）。"""
        v = self._p().get("facing")
        return None if v is None else float(v)

    def facing_rad(self):
        v = self._p().get("facing_rad")
        return None if v is None else float(v)

    def target_exists(self):
        return bool(self._t().get("exists"))

    def target_name(self):
        t = self._t()
        if not t.get("exists"):
            return None
        return t.get("name") or ""

    def target_hp_pct(self):
        t = self._t()
        if not t.get("exists"):
            return None
        v = t.get("hp_pct")
        return None if v is None else float(v) / 100.0

    def target_dead(self):
        return bool(self._t().get("dead"))

    def target_cp(self):
        """连击点（GetComboPoints("target")，0~5）。读不到返回 None。"""
        t = self._t()
        if not t.get("exists"):
            return None
        v = t.get("cp")
        return None if v is None else int(v)

    def target_dist(self):
        v = self._t().get("dist")
        return None if v is None else float(v)

    def target_melee(self):
        """UnitXP meleeAutoAttack == 0（真的够得着）。读不到返回 None。"""
        v = self._t().get("melee")
        return None if v is None else bool(v)

    def target_player_behind(self):
        """玩家在怪背后（UnitXP("behind","player","target")）。"""
        v = self._t().get("p_behind")
        return None if v is None else bool(v)

    def target_target_behind(self):
        """怪在玩家背后（UnitXP("behind","target","player")）——被怪绕背。"""
        v = self._t().get("t_behind")
        return None if v is None else bool(v)

    def loot_open(self):
        return bool(((self.snap or {}).get("loot") or {}).get("open"))

    def buffs(self):
        return (self.snap or {}).get("buffs") or []

    def buff_ids(self):
        return {b.get("id") for b in self.buffs() if b.get("id")}

    def has_buff_id(self, spell_id):
        return int(spell_id) in self.buff_ids()

    # ---------------- 反向命令 ----------------
    def send_cmd(self, op, wait=0.0, **fields):
        """写命令文件（原子替换）并发给插件。wait>0 时轮询等回执（返回 id 或 None）。"""
        self.cmd_id += 1
        cid = self.cmd_id
        obj = {"id": cid, "op": op}
        obj.update(fields)
        try:
            d = os.path.dirname(self.cmd_path)
            if d:
                os.makedirs(d, exist_ok=True)
            tmp = self.cmd_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(obj, f, ensure_ascii=False)
            os.replace(tmp, self.cmd_path)
        except Exception:
            return None
        if wait and wait > 0:
            t0 = time.time()
            while time.time() - t0 < wait:
                self.poll()
                if self.ack and self.ack.get("id") == cid:
                    return cid if self.ack.get("ok") else None
                time.sleep(0.05)
            return None
        return cid

    def ping(self, wait=1.5):
        return self.send_cmd("ping", wait=wait) is not None


_GLOBAL = None


def get(reload=False):
    """进程内全局单例（按 cfg 当前配置初始化；reload=True 重新读配置）。"""
    global _GLOBAL
    if _GLOBAL is None or reload:
        _GLOBAL = Bridge()
    return _GLOBAL


def reset():
    global _GLOBAL
    _GLOBAL = None


# ---------------- CLI 诊断 ----------------
def _fmt_state(b):
    s = b.snap
    if not s:
        return "没有快照（NocaBridge 插件未加载 / 游戏没进世界 / 文件不可写）\n  查找路径: %s" % "\n           ".join(b.state_paths)
    p = s.get("player") or {}
    t = s.get("target") or {}
    c = s.get("caps") or {}
    age = b.age()
    lines = [
        "文件 %s（%.1fs 前更新，%s）" % (b.src, age if age is not None else -1, "新鲜" if b.fresh() else "过期 >%.1fs" % b.timeout),
        "插件 v%s seq=%s boot=%s 时间 t=%s wall=%s" % (s.get("ver"), s.get("seq"), s.get("boot"), s.get("t"), s.get("wall")),
        "能力 caps: np=%s sw=%s unitxp=%s 写=%s err=%s" % (c.get("np"), c.get("sw"), c.get("xp"), c.get("wf"), c.get("err")),
        "玩家: %s %d%% （%d/%d）%s 形态=%s(%s) 坐骑=%s 战斗=%s 移动=%s 坐标=(%s,%s) geo=%s 区域=%s/%s facing=%s" % (
            p.get("name"), round(p.get("hp_pct") or 0), p.get("hp") or 0, p.get("hpmax") or 0,
            " 死亡" if p.get("dead") else "", p.get("form_name"), p.get("form"),
            p.get("mounted"), p.get("combat"), p.get("moving"),
            p.get("x"), p.get("y"), p.get("geo"), p.get("zone"), p.get("subzone"), p.get("facing")),
        "技能资源: %s %s/%s%s" % (p.get("ptype"), p.get("power"), p.get("powermax"), (" | buffs: " + ", ".join(
            "%s(%ss)" % (bf.get("id"), bf.get("left")) for bf in (s.get("buffs") or [])[:8])) if s.get("buffs") else ""),
    ]
    if t.get("exists"):
        lines.append("目标: %s HP=%d%% (%s/%s) dist=%s 近战=%s 玩家在背后=%s 怪在背后=%s 连击=%s 死亡=%s guid=%s 类别=%s/%s" % (
            t.get("name"), round(t.get("hp_pct") or 0), t.get("hp"), t.get("hpmax"), t.get("dist"), t.get("melee"),
            t.get("p_behind"), t.get("t_behind"), t.get("cp"), t.get("dead"), t.get("guid"), t.get("cls"), t.get("class")))
    else:
        lines.append("目标: 无")
    evs = s.get("events") or []
    if evs:
        def _ev_s(e):
            if e.get("e") == "clog":
                return "clog:%s@%s" % (e.get("k"), round(e.get("t") or 0, 1))
            if len(e) > 3:
                return "%s@%s(%s)" % (e.get("e"), round(e.get("t") or 0, 1),
                                      ",".join("%s=%s" % (k, v) for k, v in e.items() if k not in ("seq", "t", "e")))
            return "%s@%s" % (e.get("e"), round(e.get("t") or 0, 1))
        lines.append("最近事件(%d): %s" % (len(evs), " | ".join(_ev_s(e) for e in evs[-6:])))
    if s.get("cmd"):
        lines.append("最近回执 cmd: %s" % s.get("cmd"))
    return "\n".join(lines)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd = argv[0]
    b = Bridge()
    if cmd == "status":
        b.poll()
        if "--json" in argv:
            print(json.dumps(b.snap, ensure_ascii=False, indent=1))
        else:
            print(_fmt_state(b))
        return 0
    if cmd == "watch":
        secs = float(argv[1]) if len(argv) > 1 and argv[1].replace(".", "").isdigit() else 10.0
        t0 = time.time()
        while time.time() - t0 < secs:
            b.poll()
            print(_fmt_state(b).replace("\n", " || "))
            time.sleep(1.0)
        return 0
    if cmd == "ping":
        b.poll()
        cid = b.send_cmd("ping", wait=2.0)
        print("ping ok (id=%s)" % b.cmd_id if cid else "ping 无回执（插件未加载 / 游戏未进世界 / CustomData 不可写）")
        return 0 if cid else 1
    if cmd == "set":
        fields = {}
        for kv in argv[1:]:
            if "=" in kv:
                k, v = kv.split("=", 1)
                try:
                    fields[k] = float(v) if ("." in v) else int(v)
                except ValueError:
                    fields[k] = v
        cid = b.send_cmd("set", wait=2.0, **fields)
        print("set %s -> %s" % (fields, "ok" if cid else "无回执"))
        return 0 if cid else 1
    if cmd in ("dump", "off", "on"):
        cid = b.send_cmd(cmd, wait=2.0)
        print("%s -> %s" % (cmd, "ok" if cid else "无回执"))
        return 0 if cid else 1
    print("未知子命令: %s" % cmd)
    return 2


if __name__ == "__main__":
    sys.exit(main())
