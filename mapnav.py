"""地图坐标导航：按 M 读玩家地图坐标与朝向，右键拖拽转向，W 前进。

坐标标定（东瘟疫之地地图，默认缩放/位置）：
  x = 0.0835 * px - 3.95     (px 为地图上标记像素 x)
  y = 0.1247 * py - 18.6     (py 为地图上标记像素 y)
玩家标记：深蓝圆盘 (navy) + 银白箭头；箭头从圆盘中心指向的位置 = 面朝方向(地图坐标系)。
"""
import math
import time

import cfg
import noca
from PIL import ImageGrab

# ---------- 地图标定 ----------
X_A, X_B = 0.0835, -3.95      # coord_x = X_A * px + X_B
Y_A, Y_B = 0.1247, -18.6      # coord_y = Y_A * py + Y_B
MAP_MARKER_SEARCH = None       # 全图搜索


def px_to_coord(px, py):
    return X_A * px + X_B, Y_A * py + Y_B


def coord_to_px(x, y):
    return (x - X_B) / X_A, (y - Y_B) / Y_A


# ---------- 带状态链的 NOCA 动作 ----------
FOREGROUND_HWND = None   # 设置后，每次动作前要求该窗口在前台


class Chain:
    def __init__(self):
        self.state = None
        self._refresh_fail_ts = 0.0

    def refresh(self):
        """拿最新 state_id。NOCA 无响应时短超时（5s、只试 1 次）+ 失败后 15s 内不再重复等待，
        避免主循环（回血/补 buff/找怪）被一个挂起的 NOCA 请求卡死（主循环会继续用本地截图+直发按键）。"""
        if time.time() - self._refresh_fail_ts < 15.0:
            return None
        try:
            self.state = noca.fresh(timeout=5, attempts=1)
            self._refresh_fail_ts = 0.0
        except Exception:
            self.state = None
            self._refresh_fail_ts = time.time()
        return self.state

    def call(self, path, body, timeout=10, fg_wait=4.0):
        """调用 NOCA 动作接口；失败时状态可能已过期，清空状态并重试一次。
        若设置了 FOREGROUND_HWND，动作前校验游戏窗口仍在前台：被别的窗口抢焦点时先尝试切回游戏
        （最多等 fg_wait 秒），避免按键发到别的窗口（如浏览器）。仍不行才返回 not_foreground。"""
        r = None
        for attempt in range(2):
            if FOREGROUND_HWND is not None:
                t0 = time.time()
                fg = None
                while True:
                    try:
                        fg = noca.foreground()[0]
                    except Exception:
                        fg = None
                    if fg == FOREGROUND_HWND:
                        break
                    if time.time() - t0 >= fg_wait:
                        return {"ok": False, "error": "not_foreground", "foreground_hwnd": fg}
                    try:
                        noca.focus_window(FOREGROUND_HWND)
                    except Exception:
                        pass
                    time.sleep(0.35)
            if not self.state:
                self.refresh()
            if not self.state:
                return {"ok": False, "error": "noca_unreachable", "detail": "state refresh failed"}
            body2 = dict(body)
            body2["state_id"] = self.state
            r = noca.call("POST", path, body2, timeout=timeout)
            if r.get("ok"):
                sid = (r.get("data") or {}).get("final_successor_state_id")
                self.state = sid or None
                return r
            self.state = None
            if attempt == 0:
                time.sleep(0.3)
        return r

    def key(self, key, presses=1, interval_ms=0):
        body = {"target": {"focused": True}, "key": key, "presses": presses}
        if interval_ms:
            body["interval_ms"] = int(interval_ms)
        # 每次 NOCA 动作调用本身约 2s 开销（动作后要截屏生成新 state）；批量按键+间隔可让连按节奏 ≥1 次/秒
        return self.call("/keyboard/keyPress", body,
                         timeout=max(8, 5 + presses * interval_ms / 1000.0))

    def hotkey(self, keys):
        return self.call("/keyboard/hotkey", {"target": {"focused": True}, "keys": keys})

    def hold(self, key, duration_ms):
        return self.call("/keyboard/keyDownUp", {"target": {"focused": True}, "key": key, "duration_ms": int(duration_ms)},
                         timeout=max(8, duration_ms / 1000 + 5))

    def drag(self, dx, dy=0, button="right", cx=646, cy=520, duration_ms=300):
        return self.call("/mouse/drag", {
            "from": {"point": {"space": "desktop_px", "x": cx, "y": cy}},
            "to": {"point": {"space": "desktop_px", "x": cx + dx, "y": cy + dy}},
            "button": button, "duration_ms": duration_ms, "steps": 10})


