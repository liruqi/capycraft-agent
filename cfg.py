"""统一配置：config.json + 环境变量 + 游戏按键绑定（WTF/Account/*/bindings-cache.wtf）。

读取优先级
  路径/模型等：环境变量 > config.json > 内置默认值
  按键（角色→键）：config.json 的 keys 显式值 > 游戏 bindings 里的实际绑定 > 内置默认值

用法
    import cfg
    cfg.get("paths.wow_dir")       # 游戏目录
    cfg.key("forward")             # -> "w"（前进键）
    cfg.hotkey("form_cat")         # -> ["control", "f3"]（hotkey 接口用）
    python -W ignore cfg.py        # 打印当前生效配置 + 每个按键的实际来源（排查环境用）

按键角色（role）与游戏内绑定动作的对应关系见 ROLE_ACTIONS。
"""
import copy
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

DEFAULTS = {
    "paths": {
        "noca_dir": r"D:\Programs\noca-controllers-windows-v0.0.1",
        "wow_dir": r"D:\Games\TurtleWoW",
        "ollama_host": "http://127.0.0.1:11434",
        "ollama_model": "qwen3-vl:4b-instruct-q4_K_M",
        "whisper_dir": "models/faster-whisper-small",
        "whisper_cuda_dirs": [
            "D:/Programs/Ollama/lib/ollama/cuda_v12",
            "D:/Programs/Ollama/lib/ollama",
        ],
        "whisper_device": "auto",
    },
    "game": {
        "process": "Wow.exe",
    },
    # 聊天框 / 战斗记录 tab（farm.py 启动后与暂停恢复后自动点一次“战斗记录”tab；用户接管时可能切到综合/团队）
    "chat": {
        "auto_select_combat_log": True,   # 启动/暂停恢复后自动点开“战斗记录”聊天 tab
        "combat_log_tab_x": 122,          # “战斗记录”tab 中心的客户区坐标（按 1243x1025 校准，换 UI 布局/分辨率时改）
        "combat_log_tab_y": 752,
    },
    # NocaBridge 插件状态桥（AddOns/NocaBridge → CustomData/noca_state.json）
    "bridge": {
        "enabled": True,        # false = 完全不用桥接
        "mode": "shadow",       # shadow=只对比日志（不改现有行为）；on=用桥接数据替代视觉/OCR；off=同 disabled
        "clog_events": True,    # mode=on 时用插件战斗记录事件(clog)替代左下角战斗记录 OCR
        "events_max": 32,       # 下发插件的 events_max（快照保留最近事件条数，4~64）
        "state_file": "",       # 留空 = <wow_dir>/CustomData/noca_state.json，自动兜底 <wow_dir>/Imports/noca_state.txt
        "cmd_file": "",         # 留空 = <wow_dir>/CustomData/noca_cmd.txt（反向命令：ping/set/dump/on/off）
        "timeout_sec": 1.5,     # 快照多久没更新算失效（回退旧视觉/OCR）
        "log_interval_sec": 5.0,  # 影子对比日志间隔（秒）
        "rate_in": 0.1,         # 战斗内插件写快照间隔（秒）
        "rate_out": 0.3,        # 脱战写快照间隔（秒）
        # 朝向：GetPlayerFacing() 角度换算成寻路方位角（0=北，顺时针）= sign * facing + offset。
        # 默认 facing_use=False：nav 仍用“走一步实测朝向”，只把桥接朝向对照打进日志供校准；校准后设 true 免去试探。
        "facing_use": False,
        "facing_sign": 1,
        "facing_offset_deg": 0.0,
    },
    "quest": {
        "progress_enabled": True,       # 读任务日志 OCR 任务进度：完成后只打/只去未完成的目标怪刷新区域
        "progress_refresh_sec": 60,     # 定时刷新任务进度的间隔（秒）
        "progress_kill_cooldown_sec": 20,  # 击杀后等这么久再读任务进度（避免每杀一只都读）
        "area_near_radius": 10.0,       # 当前坐标到最近未完成怪刷新区域的距离（格）≤ 它算“在该区域”
    },
    "combat": {
        # 攻击连按间隔 = attack_gcd_ms + gcd_margin_ms（余量建议 50~100ms，避免按在公共冷却里按空）
        "attack_gcd_ms": 1000,      # 猎豹形态技能 GCD（人形/法系技能为 1500）
        "gcd_margin_ms": 80,
        "key_hold_ms": 80,          # 按下到松开的保持时长（20~200ms；太短客户端采样不到整下丢失）
        "form_gcd_ms": 1500,        # 变猎豹触发的公共冷却（变身完先等完再按技能，否则按空）
        "faerie_interval_sec": 40,  # 精灵火（c）：起手按一次，之后每 40s 补一次
        "spell_gcd_ms": 1500,       # 精灵火等法术技能 GCD（1.5s，比猎豹技能 1.0s 长）
        "far_plate_width": 115,     # 名字板宽 <= 此值视为目标离得远；只有“持续掉血+这么远+打不中”才允许战斗中往前走（疑似远程怪）
        "no_forward_sec": 3,        # 刚进入战斗后这段时间内绝不往前走（先等怪过来；够不着先变人形回血，确认远程怪才靠近）
        "back_hold_sec": 4.0,       # 怪物刚掉血后这段时间内停止按 S 后退；之后若还一直挨打且怪不掉血 → 继续边反击边按 S 后退（直到怪物掉血为止，不限步数）
        "clog_silent_sec": 6.0,     # 按了 44442 技能、战斗记录连续这么久没有任何关联记录（无你击中/未命中/报错/受到伤害）→ 判定怪在背后 → 边按技能边按 S 后退
    },
    "bindings": {
        "enabled": True,     # 从游戏 bindings-cache.wtf 读取实际按键
        "account": "",       # 指定账号目录；留空 = 自动取最近修改的 bindings-cache.wtf
        "file": "",          # 直接指定 bindings-cache.wtf 路径（相对本目录或绝对路径）
    },
    "keys": {
        # 留空 = 自动（游戏绑定优先，读不到用内置默认）；填了 = 强制用这里的键
        "forward": "",
        "backward": "",
        "turn_left": "",
        "turn_right": "",
        "autorun": "",
        "jump": "",
        "target_nearest": "",
        "target_self": "",
        "map": "",
        "quest_log": "",
        "attack": "",
        "combo_claw": "",           # 猎豹循环：4 爪击（攒连击点）
        "combo_bite": "",           # 猎豹循环：2 凶猛撕咬（消耗连击点）
        "heal1": "",
        "heal2": "",
        "pull": "",
        "form_bear": "",
        "form_cat": "",
        "form_travel": "",
        "sprint": "",                # 原野疾驰：人形态加速奔跑（默认 h；按一次看右上角 buff 图标，过期才再按）
        # ---- 常驻 buff（farm.py 脱战自动补；其他职业 buff 为预留位，填好键后把 buffs.list 对应项 enabled 改 true）----
        "buff_motw": "",            # 德鲁伊：野性印记
        "buff_thorns": "",          # 德鲁伊：荆棘术
        "buff_mage_intellect": "",  # 预留：法师常驻 buff（待定）
        "buff_warlock_1": "",       # 预留：术士常驻 buff（待定）
    },
    # 常驻 buff 调度列表：脱战且没有活目标时，距上次补 buff ≥ interval_sec 就补一次
    # 字段：name 显示名；cls 职业；role 对应 cfg.py 按键角色（从 keys/游戏绑定取键）；
    #       key 直接写键（role 为空或取不到时用）；interval_sec 多久补一次（秒）；
    #       requires_humanoid 是否需要先变人形再施放（德鲁伊在猎豹/熊形态不能施放）；
    #       enabled 是否启用
    "buffs": {
        "enabled": True,
        "refresh_with_heal": True,  # 切人形回血时顺手把需要人形的常驻 buff 全刷一遍（不管是否到期 / 不看启动缓冲与拾取门槛），避免回血完又专门变人形补 buff
        "list": [
            {"name": "野性印记", "cls": "druid", "role": "buff_motw", "key": "", "interval_sec": 1680,
             "requires_humanoid": True, "enabled": True},
            {"name": "荆棘术", "cls": "druid", "role": "buff_thorns", "key": "", "interval_sec": 540,
             "requires_humanoid": True, "enabled": True},
            {"name": "法师常驻buff", "cls": "mage", "role": "buff_mage_intellect", "key": "", "interval_sec": 1680,
             "requires_humanoid": False, "enabled": False},
            {"name": "术士常驻buff", "cls": "warlock", "role": "buff_warlock_1", "key": "", "interval_sec": 1680,
             "requires_humanoid": False, "enabled": False},
        ],
    },
}

