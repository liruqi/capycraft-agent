"""NOCA computer controller 客户端 + 窗口工具（供 agent.py 使用）。

只依赖标准库 + Pillow。所有桌面坐标均为物理像素（desktop_px）。
"""
import base64
import ctypes
import ctypes.wintypes as wt
import json
import os
import ssl
import time
import urllib.error
import urllib.request

from PIL import Image

import cfg

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = cfg.get("paths.noca_dir") or os.environ.get("NOCA_DIR", r"D:\Programs\noca-controllers-windows-v0.0.1")
CRED = os.environ.get("NOCA_CRED_DIR", os.path.join(PKG, "credentials"))


def _read_token():
    p = os.environ.get("NOCA_TOKEN_FILE", os.path.join(CRED, "service-auth-token"))
    try:
        return open(p, encoding="utf-8").read().strip()
    except Exception:
        return os.environ.get("NOCA_TOKEN", "")


def _make_ctx():
    p = os.environ.get("NOCA_CA", os.path.join(CRED, "server-cert.pem"))
    try:
        return ssl.create_default_context(cafile=p)
    except Exception:
        # 找不到自签证书时放宽校验（仅用于本机 localhost）
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx


TOKEN = _read_token()
CTX = _make_ctx()
BASE = os.environ.get("NOCA_BASE", "https://localhost:8000").rstrip("/")
SHOTS = os.path.join(HERE, "shots")
os.makedirs(SHOTS, exist_ok=True)

_user32 = ctypes.windll.user32
try:
    _user32.SetProcessDPIAware()
except Exception:
    pass


def call(method, path, body=None, timeout=10, attempts=2):
    """调用 NOCA HTTP 接口。timeout 默认 10s（正常请求 2~3s）；attempts 默认 2 次。
    以前默认 timeout=40 × 3 次重试 → NOCA 动作接口一旦挂起，单个请求会卡 2 分钟，
    主循环看起来完全没动作（回血/补 buff 都不执行）。"""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
    last_err = None
    for attempt in range(max(1, int(attempts))):
        try:
            with urllib.request.urlopen(req, context=CTX, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                return json.loads(raw)
            except Exception:
                return {"ok": False, "http": e.code, "raw": raw[:800]}
        except Exception as e:
            # NOCA 服务暂时连不上（连接被拒绝/超时）：稍等重试，不抛异常让脚本崩掉
            last_err = e
            if attempt == 0:
                time.sleep(0.5)
    return {"ok": False, "error": "noca_unreachable", "detail": str(last_err)[:160]}


# ---------------- 窗口相关（Win32） ----------------

def find_windows(pid):
    """返回 pid 的所有顶层窗口 [(hwnd, title, rect, visible, iconic)]"""
    out = []
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)

    def cb(h, l):
        p = wt.DWORD()
        _user32.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid:
            n = _user32.GetWindowTextLengthW(h)
            buf = ctypes.create_unicode_buffer(n + 1)
            _user32.GetWindowTextW(h, buf, n + 1)
            r = wt.RECT()
            _user32.GetWindowRect(h, ctypes.byref(r))
            out.append((h, buf.value, (r.left, r.top, r.right - r.left, r.bottom - r.top),
                        bool(_user32.IsWindowVisible(h)), bool(_user32.IsIconic(h))))
        return True

    _user32.EnumWindows(EnumProc(cb), 0)
    return out


