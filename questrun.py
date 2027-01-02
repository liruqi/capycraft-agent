"""执行自然语言命令：找 NPC（按插件坐标 / 地图“?”图标）→ 自动寻路（NumLock 自动奔跑 + 地图坐标 OCR 闭环转向）→ 交互交任务；
或“去做任务 [任务名]”：查任务目标怪刷新区域 → 寻路过去 → 到位后自动启动 farm.py 打这个任务。

主要入口：
  run_plan(plan, log_path)    plan 来自 nlcmd.resolve()（action = turnin / findnpc / goto / quest）

寻路原理（用户思路）：
  - 打开世界地图，鼠标悬停在地图上让底栏显示“玩家 x,y”；
  - 启动后先走直线：立即“W 试探前进+原地小步右转”测出当前朝向，转向终点直线方位后按 NumLock 奔跑（不等路线规划）；
  - 同时后台基于地图截图规划路线：把地图截图裁出来画 7x8 网格（A-G / 1-8）交给视觉模型规划格子路线（避开高山/峡谷，湖泊水面可通行）；
    校验为合法相邻格子序列后，把路线直接画回地图截图上；规划完成后暂停前进，用 Windows 原生弹窗展示“截图+规划路线图”，
    用户手动确认：Enter/【采用规划路线】→ 从当前位置续接规划途经点走；Esc/【继续直线】→ 无视规划继续直线；
  - 按 NumLock 进入自动奔跑（再按一次停止；只按一次，没动就停掉改 W 分段，避免又把它按关）；地图不用关，奔跑中地图上的坐标照常更新；
  - 每轮截图 → 局部放大底栏 → 小模型 OCR 出玩家坐标；
  - 用前后两次坐标位移算出实际朝向，与“指向目标的方位角”比较，误差 > 8° 就按住 A/D 转向（边跑边转）；
  - 奔跑中每 N 轮关地图截画面问视觉模型（选择题）正前方近处是否被陡坡/大树/岩石挡住 → 有就提前向侧方转 75° 前进一段绕开；
  - 连续几轮没位移（卡住）→ 关地图截图问模型往 left/right/back 绕 → 转向并前进一段后继续；自动奔跑连卡 2 次则切 W 分段前进；
  - 人形态按 `H` 原野疾驰加速奔跑：只按一次，靠右上角 buff 图标判断是否生效（图标在就不重复按，消失了才再按）；`config.json` 的 `keys.sprint` 可改键；
  - 到目标 1.6 单位内停跑；
  - 顺带在地图上找黄色 “?” 任务完成图标，跟插件坐标预测的位置对照。
"""
import base64
import io
import json
import math
import os
import re
import sys
import threading
import time
import urllib.request

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from PIL import Image, ImageDraw, ImageFont, ImageGrab

import bridge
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
K_SPRINT = cfg.key("sprint")          # 原野疾驰（人形态按 H 加速奔跑，出现右上角 buff 图标，过期才再按）

# 地图标定（东瘟疫之地默认“地区”视图，客户区 1234×1019）
X_A, X_B = 0.0835, -3.95
Y_A, Y_B = 0.1247, -18.6
MAP_AREA = (215, 165, 1055, 925)     # 地图内容区（排除顶部标签/右侧按钮/左侧任务栏）
COORD_CROP = (606, 930, 724, 958)    # 底栏“玩家 x,y”（悬停地图时才显示）
BAR_BOX = (440, 930, 720, 960)       # 底栏整行“鼠标 x,y 玩家 a,b”
COORD_PROMPT = "只输出图中的两个数字（玩家坐标），用英文逗号分隔，如 74,55。不要输出其他内容。"
HOVER_DESK = (610, 495)              # 悬停在地图中央的桌面坐标

TURN_MIN_MS, TURN_MAX_MS = 60, 1100
TURN_STEP_MS = 100                  # 单次转向按键时长（每次只按 ~100ms；长按 600~850ms 实测误差太大/常整段丢失）
STOP_DIST = 1.6                      # 到达判定（地图单位）
MAX_ITERS = 45
STUCK_LIMIT = 3

_LOG = None
_LOG_LOCK = threading.Lock()


def set_log(path):
    global _LOG
    _LOG = path


def log(msg):
    line = time.strftime("%H:%M:%S ") + str(msg)
    with _LOG_LOCK:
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
    """读当前地图坐标 (x,y)。
    NocaBridge（bridge.mode=on + 快照新鲜 + geo=1）优先：GetPlayerMapPosition 0~100，免开图/悬停/OCR；
    读不到时退回：抓图 → 若底栏坐标没显示则重新悬停/开图 → OCR 坐标。"""
    br = bridge.get()
    if br.enabled and br.mode == "on":
        br.poll()
        if br.ok():
            pos = br.pos()
            if pos:
                return pos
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
    """确认进入“移动”状态。返回 "autorun"（NumLock 自动奔跑确认在动）/ "hold"（用 W 分段跑）。
    只按一次 NumLock：没动时不重复按（否则会把刚打开的自动奔跑又关掉），改为停掉后走 W 模式。"""
    r = ch.key(K_AUTORUN)
    if not r.get("ok"):
        log("  按 NumLock 失败: %s → 改用 W 分段前进" % str(r)[:80])
        return "hold"
    time.sleep(1.6)
    a = read_pos(ch)
    time.sleep(1.0)
    b = read_pos(ch)
    if a and b and a != b:
        log("  NumLock 自动奔跑已确认（%s → %s）" % (a, b))
        return "autorun"
    log("  按了 NumLock 但坐标没变（%s → %s）→ 停掉自动奔跑，改用 W 分段前进" % (a, b))
    ch.key(K_AUTORUN)          # 关掉刚打开的自动奔跑，避免与 W 模式混用
    time.sleep(0.3)
    return "hold"


TURN_PROBE_MS = TURN_STEP_MS                 # 朝向未知时每次原地右转约 20°（单次 ~100ms）再试探
PROBE_FORWARD_MS = 800                       # 试探前进时长（约走 1~3 单位，坐标至少跳 1）
PROBE_MIN_MOVE = 0.35                        # 试探位移达到这个值就认为确实在朝该方向移动


def _probe_step(ch, x0, y0, forward_ms=PROBE_FORWARD_MS):
    """在当前朝向按 W 走一小段并读坐标，返回 ((x,y), 位移距离)"""
    q_hold(ch, K_FORWARD, forward_ms)
    time.sleep(0.25)
    p = read_pos(ch)
    if not p:
        return (x0, y0), 0.0
    return p, math.hypot(p[0] - x0, p[1] - y0)


def turn_towards(ch, heading, wanted, tag="  调整朝向："):
    """已知当前朝向 heading、目标方位 wanted：按误差用 A/D 分多次短按（每次 ~TURN_STEP_MS=100ms）转到目标方向。
    一次长按 600~1100ms 实测误差太大（日志：右转 801ms 后实际朝向几乎没变、或转过头）→ 拆成 100ms 一步，
    每步后重算剩余误差，最后不足一步按实际剩余角度按。返回新朝向估计。"""
    err = ang_diff(wanted, heading)
    if abs(err) < 9.0:
        return heading
    ms = int(max(TURN_MIN_MS, min(TURN_MAX_MS, abs(err) * TURN_MS_PER_DEG)))
    key = K_TURN_R if err > 0 else K_TURN_L
    n = turn_press(ch, key, ms)
    if n > 0:
        log("  %s%s %dms（%d 步×~%dms，朝向 %.0f° → 目标方位 %.0f°，误差 %+.0f°）" % (
            tag, "右转" if err > 0 else "左转", ms, n, TURN_STEP_MS, heading, wanted, err))
        return (heading + err) % 360.0
    log("  转向键失败（%s）" % ("右" if err > 0 else "左"))
    return heading