# role -> (WoW 绑定动作名, 内置默认键)
ROLE_ACTIONS = {
    "forward": ("MOVEFORWARD", "w"),
    "backward": ("MOVEBACKWARD", "s"),
    "turn_left": ("TURNLEFT", "a"),
    "turn_right": ("TURNRIGHT", "d"),
    "autorun": ("TOGGLEAUTORUN", "numlock"),
    "jump": ("JUMP", "space"),
    "target_nearest": ("TARGETNEARESTENEMY", "tab"),
    "target_self": ("TARGETSELF", "f1"),
    "map": ("TOGGLEWORLDMAP", "m"),
    "quest_log": ("TOGGLEQUESTLOG", "l"),   # 任务日志（读任务进度：哪些怪已打完/没打完）
    "attack": ("ACTIONBUTTON1", "1"),
    # 猎豹形态输出循环（用户要求不按 1 宏，直接按技能键）：4 爪击 ×4 → 2 凶猛撕咬 ×1 循环
    "combo_claw": ("ACTIONBUTTON4", "4"),
    "combo_bite": ("ACTIONBUTTON2", "2"),
    "heal1": ("ACTIONBUTTON2", "2"),
    "heal2": ("ACTIONBUTTON3", "3"),
    "pull": ("ACTIONBUTTON8", "c"),
    "form_bear": ("SHAPESHIFTBUTTON1", "ctrl+f1"),
    "form_cat": ("SHAPESHIFTBUTTON3", "ctrl+f3"),
    "form_travel": ("SHAPESHIFTBUTTON4", "ctrl+f4"),
    "sprint": (None, "h"),        # 原野疾驰（人形态加速奔跑）：用户自定义键，默认 H（不查游戏绑定）
    # 常驻 buff：6 = 动作条 6；g 是用户自己绑的技能键（不查游戏绑定，避免与 TARGETLASTHOSTILE 等冲突）
    "buff_motw": ("ACTIONBUTTON6", "6"),
    "buff_thorns": (None, "g"),
    # 预留：法师 / 术士 等其他职业的常驻 buff（默认无键 → 不生效；后面在 config.json keys 里填键并在 buffs.list 启用）
    "buff_mage_intellect": (None, ""),
    "buff_warlock_1": (None, ""),
}

