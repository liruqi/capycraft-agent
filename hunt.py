"""猎杀任务怪完成 [达隆郡的保卫者]（解放达隆郡的灵魂 15 个）。

目标怪：喋喋不休的食尸鬼（考林的十字路口 57~62 / 65~74）、
        吃人的食尸鬼（病木林）、生病的剥皮者；本脚本在考林的十字路口一带巡逻。
- 循环：读屏找红血条 → Tab 选中 → C 拉怪 → 变猎豹 → 连按 1
- 没怪时按地图坐标在刷新点之间走动（M 读坐标/朝向，右键拖拽转向，按住 W 前进）
- 音频反馈（WASAPI 回环）：持续记录声响事件；音频密集/血量下降但画面没红血条时
  自动旋转视角找怪（受击/ADD 报警）
- 进度：后台线程用本地 Qwen3-VL 读任务追踪里的 x/15，到达 15 自动停止

用法:
  python -W ignore hunt.py --max-seconds 1500
"""
import argparse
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

from PIL import Image, ImageGrab

import audio
import auto
import cfg
import mapnav as mn
import noca
import navigate as nv

HERE = os.path.dirname(os.path.abspath(__file__))
# 考林的十字路口 喋喋不休的食尸鬼刷新点（来自 pfQuest-turtle units 8531，地图 139）
NODES = [(58.4, 72.9), (59.3, 69.0), (60.1, 73.6), (60.9, 73.0),
         (61.2, 67.0), (61.9, 65.4), (62.2, 67.8), (60.4, 65.1)]
TRACKER_BOX = (0, 150, 380, 235)   # 任务追踪里“解放达隆郡的灵魂(15): x/15”这一行所在区域（含上一行任务名）
OCR_PROMPT = "图片里有一行“解放达隆郡的灵魂(15): a/15”，只输出这一行的 a/15（例如 11/15），不要输出其他任何内容。"


def log(msg, lp=None):
    line = time.strftime("%H:%M:%S ") + msg
    print(line, flush=True)
    if lp:
        with open(lp, "a", encoding="utf-8") as f:
            f.write(line + "\n")


class ProgressReader(threading.Thread):
    """后台用本地小模型读任务进度 x/15，避免阻塞猎杀循环。"""

    def __init__(self, vis, lp, interval=18):
        super().__init__(daemon=True)
        self.vis = vis
        self.lp = lp
        self.interval = interval
        self.val = None
        self.pending = None   # 上一次读数：连续两次一致才确认，避免单次误读（实测曾把 11/15 读成 5/15）
        self.stop_evt = threading.Event()

    def stop(self):
        self.stop_evt.set()

    def read_once(self):
        v = self.vis
        im = ImageGrab.grab(bbox=(v[0], v[1], v[0] + v[2], v[1] + v[3]))
        c = im.crop(TRACKER_BOX)
        c = c.resize((c.width * 3, c.height * 3), Image.LANCZOS)
        buf = io.BytesIO()
        c.save(buf, "PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        payload = {"model": cfg.get("paths.ollama_model", "qwen3-vl:4b-instruct-q4_K_M"),
                   "messages": [{"role": "user", "content": OCR_PROMPT, "images": [b64]}],
                   "stream": False, "options": {"temperature": 0, "num_ctx": 1024, "num_predict": 8}}
        req = urllib.request.Request(cfg.get("paths.ollama_host", "http://127.0.0.1:11434").rstrip("/") + "/api/chat", data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=240) as r:
            txt = json.loads(r.read().decode("utf-8"))["message"]["content"]
        m = re.search(r"(\d+)\s*/\s*15", txt)   # 必须形如 a/15，避免把行里的“(15)”误读成进度
        if m:
            n = int(m.group(1))
            if 0 <= n <= 15:
                return n
        return None

    def run(self):
        while not self.stop_evt.is_set():
            try:
                n = self.read_once()
                if n is not None:
                    if self.val is not None and n < self.val:
                        self.pending = None      # 进度不会倒退（可能是误读，丢弃）
                    elif n == self.pending:
                        self.val = n             # 连续两次一致 → 确认
                    else:
                        self.pending = n
            except Exception as e:
                log("  进度读取失败: %s" % str(e)[:80], self.lp)
            self.stop_evt.wait(self.interval)


