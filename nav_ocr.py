"""地图坐标 OCR 导航：用地图底部坐标栏“玩家 x,y”读数 + 前进位移测向，不依赖被任务图标挡住的小箭头。

为什么不用 navigate.py 的像素标记：在圣光之愿礼拜堂附近任务插件（Questie/PfQuest）的黄色“!”图标
把玩家标记的深蓝圆盘完全盖住（navy 像素=0），只剩银色箭头且被图标切割，find_marker 失效。
地图底部有一行文字“鼠标 53,28 玩家 81,59”，直接给玩家坐标，本地小模型裁剪热态 ~2.9s 可读对。

每轮：地图关着 → 按住 W 前进 walk_ms → 开图等待底栏文字出现 → OCR 玩家坐标 → 与上一轮坐标差
得到朝向（atan2(dx,-dy)）→ 算目标方位误差 → 关图 → 右键拖拽转向。
- 位移 <1 个单位视为被地形挡住：右转 ~77°（+70px）再试。
- 战斗中（红血条）→ 复用 navigate.check_fight；HP<42% 停止；游戏不在前台等待/中止。
用法: python -W ignore nav_ocr.py 23.8 77.9 --stop 1.5 --walk-ms 7000 --max-iters 80
"""
import argparse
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
import noca
import mapnav as mn
import navigate as nv
import auto

HERE = os.path.dirname(os.path.abspath(__file__))
OLLAMA = cfg.get("paths.ollama_host", "http://127.0.0.1:11434").rstrip("/")
MODEL = cfg.get("paths.ollama_model", "qwen3-vl:4b-instruct-q4_K_M")
COORD_CROP = (600, 945, 760, 985)   # “玩家 81,59” 所在条带（整图 1292x1045）
BAR_BOX = (520, 950, 760, 982)      # 判断坐标文字是否已出现（地图打开动画结束后才有）
OCR_PROMPT = "只输出图中“玩家”后面的两个数字，用英文逗号分隔，如 81,59。不要输出其他内容。"
PX_PER_DEG = 1.1                     # 右键拖拽转向：~1.1° 每像素（与 navigate.py 一致）
CENTER = (646, 520)