# 环境变量 → config.json 里的路径（兼容旧用法）
ENV_PATHS = {
    "NOCA_DIR": "paths.noca_dir",
    "WOW_DIR": "paths.wow_dir",
    "OLLAMA_HOST": "paths.ollama_host",
    "OLLAMA_MODEL": "paths.ollama_model",
    "WHISPER_DIR": "paths.whisper_dir",
    "WHISPER_DEVICE": "paths.whisper_device",
}

_REL_DIRS = ("paths.noca_dir", "paths.wow_dir", "paths.whisper_dir")

_MOD_NAMES = {"CTRL": "control", "SHIFT": "shift", "ALT": "alt"}
_NAMED_KEYS = {
    "SPACE": "space",
    "TAB": "tab",
    "ESCAPE": "escape",
    "NUMLOCK": "numlock",
    "ENTER": "enter",
    "BACKSPACE": "backspace",
    "UP": "up",
    "DOWN": "down",
    "LEFT": "left",
    "RIGHT": "right",
    "DELETE": "delete",
    "INSERT": "insert",
    "HOME": "home",
    "END": "end",
    "PAGEUP": "pageup",
    "PAGEDOWN": "pagedown",
    "PRINTSCREEN": "printscreen",
    # 小键盘数字/运算键在 NOCA 里命名不一致，不做映射（用到时在 config.json 的 keys 手动写）
}


# ---------------- 配置加载 ----------------

def config_path():
    """config.json 路径；可用环境变量 NOCA_AGENT_CONFIG 覆盖。"""
    return os.environ.get("NOCA_AGENT_CONFIG") or os.path.join(HERE, "config.json")


def _merge(dst, src):
    for k, v in (src or {}).items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _merge(dst[k], v)
        else:
            dst[k] = v


