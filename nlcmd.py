"""自然语言命令解析 + 派发（中文 / English）。

支持（命令行直接传文本，或 voicecmd.py 的 Alt+C 弹窗/语音输入调用）：
  去做任务 [哈米亚的请求]        do quest <name>                 → 查 pfQuest 目标怪刷新区域（击杀目标 + 物品掉落怪）→ 寻路过去 → 到位后自动开始打这个任务
  去任务区域 [哈米亚的请求]      quest area <name>               → 同上，但只前往区域、不自动打怪
  找npc交任务：[杀戮的理由]     turn in quest 杀戮的理由        → 查 pfQuest 交任务 NPC 坐标 → 寻路过去交任务
  找npc：纳萨诺斯·凋零者        find npc <name>                → 查 NPC 坐标并走过去
  打怪：毒性瘟疫蝙蝠,巨型瘟疫蝙蝠  farm mob <name> [, ...]        → 启动 farm.py 自动打怪
  打怪：[冬泉熊怪的威胁] [讨厌的蝙蝠]  farm [quest] [quest]          → 按任务名启动自动打怪（多任务并行）
  去 77,58                      goto 77 58                     → 走到地图坐标
  回血 / heal                                                   → 脱战回血（farm.heal_self 流程）
  停 / stop                                                     → 取消当前动作

用法:
  python -W ignore nlcmd.py "找npc交任务：[杀戮的理由]"          # 直接执行
  python -W ignore nlcmd.py --dry "找npc交任务：[杀戮的理由]"    # 只解析不执行
  python -W ignore nlcmd.py --dry "turn in quest [杀戮的理由]"
"""
import argparse
import re
import sys
import time

import pfdb

BRACKET_RE = re.compile(r"[\[【（(「『\"“]([^\]】）)」』\"”]+)[\]】）)」』\"”]")
FULLWIDTH = str.maketrans("０１２３４５６７８９，：；（）［］　", "0123456789,:;()[] ")

# “去做任务 / 完成任务 / 任务区域 / do quest / quest area”触发词（交任务已在前面分支处理）
_QUEST_TRIGGER_RE = re.compile(
    r"(?:去|前往|过去|去到|到|跑|跑回)?\s*(?:做|完成|跑|清|刷|打|找|搞定)\s*(?:一下|个|完|这个|那个)?\s*任务"
    r"|任务\s*(?:的)?\s*(?:区域|怪区|刷怪区|刷新区|地点|位置|地方|点)"
    r"|do\s+(?:the\s+)?quest|go\s+(?:to\s+)?(?:the\s+)?quest(?:\s+area)?|quest\s+area",
    re.I)
# 说了“区域/只去”之类 → 只前往不打怪
_QUEST_TRAVEL_ONLY_RE = re.compile(r"区域|怪区|刷怪区|刷新区|只去|仅去|先不(?:打|杀)|area", re.I)


def norm(text):
    return (text or "").translate(FULLWIDTH).strip()


def _pick_title(rest):
    """从“: [xxx] 吧”之类文本里抠出任务名/NPC名：优先括号内，其次去掉标点/语气词"""
    rest = norm(rest)
    rest = re.sub(r"^[\s,，。.、:：;；!！?？~～-]+", "", rest)
    if not rest:
        return ""
    m = BRACKET_RE.search(rest)
    if m:
        return m.group(1).strip()
    rest = re.sub(r"^(是|为|任务|的)?\s*[:：]?\s*", "", rest)
    rest = re.split(r"[，,。.!！?？；;]", rest)[0].strip()
    rest = re.sub(r"(吧|啊|呀|哦|了|好吗|谢谢|please)$", "", rest).strip()
    return rest.strip(" ：:")