def log(msg, lp=None):
    line = time.strftime("%H:%M:%S ") + msg
    print(line, flush=True)
    if lp:
        with open(lp, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def bar_text_count(im):
    """底栏黄色/橙色坐标文字像素数（地图打开动画中/关闭时≈0）"""
    px = im.convert("RGB").load()
    n = 0
    for y in range(BAR_BOX[1], BAR_BOX[3], 2):
        for x in range(BAR_BOX[0], BAR_BOX[2], 2):
            r, g, b = px[x, y]
            if r > 150 and g > 90 and b < 130 and r - b > 60:
                n += 1
    return n


def map_settled(im):
    """地图已打开且底栏坐标文字已显示"""
    return nv.map_parchment_frac(im) >= 0.6 and bar_text_count(im) >= 12


def ocr_coords(im):
    """读底栏“玩家 x,y”。返回 (x, y, 原文, 耗时)；失败 (None, None, 原文, 耗时)"""
    c = im.crop(COORD_CROP).convert("RGB")
    c = c.resize((c.width * 3, c.height * 3), Image.LANCZOS)
    buf = io.BytesIO()
    c.save(buf, "PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    payload = {"model": MODEL,
               "messages": [{"role": "user", "content": OCR_PROMPT, "images": [b64]}],
               "stream": False,
               "options": {"temperature": 0, "num_ctx": 512, "num_predict": 12}}
    req = urllib.request.Request(OLLAMA + "/api/chat", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            txt = json.loads(r.read().decode("utf-8"))["message"]["content"].strip()
    except Exception as e:
        return None, None, "ERR:%s" % str(e)[:80], time.time() - t
    dt = time.time() - t
    m = re.search(r"(\d{1,3})\s*[,，]\s*(\d{1,3})", txt)
    if not m:
        return None, None, txt, dt
    return int(m.group(1)), int(m.group(2)), txt, dt


def open_map(ch, vis, lp, wait_s=3.0):
    """确保地图打开且已稳定（底栏文字出现）。返回截图或 None"""
    im = mn.grab()
    if map_settled(im):
        return im
    r = ch.key(cfg.key("map"))
    if not r.get("ok"):
        log("  按 M 失败: %s" % str(r)[:100], lp)
        return None
    t0 = time.time()
    while time.time() - t0 < wait_s:
        time.sleep(0.25)
        im = mn.grab()
        if map_settled(im):
            return im
    return None


def close_map(ch, vis, lp, wait_s=1.5):
    """确保地图关闭（底栏文字消失）"""
    im = mn.grab()
    for _ in range(2):
        if not map_settled(im):
            return True
        r = ch.key(cfg.key("map"))
        if not r.get("ok"):
            log("  关图按 M 失败: %s" % str(r)[:100], lp)
        t0 = time.time()
        while time.time() - t0 < wait_s:
            time.sleep(0.22)
            im = mn.grab()
            if not map_settled(im):
                return True
    return not map_settled(im)



def heal_once(ch, vis, lp, threshold=0.58):
    """血量偏低且不在战斗时点动作条补血（回春术 236,1004 / 愈合 193,1004，之前实测有效）。返回是否点了"""
    im = mn.grab()
    hp = nv.hp_fraction(im)
    if hp >= threshold or nv.has_enemy_bar(im):
        return False
    log("  血量 %.0f%% 偏低 → 点击 愈合(193,1004) + 回春术(236,1004) 补血" % (hp * 100), lp)
    for (x, y) in ((193, 1004), (236, 1004)):
        r = ch.call("/mouse/click", {"target": {"point": {"space": "desktop_px", "x": x, "y": y}},
                                     "button": "left", "count": 1})
        if not r.get("ok"):
            log("    点击 (%d,%d) 失败: %s" % (x, y, str(r)[:80]), lp)
        time.sleep(0.35)
    time.sleep(2.4)
    hp2 = nv.hp_fraction(mn.grab())
    log("  补血后 HP≈%.0f%%" % (hp2 * 100), lp)
    return True


def wait_foreground(hwnd, lp, max_wait=180):
    t0 = time.time()
    while noca.foreground()[0] != hwnd:
        if time.time() - t0 > max_wait:
            return False
        time.sleep(0.8)
    return True


def norm_deg(a):
    return (a + 180.0) % 360.0 - 180.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tx", type=float)
    ap.add_argument("ty", type=float)
    ap.add_argument("--stop", type=float, default=1.5, help="距目标多少地图单位内停下（整数坐标，别太小）")
    ap.add_argument("--walk-ms", type=int, default=11000, help="每轮按住 W 的毫秒数")
    ap.add_argument("--max-iters", type=int, default=80)
    ap.add_argument("--turn-thresh", type=float, default=18.0)
    args = ap.parse_args()

    lp = os.path.join(HERE, "logs", "navocr-%s.log" % time.strftime("%Y%m%d-%H%M%S"))
    gw = noca.game_window()
    if not gw:
        sys.exit("找不到 Wow.exe")
    pid, hwnd, rect, vis = gw
    mn.VIS = vis
    mn.FOREGROUND_HWND = hwnd
    if noca.foreground()[0] != hwnd:
        noca.focus_window(hwnd)

    ch = mn.Chain()
    ch.refresh()
    log("OCR导航开始 -> (%.1f, %.1f)，停止距离 %.1f，模型 %s" % (args.tx, args.ty, args.stop, MODEL), lp)
    try:
        # 初始若地图开着先关掉
        if map_settled(mn.grab()):
            close_map(ch, vis, lp)

        prev = None
        last_heading = None
        stuck = 0
        for it in range(args.max_iters):
            if not wait_foreground(hwnd, lp, 180):
                log("游戏窗口长时间不在前台且切不回来，停止", lp)
                break
            if not ch.state:
                ch.refresh()

            im_world = mn.grab()
            hp = nv.hp_fraction(im_world)
            if hp <= 0.02:
                # 读不到血条：多半是截屏瞬间别的窗口在前台/加载界面，不是真的 0%
                log("读不到血条(可能窗口切换/加载中)，等待后重试", lp)
                time.sleep(1.2)
                continue
            if hp < 0.42:
                log("血量过低(血条 %.0f%%)，停止导航" % (hp * 100), lp)
                im_world.save(os.path.join(HERE, "shots", "navocr_lowhp.png"))
                break
            if nv.has_enemy_bar(im_world):
                log("发现红血条 → 战斗处理", lp)
                nv.check_fight(ch, vis, lp)
                continue
            if hp < 0.58:
                heal_once(ch, vis, lp, 0.58)
                continue

            # 1) 前进一段（地图关着时就不能开图，直接走）
            r = ch.hold(cfg.key("forward"), args.walk_ms)
            if not r.get("ok"):
                log("  按住 W 失败: %s → 刷新状态" % str(r)[:100], lp)
                ch.state = None
                ch.refresh()
                time.sleep(0.5)
                continue
            time.sleep(0.35)

            im_after = mn.grab()
            hp2 = nv.hp_fraction(im_after)
            if hp2 <= 0.02:
                log("走完读不到血条(窗口切换/加载中)，本轮跳过", lp)
                im_after.save(os.path.join(HERE, "shots", "navocr_nohp.png"))
                time.sleep(1.0)
                continue
            if hp2 < 0.42:
                log("走完血量过低(%.0f%%)，停止导航" % (hp2 * 100), lp)
                im_after.save(os.path.join(HERE, "shots", "navocr_lowhp.png"))
                break

            # 2) 开图读坐标
            im = open_map(ch, vis, lp)
            if im is None:
                im_after.save(os.path.join(HERE, "shots", "navocr_nomap.png"))
                if nv.has_enemy_bar(im_after):
                    log("地图打不开（战斗中）→ 检查敌人并战斗", lp)
                    nv.check_fight(ch, vis, lp)
                else:
                    log("地图打不开或底栏没出现，稍后重试", lp)
                    im2 = mn.grab()
                    if map_settled(im2):
                        close_map(ch, vis, lp)
                    time.sleep(0.8)
                continue
            x, y, raw, dt = ocr_coords(im)
            if x is None:
                log("OCR 读坐标失败: %r (%.1fs)" % (raw[:40], dt), lp)
                im.save(os.path.join(HERE, "shots", "navocr_ocrfail.png"))
                close_map(ch, vis, lp)
                time.sleep(0.4)
                continue

            moved = None
            heading = None
            if prev is not None:
                dx, dy = x - prev[0], y - prev[1]
                moved = math.hypot(dx, dy)
                if moved >= 1.0:
                    heading = math.degrees(math.atan2(dx, -dy)) % 360.0
                    last_heading = heading
                    stuck = 0
                else:
                    stuck += 1
                    if stuck >= 4:
                        log("连续 %d 次走不动，可能被地形/墙彻底卡住，停止" % stuck, lp)
                        close_map(ch, vis, lp)
                        mn.grab().save(os.path.join(HERE, "shots", "navocr_stuck.png"))
                        break
            dist = math.hypot(args.tx - x, args.ty - y)
            log("第%02d轮: 坐标(%d,%d) 朝向=%s 位移=%s 距离%.1f HP≈%d%% OCR='%s'(%.1fs)" % (
                it + 1, x, y, ("%.0f°" % heading) if heading is not None else "-",
                ("%.1f" % moved) if moved is not None else "-", dist, hp2 * 100, raw[:12], dt), lp)

            if dist <= args.stop:
                log("已到达目标附近（距离 %.2f 单位，坐标 %d,%d）" % (dist, x, y), lp)
                close_map(ch, vis, lp)
                im.save(os.path.join(HERE, "shots", "navocr_arrived.png"))
                mn.grab().save(os.path.join(HERE, "shots", "navocr_arrived_world.png"))
                break

            wanted = math.degrees(math.atan2(args.tx - x, -(args.ty - y))) % 360.0

            # 3) 关图准备转向
            if not close_map(ch, vis, lp):
                log("地图关不掉，重试", lp)
                continue

            if heading is not None:
                err = norm_deg(wanted - heading)
                conf = min(1.0, (moved or 0.0) / 2.2)          # 位移越小朝向越不准（整数坐标量化）
                thresh = args.turn_thresh / max(0.45, conf)
                cap = max(45.0, 140.0 * conf)
                if abs(err) > thresh:
                    px = max(-cap, min(cap, err / PX_PER_DEG))
                    r = ch.drag(px, 0, "right", CENTER[0], CENTER[1], 280)
                    log("  朝向 %.0f° -> 方位 %.0f°，误差 %+.0f° → 拖拽 %+.0fpx (%s)" % (
                        heading, wanted, err, px, "成功" if r.get("ok") else str(r)[:100]), lp)
                    time.sleep(0.35)
            elif prev is None:
                # 第一轮没有位移，无法测向：按当前朝向先走一轮再判断
                log("  首轮无位移数据，下一轮据位移测向", lp)
            else:
                # 位移为 0（被挡/滑步）：右转 ~64° 换个方向再试
                px = 60.0
                r = ch.drag(px, 0, "right", CENTER[0], CENTER[1], 280)
                log("  位移 %.1f 太小(疑似被挡, 连续%d次) → 右转 +%.0fpx (%s)" % (
                    moved if moved is not None else 0.0, stuck, px, "成功" if r.get("ok") else str(r)[:100]), lp)
                time.sleep(0.35)

            prev = (x, y)
    finally:
        log("导航结束", lp)
        print("LOG:", lp)


if __name__ == "__main__":
    main()