_cache = None


def load(reload=False):
    """返回合并后的配置 dict（带缓存）。"""
    global _cache
    if _cache is not None and not reload:
        return _cache
    c = copy.deepcopy(DEFAULTS)
    p = config_path()
    if os.path.isfile(p):
        try:
            with open(p, encoding="utf-8") as f:
                _merge(c, json.load(f))
        except Exception as e:
            print("[cfg] 读取 %s 失败: %s（改用默认值/环境变量）" % (p, e), file=sys.stderr)
    for env, dotted in ENV_PATHS.items():
        v = os.environ.get(env)
        if v:
            d, k = dotted.split(".")
            c[d][k] = v
    env_dirs = os.environ.get("WHISPER_CUDA_DIRS")
    if env_dirs:
        c["paths"]["whisper_cuda_dirs"] = [x.strip() for x in re.split(r"[;\n]+", env_dirs) if x.strip()]
    for dotted in _REL_DIRS:
        d, k = dotted.split(".")
        v = c[d].get(k) or DEFAULTS[d][k]
        if not os.path.isabs(v):
            v = os.path.join(HERE, v)
        c[d][k] = v
    _cache = c
    return c


def get(dotted, default=None):
    """读取配置项，如 cfg.get("paths.wow_dir")、cfg.get("game.process", "Wow.exe")。"""
    cur = load()
    for part in dotted.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return default if cur is None else cur


# ---------------- 游戏按键绑定 ----------------

def _wow_key_to_noca(token):
    """WoW bindings-cache 的键名 → NOCA 键名（"W"→"w"、"CTRL-F3"→"control+f3"）；不认识的返回 None。"""
    if not token:
        return None
    parts = token.strip().upper().split("-")
    mods = []
    for m in parts[:-1]:
        mm = _MOD_NAMES.get(m)
        if not mm:
            return None
        mods.append(mm)
    base = parts[-1]
    if re.fullmatch(r"[A-Z0-9]", base):
        k = base.lower()
    elif re.fullmatch(r"F(?:[1-9]|1[0-2])", base):
        k = base.lower()
    elif base in _NAMED_KEYS:
        k = _NAMED_KEYS[base]
    else:
        return None
    return "+".join(mods + [k])


def _norm_key(spec):
    """把用户写的键（"D" / "Ctrl+F3" / "A"）规范成小写 NOCA 形式（"d" / "control+f3"）。"""
    if not spec:
        return ""
    alias = {"ctrl": "control", "ctl": "control", "option": "alt"}
    parts = [alias.get(p.strip().lower(), p.strip().lower()) for p in str(spec).split("+") if p.strip()]
    return "+".join(parts)


def bindings_path():
    """找到实际生效的 bindings-cache.wtf；找不到返回 None。"""
    b = load().get("bindings") or {}
    f = (b.get("file") or "").strip()
    if f:
        p = f if os.path.isabs(f) else os.path.join(HERE, f)
        return p if os.path.isfile(p) else None
    wow = load()["paths"]["wow_dir"]
    acc = (b.get("account") or "").strip()
    if acc:
        p = os.path.join(wow, "WTF", "Account", acc, "bindings-cache.wtf")
        return p if os.path.isfile(p) else None
    cands = glob.glob(os.path.join(wow, "WTF", "Account", "*", "bindings-cache.wtf"))
    if not cands:
        return None
    return max(cands, key=os.path.getmtime)


def parse_bindings(path):
    """解析 bindings-cache.wtf（`bind <KEY> <ACTION>`）→ {ACTION: [noca 键, ...]}。
    同一动作可以绑多个键（如 W 和 ↑ 都是 MOVEFORWARD），全部保留，取值时再挑。"""
    out = {}
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                m = re.match(r"\s*bind\s+(\S+)\s+(\S+)", line)
                if not m:
                    continue
                k = _wow_key_to_noca(m.group(1))
                if k:
                    lst = out.setdefault(m.group(2).upper(), [])
                    if k not in lst:
                        lst.append(k)
    except Exception:
        pass
    return out


def _pick_key(cands, default):
    """一个动作绑了多个键时挑一个：优先内置默认键，其次单字母/数字，再其次其它。"""
    if default in cands:
        return default
    def rank(k):
        base = k.split("+")[-1]
        if re.fullmatch(r"[a-z0-9]", base):
            return (0 if "+" not in k else 2, len(k))
        return (1, len(k))
    return sorted(cands, key=rank)[0]


