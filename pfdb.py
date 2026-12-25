"""从 pfQuest / pfQuest-turtle 插件数据库读取任务与目标怪信息（名字、目标怪 id、刷新坐标）。

数据来源（TurtleWoW 客户端目录 Interface/AddOns）：
  - pfQuest/db/quests.lua               任务目标  obj.U = { mobId, ... }
  - pfQuest-turtle/db/quests-turtle.lua 同上（Turtle 新增/改写的任务）
  - pfQuest/db/zhCN/quests.lua          任务名（T = 标题）
  - pfQuest-turtle/db/zhCN/quests-turtle.lua
  - pfQuest/db/units.lua                怪物刷新坐标 coords = { {x, y, map, zone}, ... }
  - pfQuest-turtle/db/units-turtle.lua
  - pfQuest/db/zhCN/units.lua           怪物名  [id] = "名字"
  - pfQuest-turtle/db/zhCN/units-turtle.lua

坐标 (x, y) 与游戏地图底栏“玩家 x,y”同一坐标系（0~100），可直接用于地图导航。
"""
import json
import os
import re

import cfg

GAME_DIR = cfg.get("paths.wow_dir") or os.environ.get("WOW_DIR", r"D:\Games\TurtleWoW")
ADDONS = os.path.join(GAME_DIR, "Interface", "AddOns")
PF = os.path.join(ADDONS, "pfQuest")
PFT = os.path.join(ADDONS, "pfQuest-turtle")

_QUEST_DATA = [os.path.join(PF, "db", "quests.lua"),
               os.path.join(PFT, "db", "quests-turtle.lua")]
_QUEST_LOC = [os.path.join(PF, "db", "zhCN", "quests.lua"),
              os.path.join(PFT, "db", "zhCN", "quests-turtle.lua")]
_UNIT_DATA = [os.path.join(PF, "db", "units.lua"),
              os.path.join(PFT, "db", "units-turtle.lua")]
_UNIT_LOC = [os.path.join(PF, "db", "zhCN", "units.lua"),
             os.path.join(PFT, "db", "zhCN", "units-turtle.lua")]

_cache = {}


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _block(s, key):
    """取出 `[key] = { ... }` 的完整花括号块（字符串内的括号不计）"""
    m = re.search(r'\n\s*\["?%s"?\]\s*=\s*\{' % re.escape(str(key)), s)
    if not m:
        return None
    i = s.index("{", m.start())
    depth = 0
    j = i
    in_str = False
    q = ""
    while j < len(s):
        ch = s[j]
        if in_str:
            if ch == "\\":
                j += 2
                continue
            if ch == q:
                in_str = False
        else:
            if ch in "\"'":
                in_str = True
                q = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return s[i:j + 1]
        j += 1
    return None


def _unescape(s):
    return s.replace('\\"', '"').replace("\\\\", "\\")


def _unit_names():
    if "unit_names" in _cache:
        return _cache["unit_names"]
    d = {}
    for p in _UNIT_LOC:
        s = _read(p)
        for m in re.finditer(r'\[(\d+)\]\s*=\s*"((?:[^"\\]|\\.)*)"', s):
            d[int(m.group(1))] = _unescape(m.group(2))
    _cache["unit_names"] = d
    return d


def _quest_names():
    if "quest_names" in _cache:
        return _cache["quest_names"]
    d = {}
    for p in _QUEST_LOC:
        s = _read(p)
        for m in re.finditer(r'\n\s*\[(\d+)\]\s*=\s*\{', s):
            blk = _block(s, m.group(1))
            if not blk:
                continue
            t = re.search(r'\["T"\]\s*=\s*"((?:[^"\\]|\\.)*)"', blk)
            if t:
                d.setdefault(int(m.group(1)), _unescape(t.group(1)))
    _cache["quest_names"] = d
    return d


def unit_name(uid):
    return _unit_names().get(int(uid), "")


def unit_id_by_name(name):
    name = name.strip()
    for uid, nm in _unit_names().items():
        if nm == name:
            return uid
    for uid, nm in _unit_names().items():
        if name and name in nm:
            return uid
    return None


def unit_coords(uid):
    """返回 [(x, y, map_id, zone_id), ...]"""
    if "unit_coords" in _cache:
        d = _cache["unit_coords"]
    else:
        d = {}
        _cache["unit_coords"] = d
    uid = int(uid)
    if uid in d:
        return d[uid]
    out = []
    for p in _UNIT_DATA:
        s = _read(p)
        blk = _block(s, uid)
        if not blk:
            continue
        cb = re.search(r'\["coords"\]\s*=\s*\{', blk)
        if not cb:
            continue
        sub = _block(blk, "coords")
        if not sub:
            continue
        for m in re.finditer(r"\{\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\}", sub):
            out.append((float(m.group(1)), float(m.group(2)), int(m.group(3)), int(m.group(4))))
    d[uid] = out
    return out


def quest_info(qid):
    """任务信息：{id, name, mob_ids, mobs:[{id,name,coords:[(x,y,map)]}]}"""
    qid = int(qid)
    name = _quest_names().get(qid, "")
    mob_ids = []
    for p in _QUEST_DATA:
        s = _read(p)
        blk = _block(s, qid)
        if not blk:
            continue
        ob = re.search(r'\["obj"\]\s*=\s*\{', blk)
        if not ob:
            continue
        obj = _block(blk, "obj")
        if not obj:
            continue
        for m in re.finditer(r'\["U"\]\s*=\s*\{([\d,\s]+)\}', obj):
            for n in re.findall(r"\d+", m.group(1)):
                if int(n) not in mob_ids:
                    mob_ids.append(int(n))
    mobs = []
    for mid in mob_ids:
        coords = [(x, y, mp) for (x, y, mp, _z) in unit_coords(mid)]
        mobs.append({"id": mid, "name": unit_name(mid), "coords": coords})
    return {"id": qid, "name": name, "mob_ids": mob_ids, "mobs": mobs}


