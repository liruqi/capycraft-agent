"""全自动：走向任务目标 + 遇怪变猎豹按 1 攻击。

观测用本地快速截屏（ImageGrab），动作用 NOCA 控制器（每次动作前自动刷新 state）。
  - 方向：任务追踪上方的 3D 箭头（绿色=前方，黄/橙=侧后方），非绿色就右转小步，直到绿色再前进
  - 进度：每隔若干步用本地 Qwen3-VL 读一次“距离: xx.x”
  - 遇怪：顶部目标框/中央出现红色血条 → 确保猎豹形态（Ctrl+F3，头像模板校验）→ 按 1 攻击

用法:
  python auto.py --max-seconds 600 --step-ms 3500
  python auto.py --dry            # 只观察，不动作
"""
import argparse
import io
import json
import os
import sys
import time

from PIL import Image, ImageDraw, ImageGrab

import arrow as arrow_mod
import noca

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATES = {}
FORM_BOX = (20, 28, 82, 90)
TARGET_BOX = (255, 50, 470, 112)     # 目标框区域（顶部偏左，黄色血条）
NAMEPLATE_BOX = (400, 280, 1180, 820)   # 画面中部（视野内怪的红血条）
BASE_ANGLE = 19.8
CAT_KEY = ["control", "f3"]          # 猎豹形态（实测：F1 熊, F2 水生, F3 猎豹, F4 旅行）
ATTACK_KEY = "1"


def log(msg, path=None):
    line = time.strftime("%H:%M:%S ") + msg
    print(line, flush=True)
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def load_templates():
    for n in ("humanoid", "cat", "bear", "travel"):
        p = os.path.join(HERE, "templates", n + ".png")
        if os.path.exists(p):
            TEMPLATES[n] = Image.open(p).convert("RGB").resize((31, 31))


def grab(vis):
    return ImageGrab.grab(bbox=(vis[0], vis[1], vis[0] + vis[2], vis[1] + vis[3]))


def detect_form(im):
    """用头像模板判断当前形态，返回 (name, score)"""
    if not TEMPLATES:
        load_templates()
    icon = im.crop(FORM_BOX).resize((31, 31))
    best, best_score = None, 1e9
    px_i = list(icon.getdata())
    for name, t in TEMPLATES.items():
        px_t = list(t.getdata())
        s = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2]) for a, b in zip(px_i, px_t)) / (len(px_i) * 3)
        if s < best_score:
            best, best_score = name, s
    return best, round(best_score, 1)


def _red_bar_count(im, box):
    reg = im.crop(box)
    px = reg.load()
    n = 0
    for y in range(0, reg.height, 2):
        for x in range(0, reg.width, 2):
            r, g, b = px[x, y]
            if r > 115 and g < 75 and b < 75 and r - g > 55:
                n += 1
    return n


def has_target(im):
    """顶部目标框是否显示（血条为黄/红/绿/蓝任一高饱和亮色）"""
    reg = im.crop(TARGET_BOX)
    px = reg.load()
    n = 0
    for y in range(0, reg.height, 2):
        for x in range(0, reg.width, 2):
            r, g, b = px[x, y]
            mx, mn = max(r, g, b), min(r, g, b)
            if mx > 130 and mx - mn > 70:
                n += 1
    return n > 150


def has_nameplate(im):
    """中央区域是否出现红名怪血条"""
    return _red_bar_count(im, NAMEPLATE_BOX) > 150


def ensure_cat(im, lp):
    """确保处于猎豹形态；返回最新画面"""
    f, s = detect_form(im)
    if f == "cat" and s < 22:
        return im
    for _ in range(3):
        r = noca.press_hotkey(CAT_KEY)
        time.sleep(1.2)
        im = grab(grab_vis[0])
        f, s = detect_form(im)
        log("  变猎豹: 按键%s 当前形态=%s(score %.1f)" % ("成功" if r.get("ok") else "失败", f, s), lp)
        if f == "cat" and s < 22:
            return im
    return im


def attack_round(vis, lp, rounds=3):
    """遇怪处理：确保目标 → 猎豹形态 → 连按 1。返回是否真的接战"""
    im = grab(vis)
    if not has_target(im):
        r = noca.press_key("tab")   # 选最近的敌人
        log("  没有目标，按 Tab 选怪 -> %s" % ("成功" if r.get("ok") else "失败"), lp)
        time.sleep(0.6)
        im = grab(vis)
        if not has_target(im):
            log("  Tab 没有选到可攻击目标（附近怪不可选中），继续赶路", lp)
            return False
    im = ensure_cat(im, lp)
    for i in range(rounds):
        r = noca.press_key(ATTACK_KEY)
        log("  按 1 攻击 (%d/%d) -> %s" % (i + 1, rounds, "成功" if r.get("ok") else "失败"), lp)
        time.sleep(0.9)
        im = grab(vis)
        if not has_target(im):
            log("  目标消失，结束攻击", lp)
            break
    return True