def scan_rotate(ch, vis, lp, steps=4, px=84.0):
    """原地向右分步旋转视角（约 90°/步），任一步看到红血条就返回 True"""
    for i in range(steps):
        r = ch.drag(px, 0, "right", nv.CENTER[0], nv.CENTER[1], 280)
        if not r.get("ok"):
            log("  扫描转向失败: %s" % str(r)[:80], lp)
            return False
        time.sleep(0.4)
        if nv.has_enemy_bar(nv.grab(vis)):
            return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-seconds", type=int, default=1500)
    ap.add_argument("--step-ms", type=int, default=1200, help="每次按住 W 的毫秒数")
    ap.add_argument("--stop-progress", type=int, default=15)
    ap.add_argument("--no-audio", action="store_true")
    args = ap.parse_args()

    lp = os.path.join(HERE, "logs", "hunt-%s.log" % time.strftime("%Y%m%d-%H%M%S"))
    gw = noca.game_window()
    if not gw:
        sys.exit("找不到 Wow.exe")
    pid, hwnd, rect, vis = gw
    mn.VIS = vis
    mn.FOREGROUND_HWND = hwnd     # 非前台不发送任何按键/鼠标

    mon = None
    if not args.no_audio:
        mon = audio.LoopbackMonitor(clips_dir=os.path.join(HERE, "audio_clips"))
        mon.start()
        time.sleep(0.6)
        log("音频监听: 设备=%s 底噪=%s dB%s" % (
            mon.device_name, "?" if mon.baseline_db() is None else "%.1f" % mon.baseline_db(),
            "" if not mon.error else " 错误:" + str(mon.error)), lp)

    pr = ProgressReader(vis, lp)
    pr.start()
    ch = mn.Chain()
    ch.refresh()

    def ensure_fg(max_wait=180):
        """确保游戏在前台：不在前台就尝试切回（NOCA 本身也会拒绝非前台按键，不会误发到别的窗口）"""
        t0 = time.time()
        last_try = 0.0
        said = False
        while noca.foreground()[0] != hwnd:
            if not said:
                log("  游戏窗口不在前台（切到了别的窗口），等待/尝试切回...", lp)
                said = True
            if time.time() - last_try > 4.0:
                try:
                    noca.focus_window(hwnd)
                except Exception:
                    pass
                last_try = time.time()
            if time.time() - t0 > max_wait:
                return False
            time.sleep(0.5)
        if said:
            log("  游戏窗口已回到前台，继续", lp)
        return True

    log("猎杀开始：在考林的十字路口找 喋喋不休的食尸鬼 等，目标 解放达隆郡的灵魂 %d/15" % args.stop_progress, lp)
    t0 = time.time()
    prior = None
    visited = set()
    last_ocr = None
    kills = 0
    prev_hp = None
    last_alarm_t = 0.0

    while time.time() - t0 < args.max_seconds:
        if not ensure_fg(180):
            log("游戏窗口长时间不在前台且切不回来，停止猎杀", lp)
            break
        if pr.val is not None and pr.val != last_ocr:
            last_ocr = pr.val
            log("任务进度：解放达隆郡的灵魂 %d/15" % pr.val, lp)
            if pr.val >= args.stop_progress:
                log("任务目标完成 %d/15！回圣光之愿礼拜堂找卡林·雷德帕斯交任务" % pr.val, lp)
                break
        if mon:
            for e in mon.drain_events():
                log("  " + audio.format_event(e), lp)

        im = nv.grab(vis)
        hp = nv.hp_fraction(im)
        if hp < 0.36:
            log("血量过低 %.0f%%，停止猎杀（保命）" % (hp * 100), lp)
            im.save(os.path.join(HERE, "shots", "hunt_lowhp.png"))
            break

        # 1) 画面里有怪 → 打
        if nv.has_enemy_bar(im):
            if nv.check_fight(ch, vis, lp):
                kills += 1
                prev_hp = None
                time.sleep(0.4)
            continue

        # 2) 警报：音频密集爆发 或 血量下降但画面没看到怪 → 旋转找怪（ADD/被攻击）
        burst = bool(mon and len(mon.recent_events(2.0)) >= 2)
        hp_drop = prev_hp is not None and (prev_hp - hp) >= 0.03 and (time.time() - last_alarm_t) > 3
        if burst or hp_drop:
            log("警报：%s%s → 旋转视角找怪" % (
                "音频密集事件 " if burst else "",
                ("血量 %.0f%%→%.0f%%" % (prev_hp * 100, hp * 100)) if hp_drop else ""), lp)
            last_alarm_t = time.time()
            if scan_rotate(ch, vis, lp, 4, 84):
                if nv.check_fight(ch, vis, lp):
                    kills += 1
                prev_hp = None
                continue
            prev_hp = None
        else:
            prev_hp = hp

        # 3) 导航到最近的未访问刷新点
        mim = nv.ensure_map_open(ch, vis, lp, prior)
        if mim is None:
            log("地图打不开（可能在战斗），稍后重试", lp)
            time.sleep(1.0)
            continue
        mk = nv.find_marker(mim, prior, fallback=True)
        if not mk or mk[2] is None:
            log("地图上找不到玩家标记", lp)
            nv.ensure_map_closed(ch, vis, lp, prior)
            time.sleep(0.6)
            continue
        prior = (mk[0], mk[1])
        x = nv.X_A * mk[0] + nv.X_B
        y = nv.Y_A * mk[1] + nv.Y_B
        heading = mk[2]
        nv.ensure_map_closed(ch, vis, lp, prior)

        if len(visited) >= len(NODES):
            visited.clear()
            log("  刷新点走完一圈，重新开始", lp)
        # 最近的未访问节点（并且别太远）
        cand = sorted(((math.hypot(nx - x, ny - y), i, nx, ny) for i, (nx, ny) in enumerate(NODES) if i not in visited),
                      key=lambda t: t[0])
        d0, idx, nx, ny = cand[0]
        if d0 <= 1.8:
            visited.add(idx)
            log("到达刷新点%d (%.1f,%.1f) 当前(%.1f,%.1f)，旋转找怪" % (idx, nx, ny, x, y), lp)
            if scan_rotate(ch, vis, lp, 4, 84):
                if nv.check_fight(ch, vis, lp):
                    kills += 1
                prev_hp = None
            continue
        wanted = math.degrees(math.atan2(nx - x, -(ny - y))) % 360
        err = (wanted - heading + 180) % 360 - 180
        log("位置(%.1f,%.1f) 朝向%.0f° → 刷新点%d(%.1f,%.1f) 距离%.1f 误差%+.0f° HP%.0f%%" % (
            x, y, heading, idx, nx, ny, d0, err, hp * 100), lp)
        if abs(err) > 15:
            px = max(-260, min(260, err / nv.TURN_DEG_PER_PX))
            r = ch.drag(px, 0, "right", nv.CENTER[0], nv.CENTER[1], 280)
            if not r.get("ok"):
                log("  转向失败: %s" % str(r)[:80], lp)
                ch.state = None
                continue
            time.sleep(0.35)
        for k in range(2):
            if noca.foreground()[0] != hwnd:
                break
            r = ch.hold(cfg.key("forward"), args.step_ms)
            time.sleep(0.15)
            if not r.get("ok"):
                log("  按住 W 失败: %s" % str(r)[:80], lp)
                ch.state = None
                break
            im2 = nv.grab(vis)
            if nv.has_enemy_bar(im2) or nv.hp_fraction(im2) < 0.36:
                break

    log("猎杀结束：用时 %.0fs，约击杀 %d 次，最终进度 %s/15" % (time.time() - t0, kills, pr.val), lp)
    if mon:
        mon.stop()
    pr.stop()
    print("LOG:", lp)


if __name__ == "__main__":
    main()