def _farm_titles(rest):
    """“打怪”后面的部分 → 名字列表：支持 [任务A] [任务B] 或 A, B"""
    rest = norm(rest)
    out = []
    if BRACKET_RE.search(rest):
        for m in BRACKET_RE.finditer(rest):
            t = m.group(1).strip()
            if t:
                out.append(t)
        rest = BRACKET_RE.sub(" ", rest)
        rest = re.sub(r"(和|与|以及|还有|及|,|，|、|/|;|；)", " ", rest)
        for x in rest.split():
            if x:
                out.append(x)
        return out
    rest = re.sub(r"^[\s,，。.、:：;；!！?？~～-]+", "", rest)
    rest = re.sub(r"(吧|啊|呀|哦|了|好吗|谢谢|please)$", "", rest).strip(" ：:")
    return [x for x in re.split(r"[,，、/\s]+", rest) if x]


def parse(text):
    """自然语言 → 计划 dict：{"action": ..., ...}。无法识别时 {"action":"unknown"}"""
    raw = norm(text)
    if not raw:
        return {"action": "unknown", "text": raw}
    low = raw.lower()
    compact = re.sub(r"\s+", "", low)

    # ---- 停止 ----
    if re.fullmatch(r"(停|停止|停下|取消|算了|别动|stop|cancel|halt|abort)[!！。.]?", compact):
        return {"action": "stop"}

    # ---- 帮助 ----
    if compact in ("help", "?", "？", "帮助", "怎么用", "命令"):
        return {"action": "help"}

    # ---- 交任务（找 NPC 交任务）----
    m = re.search(r"交(?:付|还)?(?:一下)?任务|还任务|turn[\s-]*in(?:\s+the)?(?:\s+quest)?|hand[\s-]*in(?:\s+the)?(?:\s+quest)?|turnin", raw, re.I)
    if m or re.search(r"(交|还)\s*[:：]?\s*[\[【「『]", raw):
        if m:
            after = _pick_title(raw[m.end():])
            before = _pick_title(raw[:m.start()])
            # “找NPC交任务”里 “找NPC” 不是任务名；去掉找npc/去/帮我 之类前缀
            before = re.sub(r"(找|去|帮我|请)?\s*npc.*$", "", before, flags=re.I).strip()
            title = after or before
        else:
            title = _pick_title(raw)
        return {"action": "turnin", "quest": title, "text": raw}

    # ---- 找 NPC ----
    m = re.search(r"(?:找|寻找|去找|定位)?\s*npc\s*[:：]?\s*(.+)", raw, re.I)
    if m or re.search(r"find\s+(?:the\s+)?npc\s+(.+)", raw, re.I):
        if not m:
            m = re.search(r"find\s+(?:the\s+)?npc\s+(.+)", raw, re.I)
        title = _pick_title(m.group(1))
        return {"action": "findnpc", "npc": title, "text": raw}

    # ---- 去做任务（前往任务目标区域；默认到位后开始打该任务，说“任务区域/只去”则只前往）----
    m = _QUEST_TRIGGER_RE.search(raw)
    if m:
        after = _pick_title(raw[m.end():])
        before = raw[:m.start()]
        if not after and before:
            before = re.sub(r"^\s*(?:去|前往|过去|去到|到|跑|跑回|帮我|请|把)+", "", before)
            after = _pick_title(before)
        title = after
        travel_only = bool(_QUEST_TRAVEL_ONLY_RE.search(raw))
        return {"action": "quest", "quest": title, "farm_after": not travel_only, "text": raw}

    # ---- 打怪 / 刷怪（也支持直接说任务名，如 打怪：[冬泉熊怪的威胁]）----
    m = re.search(r"(?:去打怪|去刷怪|去杀怪|打怪|刷怪|杀怪|去打|去刷|farm|kill)\s*[:：]?\s*(.+)", raw, re.I)
    if m:
        mobs = _farm_titles(m.group(1))
        if mobs:
            return {"action": "farm", "mobs": mobs, "text": raw}

    # ---- 回血 ----
    if re.search(r"回血|治疗|加血|heal\b|rest\b", low):
        return {"action": "heal", "text": raw}

    # ---- 走到坐标 ----
    m = re.search(r"(?:去|走到|前往|跑到|goto|go\s*to|travel\s*to|move\s*to)\s*[:：]?\s*(\d{1,3})\s*[,，\s]\s*(\d{1,3})", low)
    if not m:
        m = re.fullmatch(r"(\d{1,3})\s*[,，]\s*(\d{1,3})", low)
    if m:
        return {"action": "goto", "x": int(m.group(1)), "y": int(m.group(2)), "text": raw}
    # 语音常把 “77 58” 连读成 “7758”（四位数字 → 前两位 x、后两位 y）
    m = re.search(r"(?:去|走到|前往|跑到|goto|go\s*to|travel\s*to|move\s*to)\D{0,6}?(\d{2})(\d{2})\b", low)
    if m:
        return {"action": "goto", "x": int(m.group(1)), "y": int(m.group(2)), "text": raw}

    return {"action": "unknown", "text": raw}


