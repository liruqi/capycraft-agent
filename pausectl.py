"""全局暂停开关（Alt+Z）：按一下暂停任何自动任务（farm / 寻路交任务），再按一下恢复。

原理：状态文件 logs/paused.flag（跨进程）。自动任务在每轮循环开头调用 wait_if_paused()：
处于暂停时不再发送任何按键/点击，只原地等待（寻路时先停掉 NumLock 自动奔跑），恢复后继续。

监听 Alt+Z：
  - python -W ignore voicecmd.py --listen    （常驻控制台，同时监听 Alt+C 和 Alt+Z）
  - python -W ignore pausectl.py --listen    （只监听 Alt+Z；别和 voicecmd --listen 同时开，否则会触发两次）
命令行手动切换：
  - python -W ignore pausectl.py --status | --pause | --resume | --toggle
"""
import ctypes
import ctypes.wintypes as wt
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PAUSE_FILE = os.path.join(HERE, "logs", "paused.flag")
TYPING_FILE = os.path.join(HERE, "logs", "typing.flag")   # Alt+C 输入框打开期间的临时暂停（与手动暂停分开）

MOD_ALT = 0x0001
MOD_NOREPEAT = 0x4000
VK_Z = 0x5A
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
HOTKEY_ID = 0xB0A1


def is_manual_paused():
    return os.path.exists(PAUSE_FILE)


def is_typing_paused():
    return os.path.exists(TYPING_FILE)


def is_paused():
    return is_manual_paused() or is_typing_paused()


def set_typing_paused(v):
    """Alt+C 输入框打开/关闭时调用：只暂停自动任务，不覆盖 Alt+Z 的手动暂停状态。
    返回当前是否处于输入暂停。"""
    os.makedirs(os.path.dirname(TYPING_FILE), exist_ok=True)
    if v:
        try:
            with open(TYPING_FILE, "w", encoding="utf-8") as f:
                f.write("%s input-popup\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
        except OSError:
            pass
    else:
        try:
            os.remove(TYPING_FILE)
        except OSError:
            pass
    return bool(v)


def set_paused(v, who=""):
    os.makedirs(os.path.dirname(PAUSE_FILE), exist_ok=True)
    if v:
        try:
            with open(PAUSE_FILE, "w", encoding="utf-8") as f:
                f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), who))
        except OSError:
            pass
        print(time.strftime("%H:%M:%S ") + "⏸ 已暂停自动任务（再按 Alt+Z 恢复）", flush=True)
    else:
        try:
            os.remove(PAUSE_FILE)
        except OSError:
            pass
        print(time.strftime("%H:%M:%S ") + "▶ 已恢复自动任务", flush=True)
    return v


def toggle(who=""):
    return set_paused(not is_paused(), who)


def wait_if_paused(lp=None, log_fn=None, poll=0.25):
    """若暂停中：记一条日志并阻塞等待到恢复。返回暂停持续的秒数（没暂停=0）。"""
    if not is_paused():
        return 0.0
    t0 = time.time()
    if is_manual_paused():
        msg = "⏸ 自动任务已暂停（Alt+Z 继续）"
    else:
        msg = "⏸ 正在输入指令，游戏控制已暂停（关闭输入框后自动恢复）"
    if log_fn:
        log_fn(msg, lp)
    else:
        print(time.strftime("%H:%M:%S ") + msg, flush=True)
    while is_paused():
        time.sleep(poll)
    dur = time.time() - t0
    msg = "▶ 自动任务恢复（暂停了 %.1fs）" % dur
    if log_fn:
        log_fn(msg, lp)
    else:
        print(time.strftime("%H:%M:%S ") + msg, flush=True)
    return dur




# ---------------- 低级键盘钩子（Alt+Z 被别的程序占用了 RegisterHotKey 时用） ----------------
WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0104, 0x0105
VK_MENU = 0x12
_LH = ctypes.c_ssize_t


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


_LLPROC = ctypes.WINFUNCTYPE(_LH, ctypes.c_int, wt.WPARAM, wt.LPARAM)
_hook_ref = None
_alt_z_down = False


def _alt_down():
    return bool(ctypes.windll.user32.GetAsyncKeyState(VK_MENU) & 0x8000)


def install_alt_a_hook(swallow=True):
    """装 WH_KEYBOARD_LL 钩子直接监听（并吞掉）Alt+Z。返回钩子句柄（0=失败）。
    Alt+Z 常被其它程序用 RegisterHotKey 占据（错误 1409），钩子不受影响。"""
    global _hook_ref
    u = ctypes.windll.user32
    k = ctypes.windll.kernel32
    u.SetWindowsHookExW.argtypes = [ctypes.c_int, _LLPROC, ctypes.c_void_p, wt.DWORD]
    u.SetWindowsHookExW.restype = ctypes.c_void_p
    u.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wt.WPARAM, wt.LPARAM]
    u.CallNextHookEx.restype = _LH
    u.GetAsyncKeyState.argtypes = [ctypes.c_int]
    u.GetAsyncKeyState.restype = ctypes.c_short
    k.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    k.GetModuleHandleW.restype = ctypes.c_void_p
    k.SetLastError(0)

    def proc(code, wparam, lparam):
        global _alt_z_down
        if code >= 0:
            kb = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            if kb.vkCode == VK_Z:
                if wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    if not _alt_z_down and _alt_down():
                        _alt_z_down = True
                        toggle("Alt+Z")
                        if swallow:
                            return 1
                elif wparam in (WM_KEYUP, WM_SYSKEYUP) and _alt_z_down:
                    _alt_z_down = False
                    if swallow:
                        return 1
        return u.CallNextHookEx(None, code, wparam, lparam)

    _hook_ref = _LLPROC(proc)
    h = u.SetWindowsHookExW(WH_KEYBOARD_LL, _hook_ref, k.GetModuleHandleW(None), 0)
    if not h:
        print("SetWindowsHookExW 失败, GetLastError=%s" % k.GetLastError(), file=sys.stderr, flush=True)
    return h or 0


def install_pause_listener():
    """优先 RegisterHotKey；被占用时退回低级键盘钩子。返回 True/False"""
    u = ctypes.windll.user32
    u.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
    if u.RegisterHotKey(None, HOTKEY_ID, MOD_ALT | MOD_NOREPEAT, VK_Z):
        return True
    return bool(install_alt_a_hook(swallow=True))


def listen():
    """独立监听 Alt+Z（全局热键，控制台里 Ctrl+C 结束）"""
    user32 = ctypes.windll.user32
    user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    if not install_pause_listener():
        print("✗ 注册 Alt+Z 失败（RegisterHotKey 与键盘钩子都不可用）", flush=True)
        return 1
    print("✓ 已监听 Alt+Z：按一下暂停自动任务，再按一下恢复（当前：%s）" % ("已暂停" if is_paused() else "运行中"), flush=True)
    msg = wt.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
            toggle("pausectl")
        elif msg.message == WM_QUIT:
            break
    return 0


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("--listen", "listen"):
        return listen()
    a = args[0]
    if a == "--status":
        print("已暂停" if is_paused() else "运行中")
        return 0
    if a == "--pause":
        set_paused(True, "cli")
        return 0
    if a == "--resume":
        set_paused(False)
        return 0
    if a == "--toggle":
        toggle("cli")
        return 0
    if a == "--typing-pause":
        set_typing_paused(True)
        return 0
    if a == "--typing-resume":
        set_typing_paused(False)
        return 0
    print("用法: pausectl.py [--listen|--status|--pause|--resume|--toggle|--typing-pause|--typing-resume]")
    return 2


if __name__ == "__main__":
    sys.exit(main())