def align_to_target(ch, x, y, wanted, max_probes=10):
    """朝向未知时：原地小步右转 + 前进试探，用实际位移方向测出当前朝向，
    再按规划路线的目标方位 wanted 转向。返回 (heading 或 None, 最新 (x,y))。
    NocaBridge（mode=on 且 bridge.facing_use=true）有 GetPlayerFacing 时直接用桥接朝向，不用试探走一步；
    facing_use=false 时仍实测朝向，但把桥接朝向对照打进日志，供校准 bridge.facing_sign / facing_offset_deg。"""
    br = bridge.get()
    facing_br = None
    if br.enabled and br.mode == "on":
        br.poll()
        if br.ok() and br.facing() is not None:
            raw = float(br.facing())
            sign = float(cfg.get("bridge.facing_sign", 1) or 1)
            off = float(cfg.get("bridge.facing_offset_deg", 0) or 0)
            facing_br = (sign * raw + off) % 360.0
            if bool(cfg.get("bridge.facing_use", False)):
                log("  🧭 桥接朝向 %.0f°（GetPlayerFacing=%.1f°）→ 目标方位 %.0f°" % (facing_br, raw, wanted))
                heading_br = turn_towards(ch, facing_br, wanted)
                return heading_br, (x, y)
    for i in range(max_probes):
        p1, moved = _probe_step(ch, x, y)
        if moved >= PROBE_MIN_MOVE:
            heading = bearing(x, y, p1[0], p1[1])
            log("  🧭 测出当前朝向 %.0f°（试探前进 (%d,%d)→(%d,%d) 位移 %.1f）→ 目标方位 %.0f°" % (
                heading, x, y, p1[0], p1[1], moved, wanted))
            if facing_br is not None:
                log("  🧭 桥接朝向对照 %.0f°（GetPlayerFacing=%.1f°）vs 实测 %.0f° → 差 %+.0f°"
                    "（校准 bridge.facing_sign / facing_offset_deg 后可设 facing_use=true）" % (
                        facing_br, float(br.facing() or 0), heading, ang_diff(facing_br, heading)))
            heading = turn_towards(ch, heading, wanted)
            return heading, p1
        # 没走动：可能正面对山壁/树/栏杆 → 原地右转约 40° 再试
        q_hold(ch, K_TURN_R, TURN_PROBE_MS)
        time.sleep(0.2)
        x, y = p1
    log("  ! 试探 %d 个方向都走不动（被围住/卡死）→ 交给视觉模型绕行" % max_probes)
    return None, (x, y)


def _safety_escape(ch, why="引到怪"):
    """寻路中被打/血量骤降：停止奔跑、清目标、转身跑开一段"""
    log("!! %s → 停止奔跑并逃跑" % why)
    try:
        stop_autorun(ch)
    except Exception:
        pass
    clear_target(ch)
    turn_press(ch, K_TURN_R, 800)
    for _ in range(4):
        ch.hold(K_FORWARD, 1500)
    try:
        close_map_if_open(ch)
    except Exception:
        pass


# ---------------- 视觉避障 / 地图路线规划（qwen3-vl） ----------------

VISION_EVERY = 4                 # 奔跑中每 N 轮主动做一次视觉避障检测
VISION_MIN_SEC = 9.0             # 两次主动检测至少间隔秒数
WAYPOINT_STOP = 2.6              # 中间途经点到达判定（单位，可粗一些）
AVOID_PROMPT_TIME = 140          # 单次视觉模型超时（秒）

# ---- 原野疾驰（人形态按 H 加速奔跑）：按一次，施法成功后右上角出现 buff 图标；图标还在就不重复按，消失了再按 ----
SPRINT_ZONE_REL = (0.64, 0.015, 0.865, 0.34)   # 右上角小地图左侧 buff 图标区（相对窗口宽高的比例）
SPRINT_POLL_SEC = 1.2            # 检查 buff 图标的间隔（秒）
SPRINT_RETRY_SEC = 6.0           # 按了 H 但没看到 buff 图标（冷却中/没生效）→ 隔这么久再试
SPRINT_MATCH_TH = 14.0           # 模板匹配平均绝对灰度差阈值（实机：生效时 ~0，消失后 ~31）
_SPRINT = {"tpl": None, "cx": 0, "cy": 0, "last_poll": 0.0, "last_press": 0.0,
           "active": False, "miss": 0}


def _sprint_zone(im):
    w, h = im.size
    x0, y0, x1, y1 = SPRINT_ZONE_REL
    return int(w * x0), int(h * y0), int(w * x1), int(h * y1)


def _sprint_find(im, tpl, cx, cy, rx=60, ry=80):
    """在右上角 buff 区（上次图标位置 ±rx/±ry）滑窗匹配模板；返回 (最小平均灰度差, (x,y))"""
    g = np.asarray(im.convert("L"), dtype=np.float32)
    H, W = g.shape
    th, tw = tpl.shape
    zx0, zy0, zx1, zy1 = _sprint_zone(im)
    sx0, sy0 = max(zx0, cx - rx), max(zy0, cy - ry)
    sx1, sy1 = min(zx1, cx + rx + tw), min(zy1, cy + ry + th)
    if sx1 - sx0 < tw or sy1 - sy0 < th:
        return 999.0, None
    win = g[sy0:sy1, sx0:sx1]
    sw = sliding_window_view(win, (th, tw))
    d = np.abs(sw - tpl).mean(axis=(2, 3))
    i = np.unravel_index(int(np.argmin(d)), d.shape)
    return float(d.min()), (sx0 + int(i[1]), sy0 + int(i[0]))


def _sprint_learn_icon(before, after):
    """对比按 H 前后的右上角：新出现的方形 buff 图标 → (灰度模板, x, y)；没新图标返回 None"""
    if before.size != after.size:
        return None
    a = np.asarray(before.convert("L"), dtype=np.float32)
    b = np.asarray(after.convert("L"), dtype=np.float32)
    zx0, zy0, zx1, zy1 = _sprint_zone(after)
    m = np.abs(a - b)[zy0:zy1, zx0:zx1] > 30.0
    if int(m.sum()) < 100:
        return None
    rows = np.where(m.sum(axis=1) >= 8)[0]
    if len(rows) == 0:
        return None
    segs = []
    s = p = int(rows[0])
    for y in rows[1:]:
        y = int(y)
        if y - p > 1:
            segs.append((s, p))
            s = y
        p = y
    segs.append((s, p))
    for r0, r1 in segs:                       # 从上往下找：图标是近方形块，下面的 "N/A" 文字块太扁会跳过
        cols = np.where(m[r0:r1 + 1].sum(axis=0) >= 8)[0]
        if len(cols) == 0:
            continue
        c0, c1 = int(cols.min()), int(cols.max())
        bw, bh = c1 - c0 + 1, r1 - r0 + 1
        if 16 <= bw <= 64 and 16 <= bh <= 64 and abs(bw - bh) <= 8:
            ix0, iy0 = zx0 + c0 + 2, zy0 + r0 + 2      # 去掉边框 2px 取内部
            ix1, iy1 = zx0 + c1 - 1, zy0 + r1 - 1
            if ix1 - ix0 < 10 or iy1 - iy0 < 10:
                continue
            return b[iy0:iy1, ix0:ix1].copy(), ix0, iy0
    return None