def _classify_farm(items):
    """目标名字列表 → (怪 id 列表, 任务列表, 未知列表)；任务名支持 [ ] / 错别字 / 同音字"""
    mobs, quests, unknown = [], [], []
    for mb in items:
        mb = str(mb).strip()
        if not mb:
            continue
        if mb.isdigit():
            mobs.append(mb)
            continue
        hid = pfdb.unit_id_by_name(mb)
        if hid:
            if str(hid) not in mobs:
                mobs.append(str(hid))
            continue
        hit = pfdb.match_quest_name(mb)
        if hit:
            qid, qname, score = hit
            if qid not in [q["id"] for q in quests]:
                quests.append({"id": qid, "name": qname, "title": mb, "score": round(score, 2)})
            continue
        unknown.append(mb)
    return mobs, quests, unknown


def resolve(plan):
    """补全数据库查到的信息：quest_id / 交任务 NPC / 坐标。返回同一个 dict（加 resolved 字段）。"""
    act = plan.get("action")
    if act == "turnin":
        title = plan.get("quest") or ""
        if not title:
            plan["error"] = "没听清任务名，请按“找npc交任务：[任务名]”来说"
            return plan
        hit = pfdb.match_quest_name(title)
        if not hit:
            plan["error"] = "pfQuest 数据库里没找到任务：%s" % title
            return plan
        qid, qname, score = hit
        npcs = pfdb.quest_npcs(qid)
        ends = npcs.get("end") or npcs.get("start") or []
        withcoord = [n for n in ends if n["coords"]]
        plan.update({"quest": qname, "quest_id": qid, "score": round(score, 2),
                     "npcs": [{"id": n["id"], "name": n["name"], "coords": n["coords"]} for n in ends]})
        if not withcoord:
            plan["error"] = "任务 [%s] (#%d) 在数据库里没有可用的交任务 NPC 坐标" % (qname, qid)
            return plan
        n0 = withcoord[0]
        # 坐标 (x, y, map) → 默认只取第一个
        x, y, mp = n0["coords"][0]
        plan["npc"] = {"id": n0["id"], "name": n0["name"], "x": x, "y": y, "map": mp}
    elif act == "findnpc":
        name = plan.get("npc") or ""
        if not name:
            plan["error"] = "没听清 NPC 名字，请按“找npc：名字”来说"
            return plan
        found = pfdb.find_npcs(name)
        withcoord = [n for n in found if n["coords"]]
        plan["npcs"] = found
        if not withcoord:
            plan["error"] = "没找到带坐标的 NPC：%s" % name
            return plan
        n0 = withcoord[0]
        x, y, mp = n0["coords"][0]
        plan["npc"] = {"id": n0["id"], "name": n0["name"], "x": x, "y": y, "map": mp}
    elif act == "farm":
        mobs, quests, unknown = _classify_farm(plan.get("mobs") or [])
        plan["farm_mobs"] = mobs
        plan["quests"] = quests
        if unknown:
            plan["error"] = "pfQuest 里没找到怪或任务：%s" % ", ".join(unknown)
        elif not mobs and not quests:
            plan["error"] = "没指定怪或任务"
    elif act == "quest":
        title = plan.get("quest") or ""
        if not title:
            plan["error"] = "没听清任务名，请按“去做任务 [任务名]”来说"
            return plan
        hit = pfdb.match_quest_name(title)
        if not hit:
            plan["error"] = "pfQuest 数据库里没找到任务：%s" % title
            return plan
        qid, qname, score = hit
        try:
            info = pfdb.quest_areas(qid)
        except Exception as e:  # noqa: BLE001
            plan["error"] = "读取任务 #%d 数据失败: %s" % (qid, str(e)[:100])
            return plan
        plan.update({"quest": qname, "quest_id": qid, "score": round(score, 2),
                     "mobs": info["mobs"], "items": info["items"], "main_map": info["main_map"],
                     "areas": info["areas"], "fallback": info["fallback"]})
        if not info["areas"] and not info["fallback"]:
            plan["error"] = "任务 [%s] (#%d) 在数据库里没有目标怪刷新点，也没有可用的接/交任务坐标" % (qname, qid)
    return plan