def read_distance(im):
    import base64
    import urllib.request
    import re
    crop = im.crop((560, 640, 800, 700))
    crop = crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS)
    buf = io.BytesIO()
    crop.save(buf, "PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    payload = {"model": os.environ.get("OLLAMA_MODEL", "qwen3-vl:4b-instruct-q4_K_M"),
               "messages": [{"role": "user", "content": "只输出图片里“距离:”后面的数字，不要输出其他任何内容。", "images": [b64]}],
               "stream": False, "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 8}}
    req = urllib.request.Request(os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/") + "/api/chat",
                                 data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            txt = json.loads(r.read().decode("utf-8"))["message"]["content"]
        m = re.search(r"\d+(?:\.\d+)?", txt)
        return float(m.group()) if m else None
    except Exception as e:
        log("读距离失败: %s" % e)
        return None


grab_vis = [None]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-seconds", type=int, default=600)
    ap.add_argument("--step-ms", type=int, default=3500, help="每次按住 W 的毫秒数")
    ap.add_argument("--target", type=float, default=3.0)
    ap.add_argument("--dist-every", type=int, default=8, help="每前进几步读一次距离")
    ap.add_argument("--max-combat-rounds", type=int, default=4, help="连续战斗超过该轮数则放弃目标继续走")
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    lp = os.path.join(HERE, "logs", "auto-%s.log" % time.strftime("%Y%m%d-%H%M%S"))
    gw = noca.game_window("Wow.exe")
    if not gw:
        sys.exit("找不到 Wow.exe 窗口")
    pid, hwnd, rect, vis = gw
    grab_vis[0] = vis
    if noca.foreground()[0] != hwnd:
        noca.focus_window(hwnd)
    log("自动行走+战斗开始：窗口 %s，最多 %ds，每步 %dms" % (str(vis), args.max_seconds, args.step_ms), lp)

    t0 = time.time()
    steps = 0
    turns = 0
    none_streak = 0
    dist = None
    combat_rounds = 0
    ignore_until = 0

    while time.time() - t0 < args.max_seconds:
        im = grab(vis)
        f, s = detect_form(im)

        # 1) 遇怪检测
        enemy = has_target(im) or has_nameplate(im)
        if enemy and time.time() < ignore_until:
            enemy = False
        if enemy:
            combat_rounds += 1
            log("检测到野怪（目标框=%s 红血条=%s）当前形态=%s 第 %d 轮" % (has_target(im), has_nameplate(im), f, combat_rounds), lp)
            if args.dry:
                break
            if combat_rounds > args.max_combat_rounds:
                log("战斗持续过久（%d 轮），按 Esc 放弃目标并继续赶路" % combat_rounds, lp)
                noca.press_key("escape")
                combat_rounds = 0
                ignore_until = time.time() + 15
                continue
            if not attack_round(vis, lp):
                combat_rounds = 0
                ignore_until = time.time() + 12
            continue
        if combat_rounds and not enemy:
            combat_rounds = 0

        # 2) 方向
        a = arrow_mod.find_arrow(im)
        if not a:
            none_streak += 1
            if none_streak > 10:
                log("连续 %d 次看不到箭头，判定已到达或目标丢失，停止" % none_streak, lp)
                break
            if args.dry:
                log("箭头不可见，当前形态=%s" % f, lp)
                break
            r = noca.drag(26)   # 看不到箭头时持续右转
            log("箭头不可见，右转 20° -> %s" % ("成功" if r.get("ok") else "失败"), lp)
            time.sleep(0.3)
            continue
        none_streak = 0
        ang, color = a["angle"], a["color"]
        # 只用颜色做闭环：绿色=目标在前方(±45°)；黄/橙=在侧后方 → 固定小步右转，直到变绿
        if args.dry:
            log("箭头=%s %.1f° 形态=%s 目标框=%s 红血条=%s" % (color, ang, f, has_target(im), has_nameplate(im)), lp)
            break
        if color != "green":
            turns += 1
            if turns > 30:
                log("转向次数过多，停止", lp)
                break
            r = noca.drag(28)
            log("箭头=%s %.1f° → 右转 22° -> %s" % (color, ang, "成功" if r.get("ok") else "失败"), lp)
            time.sleep(0.25)
            continue

        turns = 0
        r = noca.hold_key("w", args.step_ms)
        steps += 1
        log("前进 W %dms -> %s (第 %d 步, 用时 %.0fs, 形态=%s)" % (args.step_ms, "成功" if r.get("ok") else "失败", steps, time.time() - t0, f), lp)
        time.sleep(0.2)

        if steps % args.dist_every == 0:
            im2 = grab(vis)
            d = read_distance(im2)
            log("距离读数: %s" % d, lp)
            if d is not None:
                if dist is not None and d >= dist - 0.05:
                    log("距离没有缩短（%s -> %s），可能被挡住，右转 40° 再试" % (dist, d), lp)
                    noca.drag(45)
                    time.sleep(0.3)
                dist = d
                if d <= args.target:
                    log("已到达目标附近（距离 %.1f）" % d, lp)
                    break

    log("结束，用时 %.0fs，前进 %d 步，转向 %d 次" % (time.time() - t0, steps, turns), lp)


if __name__ == "__main__":
    main()
