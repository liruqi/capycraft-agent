"""执行自然语言命令：找 NPC（按插件坐标 / 地图“?”图标）→ 自动寻路（NumLock 自动奔跑 + 地图坐标 OCR 闭环转向）→ 交互交任务。

主要入口：
  run_plan(plan, log_path)    plan 来自 nlcmd.resolve()（action = turnin / findnpc / goto / heal）

寻路原理（用户思路）：
  - 打开世界地图，鼠标悬停在地图上让底栏显示“玩家 x,y”；
  - 按 NumLock 进入自动奔跑（再按一次停止）；地图不用关，奔跑中地图上的坐标照常更新；
  - 每轮截图 → 局部放大底栏 → 小模型 OCR 出玩家坐标；
  - 用前后两次坐标位移算出实际朝向，与“指向目标的方位角”比较，误差 > 8° 就按住 A/D 转向（边跑边转）；
  - 走不动的连续几轮就跳一下/转身，避免卡地形；到目标 1.6 单位内停跑；
  - 顺带在地图上找黄色 “?” 任务完成图标，跟插件坐标预测的位置对照。
"""
import base64
import io
import json
import math
import os
import re
import sys
import time
import urllib.request

from PIL import Image, ImageGrab

import cfg
import mapnav as mn
import noca
import navigate as nv
import pfdb
import pausectl

HERE = os.path.dirname(os.path.abspath(__file__))
OLLAMA = cfg.get("paths.ollama_host", "http://127.0.0.1:11434").rstrip("/")
MODEL = cfg.get("paths.ollama_model", "qwen3-vl:4b-instruct-q4_K_M")

# 动作按键（由 config.json / 游戏 bindings-cache.wtf 解析，查看：python cfg.py）
K_FORWARD = cfg.key("forward")
K_TURN_L = cfg.key("turn_left")
K_TURN_R = cfg.key("turn_right")
K_AUTORUN = cfg.key("autorun")
K_JUMP = cfg.key("jump")
K_MAP = cfg.key("map")

# 地图标定（东瘟疫之地默认“地区”视图，客户区 1234×1019）
X_A, X_B = 0.0835, -3.95
Y_A, Y_B = 0.1247, -18.6
MAP_AREA = (215, 165, 1055, 925)     # 地图内容区（排除顶部标签/右侧按钮/左侧任务栏）
COORD_CROP = (606, 930, 724, 958)    # 底栏“玩家 x,y”（悬停地图时才显示）
BAR_BOX = (440, 930, 720, 960)       # 底栏整行“鼠标 x,y 玩家 a,b”
COORD_PROMPT = "只输出图中的两个数字（玩家坐标），用英文逗号分隔，如 74,55。不要输出其他内容。"
HOVER_DESK = (610, 495)              # 悬停在地图中央的桌面坐标

TURN_MS_PER_DEG = 5.5                # A/D 键盘转向：约 180°/s ⇒ 5.5ms/°
TURN_MIN_MS, TURN_MAX_MS = 60, 1100
STOP_DIST = 1.6                      # 到达判定（地图单位）
MAX_ITERS = 45
STUCK_LIMIT = 3

_LOG = None


def set_log(path):
    global _LOG
    _LOG = path