def find_mobs(specs):
    """specs: 怪物名或 id（字符串/整数）列表 → [{id,name,coords:[(x,y,map)]}]"""
    out = []
    seen = set()
    for sp in specs:
        sp = str(sp).strip()
        if not sp:
            continue
        uid = None
        if sp.isdigit():
            uid = int(sp)
        else:
            uid = unit_id_by_name(sp)
        if uid is None or uid in seen:
            continue
        seen.add(uid)
        coords = [(x, y, mp) for (x, y, mp, _z) in unit_coords(uid)]
        out.append({"id": uid, "name": unit_name(uid) or sp, "coords": coords})
    return out


# ---------------- 任务名模糊查找 / NPC（start、end） ----------------

def quest_names():
    """{qid: 中文任务名}"""
    return _quest_names()


def _norm(s):
    s = (s or "").strip().lower()
    if _T2S is not None:
        try:
            s = _T2S.convert(s)
        except Exception:
            pass
    return re.sub(r"[\s\[\]【】（）()：:，,。.、!！?？\"'“”‘’]", "", s)


try:
    from opencc import OpenCC as _OpenCC
    _T2S = _OpenCC("t2s")
except Exception:
    _T2S = None


def _pinyin(s):
    try:
        from pypinyin import lazy_pinyin
        return " ".join(lazy_pinyin(s))
    except Exception:
        return s


def match_quest_name(text, cutoff=0.72):
    """按任务名（可带 [ ]、错别字、同音字、繁体）找任务。返回 (qid, name, score) 或 None。"""
    import difflib
    q = _norm(text)
    if not q:
        return None
    names = _quest_names()
    best = None
    pq = None
    for qid, nm in names.items():
        n = _norm(nm)
        if not n:
            continue
        if q == n:
            score = 1.0
        elif n in q or (len(q) >= 2 and q in n):
            score = 0.93
        else:
            score = difflib.SequenceMatcher(None, q, n).ratio() * 0.9
            if score < cutoff:
                # 同音字容错：拼音串相似（如 “杀路的理由” ≈ “杀戮的理由”）
                if pq is None:
                    pq = _pinyin(q).replace(" ", "")
                pn = _pinyin(n).replace(" ", "")
                ps = difflib.SequenceMatcher(None, pq, pn).ratio()
                if ps > score:
                    score = ps * 0.92
        if best is None or score > best[2]:
            best = (qid, nm, score)
    if best and best[2] >= cutoff:
        return best
    return None


def _npc_refs(qid, which):
    """任务里 start / end 段的 NPC id 列表（["end"]["U"] / ["start"]["U"]）"""
    out = []
    for p in _QUEST_DATA:
        s = _read(p)
        blk = _block(s, qid)
        if not blk:
            continue
        m = re.search(r'\["%s"\]\s*=\s*\{' % which, blk)
        if not m:
            continue
        seg = _block(blk, which)
        if not seg:
            continue
        um = re.search(r'\["U"\]\s*=\s*\{([\d,\s]+)\}', seg)
        if um:
            for n in re.findall(r"\d+", um.group(1)):
                if int(n) not in out:
                    out.append(int(n))
    return out


def npc_info(uid):
    """NPC/单位信息：{id, name, coords:[(x,y,map), ...]}"""
    uid = int(uid)
    coords = [(x, y, mp) for (x, y, mp, _z) in unit_coords(uid)]
    return {"id": uid, "name": unit_name(uid), "coords": coords}


def quest_npcs(qid):
    """任务相关 NPC：start=接任务、end=交任务。返回 {id, name, start:[npc], end:[npc]}"""
    return {"id": int(qid), "name": _quest_names().get(int(qid), ""),
            "start": [npc_info(u) for u in _npc_refs(qid, "start")],
            "end": [npc_info(u) for u in _npc_refs(qid, "end")]}


def find_npcs(spec):
    """按 NPC 名字模糊找（返回 [{id,name,coords}]，最多 8 个）"""
    import difflib
    q = _norm(spec)
    if not q:
        return []
    scored = []
    for uid, nm in _unit_names().items():
        n = _norm(nm)
        if not n:
            continue
        if q == n:
            sc = 1.0
        elif n in q or q in n:
            sc = 0.93
        else:
            sc = difflib.SequenceMatcher(None, q, n).ratio()
        if sc >= 0.72:
            scored.append((sc, uid))
    scored.sort(reverse=True)
    return [npc_info(uid) for _sc, uid in scored[:8]]


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "quest":
        # python pfdb.py quest 杀戮的理由
        txt = " ".join(sys.argv[2:])
        m = match_quest_name(txt)
        print("match:", m)
        if m:
            print(json.dumps(quest_npcs(m[0]), ensure_ascii=False, indent=1))
        sys.exit(0)
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        info = quest_info(int(sys.argv[1]))
        print(info["id"], info["name"])
        for mob in info["mobs"]:
            print("  ", mob["id"], mob["name"], len(mob["coords"]), mob["coords"][:5])
    else:
        for mob in find_mobs(sys.argv[1:] or ["毒性瘟疫蝙蝠", "巨型瘟疫蝙蝠"]):
            print(mob["id"], mob["name"], len(mob["coords"]), mob["coords"][:5])