# ---------- 读地图 ----------
VIS = None


def grab():
    v = VIS
    return ImageGrab.grab(bbox=(v[0], v[1], v[0] + v[2], v[1] + v[3]))


def find_marker(im):
    """返回 (navy_cx, navy_cy, heading_deg, n_navy, n_silver)"""
    px = im.load()
    # 地图区域内搜索深蓝色圆盘
    xs0, ys0, xs1, ys1 = 60, 120, 1240, 940
    pts = []
    for y in range(ys0, ys1, 1):
        for x in range(xs0, xs1, 1):
            r, g, b = px[x, y]
            if b > r + 15 and b > g + 5 and b < 130 and r < 90:
                pts.append((x, y))
    if len(pts) < 20:
        return None
    # 取最大的连通簇（4邻域）
    pset = set(pts)
    best = []
    while pset:
        seed = pset.pop()
        stack = [seed]
        comp = [seed]
        while stack:
            cx0, cy0 = stack.pop()
            for nx, ny in ((cx0 + 1, cy0), (cx0 - 1, cy0), (cx0, cy0 + 1), (cx0, cy0 - 1)):
                if (nx, ny) in pset:
                    pset.discard((nx, ny))
                    stack.append((nx, ny))
                    comp.append((nx, ny))
        if len(comp) > len(best):
            best = comp
    if len(best) < 20:
        return None
    cx = sum(p[0] for p in best) / len(best)
    cy = sum(p[1] for p in best) / len(best)
    # 银白箭头像素
    silver = []
    for y in range(int(cy) - 26, int(cy) + 28):
        for x in range(int(cx) - 24, int(cx) + 26):
            r, g, b = px[x, y]
            mx, mn = max(r, g, b), min(r, g, b)
            if mx > 110 and mx - mn < 28 and not (b > r + 15) and (x - cx) ** 2 + (y - cy) ** 2 <= 24 ** 2:
                silver.append((x, y))
    if len(silver) < 15:
        return (cx, cy, None, len(best), len(silver))
    sx = sum(p[0] for p in silver) / len(silver)
    sy = sum(p[1] for p in silver) / len(silver)
    # 转到地图坐标单位
    dx = (sx - cx) / 11.976
    dy = (sy - cy) / 8.02
    heading = math.degrees(math.atan2(dx, -dy)) % 360
    return (cx, cy, heading, len(best), len(silver))


def open_map(ch=None):
    if ch is None:
        ch = Chain()
        ch.refresh()
    r = ch.key(cfg.key("map"))
    time.sleep(0.9)
    return r


def read_pos(im=None):
    if im is None:
        im = grab()
    m = find_marker(im)
    if not m:
        return None
    cx, cy, heading, nn, ns = m
    x, y = px_to_coord(cx, cy)
    return {"px": cx, "py": cy, "x": x, "y": y, "heading": heading, "navy": nn, "silver": ns, "img": im}


def bearing_to(x0, y0, x1, y1):
    """地图坐标下从 (x0,y0) 到 (x1,y1) 的方位角（0=北/-y, 90=东/+x）"""
    return math.degrees(math.atan2(x1 - x0, -(y1 - y0))) % 360


def ang_diff(a, b):
    d = (a - b + 180) % 360 - 180
    return d