def log(msg):
    line = time.strftime("%H:%M:%S ") + str(msg)
    print(line, flush=True)
    if _LOG:
        try:
            with open(_LOG, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass


# ---------------- 坐标变换 ----------------

def coord_to_px(x, y):
    return (x - X_B) / X_A, (y - Y_B) / Y_A


def px_to_coord(px, py):
    return X_A * px + X_B, Y_A * py + Y_B


def bearing(x0, y0, x1, y1):
    """地图坐标 (x0,y0)→(x1,y1) 的方位角，0=北(-y)，90=东(+x)"""
    return math.degrees(math.atan2(x1 - x0, -(y1 - y0))) % 360.0


def ang_diff(a, b):
    return (a - b + 180.0) % 360.0 - 180.0


# ---------------- 画面判断 ----------------

def bar_has_text(im):
    """底栏坐标文字（黄色“鼠标/玩家”）像素数"""
    px = im.convert("RGB").load()
    W, H = im.size
    n = 0
    for y in range(BAR_BOX[1], min(BAR_BOX[3], H)):
        for x in range(BAR_BOX[0], min(BAR_BOX[2], W)):
            r, g, b = px[x, y]
            if r > 170 and g > 110 and b < 120 and r - b > 60:
                n += 1
    return n


def map_visible(im):
    """世界地图打开且鼠标悬停（底栏出现坐标文字）"""
    return nv.map_parchment_frac(im) >= 0.5 and bar_has_text(im) >= 150


def grab():
    v = mn.VIS
    return ImageGrab.grab(bbox=(v[0], v[1], v[0] + v[2], v[1] + v[3]))


def hover_map(ch):
    """把鼠标移到地图中央（NOCA moveTo）。返回是否成功"""
    if not ch.state:
        ch.refresh()
    r = noca.call("POST", "/mouse/moveTo", {"state_id": ch.state,
                                            "target": {"point": {"space": "desktop_px", "x": HOVER_DESK[0], "y": HOVER_DESK[1]}},
                                            "duration_ms": 80})
    if r.get("ok"):
        sid = (r.get("data") or {}).get("final_successor_state_id")
        ch.state = sid or None
        return True
    ch.state = None
    return False


def ensure_map(ch, tries=3):
    """确保世界地图打开并已悬停。返回 (True, im) 或 (False, None)"""
    for i in range(tries):
        im = grab()
        if map_visible(im):
            return True, im
        # 先悬停（地图已开但鼠标没停在上面）
        hover_map(ch)
        time.sleep(0.5)
        im = grab()
        if map_visible(im):
            return True, im
        # 地图没开 → 按 M 打开（羊皮纸底色判断，避免把开着的图按关）
        if nv.map_parchment_frac(im) < 0.5:
            r = ch.key(K_MAP)
            if not r.get("ok"):
                log("  按 M 开图失败: %s" % str(r)[:80])
                time.sleep(0.6)
                continue
            time.sleep(1.4)
        else:
            # 羊皮纸在但底栏没有文字：可能鼠标没悬停，再 hover 一次
            hover_map(ch)
            time.sleep(0.4)
        im = grab()
        if map_visible(im):
            return True, im
    return False, None


def ocr_coords(im, tries=2):
    """底栏“玩家 x,y”→ (int x, int y) 或 None"""
    for _ in range(tries):
        c = im.convert("RGB").crop(COORD_CROP)
        c = c.resize((c.width * 4, c.height * 4), Image.LANCZOS)
        buf = io.BytesIO()
        c.save(buf, "PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        payload = {"model": MODEL, "messages": [{"role": "user", "content": COORD_PROMPT, "images": [b64]}],
                   "stream": False, "options": {"temperature": 0, "num_ctx": 1024, "num_predict": 10}}
        req = urllib.request.Request(OLLAMA + "/api/chat", data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                txt = json.loads(r.read().decode("utf-8"))["message"]["content"].strip()
        except Exception as e:
            log("  坐标 OCR 失败: %s" % str(e)[:90])
            return None
        m = re.search(r"(\d{1,3})\s*[,，]\s*(\d{1,3})", txt)
        if m:
            x, y = int(m.group(1)), int(m.group(2))
            if 0 <= x <= 100 and 0 <= y <= 100:
                return x, y
        log("  坐标 OCR 未读出: %r" % txt[:30])
        time.sleep(0.3)
    return None


def find_qmarks(im):
    """地图上的黄色 “?” / “!” 任务标记簇 → [(cx, cy, w, h, n), ...]。
    只认地图内容区，排除左侧任务追踪栏(x<215)与右上角按钮区。"""
    px = im.convert("RGB").load()
    x0, y0, x1, y1 = MAP_AREA
    x1 = min(x1, im.width)
    y1 = min(y1, im.height)
    pts = set()
    for y in range(y0, y1):
        for x in range(max(x0, 215), x1):
            r, g, b = px[x, y]
            if r > 185 and g > 160 and b < 95 and r - b > 110:
                pts.add((x, y))
    comps = []
    while pts:
        seed = pts.pop()
        stack = [seed]
        comp = [seed]
        while stack:
            cx, cy = stack.pop()
            for nx in (cx - 1, cx, cx + 1):
                for ny in (cy - 1, cy, cy + 1):
                    if (nx, ny) in pts:
                        pts.discard((nx, ny))
                        stack.append((nx, ny))
                        comp.append((nx, ny))
        if not (25 <= len(comp) <= 900):
            continue
        xs = [p[0] for p in comp]
        ys = [p[1] for p in comp]
        w, h = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
        if w > 42 or h > 46:      # 大片黄色文字/图标不算标记
            continue
        comps.append((round(sum(xs) / len(xs)), round(sum(ys) / len(ys)), w, h, len(comp)))
    comps.sort(key=lambda c: -c[4])
    return comps


# ---------------- Esc / 主菜单 ----------------

def menu_open(im):
    """游戏主菜单是否弹出：中央一列深红色按钮条（≥3 条横条）"""
    px = im.convert("RGB").load()
    W, H = im.size
    rows = []
    for y in range(430, min(660, H)):
        n = 0
        for x in range(540, min(680, W)):
            r, g, b = px[x, y]
            if r > 50 and g < 45 and b < 45 and r - g > 30:
                n += 1
        if n >= 85:
            rows.append(y)
    bands = 0
    prev = -9
    for y in rows:
        if y - prev > 4:
            bands += 1
        prev = y
    return bands >= 3


def clear_target(ch):
    """按 Esc 清目标；没有目标时 Esc 会弹出主菜单 → 自动再按一次 Esc 把它关掉（不让主菜单挂着）"""
    r = ch.key("escape")
    time.sleep(0.45)
    if menu_open(grab()):
        log("  Esc 弹出了主菜单 → 再按一次 Esc 关闭")
        ch.key("escape")
        time.sleep(0.5)
        if menu_open(grab()):
            log("  ⚠ 主菜单仍开着，再按一次 Esc")
            ch.key("escape")
            time.sleep(0.5)
    return r.get("ok")


# ---------------- 导航 ----------------

TURN_MS_PER_DEG = 4.8               # A/D 键盘转向（实测 d 600ms ≈ +135°，按 4.4~5.5 ms/° 取中）
MAX_SPEED = 1.3                     # 地图单位/秒 上限（用于剔除 OCR 误读的大跳变）
HP_ABORT = 0.72                     # 寻路中血量掉到 72% 以下 → 停跑、脱离


def stop_autorun(ch):
    r = ch.key(K_AUTORUN)
    if not r.get("ok"):
        log("  停止自动奔跑失败: %s" % str(r)[:80])


def read_pos(ch, tag=""):
    """抓图 → 若底栏坐标没显示则重新悬停/开图 → OCR 坐标。返回 (x,y) 或 None"""
    for _ in range(3):
        im = grab()
        if not map_visible(im):
            im = map_state(ch)
            if im is None:
                return None
        p = ocr_coords(im)
        if p:
            return p
        time.sleep(0.3)
    return None


def map_state(ch, tries=4):
    """确保世界地图打开 + 鼠标悬停其上（底栏坐标可见）。返回带底栏的截图或 None"""
    for _ in range(tries):
        im = grab()
        if map_visible(im):
            return im
        hover_map(ch)
        time.sleep(0.5)
        im = grab()
        if map_visible(im):
            return im
        # 地图没开 → 按 M；按完多等一会儿，地图渲染/名字加载有延迟
        r = ch.key(K_MAP)
        if not r.get("ok"):
            log("  按 M 开图失败: %s" % str(r)[:80])
            time.sleep(0.6)
            continue
        for wait in (1.6, 1.2, 1.2):
            time.sleep(wait)
            im = grab()
            if map_visible(im):
                return im
        hover_map(ch)
        time.sleep(0.4)
        im = grab()
        if map_visible(im):
            return im
    return None


def _ensure_running(ch, p0):
    """确认进入“移动”状态。返回 "autorun"（NumLock 自动奔跑确认在动）/ "hold"（用 W 分段跑）
    判定：按 NumLock 后隔 ~1s 连续两次 OCR 坐标不同 → 在跑。
    """
    for _ in range(2):
        r = ch.key(K_AUTORUN)
        if not r.get("ok"):
            break
        time.sleep(1.8)
        a = read_pos(ch)
        time.sleep(1.0)
        b = read_pos(ch)
        if a and b and a != b:
            log("  NumLock 自动奔跑已确认（%s → %s）" % (a, b))
            return "autorun"
        log("  按了 NumLock 但坐标没变（%s → %s）" % (a, b))
    log("  NumLock 自动奔跑没生效 → 改用 W 分段前进")
    return "hold"


def _safety_escape(ch, why="引到怪"):
    """寻路中被打/血量骤降：停止奔跑、清目标、转身跑开一段"""
    log("!! %s → 停止奔跑并逃跑" % why)
    try:
        stop_autorun(ch)
    except Exception:
        pass
    clear_target(ch)
    ch.hold(K_TURN_R, 800)
    for _ in range(4):
        ch.hold(K_FORWARD, 1500)
    try:
        close_map_if_open(ch)
    except Exception:
        pass


def nav_to(ch, tx, ty, stop=STOP_DIST, max_iters=MAX_ITERS):
    """自动寻路到地图坐标 (tx,ty)。返回 "arrived" / "timeout" / "combat" / "error"。"""
    im = map_state(ch)
    if im is None:
        log("✗ 打不开世界地图（战斗中？）")
        return "error"
    time.sleep(0.4)
    im = grab()
    if not map_visible(im):
        im = map_state(ch) or im
    qm = find_qmarks(im)
    ex, ey = coord_to_px(tx, ty)
    if qm:
        near = min(qm, key=lambda c: math.hypot(c[0] - ex, c[1] - ey))
        d = math.hypot(near[0] - ex, near[1] - ey)
        log("地图任务标记 %d 个，最近黄色标记 (%d,%d) 距插件预测 (%d,%d) %.0fpx (%.1f 单位)" % (
            len(qm), near[0], near[1], ex, ey, d, d / 11.0))
    else:
        log("地图上暂时没找到黄色 ?/! 标记（名字还没加载完/被筛选隐藏）")

    pos = ocr_coords(im) or read_pos(ch)
    if not pos:
        log("✗ 读不到玩家坐标（底栏没显示？）")
        return "error"
    x, y = pos
    dist = math.hypot(tx - x, ty - y)
    log("起点 (%d,%d) → 目标 (%.1f,%.1f)  距离 %.1f" % (x, y, tx, ty, dist))
    if dist <= stop:
        return "arrived"

    mode = _ensure_running(ch, (x, y))
    prev = (x, y)
    prev_t = time.time()
    heading = None
    zero = 0
    bad = 0
    turn_acc = 0.0
    t0 = time.time()
    it = 0
    try:
        while it < max_iters:
            it += 1
            # --- Alt+Z 暂停：停掉自动奔跑、原地等恢复 ---
            if pausectl.is_paused():
                log("⏸ 自动任务已暂停（Alt+Z 继续）")
                was_run = (mode == "autorun")
                if was_run:
                    stop_autorun(ch)
                while pausectl.is_paused():
                    time.sleep(0.25)
                log("▶ 自动任务恢复")
                if was_run:
                    ch.key(K_AUTORUN)
                    time.sleep(1.4)
                    mode = "autorun"
                continue
            # --- 取位置 ---
            if mode == "hold":
                r = ch.hold(K_FORWARD, 3500)
                if not r.get("ok"):
                    log("  W 前进失败: %s" % str(r)[:70])
            im = grab()
            hp = None
            try:
                import farm
                hp = farm.hp_fraction(im)
            except Exception:
                hp = None
            if hp is not None and hp < HP_ABORT:
                _safety_escape(ch, "寻路中血量 %.0f%%" % (hp * 100))
                return "combat"
            if not map_visible(im):
                im2 = map_state(ch)
                if im2 is None:
                    log("  地图界面丢失，重试")
                    continue
                im = im2
            pos = ocr_coords(im)
            if pos is None:
                log("  [%d] 坐标 OCR 失败，重试" % it)
                continue
            now = time.time()
            dt = max(0.3, now - prev_t)
            x, y = pos
            step = math.hypot(x - prev[0], y - prev[1])
            if step > max(1.6, dt * MAX_SPEED + 1.8):
                bad += 1
                log("  [%d] 忽略可疑读数 %s（上一点 %s，%.1fs 位移 %.1f 超速）" % (it, pos, prev, dt, step))
                if bad >= 4:
                    prev, prev_t, bad = pos, now, 0
                continue
            bad = 0
            if step >= 0.9:
                heading = bearing(prev[0], prev[1], x, y)
                zero = 0
            else:
                zero += 1
            dist = math.hypot(tx - x, ty - y)
            wanted = bearing(x, y, tx, ty)
            log("  [%d] 位置(%d,%d) 距目标%.1f 朝向%s 目标方位%.0f %s" % (
                it, x, y, dist, ("%.0f°" % heading) if heading is not None else "-", wanted,
                "(停走%d次)" % zero if zero else ""))
            prev, prev_t = (x, y), now
            if dist <= stop:
                if mode == "autorun":
                    stop_autorun(ch)
                log("✓ 到达 (%d,%d) 距目标 %.1f 单位，用时 %.0fs" % (x, y, dist, time.time() - t0))
                return "arrived"
            # --- 判断移动状态是否正常 ---
            if zero >= 3:
                if mode == "autorun":
                    log("  连续 %d 轮没位移 → 可能没在跑或卡住：跳一下，必要时切 W 模式" % zero)
                    ch.key(K_JUMP)
                if zero >= 5:
                    log("  → 切到 W 分段前进模式")
                    mode = "hold"
                zero = 0
            # --- 转向 ---
            if heading is not None:
                err = ang_diff(wanted, heading)
                if abs(err) >= 9.0:
                    ms = int(max(TURN_MIN_MS, min(TURN_MAX_MS, abs(err) * TURN_MS_PER_DEG)))
                    key = K_TURN_R if err > 0 else K_TURN_L
                    r = ch.hold(key, ms)
                    if not r.get("ok"):
                        log("  转向键失败: %s" % str(r)[:70])
                    else:
                        log("  转向%s %dms（误差 %+.0f°）" % ("右" if err > 0 else "左", ms, err))
                        heading = (heading + err) % 360.0
                        turn_acc += ms
                    time.sleep(0.15)
        log("超时：%d 轮内没走到（位置 (%d,%d) 距目标 %.1f）" % (max_iters, prev[0], prev[1],
                                                          math.hypot(tx - prev[0], ty - prev[1])))
        return "timeout"
    finally:
        if mode == "autorun":
            stop_autorun(ch)


# ---------------- 执行 ----------------

def setup_game(lp=None):
    """初始化全局窗口信息 + 让游戏在前台。返回 (ch, hwnd) 或 (None, None)"""
    gw = noca.game_window()
    if not gw:
        log("✗ 找不到 Wow.exe 窗口")
        return None, None
    pid, hwnd, rect, vis = gw
    mn.VIS = vis
    noca.FOREGROUND_HWND = hwnd
    mn.FOREGROUND_HWND = hwnd
    if noca.foreground()[0] != hwnd:
        try:
            noca.focus_window(hwnd)
        except Exception:
            pass
        time.sleep(0.5)
    ch = mn.Chain()
    ch.refresh()
    return ch, hwnd


def close_map_if_open(ch):
    im = grab()
    if nv.map_parchment_frac(im) > 0.5:
        ch.key(K_MAP)
        time.sleep(1.2)


def run_plan(plan, log_path=None):
    """执行 turnin / findnpc / goto 计划。返回是否成功走到/完成。"""
    if log_path:
        set_log(log_path)
    act = plan.get("action")
    if plan.get("error") or act not in ("turnin", "findnpc", "goto"):
        return False
    ch, hwnd = setup_game()
    if not ch:
        return False
    if act == "goto":
        tx, ty = float(plan["x"]), float(plan["y"])
        who = "坐标 (%.1f,%.1f)" % (tx, ty)
    else:
        n = plan["npc"]
        tx, ty = float(n["x"]), float(n["y"])
        who = "%s @ (%.1f, %.1f)" % (n["name"], tx, ty)
    log("寻路目标: %s" % who)
    res = nav_to(ch, tx, ty)
    if res != "arrived" or act == "goto":
        return res == "arrived"
    return interact_target(ch, hwnd, plan)


# ---------------- 交任务交互（走近后） ----------------

def interact_target(ch, hwnd, plan):
    """到 NPC 附近后：关地图 → 选中 NPC → 右键交互 → 尝试点掉对话/奖励框。"""
    close_map_if_open(ch)
    time.sleep(0.6)
    im = grab()
    im.save(os.path.join(noca.SHOTS, "questrun_arrived.png"))
    log("  已到附近，截图 shots/questrun_arrived.png 待交互（NPC: %s）" % plan["npc"].get("name"))
    return True


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["goto", "turnin", "findnpc", "qmarks"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--log", default=None)
    a = ap.parse_args()
    if a.cmd == "goto":
        ok = run_plan({"action": "goto", "x": float(a.args[0]), "y": float(a.args[1])}, a.log)
        sys.exit(0 if ok else 1)
    if a.cmd == "turnin":
        import nlcmd
        plan = nlcmd.resolve(nlcmd.parse("找npc交任务：[%s]" % " ".join(a.args)))
        print(nlcmd.describe(plan))
        sys.exit(0 if run_plan(plan, a.log) else 1)
    if a.cmd == "qmarks":
        from PIL import Image
        im = Image.open(a.args[0]).convert("RGB")
        print(find_qmarks(im))
