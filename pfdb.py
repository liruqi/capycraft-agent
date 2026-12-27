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
import math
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
_ITEM_DATA = [os.path.join(PF, "db", "items.lua"),
              os.path.join(PFT, "db", "items-turtle.lua")]
_ITEM_LOC = [os.path.join(PF, "db", "zhCN", "items.lua"),
             os.path.join(PFT, "db", "zhCN", "items-turtle.lua")]
_OBJECT_DATA = [os.path.join(PF, "db", "objects.lua"),
                os.path.join(PFT, "db", "objects-turtle.lua")]
_OBJECT_LOC = [os.path.join(PF, "db", "zhCN", "objects.lua"),
               os.path.join(PFT, "db", "zhCN", "objects-turtle.lua")]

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


def _block_any(s, key):
    """同 _block，但不要求 key 前必须换行（用于块内子表，如 ["U"] = { ... } / ["coords"] = { ... }）"""
    m = re.search(r'\["%s"\]\s*=\s*\{' % re.escape(str(key)), s)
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


def _id_list(seg):
    """`{ 12, 34 }` 或 `{ [12] = 100, [34] = 5 }` → [12, 34]（只取 id，不取数值）"""
    if not seg:
        return []
    out = []
    keyed = re.findall(r"\[(\d+)\]\s*=\s*[\d.]+", seg)
    if keyed:
        for n in keyed:
            if int(n) not in out:
                out.append(int(n))
        return out
    inner = seg[1:-1] if seg.startswith("{") and seg.endswith("}") else seg
    for n in re.findall(r"\d+", inner):
        if int(n) not in out:
            out.append(int(n))
    return out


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


def quest_objectives(qid):
    """任务目标：{"units":[怪 id], "items":[物品 id], "objects":[对象 id], "areatriggers":[id]}"""
    qid = int(qid)
    cache = _cache.setdefault("quest_obj", {})
    if qid in cache:
        return cache[qid]
    out = {"units": [], "items": [], "objects": [], "areatriggers": []}
    for p in _QUEST_DATA:
        s = _read(p)
        blk = _block(s, qid)
        if not blk:
            continue
        obj = _block_any(blk, "obj")
        if not obj:
            continue
        for key, name in (("U", "units"), ("I", "items"), ("O", "objects"), ("A", "areatriggers")):
            for m in re.finditer(r'\["%s"\]\s*=\s*\{([\d,\s]+)\}' % key, obj):
                for n in re.findall(r"\d+", m.group(1)):
                    if int(n) not in out[name]:
                        out[name].append(int(n))
    cache[qid] = out
    return out


def quest_mobs(qid, with_item_sources=True):
    """任务目标怪：击杀目标（obj.U）+ 物品目标（obj.I）的掉落来源怪。
    返回 [{id, name, coords:[(x,y,map)], via:"kill" / "item:<物品id>"}]"""
    obj = quest_objectives(qid)
    mobs, seen = [], set()

    def add(uid, via):
        uid = int(uid)
        if uid in seen:
            return
        seen.add(uid)
        mobs.append({"id": uid, "name": unit_name(uid),
                     "coords": [(x, y, mp) for (x, y, mp, _z) in unit_coords(uid)],
                     "via": via})

    for uid in obj["units"]:
        add(uid, "kill")
    if with_item_sources:
        for iid in obj["items"]:
            for uid in item_sources(iid)["units"]:
                add(uid, "item:%d" % iid)
    return mobs


def quest_info(qid, with_item_sources=True):
    """任务信息：{id, name, mob_ids, mobs:[{id,name,coords:[(x,y,map)],via}]}
    with_item_sources=True 时把“物品目标”的掉落怪也算进目标怪（物品收集类任务也能自动打怪 / 找区域）"""
    qid = int(qid)
    mobs = quest_mobs(qid, with_item_sources=with_item_sources)
    return {"id": qid, "name": _quest_names().get(qid, ""),
            "mob_ids": [m["id"] for m in mobs], "mobs": mobs}


def cluster_points(points, radius=4.5):
    """把刷新坐标按距离聚成区域 → [(cx, cy, 点数), ...]（点数多的在前）"""
    groups = []
    for (x, y) in points:
        for g in groups:
            if math.hypot(g[0] - x, g[1] - y) <= radius:
                g[2].append((x, y))
                break
        else:
            groups.append([x, y, [(x, y)]])
    out = []
    for g in groups:
        pts = g[2]
        out.append((round(sum(p[0] for p in pts) / len(pts), 1),
                    round(sum(p[1] for p in pts) / len(pts), 1), len(pts)))
    out.sort(key=lambda t: -t[2])
    return out


