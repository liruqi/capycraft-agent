"""自然语言控制台：全局热键 Alt+C 弹出输入框，输入文字 或 语音听写（中/英），可手动修改，Enter 执行。

用法:
  python -W ignore voicecmd.py --listen                 # 常驻：等 Alt+C 弹窗
  python -W ignore voicecmd.py "找npc交任务：[杀戮的理由]"   # 命令行直接执行
  python -W ignore voicecmd.py -c "去做任务 [哈米亚的请求]"  # 前往任务目标区域并自动开打
  python -W ignore voicecmd.py -c "找npc交任务 [讨厌的蝙蝠]" # 同上（-c/--cmd 指定自然语言指令）
  python -W ignore voicecmd.py --listen -c "去 77,58"     # 先执行一条指令，再进入常驻监听
  python -W ignore voicecmd.py --dry "去 77,58"          # 只解析
  python -W ignore voicecmd.py --listen --demo "找NPC交任务 杀戮的理由"   # 调试：弹窗并模拟语音听写
  python -W ignore voicecmd.py --listen --demo "帮助" --auto-enter        # 调试：自动按 Enter

弹窗交互:
  - 打开即暂停所有自动任务（farm/questrun 不再发送按键），避免游戏窗口抢焦点
  - 打开即开始监听麦克风；说话内容实时填进编辑框（中间结果会被下一句覆盖，断句后定稿追加）
  - 手动改过编辑框后不再自动覆盖（状态栏仍显示听到的内容）
  - Enter 执行；Esc 取消；再次按 Alt+C 只是重新聚焦
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import nlcmd
import pausectl

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32
try:
    user32.SetProcessDPIAware()  # 与截图像素 1:1（否则 125% 缩放下窗口位置/尺寸会偏）
except Exception:
    pass

LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, ctypes.c_uint, WPARAM, LPARAM)

WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_HOTKEY = 0x0312
WM_APP = 0x8000
WM_APP_VOICE = WM_APP + 1
WM_SETTEXT = 0x000C
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
WM_KEYDOWN = 0x0100
WM_CLOSE = 0x0010
EN_CHANGE = 0x0300
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B

WS_POPUP = 0x80000000
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_VISIBLE = 0x10000000
WS_CHILD = 0x40000000
WS_TABSTOP = 0x00010000
WS_BORDER = 0x00800000
ES_AUTOHSCROLL = 0x0080
ES_LEFT = 0x0000
ES_WANTRETURN = 0
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080

GWLP_WNDPROC = -4
WM_SETFONT = 0x0030
SW_SHOW = 5
SW_RESTORE = 9
MOD_ALT = 0x0001
MOD_NOREPEAT = 0x4000
VK_C = 0x43
HOTKEY_ID = 0xB001
HOTKEY_PAUSE_ID = pausectl.HOTKEY_ID

user32.DefWindowProcW.argtypes = [wt.HWND, ctypes.c_uint, WPARAM, LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wt.HWND, ctypes.c_uint, WPARAM, LPARAM]
user32.CallWindowProcW.restype = LRESULT
user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_void_p]
user32.SetWindowLongPtrW.restype = ctypes.c_void_p
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
user32.CreateWindowExW.restype = wt.HWND
user32.SetWindowTextW.argtypes = [wt.HWND, wt.LPCWSTR]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.SendMessageW.argtypes = [wt.HWND, ctypes.c_uint, WPARAM, LPARAM]
user32.SendMessageW.restype = LRESULT
user32.PostMessageW.argtypes = [wt.HWND, ctypes.c_uint, WPARAM, LPARAM]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.GetForegroundWindow.restype = wt.HWND
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.BringWindowToTop.argtypes = [wt.HWND]
user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
user32.AttachThreadInput.restype = wt.BOOL
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
kernel32.GetCurrentThreadId.restype = wt.DWORD
user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.LoadCursorW.argtypes = [wt.HINSTANCE, wt.LPCWSTR]
user32.LoadCursorW.restype = wt.HANDLE
user32.RegisterClassW.argtypes = [ctypes.c_void_p]
user32.RegisterClassW.restype = wt.ATOM
user32.SetFocus.argtypes = [wt.HWND]
user32.SetFocus.restype = wt.HWND
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HANDLE
gdi32.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wt.DWORD] * 8 + [wt.LPCWSTR]
gdi32.CreateFontW.restype = wt.HANDLE
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


CLASS_NAME = "NocaVoiceCmdPopup"
EXEC_LOCK = threading.Lock()
EXEC_LOG = None


def log(msg):
    line = time.strftime("%H:%M:%S ") + str(msg)
    print(line, flush=True)
    if EXEC_LOG:
        try:
            with open(EXEC_LOG, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass


def run_command(text):
    """后台线程执行一条自然语言命令。"""
    text = (text or "").strip()
    if not text:
        return
    if not EXEC_LOCK.acquire(blocking=False):
        log("⚠ 上一条命令还在执行，忽略: %s" % text)
        return
    try:
        log("▶ 命令: %s" % text)
        plan = nlcmd.resolve(nlcmd.parse(text))
        log("  " + nlcmd.describe(plan).replace("\n", "\n  "))
        if plan.get("action") in ("unknown", "help") or plan.get("error"):
            return
        nlcmd.execute(plan, log_path=EXEC_LOG)
    except Exception as e:  # noqa: BLE001
        import traceback
        log("✗ 执行出错: %s" % str(e)[:200])
        traceback.print_exc()
    finally:
        EXEC_LOCK.release()


class Popup:
    """Win32 原生弹窗：编辑框 + 状态栏；Alt+C 全局热键；麦克风听写填充。"""

    def __init__(self, demo_text=None, auto_enter=False, lang=None):
        self.hwnd = None
        self.edit = None
        self.status = None
        self.font = None
        self.visible = False
        self.voice_final = ""     # 已定稿的语音文字
        self.partial = ""         # 当前句的中间结果
        self.user_edited = False  # 用户手动改过编辑框
        self._setting = False
        self.listener = None
        self._pending = []
        self._plock = threading.Lock()
        self._wndproc_ref = WNDPROC(self._wndproc)
        self._editproc_ref = WNDPROC(self._edit_proc)
        self._old_edit_proc = None
        self.demo_text = demo_text
        self.auto_enter = auto_enter
        self.lang = lang
        self._typing_paused = False
        self._game_hwnd = 0
        self._guard_stop = threading.Event()
        self._guard_thread = None
        self._create()

    # ---------- 窗口 ----------
    def _create(self):
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.style = 0
        wc.lpfnWndProc = self._wndproc_ref
        wc.lpWndExtra = 0
        wc.hInstance = hinst
        wc.hCursor = user32.LoadCursorW(None, ctypes.cast(32512, wt.LPCWSTR))  # IDC_ARROW
        wc.hbrBackground = 6  # COLOR_WINDOW+1
        wc.lpszClassName = CLASS_NAME
        user32.RegisterClassW(ctypes.byref(wc))
        self.font = gdi32.CreateFontW(-17, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Microsoft YaHei UI")
        w, h = 660, 152
        self.hwnd = user32.CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_TOOLWINDOW, CLASS_NAME, "NOCA 语音/文字命令（Alt+C）",
            WS_POPUP | WS_CAPTION | WS_SYSMENU, 287, 210, w, h, None, None, hinst, None)
        self.label = user32.CreateWindowExW(0, "STATIC", "说命令，或直接输入：", WS_CHILD | WS_VISIBLE,
                                            14, 6, 300, 22, self.hwnd, None, hinst, None)
        self.edit = user32.CreateWindowExW(
            0, "EDIT", "", WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_BORDER | ES_AUTOHSCROLL | ES_LEFT,
            14, 30, w - 28, 30, self.hwnd, 101, hinst, None)
        self.status = user32.CreateWindowExW(0, "STATIC",
                                             "语音听写中…  Enter 执行 / Esc 取消", WS_CHILD | WS_VISIBLE,
                                             14, 66, w - 28, 24, self.hwnd, 102, hinst, None)
        for h in (self.label, self.edit, self.status):
            user32.SendMessageW(h, WM_SETFONT, self.font, 1)
        old = user32.SetWindowLongPtrW(self.edit, GWLP_WNDPROC, ctypes.cast(self._editproc_ref, ctypes.c_void_p))
        self._old_edit_proc = old

    def _edit_proc(self, h, msg, w, l):
        if msg == WM_KEYDOWN:
            if w == VK_RETURN:
                self.on_enter()
                return 0
            if w == VK_ESCAPE:
                self.on_escape()
                return 0
        return user32.CallWindowProcW(self._old_edit_proc, h, msg, w, l)

    def _wndproc(self, h, msg, w, l):
        if msg == WM_HOTKEY and w == HOTKEY_ID:
            self.show()
            return 0
        if msg == WM_HOTKEY and w == HOTKEY_PAUSE_ID:
            pausectl.toggle("voicecmd")
            return 0
        if msg == WM_APP_VOICE:
            self._drain_voice()
            return 0
        if msg == WM_COMMAND:
            # 编辑框内容变化（EN_CHANGE）
            cid = w & 0xFFFF
            code = (w >> 16) & 0xFFFF
            if cid == 101 and code == EN_CHANGE and not self._setting:
                self.user_edited = True
            return 0
        if msg == WM_CLOSE:
            self.hide()
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(h, msg, w, l)

    # ---------- 文本 ----------
    def _set_text(self, text):
        self._setting = True
        try:
            user32.SetWindowTextW(self.edit, text)
        finally:
            self._setting = False

    def get_text(self):
        n = user32.SendMessageW(self.edit, WM_GETTEXTLENGTH, 0, 0)
        buf = ctypes.create_unicode_buffer(int(n) + 2)
        user32.SendMessageW(self.edit, WM_GETTEXT, int(n) + 1, ctypes.cast(buf, ctypes.c_void_p).value)
        return buf.value

    def _compose(self):
        """定稿文字 + 中间结果（中间结果用 ⏳ 展示但也在编辑框里）"""
        return (self.voice_final + self.partial).strip()

    def _set_status(self, txt):
        user32.SetWindowTextW(self.status, txt)

    # ---------- 语音回调（线程安全：入队后 PostMessage 到 UI 线程） ----------
    def _on_partial(self, text):
        with self._plock:
            self._pending.append(("partial", text))
        user32.PostMessageW(self.hwnd, WM_APP_VOICE, 0, 0)

    def _on_final(self, text):
        with self._plock:
            self._pending.append(("final", text))
        user32.PostMessageW(self.hwnd, WM_APP_VOICE, 0, 0)

    def _drain_voice(self):
        with self._plock:
            items, self._pending = self._pending, []
        for kind, text in items:
            if kind == "partial":
                self.partial = text
                if not self.user_edited:
                    self._set_text(self._compose())
                self._set_status("语音: %s" % text[:40])
            else:
                self.partial = ""
                if text:
                    self.voice_final = (self.voice_final + " " + text).strip() if self.voice_final else text
                if not self.user_edited:
                    self._set_text(self._compose())
                self._set_status("已识别: %s（Enter 执行 / 继续说话可追加）" % (self._compose()[:46]))

    # ---------- 显示 / 隐藏 ----------
    def _focus_self(self):
        """把弹窗切到前台并让编辑框拿到输入焦点（AttachThreadInput 绕过前台锁，否则后台进程抢不过游戏）"""
        try:
            user32.ShowWindow(self.hwnd, SW_SHOW)
            fg = user32.GetForegroundWindow()
            pid = wt.DWORD()
            fg_tid = user32.GetWindowThreadProcessId(fg, ctypes.byref(pid)) if fg else 0
            cur_tid = kernel32.GetCurrentThreadId()
            attached = False
            if fg_tid and fg_tid != cur_tid:
                attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            try:
                user32.BringWindowToTop(self.hwnd)
                user32.SetForegroundWindow(self.hwnd)
            finally:
                if attached:
                    user32.AttachThreadInput(cur_tid, fg_tid, False)
        except Exception:
            pass
        user32.SetFocus(self.edit)

    def _start_focus_guard(self):
        """弹窗打开期间：如果正在进行中的自动动作把游戏窗口抢回前台，立刻把焦点抢回输入框。"""
        if self._guard_thread is not None and self._guard_thread.is_alive():
            return
        self._guard_stop.clear()

        def loop():
            # 先识别一次游戏窗口（即使当前弹窗在前台），这样游戏一抢焦点就能立刻认出来
            if not self._game_hwnd:
                try:
                    import noca
                    gw = noca.game_window()
                    self._game_hwnd = gw[1] if gw else 0
                except Exception:
                    self._game_hwnd = 0
            while not self._guard_stop.is_set():
                if self.visible:
                    try:
                        fg = user32.GetForegroundWindow()
                        if fg != self.hwnd and fg and fg == self._game_hwnd:
                            self._focus_self()
                    except Exception:
                        pass
                self._guard_stop.wait(0.1)

        self._guard_thread = threading.Thread(target=loop, daemon=True)
        self._guard_thread.start()

    def show(self):
        # 输入期间暂停所有自动任务：farm/questrun 不再发送按键，也不会把游戏窗口切回前台
        pausectl.set_typing_paused(True)
        if not self._typing_paused:
            log("⏸ 输入框打开：已暂停游戏控制（Enter 执行 / Esc 取消后恢复）")
        self._typing_paused = True
        self._start_focus_guard()
        if self.visible:
            self._focus_self()
            return
        self.visible = True
        self.voice_final = ""
        self.partial = ""
        self.user_edited = False
        self._set_text("")
        self._set_status("语音听写中…（游戏控制已暂停）  Enter 执行 / Esc 取消 / 可直接键入")
        self._focus_self()
        self._start_mic()
        if self.demo_text:
            threading.Thread(target=self._run_demo, daemon=True).start()

    def _run_demo(self):
        txt = self.demo_text
        time.sleep(0.6)
        for i in range(1, len(txt) + 1):
            self._on_partial(txt[:i] if i < len(txt) else "")
            if i < len(txt):
                time.sleep(0.05)
        self._on_final(txt)
        if self.auto_enter:
            time.sleep(0.8)
            self.on_enter()

    def _start_mic(self):
        if self.demo_text:
            return
        try:
            import stt
            if self.listener is not None:
                self.listener.stop()
            self.listener = stt.MicListener(on_partial=self._on_partial, on_final=self._on_final,
                                            language=self.lang).start()
        except Exception as e:  # noqa: BLE001
            log("麦克风启动失败: %s" % str(e)[:120])
            self._set_status("麦克风不可用，可直接键入命令: %s" % str(e)[:60])

    def _stop_mic(self):
        if self.listener is not None:
            try:
                self.listener.stop()
            except Exception:
                pass
            self.listener = None

    def hide(self):
        self._stop_mic()
        self.visible = False
        user32.ShowWindow(self.hwnd, 0)  # SW_HIDE
        self._guard_stop.set()
        if self._typing_paused:
            # 只清输入期间的临时暂停；Alt+Z 的手动暂停（logs/paused.flag）保持不动
            pausectl.set_typing_paused(False)
            self._typing_paused = False
            log("▶ 输入结束：已恢复游戏控制")

    def on_enter(self):
        text = self.get_text().strip()
        self.hide()
        if text:
            threading.Thread(target=run_command, args=(text,), daemon=True).start()
        else:
            log("（空命令）")

    def on_escape(self):
        self.hide()
        log("已取消输入")


def listen(demo=None, auto_enter=False, lang=None):
    # 清掉上次异常退出可能残留的“输入暂停”标记（手动暂停 paused.flag 不受影响）
    pausectl.set_typing_paused(False)
    p = Popup(demo_text=demo, auto_enter=auto_enter, lang=lang)
    ok = user32.RegisterHotKey(None, HOTKEY_ID, MOD_ALT | MOD_NOREPEAT, VK_C)
    if not ok:
        print("✗ 注册全局热键 Alt+C 失败（可能被其它程序占用）", file=sys.stderr, flush=True)
    else:
        print("✓ 已监听全局热键 Alt+C：按下弹出输入框（语音自动听写，可手动修改，Enter 执行）", flush=True)
    ok2 = pausectl.install_pause_listener()   # 先试 RegisterHotKey；被占用（错误 1409）时退回低级键盘钩子
    if ok2:
        print("✓ 已监听 Alt+Z：按一下暂停自动任务，再按一下恢复（当前：%s）" % ("已暂停" if pausectl.is_paused() else "运行中"), flush=True)
    else:
        print("⚠ Alt+Z 监听失败（可用 python pausectl.py --listen 单独监听）", flush=True)
    if demo:
        p.show()
    msg = wt.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        # RegisterHotKey(hwnd=None) 的 WM_HOTKEY 是线程消息（MSG.hwnd 为空），不会进窗口过程，要在这里处理
        if msg.message == WM_HOTKEY:
            if msg.wParam == HOTKEY_ID:
                p.show()
            elif msg.wParam == HOTKEY_PAUSE_ID:
                pausectl.toggle("Alt+C控制台")
            continue
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    return 0


def main():
    global EXEC_LOG
    ap = argparse.ArgumentParser()
    ap.add_argument("text", nargs="*", help="直接执行的命令文字（不弹窗）")
    ap.add_argument("-c", "--cmd", "--command", dest="cmd", default=None,
                    help="自然语言指令，如 -c \"找npc交任务 [讨厌的蝙蝠]\"（与 --listen 同用则先执行再监听）")
    ap.add_argument("--listen", action="store_true", help="常驻监听 Alt+C（弹窗输入/语音）")
    ap.add_argument("--dry", action="store_true", help="只解析不执行")
    ap.add_argument("--demo", default=None, help="调试：弹窗并模拟语音听写这段文字")
    ap.add_argument("--auto-enter", action="store_true", help="调试：--demo 填完自动按 Enter")
    ap.add_argument("--lang", default=None, help="强制语音语言 zh / en（默认自动）")
    ap.add_argument("--log", default=None, help="把命令与执行日志同时写到文件")
    a = ap.parse_args()
    EXEC_LOG = a.log
    raw = (a.cmd if a.cmd is not None else " ".join(a.text)).strip()
    if a.listen or a.demo is not None:
        if raw:
            if a.dry:
                print(nlcmd.describe(nlcmd.resolve(nlcmd.parse(raw))), flush=True)
            else:
                # 后台执行这条指令，同时继续监听 Alt+C/Alt+Z（不阻塞输入）
                threading.Thread(target=run_command, args=(raw,), daemon=True).start()
        return listen(demo=a.demo, auto_enter=a.auto_enter, lang=a.lang)
    if not raw:
        ap.print_help()
        return 2
    plan = nlcmd.resolve(nlcmd.parse(raw))
    print(nlcmd.describe(plan))
    if a.dry:
        return 0
    return 0 if nlcmd.execute(plan, log_path=None) else 1


if __name__ == "__main__":
    sys.exit(main())