_bind_cache = {"sig": None, "map": {}}


def game_bindings():
    """当前账号在游戏里保存的按键绑定 {动作名: noca 键}（带 mtime 缓存）。"""
    if not (load().get("bindings") or {}).get("enabled", True):
        return {}
    p = bindings_path()
    if not p:
        return {}
    try:
        st = os.stat(p)
        sig = (p, st.st_mtime_ns, st.st_size)
        if _bind_cache["sig"] != sig:
            _bind_cache["map"] = parse_bindings(p)
            _bind_cache["sig"] = sig
    except Exception:
        return {}
    return _bind_cache["map"]


def key(role, with_source=False):
    """按键角色 → NOCA 键名。with_source=True 时返回 (键, "config"|"game"|"default")。"""
    if role not in ROLE_ACTIONS:
        raise KeyError("未知按键角色: %s（可选: %s）" % (role, ", ".join(ROLE_ACTIONS)))
    action, default = ROLE_ACTIONS[role]
    explicit = _norm_key((load().get("keys") or {}).get(role) or "")
    if explicit:
        val, src = explicit, "config"
    else:
        cands = game_bindings().get(action)
        if cands:
            val, src = _pick_key(cands, default), "game"
        else:
            val, src = default, "default"
    return (val, src) if with_source else val


def hotkey(role):
    """按键角色 → hotkey 接口用的按键列表（如 ["control", "f3"]）。"""
    return key(role).split("+")


# ---------------- CLI 诊断 ----------------

_SRC_LABEL = {"config": "config.json", "game": "游戏绑定", "default": "内置默认"}


def describe():
    c = load()
    p = config_path()
    lines = ["配置文件: %s %s" % (p, "(已加载)" if os.path.isfile(p) else "(不存在，使用内置默认值)")]
    lines.append("")
    lines.append("[paths]")
    for k, v in c["paths"].items():
        lines.append("  %-18s %s" % (k, v))
    lines.append("")
    lines.append("[bindings]")
    bp = bindings_path()
    lines.append("  文件: %s" % (bp or "（未找到 WTF/Account/*/bindings-cache.wtf；改用 config/默认）"))
    lines.append("")
    lines.append("[keys]  角色 → 生效键（来源）")
    for role in ROLE_ACTIONS:
        val, src = key(role, with_source=True)
        lines.append("  %-15s %-14s %s" % (role, val, _SRC_LABEL.get(src, src)))
    lines.append("")
    cm = c.get("combat") or {}
    gcd = int(cm.get("attack_gcd_ms", DEFAULTS["combat"]["attack_gcd_ms"]))
    margin = int(cm.get("gcd_margin_ms", DEFAULTS["combat"]["gcd_margin_ms"]))
    lines.append("[combat]  战斗动作")
    lines.append("  攻击连按间隔 = GCD %dms + 余量 %dms = %dms（按 1 的频率，按空可调大余量/按技能实际 GCD 改 attack_gcd_ms）" % (
        gcd, margin, gcd + margin))
    lines.append("")
    lines.append("[buffs]  常驻 buff（farm.py 脱战自动补；interval_sec 秒补一次）")
    bl = c.get("buffs") or {}
    if not bl.get("enabled", True):
        lines.append("  （buffs.enabled=false，已整体禁用）")
    for b in (bl.get("list") or []):
        if not isinstance(b, dict):
            continue
        role = (b.get("role") or "").strip()
        if role in ROLE_ACTIONS:
            val, src = key(role, with_source=True)
        else:
            val, src = _norm_key(b.get("key") or ""), "config"
        if not val:
            val = (b.get("key") or "").strip() or "（未配置按键）"
        state = "启用" if b.get("enabled", True) else "停用"
        lines.append("  %-14s [%s] %-15s 键=%-8s 间隔=%ss 需人形=%s（%s）" % (
            b.get("name") or "", state, b.get("cls") or "-", val,
            b.get("interval_sec", "?"), "是" if b.get("requires_humanoid") else "否", _SRC_LABEL.get(src, src)))
    return "\n".join(lines)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(describe())