def find_pid_by_name(exe_name):
    """按进程名（不区分大小写）找 pid，找不到返回 None"""
    import subprocess
    try:
        raw = subprocess.check_output(["tasklist", "/FI", "IMAGENAME eq " + exe_name, "/FO", "CSV", "/NH"],
                                      text=True, errors="ignore", creationflags=0x08000000)
    except Exception:
        return None
    for line in raw.splitlines():
        parts = [x.strip('"') for x in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() == exe_name.lower():
            try:
                return int(parts[1])
            except ValueError:
                pass
    return None


def foreground():
    h = _user32.GetForegroundWindow()
    p = wt.DWORD()
    _user32.GetWindowThreadProcessId(h, ctypes.byref(p))
    return h, p.value


def focus_window(hwnd):
    """把窗口切到前台，返回是否成功"""
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    _user32.keybd_event(0x12, 0, 0, 0)
    _user32.SetForegroundWindow(hwnd)
    _user32.keybd_event(0x12, 0, 2, 0)
    time.sleep(0.6)
    return foreground()[0] == hwnd


def screen_size():
    return _user32.GetSystemMetrics(0), _user32.GetSystemMetrics(1)


def game_window(exe_name=None):
    """返回 (pid, hwnd, rect, visible_rect)：visible_rect 是窗口与屏幕的交集 (x,y,w,h)。exe_name 默认读 config.json 的 game.process。"""
    pid = find_pid_by_name(exe_name or cfg.get("game.process", "Wow.exe"))
    if not pid:
        return None
    wins = [w for w in find_windows(pid) if w[3] and w[2][2] > 200 and w[2][3] > 200]
    if not wins:
        return None
    wins.sort(key=lambda w: w[2][2] * w[2][3], reverse=True)
    hwnd, title, rect, _, _ = wins[0]
    sw, sh = screen_size()
    x, y, w, h = rect
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(sw, x + w), min(sh, y + h)
    return pid, hwnd, rect, (x0, y0, x1 - x0, y1 - y0)


# ---------------- 截图 / 动作 ----------------

def screenshot(name="shot", crop=None, save=True):
    """整屏截图。返回 (state_id, Image, path)。crop=(x,y,w,h) 为裁剪区域（desktop 坐标）。"""
    d = call("GET", "/screenshot/")
    if not d.get("ok"):
        raise RuntimeError("NOCA 截图失败: " + json.dumps(d, ensure_ascii=False)[:300])
    st = d["data"]["state"]
    state_id = st["header"]["state_id"]
    png = os.path.join(SHOTS, name + ".png")
    open(png, "wb").write(base64.b64decode(st["image"]["base64"]))
    im = Image.open(png).convert("RGB")
    if crop:
        x, y, w, h = crop
        im = im.crop((x, y, x + w, y + h))
    if save:
        im.save(os.path.join(SHOTS, name + "_crop.png"))
    return state_id, im, png


def act_key(state_id, key, presses=1):
    return call("POST", "/keyboard/keyPress",
                {"state_id": state_id, "target": {"focused": True}, "key": key, "presses": presses})


def act_hotkey(state_id, keys):
    return call("POST", "/keyboard/hotkey", {"state_id": state_id, "target": {"focused": True}, "keys": keys})


def act_type(state_id, text, interval_ms=0):
    return call("POST", "/keyboard/type",
                {"state_id": state_id, "target": {"focused": True}, "text": text, "interval_ms": interval_ms})


def act_click(state_id, x, y, button="left", count=1):
    return call("POST", "/mouse/click",
                {"state_id": state_id, "target": {"point": {"space": "desktop_px", "x": x, "y": y}},
                 "button": button, "count": count})


def act_move(state_id, x, y, duration_ms=0):
    return call("POST", "/mouse/moveTo",
                {"state_id": state_id, "target": {"point": {"space": "desktop_px", "x": x, "y": y}},
                 "duration_ms": duration_ms})


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "info":
        print("screen", screen_size())
        print("foreground", foreground())
        print("game", game_window())
        print("windows", find_windows(find_pid_by_name("Wow.exe")) if find_pid_by_name("Wow.exe") else None)


def act_hold(state_id, key, duration_ms):
    """按住某键 duration_ms 毫秒后松开（用于 W/A/S/D 行走）"""
    return call("POST", "/keyboard/keyDownUp",
                {"state_id": state_id, "target": {"focused": True}, "key": key, "duration_ms": int(duration_ms)},
                timeout=max(8, duration_ms / 1000 + 6))


def fresh(timeout=8, attempts=2):
    """向 NOCA 截一次图并返回最新 state_id（每个动作前调用，避免 state_stale）"""
    d = call("GET", "/screenshot/", timeout=timeout, attempts=attempts)
    if not d.get("ok"):
        raise RuntimeError("NOCA 截图失败: " + json.dumps(d, ensure_ascii=False)[:200])
    return d["data"]["state"]["header"]["state_id"]


def with_state(fn, retries=2):
    """用最新 state 调用 fn(state_id)；state_stale 时自动刷新重试"""
    for i in range(retries + 1):
        sid = fresh()
        r = fn(sid)
        if r.get("ok"):
            return r
        if "stale" in json.dumps(r, ensure_ascii=False):
            continue
        return r
    return r


def press_key(key, presses=1):
    return with_state(lambda s: act_key(s, key, presses))


def press_hotkey(keys):
    return with_state(lambda s: act_hotkey(s, keys))


def hold_key(key, duration_ms):
    return with_state(lambda s: act_hold(s, key, duration_ms))


def drag(dx, dy=0, button="right", cx=646, cy=520, duration_ms=300):
    return with_state(lambda s: call("POST", "/mouse/drag", {
        "state_id": s,
        "from": {"point": {"space": "desktop_px", "x": cx, "y": cy}},
        "to": {"point": {"space": "desktop_px", "x": cx + dx, "y": cy + dy}},
        "button": button, "duration_ms": duration_ms, "steps": 10}))


def click(x, y, button="left", count=1):
    return with_state(lambda s: act_click(s, x, y, button, count))