def describe(plan):
    """给用户看的一行/多行说明"""
    act = plan.get("action")
    if act == "unknown":
        return ("没听懂：%r（试试“去做任务 [任务名]” / “找npc交任务：[任务名]” / “打怪：怪名” / "
                "“去 77,58” / “回血” / “停”）" % plan.get("text", ""))
    if act == "help":
        return ("可用命令：\n"
                "  去做任务 [任务名]      查 pfQuest 目标怪刷新区域 → 寻路过去，到位后自动开始打这个任务\n"
                "  去任务区域 [任务名]    同上，但只前往区域、不自动打怪\n"
                "  找npc交任务：[任务名]   查 pfQuest 交任务 NPC 并寻路过去交任务\n"
                "  找npc：名字             查 NPC 坐标并走过去\n"
                "  打怪：怪名[, 怪名2] / 打怪：[任务名]  启动自动打怪（可多个任务并行）\n"
                "  去 77,58               走到地图坐标\n"
                "  回血 / 停              脱战回血 / 取消")
    if plan.get("error"):
        return "✗ %s" % plan["error"]
    if act == "turnin":
        n = plan["npc"]
        return "任务 [%s] (#%d%s) → 交任务 NPC %s (#%d) @ (%.1f, %.1f) 地图 %s" % (
            plan["quest"], plan["quest_id"], "" if plan.get("score", 1) >= 0.999 else " 语音容错%.2f" % plan["score"],
            n["name"], n["id"], n["x"], n["y"], n["map"])
    if act == "findnpc":
        n = plan["npc"]
        return "NPC %s (#%d) @ (%.1f, %.1f) 地图 %s" % (n["name"], n["id"], n["x"], n["y"], n["map"])
    if act == "farm":
        parts = []
        if plan.get("quests"):
            parts.append("任务 " + " / ".join(
                "[%s](#%d%s)" % (q["name"], q["id"], "" if q["score"] >= 0.999 else " 容错%.2f" % q["score"])
                for q in plan["quests"]))
        if plan.get("farm_mobs"):
            parts.append("怪 " + ", ".join(plan["farm_mobs"]))
        if not parts:
            return "自动打怪：%s" % ", ".join(plan["mobs"])
        return "自动打怪：%s" % "，".join(parts)
    if act == "goto":
        return "走到地图坐标 (%.1f, %.1f)" % (plan["x"], plan["y"])
    if act == "quest":
        mobs = plan.get("mobs") or []
        areas = plan.get("areas") or []
        fb = plan.get("fallback") or []
        lines = ["任务 [%s] (#%d%s)" % (plan["quest"], plan["quest_id"],
                                      "" if plan.get("score", 1) >= 0.999 else " 语音容错%.2f" % plan["score"])]
        if mobs:
            txt = ", ".join("%s(%d%s)" % (m["name"] or "?", m["id"], "" if m.get("via") == "kill" else " 掉落")
                            for m in mobs[:8])
            if len(mobs) > 8:
                txt += " 等 %d 种" % len(mobs)
            lines.append("  目标怪 %s" % txt)
        if areas:
            lines.append("  刷新区域 %d 个（地图 id=%s）：%s" % (
                len(areas), plan.get("main_map"),
                " / ".join("(%.0f,%.0f)×%d" % a for a in areas[:4])))
        elif fb:
            lines.append("  没有目标怪刷新点 → 兜底坐标：%s" % " / ".join(
                "%s (%.1f,%.1f)" % (f["label"], f["x"], f["y"]) for f in fb[:3]))
        lines.append("  → 寻路前往最近的区域，%s" % (
            "到位后自动开始打这个任务" if plan.get("farm_after", True) else "只前往区域、不打怪"))
        return "\n".join(lines)
    if act == "heal":
        return "脱战回血"
    if act == "stop":
        return "停止当前动作"
    return str(plan)