def quest_areas(qid, radius=4.5):
    """任务“要做的地方”：目标怪刷新区域（只取点数最多的地图）+ 没有目标怪时的兜底坐标。
    返回 {"quest_id","name","mobs","items","main_map","areas":[(cx,cy,点数)],"fallback":[{"label","x","y","map"}]}"""
    from collections import Counter
    qid = int(qid)
    obj = quest_objectives(qid)
    mobs = quest_mobs(qid)
    cnt = Counter(mp for m in mobs for (_x, _y, mp) in m["coords"])
    main_map = cnt.most_common(1)[0][0] if cnt else None
    points = [(x, y) for m in mobs for (x, y, mp) in m["coords"] if mp == main_map]
    areas = cluster_points(points, radius)
    fallback = []
    for oid in obj["objects"]:
        nm = object_name(oid) or "#%d" % oid
        for (x, y, mp, _z) in object_coords(oid):
            fallback.append({"label": "任务目标对象 %s" % nm, "x": x, "y": y, "map": mp})
    if not areas and not fallback:
        for which, label in (("start", "接任务"), ("end", "交任务")):
            for uid in _npc_refs(qid, which):
                nm = unit_name(uid) or "#%d" % uid
                for (x, y, mp, _z) in unit_coords(uid):
                    fallback.append({"label": "%s NPC %s" % (label, nm), "x": x, "y": y, "map": mp})
            for oid in _obj_refs(qid, which):
                nm = object_name(oid) or "#%d" % oid
                for (x, y, mp, _z) in object_coords(oid):
                    fallback.append({"label": "%s对象 %s" % (label, nm), "x": x, "y": y, "map": mp})
    return {"quest_id": qid, "name": _quest_names().get(qid, ""), "mobs": mobs,
            "items": [{"id": i, "name": item_name(i)} for i in obj["items"]],
            "main_map": main_map, "areas": areas, "fallback": fallback}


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


# ---------------- 物品 / 对象（物品目标掉落来源、可交互对象坐标） ----------------

def _loc_names(paths, cache_key):
    if cache_key in _cache:
        return _cache[cache_key]
    d = {}
    for p in paths:
        s = _read(p)
        for m in re.finditer(r'\[(\d+)\]\s*=\s*"((?:[^"\\]|\\.)*)"', s):
            d[int(m.group(1))] = _unescape(m.group(2))
    _cache[cache_key] = d
    return d


def item_name(iid):
    return _loc_names(_ITEM_LOC, "item_names").get(int(iid), "")


def object_name(oid):
    return _loc_names(_OBJECT_LOC, "object_names").get(int(oid), "")


def item_sources(iid):
    """物品来源（pfQuest db/items*.lua）：{"units":[掉落怪 id], "objects":[可交互对象 id]}"""
    iid = int(iid)
    cache = _cache.setdefault("item_src", {})
    if iid in cache:
        return cache[iid]
    units, objects = [], []
    for p in _ITEM_DATA:
        s = _read(p)
        blk = _block(s, iid)
        if not blk:
            continue
        for uid in _id_list(_block_any(blk, "U")):
            if uid not in units:
                units.append(uid)
        for oid in _id_list(_block_any(blk, "O")):
            if oid not in objects:
                objects.append(oid)
    out = {"units": units, "objects": objects}
    cache[iid] = out
    return out


def object_coords(oid):
    """对象（可交互物）坐标 → [(x, y, map_id, zone_id), ...]"""
    oid = int(oid)
    cache = _cache.setdefault("object_coords", {})
    if oid in cache:
        return cache[oid]
    out = []
    for p in _OBJECT_DATA:
        s = _read(p)
        blk = _block(s, oid)
        if not blk:
            continue
        sub = _block_any(blk, "coords")
        if not sub:
            continue
        for m in re.finditer(r"\{\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*(\d+)\s*(?:,\s*(\d+)\s*)?\}", sub):
            out.append((float(m.group(1)), float(m.group(2)), int(m.group(3)), int(m.group(4) or 0)))
    cache[oid] = out
    return out


def object_info(oid):
    return {"id": int(oid), "name": object_name(oid),
            "coords": [(x, y, mp) for (x, y, mp, _z) in object_coords(oid)]}


def _obj_refs(qid, which):
    """任务里 start / end 段的对象 id 列表（["start"]["O"] / ["end"]["O"]）"""
    out = []
    for p in _QUEST_DATA:
        s = _read(p)
        blk = _block(s, qid)
        if not blk:
            continue
        seg = _block_any(blk, which)
        if not seg:
            continue
        for m in re.finditer(r'\["O"\]\s*=\s*\{([\d,\s]+)\}', seg):
            for n in re.findall(r"\d+", m.group(1)):
                if int(n) not in out:
                    out.append(int(n))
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
