"""自动走向任务目标点。

原理（不依赖模型做控制，只做像素级闭环）：
  1. 任务追踪上方的 3D 箭头（Questie 风格）始终指向任务目标：
     - 绿色 + 指向正上方(约 20°基线) = 目标在正前方
     - 橙色 + 指向左右/下方 = 目标在侧方或后方
  2. 用右键拖拽旋转视角：把箭头转回“正前方”
  3. 按住 W 前进一小段，循环；每隔几步用本地小模型读一次“距离: xx.x”判断进度

用法:
  python walk.py                 # 自动走，最多 180 秒
  python walk.py --max-seconds 300 --step-ms 1200 --target 4
  python walk.py --dry           # 只看箭头方向，不动
"""
import argparse
import base64
import io
import json
import math
import os
import sys
import time
import urllib.request

from PIL import Image

import arrow as arrow_mod
import cfg
import noca

HERE = os.path.dirname(os.path.abspath(__file__))
OLLAMA = cfg.get("paths.ollama_host", "http://127.0.0.1:11434").rstrip("/")
MODEL = cfg.get("paths.ollama_model", "qwen3-vl:4b-instruct-q4_K_M")
BASE_ANGLE = 19.8  # 箭头正对前方时的测量基线（由实测截图标定）
TURN_GAIN = 1.15   # 每度偏角需要拖拽的像素数（实测 110px ≈ 88°）
DIST_BOX = (560, 640, 800, 700)  # 距离文字区域（游戏窗口坐标）


def log(msg, path=None):
    line = time.strftime("%H:%M:%S ") + msg
    print(line, flush=True)
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def read_distance(im, ctx=2048):
    """用本地小模型读“距离: xx.x”数字，失败返回 None"""
    crop = im.crop(DIST_BOX)
    crop = crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS)
    buf = io.BytesIO()
    crop.save(buf, "PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": "只输出图片里“距离:”后面的数字，不要输出其他任何内容。", "images": [b64]}],
        "stream": False,
        "options": {"temperature": 0, "num_ctx": ctx, "num_predict": 8},
    }
    req = urllib.request.Request(OLLAMA + "/api/chat", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            d = json.loads(r.read().decode("utf-8"))
        txt = d["message"]["content"].strip()
        import re
        m = re.search(r"-?\d+(?:\.\d+)?", txt)
        return float(m.group()) if m else None
    except Exception as e:
        log("读距离失败: %s" % e)
        return None


def grab(name):
    """截取游戏窗口，必要时切前台。返回 (im, sid, crop)"""
    gw = noca.game_window()
    if gw:
        pid, hwnd, rect, vis = gw
        if noca.foreground()[0] != hwnd:
            noca.focus_window(hwnd)
            time.sleep(0.3)
        crop = vis
    else:
        crop = (0, 0) + noca.screen_size()
    sid, im, _ = noca.screenshot(name, crop=crop)
    return im, sid, crop


def turn(sid, dx, cy=520):
    """右键水平拖拽 dx 像素（正=向右转）"""
    cx = 646
    body = {"state_id": sid,
            "from": {"point": {"space": "desktop_px", "x": cx, "y": cy}},
            "to": {"point": {"space": "desktop_px", "x": cx + dx, "y": cy}},
            "button": "right", "duration_ms": 350, "steps": 12}
    r = noca.call("POST", "/mouse/drag", body)
    return r.get("ok", False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-seconds", type=int, default=180)
    ap.add_argument("--step-ms", type=int, default=1200, help="每次按住 W 的毫秒数")
    ap.add_argument("--target", type=float, default=4.0, help="距离小于该值视为到达")
    ap.add_argument("--dry", action="store_true", help="只观察不动")
    ap.add_argument("--dist-every", type=int, default=5, help="每走几步读一次距离")
    args = ap.parse_args()

    log_path = os.path.join(HERE, "logs", "walk-%s.log" % time.strftime("%Y%m%d-%H%M%S"))
    log("自动行走开始：最多 %ds，每步 %dms，目标距离 %.1f" % (args.max_seconds, args.step_ms, args.target), log_path)
    t0 = time.time()
    steps = 0
    dist = None
    turns = 0

    while time.time() - t0 < args.max_seconds:
        im, sid, crop = grab("walk_now")
        a = arrow_mod.find_arrow(im)
        if not a:
            log("看不到任务箭头（可能目标已完成/在战斗中/追踪被隐藏），停止", log_path)
            break
        ang, color = a["angle"], a["color"]
        log("箭头: 颜色=%s 角度=%.1f°" % (color, ang), log_path)

        if args.dry:
            break

        if color == "orange" or abs(ang - BASE_ANGLE) > 26:
            if turns > 12:
                log("转向次数过多，停止", log_path)
                break
            # 目标在右侧(ang>0) → 向右拖；在左侧(ang<0) → 向左拖
            delta = ang if color == "orange" else (ang - BASE_ANGLE)
            if color == "orange" and abs(delta) < 25:
                delta = 25 * (1 if delta >= 0 else -1)
            dx = int(round(max(-280, min(280, delta * TURN_GAIN))))
            if dx == 0:
                dx = 30
            ok = turn(sid, dx)
            turns += 1
            log("转向: 拖拽 %+d px -> %s" % (dx, "成功" if ok else "失败"), log_path)
            time.sleep(0.5)
            continue

        turns = 0
        r = noca.act_hold(sid, "w", args.step_ms)
        ok = r.get("ok", False)
        steps += 1
        log("前进: 按住 W %dms -> %s (累计 %d 步, 用时 %.0fs)" % (args.step_ms, "成功" if ok else "失败", steps, time.time() - t0), log_path)
        time.sleep(0.25)

        if steps % args.dist_every == 0:
            im2, _, _ = grab("walk_dist")
            d = read_distance(im2)
            log("距离读数: %s" % d, log_path)
            if d is not None:
                if dist is not None and d >= dist - 0.05:
                    log("距离没有缩短（%s -> %s），可能被地形挡住，尝试微转方向" % (dist, d), log_path)
                    # 向右转一点再继续
                    turn(sid, 60)
                    time.sleep(0.4)
                dist = d
                if d <= args.target:
                    log("已到达目标附近（距离 %.1f）" % d, log_path)
                    break
    log("自动行走结束，用时 %.0fs，前进 %d 步" % (time.time() - t0, steps), log_path)


if __name__ == "__main__":
    main()