def sprint_update(ch, im):
    """原野疾驰（人形态按 H）：施法成功后右上角会出现 buff 图标 → 图标在就不重复按；
    图标消失（buff 到期）才再按一次。返回当前是否生效。"""
    st = _SPRINT
    now = time.time()
    if now - st["last_poll"] < SPRINT_POLL_SEC:
        return st["active"]
    st["last_poll"] = now
    tpl = st["tpl"]
    if tpl is not None:
        sc, loc = _sprint_find(im, tpl, st["cx"], st["cy"])
        if sc < SPRINT_MATCH_TH:
            if not st["active"]:
                log("  ⚡ 原野疾驰 buff 生效中（图标匹配 %.1f）→ 不重复按 %s" % (sc, str(K_SPRINT).upper()))
            st["active"] = True
            st["miss"] = 0
            if loc:
                st["cx"], st["cy"] = loc
            return True
        st["miss"] += 1
        if st["active"] and st["miss"] < 2:          # 单帧没对上（特效/遮挡）先等下一轮确认
            return True
        if st["active"]:
            log("  ⏳ 原野疾驰 buff 图标消失（匹配差 %.1f）→ 重新按 %s" % (sc, str(K_SPRINT).upper()))
        st["active"] = False
    # 不在 buff 中：按 H 发动（距上次按键至少 SPRINT_RETRY_SEC，避免冷却中狂按）
    if now - st["last_press"] >= SPRINT_RETRY_SEC:
        st["last_press"] = now
        if not q_tap(ch, K_SPRINT):
            log("  ! 原野疾驰按键 %s 发送失败" % str(K_SPRINT).upper())
            return False
        time.sleep(0.9)
        time.sleep(0.5)
        im3 = grab()                       # 施法后等 0.9+0.5s 取图，避开刚按下的转圈特效
        if tpl is None:
            got = _sprint_learn_icon(im, im3)
            if got:
                t, x, y = got
                st.update(tpl=t, cx=x, cy=y, active=True, miss=0)
                log("  ⚡ 原野疾驰发动成功（按 %s）→ 右上角出现 buff 图标 [%dx%d @%d,%d]，生效中不重复按" % (
                    str(K_SPRINT).upper(), t.shape[1], t.shape[0], x, y))
                return True
            log("  ⚡ 按了 %s（原野疾驰）但右上角没看到新 buff 图标（冷却中/未生效？%.0fs 后再试）" % (
                str(K_SPRINT).upper(), SPRINT_RETRY_SEC))
            return False
        sc, loc = _sprint_find(im3, tpl, st["cx"], st["cy"])
        if sc < SPRINT_MATCH_TH:
            st["active"] = True
            st["miss"] = 0
            if loc:
                st["cx"], st["cy"] = loc
            log("  ⚡ 原野疾驰发动成功（按 %s）→ buff 图标已出现，生效中不重复按" % str(K_SPRINT).upper())
            return True
        log("  ⚡ 按了 %s（原野疾驰）但没看到 buff 图标（冷却中？%.0fs 后再试）" % (
            str(K_SPRINT).upper(), SPRINT_RETRY_SEC))
        return False
    return bool(st["active"])

FRONT_PROMPT = (
    "这是《魔兽世界》游戏画面，角色在画面中央偏下、面朝屏幕正前方。"
    "看画面：角色正前方紧挨着（往前走 1~2 秒内就会碰到）的是什么？从选项里选一个："
    "A.开阔的平地或道路  B.陡坡或山壁  C.大树干或树根  D.岩石、墙或建筑  E.水面。"
    "只输出选项字母（A/B/C/D/E）加一句 15 字以内的原因。")
SIDE_PROMPT = (
    "这是《魔兽世界》游戏画面，角色在画面中央、面朝屏幕正前方。"
    "%s应该往哪边绕过去？只输出一个词：left（向左转绕过）或 right（向右转绕过）或 back（后退掉头）。")


def _fg():
    """游戏窗口当前是否在前台（直发按键要求）"""
    try:
        return noca.foreground()[0] == noca.FOREGROUND_HWND
    except Exception:
        return False


def _vl_ask(prompt, im, max_w=640, num_predict=60, timeout=AVOID_PROMPT_TIME):
    """问视觉模型（缩图 + JPEG + 非思考模式）。返回文本或 None"""
    try:
        w, h = im.size
        if w > max_w:
            im = im.resize((max_w, max(1, int(h * max_w / w))), Image.LANCZOS)
        buf = io.BytesIO()
        im.convert("RGB").save(buf, "JPEG", quality=85)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        payload = {"model": MODEL, "messages": [{"role": "user", "content": prompt, "images": [b64]}],
                   "stream": False, "think": False,
                   "options": {"temperature": 0, "num_predict": num_predict}}
        req = urllib.request.Request(OLLAMA + "/api/chat", data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))["message"]["content"].strip()
    except Exception as e:
        log("  [视觉模型] 调用失败: %s" % str(e)[:90])
        return None


def q_tap(ch, key, hold_ms=28):
    """快速按一下键：游戏窗口在前台时用 keybd_event 直发（毫秒级），否则回退 NOCA。"""
    if _fg():
        try:
            import farm
            if farm.fast_tap(key, 1, 0, hold_ms):
                return True
        except Exception:
            pass
    r = ch.key(key)
    time.sleep(0.4)
    return bool(r.get("ok"))


def q_hold(ch, key, ms):
    """按住一个键 ms 毫秒：前台直发（毫秒级），否则回退 NOCA。"""
    if _fg():
        try:
            import farm
            if farm.fast_tap(key, 1, 0, ms):
                return True
        except Exception:
            pass
    r = ch.hold(key, ms)
    time.sleep(0.1)
    return bool(r.get("ok"))


def turn_press(ch, key, total_ms, step_ms=None):
    """把一次转向拆成多次短按（每次 ≤ TURN_STEP_MS=100ms，中间隔 60ms 让游戏采样/生效），
    返回成功按下的次数（0=失败）。实测长按 600~850ms 常整段丢失/误差极大；单次 ~100ms 稳定得多。"""
    step = max(30, int(step_ms or TURN_STEP_MS))
    left = int(total_ms)
    n = 0
    while left > 0:
        ms = min(step, left)
        if not q_hold(ch, key, ms):
            return n
        left -= ms
        n += 1
        if left > 0:
            time.sleep(0.06)
    return n


def vision_obstacle(im, stuck=False):
    """问视觉模型：前方是否被挡住、该往哪边绕（选择题比让它直接报坐标可靠）。
    stuck=True 表示已经走不动被卡住，直接问往哪边绕。
    返回 {"front": "A".."E"/None, "blocked": bool, "side": "left"/"right"/"back"/None, "reason": str}"""
    out = {"front": None, "blocked": False, "side": None, "reason": ""}
    if not stuck:
        t = _vl_ask(FRONT_PROMPT, im, max_w=640, num_predict=36)
        if not t:
            return out
        out["reason"] = t.replace("\n", " ")[:50]
        m = re.search(r"[A-E]", t)
        if m:
            out["front"] = m.group(0)
        out["blocked"] = out["front"] in ("B", "C", "D")
        if not out["blocked"]:
            return out
    q = SIDE_PROMPT % ("角色往前走被地形/障碍卡住、走不动了。" if stuck else "角色正前方被挡住了。")
    t2 = _vl_ask(q, im, max_w=640, num_predict=8)
    if t2:
        t2l = t2.lower()
        for k in ("left", "right", "back"):
            if k in t2l:
                out["side"] = k
                break
        out["reason"] = (out["reason"] + " | " + t2.replace("\n", " ")[:36]).strip(" |")
    return out


def vision_detour(ch, side):
    """按模型建议绕障碍：向侧面转约 75°（back=掉头 170°）后前进一段。转向拆成 ~100ms 短按（长按误差大），
    前进仍一次按住（直发按键，毫秒级）。"""
    if side == "back":
        turn_press(ch, K_TURN_R, 850)
        time.sleep(0.15)
        q_hold(ch, K_FORWARD, 1300)
    elif side == "right":
        turn_press(ch, K_TURN_R, 380)
        time.sleep(0.15)
        q_hold(ch, K_FORWARD, 1400)
    else:
        turn_press(ch, K_TURN_L, 380)
        time.sleep(0.15)
        q_hold(ch, K_FORWARD, 1400)


def game_shot_no_map(ch):
    """截游戏画面（若世界地图开着、挡住了画面，先直发 M 关掉）。返回 (im, was_open)。"""
    im = grab()
    if nv.map_parchment_frac(im) < 0.5:
        return im, False
    q_tap(ch, K_MAP)
    time.sleep(0.7)
    return grab(), True


def reopen_map(ch, tries=4):
    """重新打开世界地图并悬停（底栏坐标可见）。返回带底栏的截图或 None"""
    for _ in range(tries):
        im = grab()
        if map_visible(im):
            return im
        if nv.map_parchment_frac(im) < 0.5:
            q_tap(ch, K_MAP)
            time.sleep(1.4)
        else:
            hover_map(ch)
            time.sleep(0.4)
    im = grab()
    return im if map_visible(im) else None