def execute(plan, log_path=None):
    """执行解析好的计划（阻塞，直到该动作结束或失败）。返回 True/False。"""
    act = plan.get("action")
    if act in ("unknown", "help") or plan.get("error"):
        print(describe(plan), flush=True)
        return False
    if act == "stop":
        print("（没有正在运行的动作可停；如 farm.py 在跑请 Ctrl+C）", flush=True)
        return True
    if act in ("turnin", "findnpc", "goto", "heal", "quest"):
        import questrun
        return questrun.run_plan(plan, log_path=log_path)
    if act == "farm":
        import subprocess
        import os
        args = [sys.executable, "-W", "ignore", os.path.join(os.path.dirname(os.path.abspath(__file__)), "farm.py")]
        for mb in plan.get("farm_mobs", []):
            args += ["--mob", mb]
        for q in plan.get("quests", []):
            args += ["--quest", q["name"]]
        print("▶ 启动:", " ".join(args), flush=True)
        subprocess.call(args)
        return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("text", nargs="*", help="自然语言命令，如 “找npc交任务：[杀戮的理由]”")
    ap.add_argument("-c", "--cmd", "--command", dest="cmd", default=None,
                    help="自然语言命令字符串（等价于直接写 text），如 -c \"找npc交任务 [讨厌的蝙蝠]\"")
    ap.add_argument("--dry", action="store_true", help="只解析并显示计划，不操作游戏")
    a = ap.parse_args()
    raw = (a.cmd if a.cmd is not None else " ".join(a.text)).strip()
    if not raw:
        ap.print_help()
        return 2
    plan = resolve(parse(raw))
    print("命令:", raw)
    print(describe(plan))
    if a.dry:
        return 0
    ok = execute(plan)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())


def _self_test():
    cases = [
        ("找npc交任务：[杀戮的理由]", "turnin", "杀戮的理由"),
        ("找NPC交任务 杀戮的理由", "turnin", "杀戮的理由"),
        ("交任务：杀戮的理由", "turnin", "杀戮的理由"),
        ("交 [杀戮的理由]", "turnin", "杀戮的理由"),
        ("turn in quest [杀戮的理由]", "turnin", "杀戮的理由"),
        ("turn in 杀戮的理由", "turnin", "杀戮的理由"),
        ("杀路的理由交任务", "turnin", None),
        ("找npc：纳萨诺斯·凋零者", "findnpc", "纳萨诺斯·凋零者"),
        ("find npc 纳萨诺斯·凋零者", "findnpc", "纳萨诺斯·凋零者"),
        ("打怪：毒性瘟疫蝙蝠,巨型瘟疫蝙蝠", "farm", None),
        ("farm 毒性瘟疫蝙蝠", "farm", None),
        ("打怪：[冬泉熊怪的威胁]", "farm", None),
        ("打怪：[冬泉熊怪的威胁], [讨厌的蝙蝠]", "farm", None),
        ("去 77,58", "goto", None),
        ("goto 77 58", "goto", None),
        ("go to 7758", "goto", None),
        ("回血", "heal", None),
        ("stop", "stop", None),
        ("今天天气怎么样", "unknown", None),
    ]
    bad = 0
    for text, act, quest in cases:
        p = parse(text)
        got = p.get("npc") if act == "findnpc" else p.get("quest")
        ok = p.get("action") == act and (quest is None or got == quest)
        if not ok:
            bad += 1
            print("FAIL", repr(text), "→", p)
    print("self-test: %d/%d passed" % (len(cases) - bad, len(cases)))
    return bad