# 地图格子（让模型按格子选路，比让它直接报坐标可靠）：显示区 x 14..84 → 7 列 A-G，y 2..98 → 8 行 1-8
CELL_X0, CELL_XS, CELL_NX = 14, 10, 7
CELL_Y0, CELL_YS, CELL_NY = 2, 12, 8
CELL_COLS = "ABCDEFG"
ROUTE_PROMPT = (
    "这是《魔兽世界》世界地图截图，上面画了青色网格：列标 A-G（从左到右），行标 1-8（从上到下）。"
    "绿色圈 S 是起点，在 %(sc)s 格（坐标 %(sx)g,%(sy)g）；紫色圈 T 是终点，在 %(tc)s 格（坐标 %(tx)g,%(ty)g）。"
    "角色不能爬高山、翻山脊、穿峡谷（图中隆起、有山体纹理的深色区域不可通行），可以走平地、道路，湖和浅水可以通行。"
    "请规划一条从 S 格走到 T 格、避开高山、尽量短的格子路线：每一步只能走到上下左右相邻的格子，不能斜走。"
    "只输出 JSON 数组（格子名字列表，从 S 格开始、到 T 格结束），例如 [\"A1\",\"B1\",\"B2\"]，不要解释。")


def cell_of(x, y):
    """地图坐标 → 格子名（如 C6）；超出格子范围返回 None"""
    i = int((x - CELL_X0) // CELL_XS)
    j = int((y - CELL_Y0) // CELL_YS)
    if 0 <= i < CELL_NX and 0 <= j < CELL_NY:
        return CELL_COLS[i] + str(j + 1)
    return None


def cell_center(name):
    i, j = _cell_ij(name)
    return CELL_X0 + (i + 0.5) * CELL_XS, CELL_Y0 + (j + 0.5) * CELL_YS


def _cell_ij(name):
    return CELL_COLS.index(name[0]), int(name[1]) - 1


def _local_px(x, y):
    """地图坐标 → 地图裁切图（MAP_AREA）里的像素坐标"""
    px, py = coord_to_px(x, y)
    return px - MAP_AREA[0], py - MAP_AREA[1]


def draw_cells(im, sx, sy, tx, ty):
    """在地图 MAP_AREA 裁切图上画 7x8 格子 + 列/行号 + S/T 圈，返回裁切图"""
    x0, y0, x1, y1 = MAP_AREA
    crop = im.convert("RGB").crop((x0, y0, min(x1, im.width), min(y1, im.height)))
    d = ImageDraw.Draw(crop)
    try:
        font_big = ImageFont.truetype("arialbd.ttf", 18)
    except Exception:
        font_big = ImageFont.load_default()
    for i in range(CELL_NX + 1):
        lx, _ = _local_px(CELL_X0 + i * CELL_XS, 0)
        d.line([(lx, 0), (lx, crop.height)], fill=(0, 255, 255), width=1)
        if i < CELL_NX:
            d.text((lx + 3, 1), CELL_COLS[i], fill=(0, 255, 255), font=font_big)
    for j in range(CELL_NY + 1):
        _, ly = _local_px(0, CELL_Y0 + j * CELL_YS)
        d.line([(0, ly), (crop.width, ly)], fill=(0, 255, 255), width=1)
        if j < CELL_NY:
            d.text((2, ly + 1), str(j + 1), fill=(0, 255, 255), font=font_big)
    for name, (cx, cy), col in (("S", (sx, sy), (0, 255, 0)), ("T", (tx, ty), (255, 0, 255))):
        lx, ly = _local_px(cx, cy)
        d.ellipse([lx - 7, ly - 7, lx + 7, ly + 7], outline=col, width=3)
        d.text((lx + 9, ly - 10), name, fill=col, font=font_big)
    return crop


def cells_to_waypoints(cells, sx, sy, tx, ty):
    """校验模型给的格子序列（起点格→终点格、每步上下左右相邻）→ 拐点坐标列表（含真实终点）；无效返回 None"""
    if not cells or len(cells) > 30:
        return None
    sc, tc = cell_of(sx, sy), cell_of(tx, ty)
    if not sc or not tc or cells[0] != sc or cells[-1] != tc:
        return None
    for a, b in zip(cells, cells[1:]):
        ia, ib = _cell_ij(a), _cell_ij(b)
        if abs(ia[0] - ib[0]) + abs(ia[1] - ib[1]) != 1:
            return None
    # 只在拐弯处的格子生成途经点（直行经过的格子不绕去格中心）
    keep = []
    for i in range(1, len(cells) - 1):
        a, b, c = _cell_ij(cells[i - 1]), _cell_ij(cells[i]), _cell_ij(cells[i + 1])
        if (b[0] - a[0], b[1] - a[1]) != (c[0] - b[0], c[1] - b[1]):
            keep.append(cells[i])
    wps = [cell_center(c) for c in keep]
    wps = [p for p in wps if math.hypot(p[0] - sx, p[1] - sy) >= 3.0]
    wps.append((tx, ty))
    return wps


def plan_route_im(im, sx, sy, tx, ty):
    """把带格子的地图截图发给视觉模型，规划绕开高山/峡谷的路线。
    返回 (waypoints, cells)；失败返回 (None, None)"""
    sc, tc = cell_of(sx, sy), cell_of(tx, ty)
    if not sc or not tc or sc == tc:
        return None, None
    crop = draw_cells(im, sx, sy, tx, ty)
    t = _vl_ask(ROUTE_PROMPT % {"sc": sc, "tc": tc, "sx": sx, "sy": sy, "tx": tx, "ty": ty},
                crop, max_w=760, num_predict=80)
    if not t:
        return None, None
    cells = []
    for c in re.findall(r"[A-G][1-8]", t):
        if not cells or cells[-1] != c:
            cells.append(c)
    wps = cells_to_waypoints(cells, sx, sy, tx, ty)
    if not wps:
        log("  [路线规划] 模型输出不是 %s→%s 的相邻格子路线，不采用: %s" % (
            sc, tc, "→".join(cells[:16]) or t.replace("\n", " ")[:60]))
        return None, None
    total = 0.0
    pts = [(sx, sy)] + wps
    for a, b in zip(pts, pts[1:]):
        total += math.hypot(b[0] - a[0], b[1] - a[1])
    straight = math.hypot(tx - sx, ty - sy)
    if total > max(straight * 3.2, straight + 30.0):
        log("  [路线规划] 模型路线绕太远（%.0f 单位，直线 %.0f）→ 不采用" % (total, straight))
        return None, None
    return wps, cells


def draw_route(im, sx, sy, tx, ty, wps, cells=None):
    """地图裁切图（带 7x8 网格/S/T）上画规划路线：橙色=模型给的格子中心连线，红色=实际途经点/终点及编号"""
    crop = draw_cells(im, sx, sy, tx, ty)
    d = ImageDraw.Draw(crop)
    try:
        font = ImageFont.truetype("arialbd.ttf", 14)
    except Exception:
        font = ImageFont.load_default()
    if cells:
        pts = [_local_px(sx, sy)]
        for c in cells:
            pts.append(_local_px(*cell_center(c)))
        pts.append(_local_px(tx, ty))
        if len(pts) >= 2:
            d.line(pts, fill=(255, 150, 0), width=3)
    pts2 = [_local_px(sx, sy)] + [_local_px(px, py) for px, py in wps]
    if len(pts2) >= 2:
        d.line(pts2, fill=(230, 30, 30), width=4)
    for i, (px, py) in enumerate(wps):
        lx, ly = _local_px(px, py)
        d.ellipse([lx - 7, ly - 7, lx + 7, ly + 7], fill=(230, 30, 30), outline=(255, 255, 255), width=2)
        d.text((lx + 9, ly - 18), str(i + 1), fill=(255, 255, 0), font=font)
    return crop


def remaining_route(wps, sx, sy, x, y):
    """用户确认采用规划路线后，把路线投影到当前位置，返回后续还要走的途经点（含终点）。
    避免直线走了一段后还掉头回到已经错过的早期途经点。"""
    if not wps:
        return []
    pts = [(sx, sy)] + list(wps)
    best_d, best_j = None, 0
    for j in range(len(pts) - 1):
        ax, ay = pts[j]
        bx, by = pts[j + 1]
        vx, vy = bx - ax, by - ay
        l2 = vx * vx + vy * vy
        t = 0.0 if l2 <= 1e-9 else max(0.0, min(1.0, ((x - ax) * vx + (y - ay) * vy) / l2))
        d = math.hypot(x - (ax + t * vx), y - (ay + t * vy))
        if best_d is None or d < best_d:
            best_d, best_j = d, j
    rem = list(pts[best_j + 1:])
    while len(rem) > 1 and math.hypot(rem[0][0] - x, rem[0][1] - y) <= WAYPOINT_STOP:
        rem.pop(0)
    return rem


def _win32_route_popup(preview, text, state):
    """Windows 原生 Win32 弹窗（ctypes user32/gdi32，不依赖 tkinter）：
    顶部显示规划路线预览图（BMP 位图，按屏幕/游戏窗口右侧空间缩放），下方说明文字，
    两个按钮【继续直线】【采用规划路线】；Enter=采用，Esc/关闭=继续直线；state["cancel"] 置位则关闭返回 cancel。"""
    import ctypes
    import tempfile
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    kernel32 = ctypes.windll.kernel32
    LR = ctypes.c_ssize_t
    LRESULT = ctypes.c_ssize_t
    WPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", wintypes.UINT),
                    ("lpfnWndProc", WPROC),
                    ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE),
                    ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE),
                    ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR)]

    def sig(fn, args, ret):
        fn.argtypes = args
        fn.restype = ret

    HWND, UINT, DWORD, INT, BOOL = wintypes.HWND, wintypes.UINT, wintypes.DWORD, ctypes.c_int, wintypes.BOOL
    sig(kernel32.GetModuleHandleW, [wintypes.LPCWSTR], wintypes.HINSTANCE)
    sig(user32.RegisterClassW, [ctypes.POINTER(WNDCLASSW)], wintypes.ATOM)
    sig(user32.UnregisterClassW, [wintypes.LPCWSTR, wintypes.HINSTANCE], BOOL)
    sig(user32.DefWindowProcW, [HWND, UINT, wintypes.WPARAM, wintypes.LPARAM], LRESULT)
    sig(user32.CreateWindowExW, [DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, DWORD, INT, INT, INT, INT,
                                 HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID], HWND)
    sig(user32.DestroyWindow, [HWND], BOOL)
    sig(user32.PostQuitMessage, [INT], None)
    sig(user32.PostMessageW, [HWND, UINT, wintypes.WPARAM, wintypes.LPARAM], BOOL)
    sig(user32.SendMessageW, [HWND, UINT, wintypes.WPARAM, wintypes.LPARAM], LRESULT)
    sig(user32.PeekMessageW, [ctypes.POINTER(wintypes.MSG), HWND, UINT, UINT, UINT], BOOL)
    sig(user32.TranslateMessage, [ctypes.POINTER(wintypes.MSG)], BOOL)
    sig(user32.DispatchMessageW, [ctypes.POINTER(wintypes.MSG)], LRESULT)
    sig(user32.SetWindowPos, [HWND, HWND, INT, INT, INT, INT, UINT], BOOL)
    sig(user32.ShowWindow, [HWND, INT], BOOL)
    sig(user32.SetForegroundWindow, [HWND], BOOL)
    sig(user32.SetFocus, [HWND], HWND)
    sig(user32.GetSystemMetrics, [INT], INT)
    sig(user32.AdjustWindowRectEx, [ctypes.POINTER(wintypes.RECT), DWORD, BOOL, DWORD], BOOL)
    sig(user32.LoadImageW, [wintypes.HINSTANCE, wintypes.LPCWSTR, UINT, INT, INT, UINT], wintypes.HANDLE)
    sig(user32.LoadCursorW, [wintypes.HINSTANCE, ctypes.c_void_p], wintypes.HANDLE)
    sig(user32.GetSysColorBrush, [INT], wintypes.HBRUSH)
    sig(gdi32.CreateFontW, [INT, INT, INT, INT, INT, DWORD, DWORD, DWORD, DWORD, DWORD, DWORD, DWORD, DWORD,
                            wintypes.LPCWSTR], wintypes.HANDLE)
    sig(gdi32.DeleteObject, [wintypes.HANDLE], BOOL)

    ID_REJECT, ID_ACCEPT = 102, 101
    WM_COMMAND, WM_KEYDOWN, WM_CLOSE, WM_DESTROY, WM_QUIT = 0x0111, 0x0100, 0x0010, 0x0002, 0x0012
    WM_SETFONT, STM_SETIMAGE = 0x0030, 0x0172
    WS_CHILD, WS_VISIBLE, WS_TABSTOP = 0x40000000, 0x10000000, 0x00010000
    WS_POPUP, WS_CAPTION, WS_SYSMENU = 0x80000000, 0x00C00000, 0x00080000
    WS_EX_TOPMOST, WS_EX_DLGMODALFRAME = 0x00000008, 0x00000001
    SS_LEFT, SS_BITMAP = 0x00000000, 0x0000000E
    BS_PUSHBUTTON, BS_DEFPUSHBUTTON = 0, 1
    SWP_SHOWWINDOW, PM_REMOVE, VK_RETURN, VK_ESCAPE = 0x0040, 0x0001, 0x0D, 0x1B
    IMAGE_BITMAP, LR_LOADFROMFILE = 0, 0x0010

    ans = {"v": "reject"}
    hinst = kernel32.GetModuleHandleW(None)
    cls = "QuestRunRoute_%d_%d" % (os.getpid(), int(time.time() * 1000) % 1000000)

    def wndproc(hwnd, msg, wparam, lparam):
        if msg == WM_COMMAND:
            cid = int(wparam) & 0xFFFF
            if cid == ID_ACCEPT or cid == ID_REJECT:
                ans["v"] = "accept" if cid == ID_ACCEPT else "reject"
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            return 0
        if msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    proc = WPROC(wndproc)
    sw = user32.GetSystemMetrics(0)
    sh = user32.GetSystemMetrics(1)
    v = mn.VIS or (0, 0, 1234, 1019)
    right_space = sw - (v[0] + v[2]) - 24
    max_w = 600 if right_space < 520 else min(720, max(420, right_space - 30))
    max_h = max(280, min(600, sh - 360))
    im2 = None
    if preview is not None:
        im2 = preview.convert("RGB")
        sc = min(max_w / float(im2.width), max_h / float(im2.height), 1.0)
        if sc < 1.0:
            im2 = im2.resize((max(1, int(im2.width * sc)), max(1, int(im2.height * sc))), Image.LANCZOS)
    img_w, img_h = (im2.size if im2 is not None else (0, 0))
    content_w = max(520, img_w)
    text_h = 140
    margin = 12
    btn_h, reject_w, accept_w = 36, 150, 190
    text_y = margin + (img_h + 10 if img_h else 0)
    btn_y = text_y + text_h + 10
    client_w = content_w + margin * 2
    client_h = btn_y + btn_h + margin

    style = WS_POPUP | WS_CAPTION | WS_SYSMENU
    exstyle = WS_EX_TOPMOST | WS_EX_DLGMODALFRAME
    rc = wintypes.RECT(0, 0, client_w, client_h)
    user32.AdjustWindowRectEx(ctypes.byref(rc), style, False, exstyle)
    out_w, out_h = rc.right - rc.left, rc.bottom - rc.top
    right_x = v[0] + v[2] + 10
    wx = right_x if right_x + out_w <= sw - 4 else max(0, (sw - out_w) // 2)
    wy = max(0, min(sh - out_h - 32, (sh - out_h) // 2))

    wc = WNDCLASSW()
    wc.style = 0
    wc.lpfnWndProc = proc
    wc.cbClsExtra = 0
    wc.cbWndExtra = 0
    wc.hInstance = hinst
    wc.hIcon = None
    wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(32512))
    wc.hbrBackground = user32.GetSysColorBrush(15)
    wc.lpszMenuName = None
    wc.lpszClassName = cls
    if not user32.RegisterClassW(ctypes.byref(wc)):
        raise ctypes.WinError()
    hwnd = None
    bmp_path = None
    himg = None
    hfont = None
    try:
        hwnd = user32.CreateWindowExW(exstyle, cls, "寻路 · 规划路线确认", style,
                                      wx, wy, out_w, out_h, None, None, hinst, None)
        if not hwnd:
            raise ctypes.WinError()
        state["hwnd"] = hwnd
        hfont = gdi32.CreateFontW(-16, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0, "Microsoft YaHei UI")
        # 预览图
        if im2 is not None:
            bmp_path = os.path.join(tempfile.gettempdir(), "questrun_route_%d.bmp" % os.getpid())
            im2.save(bmp_path, "BMP")
            himg = user32.LoadImageW(None, bmp_path, IMAGE_BITMAP, img_w, img_h, LR_LOADFROMFILE)
            if himg:
                pic = user32.CreateWindowExW(0, "STATIC", None, WS_CHILD | WS_VISIBLE | SS_BITMAP,
                                             margin, margin, img_w, img_h, hwnd, None, hinst, None)
                if pic:
                    user32.SendMessageW(pic, STM_SETIMAGE, 0, himg)
        # 说明文字
        lbl = user32.CreateWindowExW(0, "STATIC", text, WS_CHILD | WS_VISIBLE | SS_LEFT,
                                     margin, text_y, content_w, text_h, hwnd, None, hinst, None)
        # 按钮
        btn_rej = user32.CreateWindowExW(0, "BUTTON", "继续直线（Esc）",
                                         WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON,
                                         client_w - margin - accept_w - 12 - reject_w, btn_y, reject_w, btn_h,
                                         hwnd, wintypes.HMENU(ID_REJECT), hinst, None)
        btn_acc = user32.CreateWindowExW(0, "BUTTON", "采用规划路线（Enter）",
                                         WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_DEFPUSHBUTTON,
                                         client_w - margin - accept_w, btn_y, accept_w, btn_h,
                                         hwnd, wintypes.HMENU(ID_ACCEPT), hinst, None)
        if hfont:
            for c in (lbl, btn_rej, btn_acc):
                if c:
                    user32.SendMessageW(c, WM_SETFONT, hfont, 1)
        if btn_acc:
            user32.SetFocus(btn_acc)
        user32.SetWindowPos(hwnd, wintypes.HWND(-1), wx, wy, out_w, out_h, SWP_SHOWWINDOW)
        user32.ShowWindow(hwnd, 5)   # SW_SHOW
        user32.SetForegroundWindow(hwnd)
        msg = wintypes.MSG()
        running = True
        while running:
            if state.get("cancel"):
                ans["v"] = "cancel"
                user32.DestroyWindow(hwnd)
                break
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                if msg.message == WM_QUIT:
                    running = False
                    break
                if msg.message == WM_KEYDOWN:
                    if msg.wParam == VK_RETURN:
                        ans["v"] = "accept"
                        user32.DestroyWindow(hwnd)
                        break
                    if msg.wParam == VK_ESCAPE:
                        ans["v"] = "reject"
                        user32.DestroyWindow(hwnd)
                        break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            time.sleep(0.03)
    finally:
        state.pop("hwnd", None)
        if hfont:
            gdi32.DeleteObject(hfont)
        if himg:
            gdi32.DeleteObject(himg)
        try:
            user32.UnregisterClassW(cls, hinst)
        except Exception:
            pass
        if bmp_path:
            try:
                os.remove(bmp_path)
            except Exception:
                pass
    return ans["v"]


def route_confirm_popup(preview, cells, wps, sx, sy, tx, ty, state):
    """弹窗展示规划路线图，让用户手动确认：返回 "accept"（采用规划路线）/ "reject"（继续直线）。
    Windows 原生 Win32 弹窗（ctypes，无 tkinter 依赖）；弹窗会抢前台焦点，调用前主循环必须已停步并等待确认。"""
    cells_txt = " → ".join(cells) if cells else "(无格子信息)"
    wps_txt = " → ".join("(%d,%d)" % (int(round(px)), int(round(py))) for px, py in wps)
    info = ("起点 (%d,%d) → 终点 (%d,%d)\n"
            "模型规划格子：%s\n"
            "途经点：%s\n\n"
            "请确认：按【采用规划路线】改走上述路线；\n"
            "按【继续直线】则无视规划，直接朝终点走。") % (
        int(round(sx)), int(round(sy)), int(round(tx)), int(round(ty)), cells_txt, wps_txt)
    try:
        return _win32_route_popup(preview, info, state)
    except Exception as e:
        log("  ! 弹窗失败（%s）→ 默认继续直线" % str(e)[:80])
        return "reject"


def _route_plan_worker(im, sx, sy, tx, ty, state):
    """后台线程：地图截图→视觉模型规划路线；完成后等主循环暂停游戏再弹窗让用户确认。
    state["status"]: planning → ready（等主循环 ui_go）→ asking → accept/reject / failed"""
    try:
        log("🗺 后台地图路线规划中（同时先沿直线朝目标走）…")
        wps, cells = plan_route_im(im, sx, sy, tx, ty)
        if state.get("cancel"):
            return
        if not wps:
            state["status"] = "failed"
            log("🗺 后台路线规划没得到可用路线 → 继续直线前往目标")
            return
        log("🗺 后台路线规划完成：%s → 途经点 %s（等用户确认是否采用）" % (
            "→".join(cells), " → ".join("(%.0f,%.0f)" % p for p in wps)))
        try:
            preview = draw_route(im, sx, sy, tx, ty, wps, cells)
            try:
                rp = os.path.join(noca.SHOTS, "route_plan.png")
                preview.save(rp)
                log("🗺 路线已直接画在地图截图上 → %s" % rp)
            except Exception:
                pass
        except Exception as e:
            log("  ! 画路线预览图失败（%s）→ 弹窗只显示文字" % str(e)[:60])
            preview = None
        state["wps"], state["cells"], state["preview"] = wps, cells, preview
        state["status"] = "ready"
        while not state.get("cancel") and not state.get("ui_go"):
            time.sleep(0.1)
        if state.get("cancel"):
            return
        ans = route_confirm_popup(preview, cells, wps, sx, sy, tx, ty, state)
        if ans == "cancel":
            state["decision"] = "reject"
            state["status"] = "failed"
            return
        state["decision"] = ans
        state["status"] = ans
        log("🗺 用户确认：%s" % ("采用规划路线" if ans == "accept" else "继续直线前往目标"))
    except Exception as e:
        state["status"] = "failed"
        state["error"] = str(e)
        state["decision"] = "reject"
        log("🗺 后台路线规划异常: %s → 继续直线" % str(e)[:90])


def ensure_humanoid(ch):
    """原野疾驰（H）只能人形态用：寻路前若在猎豹/熊形态，先按形态键变回人形（失败不影响寻路）"""
    try:
        im = grab()
        if nv.map_parchment_frac(im) > 0.5:      # 地图挡住头像框 → 先关掉看形态
            q_tap(ch, K_MAP)
            time.sleep(0.7)
            im = grab()
        import farm
        f = farm.form_of(im)
        if f not in ("cat", "bear"):
            if f == "humanoid":
                log("  形态=人形 → 可按 %s 原野疾驰加速奔跑（看右上角 buff 图标，过期才再按）" % str(K_SPRINT).upper())
            return
        keys = cfg.hotkey("form_cat") if f == "cat" else cfg.hotkey("form_bear")
        ok = False
        if _fg():
            try:
                ok = farm.fast_hotkey(keys)
            except Exception:
                ok = False
        if not ok:
            ok = bool(ch.hotkey(keys).get("ok"))
        time.sleep(1.0)
        f2 = farm.form_of(grab())
        log("  寻路前切回人形态（%s，%s）→ 形态=%s（人形态可按 %s 加速奔跑）" % (
            f, "+".join(keys), f2, str(K_SPRINT).upper()))
    except Exception as e:
        log("  切人形态检查失败（忽略）: %s" % str(e)[:80])


def nav_to(ch, tx, ty, stop=STOP_DIST, max_iters=MAX_ITERS):
    """自动寻路到地图坐标 (tx,ty)。返回 "arrived" / "timeout" / "combat" / "error"。
    出发前：若在猎豹/熊形态先切回人形（可按 H 原野疾驰加速奔跑，按一次有 buff 图标，过期才再按）；
    启动后立刻按直线方位校准朝向并开跑（先走直线，不等路线规划）；
    同时后台把地图截图+格子网格交给视觉模型规划路线（避开高山/峡谷、水面可走），
    规划完成后暂停脚步弹窗展示路线图，用户手动确认（Enter/按钮=采用规划路线，Esc=继续直线）；
    奔跑中定期用视觉模型看前方障碍主动绕行；卡住时问模型往哪边绕。"""
    ensure_humanoid(ch)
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
    br = bridge.get()
    if br.enabled and br.mode == "on":
        br.poll()
        if br.ok() and br.pos():
            pos = br.pos()          # 桥接坐标比底栏 OCR 更准且不用悬停地图
    if not pos:
        log("✗ 读不到玩家坐标（底栏没显示？）")
        return "error"
    x, y = pos
    dist = math.hypot(tx - x, ty - y)
    log("起点 (%d,%d) → 目标 (%.1f,%.1f)  距离 %.1f" % (x, y, tx, ty, dist))
    if dist <= stop:
        return "arrived"

    # --- 先走直线：不等路线规划，马上按直线方位校准朝向并开跑 ---
    targets = [(tx, ty)]
    ti = 0
    # --- 同时后台截图规划路线（避开高山/峡谷；湖水可走）；完成后弹窗让用户手动确认是否走规划路线 ---
    route_state = {"status": "planning", "wps": None, "cells": None, "preview": None,
                   "decision": None, "cancel": False, "ui_go": False, "root": None,
                   "start": (x, y)}
    threading.Thread(target=_route_plan_worker,
                     args=(im, x, y, tx, ty, route_state), daemon=True).start()
    log("🏃 先沿直线朝目标 (%.0f,%.0f) 出发（后台同时做地图路线规划，完成后弹窗确认是否走规划路线）" % (tx, ty))

    # --- 朝向校准：探出当前朝向 → 转向直线目标方位，再开始奔跑 ---
    wanted0 = bearing(x, y, targets[0][0], targets[0][1])
    log("🎯 直线目标 (%d,%d) 方位 %.0f° → 先校准当前朝向并调整姿态" % (
        int(targets[0][0] + 0.5), int(targets[0][1] + 0.5), wanted0))
    try:
        heading, (x, y) = align_to_target(ch, x, y, wanted0)
        mode = _ensure_running(ch, (x, y))
    except Exception:
        route_state["cancel"] = True
        raise
    prev = (x, y)
    prev_t = time.time()
    zero = 0
    bad = 0
    turn_acc = 0.0
    detour_n = 0
    stuck_times = 0
    last_vision_t = 0.0
    t0 = time.time()
    it = 0
    try:
        while it < max_iters:
            # --- 后台规划路线出结果 → 停步弹窗，用户手动确认是否采用规划路线 ---
            st = route_state.get("status")
            if st == "ready":
                route_state["status"] = "asking"
                if mode == "autorun":
                    stop_autorun(ch)
                    time.sleep(0.25)
                log("🗺 规划路线已出图 → 暂停前进，弹窗等待手动确认（Enter/按钮=采用规划路线，Esc=继续直线）")
                route_state["ui_go"] = True
                t_pop = time.time()
                while route_state.get("status") == "asking" and time.time() - t_pop < 180:
                    time.sleep(0.15)
                if route_state.get("status") == "asking":
                    route_state["cancel"] = True
                    log("  ! 弹窗确认超时（180s 未回应）→ 默认继续直线")
                    for _ in range(20):
                        time.sleep(0.1)
                        if route_state.get("status") != "asking":
                            break
                    if route_state.get("status") == "asking":
                        route_state["status"] = "reject"
                        route_state["decision"] = "reject"
                decision = route_state.get("decision") or (
                    "accept" if route_state.get("status") == "accept" else "reject")
                if mode == "autorun":
                    ch.key(K_AUTORUN)
                    time.sleep(0.8)
                if decision == "accept" and route_state.get("wps"):
                    sx0, sy0 = route_state.get("start") or (x, y)
                    targets = remaining_route(route_state["wps"], sx0, sy0, x, y) or [(tx, ty)]
                    ti = 0
                    zero = 0
                    log("🗺 采用规划路线 → 从当前位置 (%d,%d) 续接：%s" % (
                        x, y, " → ".join("(%.0f,%.0f)" % p for p in targets)))
                else:
                    targets = [(tx, ty)]
                    ti = 0
                    log("🏃 继续直线前往目标 (%.0f,%.0f)" % (tx, ty))
                continue
            if st == "asking":
                time.sleep(0.15)
                continue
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
            ctx, cty = targets[ti]
            last_wp = (ti == len(targets) - 1)
            cur_stop = stop if last_wp else WAYPOINT_STOP
            if mode == "hold":
                r = ch.hold(K_FORWARD, 3500)
                if not r.get("ok"):
                    log("  W 前进失败: %s" % str(r)[:70])
            im = grab()
            hp = None
            try:
                import farm
                _ui = farm.read_ui(im)
                if _ui.get("ok"):
                    hp = _ui.get("hp")      # 读不到/模型失败时为 None（不再当 0% 误判死亡逃跑）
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
            dist = math.hypot(ctx - x, cty - y)
            wanted = bearing(x, y, ctx, cty)
            log("  [%d] 位置(%d,%d) 距%s%.1f 朝向%s 目标方位%.0f %s%s" % (
                it, x, y, "目标" if last_wp else "途经点", dist,
                ("%.0f°" % heading) if heading is not None else "-", wanted,
                "(停走%d次)" % zero if zero else "",
                "" if last_wp else " [途经点 %d/%d]" % (ti + 1, len(targets))))
            prev, prev_t = (x, y), now
            if dist <= cur_stop:
                if not last_wp:
                    ti += 1
                    zero = 0
                    log("  ➜ 到达途经点 %d/%d (%d,%d)，下一段 → (%d,%d)" % (
                        ti, len(targets), x, y, int(targets[ti][0] + 0.5), int(targets[ti][1] + 0.5)))
                    continue
                if mode == "autorun":
                    stop_autorun(ch)
                log("✓ 到达 (%d,%d) 距目标 %.1f 单位，用时 %.0fs" % (x, y, dist, time.time() - t0))
                return "arrived"
            # --- 朝向未知（刚绕行/换点后没测到位移）且没走动 → 先试探转向按目标方位摆正，别朝错方向傻卡 ---
            if heading is None and zero >= 1:
                if mode == "autorun":
                    stop_autorun(ch)
                    time.sleep(0.2)
                log("  🧭 朝向未知且没位移 → 先试探转身测朝向，再朝目标方位 %.0f° 调整" % wanted)
                h, (x2, y2) = align_to_target(ch, x, y, wanted)
                if h is not None:
                    heading = h
                    x, y = x2, y2
                    prev, prev_t = (x, y), time.time()
                zero = 0
                if mode == "autorun":
                    ch.key(K_AUTORUN)
                    time.sleep(1.2)
                continue
            # --- 卡住（连续没位移）→ 关地图截图，问视觉模型往哪边绕 ---
            if zero >= 2:
                if mode == "autorun" and stuck_times >= 2:
                    log("  NumLock 自动奔跑可能没生效（连卡 %d 次）→ 切到 W 分段前进模式" % stuck_times)
                    mode = "hold"
                    stuck_times = 0
                    zero = 0
                    continue
                stuck_times += 1
                log("  连续 %d 轮没位移 → 被障碍卡住：关地图截图，问视觉模型往哪边绕" % zero)
                im_g, was_open = game_shot_no_map(ch)
                info = vision_obstacle(im_g, stuck=True)
                side = info.get("side")
                if side not in ("left", "right", "back"):
                    side = "left" if detour_n % 2 == 0 else "right"
                detour_n += 1
                log("  🧭 卡住绕行（模型：%s）→ 向%s转并前进一段" % (
                    info.get("reason") or "未给出方向，左右交替", {"left": "左", "right": "右", "back": "后"}.get(side, side)))
                if mode == "autorun":
                    stop_autorun(ch)
                    time.sleep(0.25)
                vision_detour(ch, side)
                heading = None
                zero = 0
                if mode == "autorun":
                    ch.key(K_AUTORUN)
                    time.sleep(1.2)
                if was_open:
                    reopen_map(ch)
                continue
            # --- 主动视觉避障：每 N 轮关地图截图问模型，正前方近处有障碍就提前绕 ---
            if it % VISION_EVERY == 0 and (time.time() - last_vision_t) >= VISION_MIN_SEC:
                last_vision_t = time.time()
                im_g, was_open = game_shot_no_map(ch)
                info = vision_obstacle(im_g, stuck=False)
                if info.get("blocked"):
                    side = info.get("side")
                    if side not in ("left", "right", "back"):
                        side = "left" if detour_n % 2 == 0 else "right"
                    detour_n += 1
                    log("  👁 主动避障：正前方 %s（%s）→ 不等撞上，向%s转并前进一段" % (
                        info.get("front") or "?", info.get("reason") or "",
                        {"left": "左", "right": "右", "back": "后"}.get(side, side)))
                    if mode == "autorun":
                        stop_autorun(ch)
                        time.sleep(0.25)
                    vision_detour(ch, side)
                    heading = None
                    zero = 0
                    if mode == "autorun":
                        ch.key(K_AUTORUN)
                        time.sleep(1.2)
                    if was_open:
                        reopen_map(ch)
                    continue
                log("  👁 主动避障检测：正前方 %s（%s）→ 没挡路，继续" % (
                    info.get("front") or "?", info.get("reason") or ""))
                if was_open:
                    reopen_map(ch)
            # --- 原野疾驰（人形态按 H）：按一次后看右上角 buff 图标，图标还在就不重复按，消失了再按 ---
            sprint_update(ch, im)
            # --- 转向 ---
            if heading is not None:
                err = ang_diff(wanted, heading)
                if abs(err) >= 9.0:
                    ms = int(max(TURN_MIN_MS, min(TURN_MAX_MS, abs(err) * TURN_MS_PER_DEG)))
                    key = K_TURN_R if err > 0 else K_TURN_L
                    n = turn_press(ch, key, ms)      # 拆成每次 ~100ms 短按，避免长按丢失/转过头
                    if n <= 0:
                        log("  转向键失败: %s" % ("右" if err > 0 else "左"))
                    else:
                        log("  转向%s %dms（%d 步×~%dms，误差 %+.0f°）" % (
                            "右" if err > 0 else "左", ms, n, TURN_STEP_MS, err))
                        heading = (heading + err) % 360.0
                        turn_acc += ms
                    time.sleep(0.15)
        log("超时：%d 轮内没走到（位置 (%d,%d) 距目标 %.1f）" % (max_iters, prev[0], prev[1],
                                                          math.hypot(tx - prev[0], ty - prev[1])))
        return "timeout"
    finally:
        route_state["cancel"] = True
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
    """执行 turnin / findnpc / goto / quest 计划。返回是否成功走到/完成。"""
    if log_path:
        set_log(log_path)
    act = plan.get("action")
    if plan.get("error") or act not in ("turnin", "findnpc", "goto", "quest"):
        return False
    ch, hwnd = setup_game()
    if not ch:
        return False
    if act == "goto":
        tx, ty = float(plan["x"]), float(plan["y"])
        who = "坐标 (%.1f,%.1f)" % (tx, ty)
    elif act == "quest":
        return run_quest(ch, plan)
    else:
        n = plan["npc"]
        tx, ty = float(n["x"]), float(n["y"])
        who = "%s @ (%.1f, %.1f)" % (n["name"], tx, ty)
    log("寻路目标: %s" % who)
    res = nav_to(ch, tx, ty)
    if res != "arrived" or act == "goto":
        return res == "arrived"
    return interact_target(ch, hwnd, plan)


# ---------------- 去做任务（前往任务目标区域 → 到位后可选自动打怪） ----------------

QUEST_AREA_STOP = 2.5        # 到任务区域中心的判定距离（地图单位）


def run_quest(ch, plan):
    """“去做任务 [任务名]”：选一个任务目标区域（离当前位置最近的）→ 寻路过去 →
    farm_after=True 时到位后直接启动 farm.py 打这个任务。"""
    areas = plan.get("areas") or []
    fallback = plan.get("fallback") or []
    if not areas and not fallback:
        log("✗ 任务 [%s] 没有可用的目标区域坐标" % plan.get("quest"))
        return False
    pos = None
    try:
        pos = read_pos(ch)
    except Exception as e:  # noqa: BLE001
        log("  读当前坐标失败（%s）→ 按刷新点数量选区域" % str(e)[:80])
    target = None
    if areas:
        if pos:
            idx = min(range(len(areas)), key=lambda i: math.hypot(areas[i][0] - pos[0], areas[i][1] - pos[1]))
        else:
            idx = 0
        cx, cy, cnt = areas[idx]
        target = (float(cx), float(cy))
        log("任务 [%s]：共 %d 个刷新区域（地图 id=%s），当前位置 %s → 选%s #%d (%.1f,%.1f)，该区域 %d 个刷新点" % (
            plan.get("quest"), len(areas), plan.get("main_map"), pos or "未知",
            "最近的" if pos else "刷新点最多的", idx + 1, cx, cy, cnt))
    else:
        cand = fallback
        if pos:
            f = min(cand, key=lambda c: math.hypot(c["x"] - pos[0], c["y"] - pos[1]))
        else:
            f = cand[0]
        target = (float(f["x"]), float(f["y"]))
        log("任务 [%s] 没有目标怪刷新点 → 前往%s (%.1f,%.1f)" % (plan.get("quest"), f["label"], f["x"], f["y"]))
    if pos and math.hypot(target[0] - pos[0], target[1] - pos[1]) > 60:
        log("⚠ 目标区域离当前位置 %.0f 格，可能不在同一张地图（数据库地图 id=%s）→ 寻路可能不准，"
            "必要时先手动跑到目标地图再下指令" % (math.hypot(target[0] - pos[0], target[1] - pos[1]),
                                          plan.get("main_map")))
    res = nav_to(ch, target[0], target[1], stop=QUEST_AREA_STOP)
    if res != "arrived":
        log("✗ 没走到任务区域（%s）" % res)
        return False
    if not plan.get("farm_after", True):
        log("✓ 已到任务区域（只前往模式，不启动打怪）")
        return True
    if not plan.get("mobs"):
        log("✓ 已到任务地点，但这个任务在数据库里没有可打的目标怪 → 不启动自动打怪")
        return True
    return start_farm(plan)


def start_farm(plan):
    """到位后启动 farm.py 打这个任务（阻塞，直到 farm.py 退出）。"""
    import subprocess
    args = [sys.executable, "-W", "ignore", os.path.join(HERE, "farm.py"), "--quest", str(plan.get("quest"))]
    log("▶ 已到任务区域，启动自动打怪: %s" % " ".join(args))
    try:
        return subprocess.call(args) == 0
    except KeyboardInterrupt:
        log("已中断自动打怪")
        return False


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
    ap.add_argument("cmd", choices=["goto", "turnin", "findnpc", "quest", "qmarks"])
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
    if a.cmd == "quest":
        import nlcmd
        plan = nlcmd.resolve(nlcmd.parse("去做任务 [%s]" % " ".join(a.args)))
        print(nlcmd.describe(plan))
        sys.exit(0 if run_plan(plan, a.log) else 1)
    if a.cmd == "qmarks":
        from PIL import Image
        im = Image.open(a.args[0]).convert("RGB")
        print(find_qmarks(im))
