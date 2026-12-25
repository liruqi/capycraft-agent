"""自动走向地图坐标目标（按 M 读坐标/朝向，右键拖拽转向，W 前进）。

用法:
  python navigate.py 79.5 63.9 --stop 1.0
"""
import argparse
import math
import os
import sys
import time

from PIL import Image

import auto
import cfg
import mapnav as mn
import noca

HERE = os.path.dirname(os.path.abspath(__file__))

# 标定（世界地图默认“地区”视图）
X_A, X_B = 0.0835, -3.95
Y_A, Y_B = 0.1247, -18.6
PX_PER_X = 11.976
PX_PER_Y = 8.02
TURN_DEG_PER_PX = 1.1
BAR_BOX = (470, 936, 800, 968)
CENTER = (646, 520)

# 动作按键（config.json / 游戏 bindings-cache.wtf）
K_FORWARD = cfg.key("forward")
K_MAP = cfg.key("map")
K_ATTACK = cfg.key("attack")
K_PULL = cfg.key("pull")
K_TAB = cfg.key("target_nearest")
K_FORM_CAT = cfg.hotkey("form_cat")


def log(msg, lp=None):
    line = time.strftime("%H:%M:%S ") + msg
    print(line, flush=True)
    if lp:
        with open(lp, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def grab(vis):
    return mn.grab()


def bar_has_text(im):
    """地图底部坐标栏是否有黄色文字"""
    px = im.crop(BAR_BOX).convert("RGB").load()
    w, h = BAR_BOX[2] - BAR_BOX[0], BAR_BOX[3] - BAR_BOX[1]
    n = 0
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            r, g, b = px[x, y]
            if r > 170 and g > 110 and b < 110 and r - b > 90:
                n += 1
    return n * 4


MAP_X0, MAP_X1, MAP_Y0, MAP_Y1 = 90, 1245, 125, 930   # 世界地图内容区域（排除底部按钮/坐标栏）


def find_marker(im, prior, fallback=True):
    """查找玩家标记（深蓝圆盘 + 银白箭头）。返回 (cx, cy, heading, n_navy, n_silver) 或 None。

    先在 prior 附近找；找不到且 fallback=True 时扫描整张地图区域。
    """
    im = im.convert("RGB")
    W, H = im.size
    full = im.load()

    def clusters(x0, y0, x1, y1, min_size=20):
        x0, x1 = max(0, int(x0)), min(W, int(x1))
        y0, y1 = max(0, int(y0)), min(H, int(y1))
        pts = set()
        for y in range(y0, y1):
            for x in range(x0, x1):
                r, g, b = full[x, y]
                if b > r + 15 and b > g + 5 and b < 130 and r < 90:
                    pts.add((x, y))
        comps = []
        while pts:
            seed = pts.pop(); stack = [seed]; comp = [seed]
            while stack:
                cx, cy = stack.pop()
                for nb in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                    if nb in pts:
                        pts.discard(nb); stack.append(nb); comp.append(nb)
            if len(comp) >= min_size:
                comps.append(comp)
        comps.sort(key=len, reverse=True)
        return comps

    def evaluate(comp):
        cx = sum(p[0] for p in comp) / len(comp)
        cy = sum(p[1] for p in comp) / len(comp)
        # 银色箭头（低饱和、较亮）
        silver = []
        for yy in range(max(0, int(cy) - 26), min(H, int(cy) + 27)):
            for xx in range(max(0, int(cx) - 26), min(W, int(cx) + 27)):
                if (xx - cx) ** 2 + (yy - cy) ** 2 > 24 ** 2:
                    continue
                r, g, b = full[xx, yy]
                mx, mn_ = max(r, g, b), min(r, g, b)
                if mx > 110 and mx - mn_ < 28 and not (b > r + 15):
                    silver.append((xx, yy))
        if len(silver) < 20:
            return None
        sx = sum(p[0] for p in silver) / len(silver)
        sy = sum(p[1] for p in silver) / len(silver)
        off = math.hypot(sx - cx, sy - cy)
        if not (3 <= off <= 18):
            return None
        dx = (sx - cx) / PX_PER_X
        dy = (sy - cy) / PX_PER_Y
        hd = math.degrees(math.atan2(dx, -dy)) % 360
        return (cx, cy, hd, len(comp), len(silver))

    def pick(comps):
        for comp in comps:
            if not (35 <= len(comp) <= 120):
                continue
            xs = [p[0] for p in comp]; ys = [p[1] for p in comp]
            if max(xs) - min(xs) + 1 > 20 or max(ys) - min(ys) + 1 > 20:
                continue
            e = evaluate(comp)
            if e:
                return e
        return None

    if prior:
        res = pick(clusters(prior[0] - 55, prior[1] - 55, prior[0] + 55, prior[1] + 55))
        if res:
            return res
        if not fallback:
            return None
    res = pick(clusters(MAP_X0, MAP_Y0, MAP_X1, MAP_Y1))
    if res:
        return res
    # 地图打开时右上角小地图已被覆盖；仍找不到时排除右上角（小地图）再扫一次
    res = pick(clusters(MAP_X0, MAP_Y0, 1035, MAP_Y1))
    if res:
        return res
    return pick(clusters(MAP_X0, 240, MAP_X1, MAP_Y1))


def hp_fraction(im):
    """头像框血量比例（需地图关闭；血条区域 x88..208,y56..72）"""
    reg = im.crop((88, 56, 208, 72)).convert("RGB")
    px = reg.load()
    w, h = reg.size
    cols = 0
    for x in range(w):
        fill = 0
        for y in range(h):
            r, g, b = px[x, y]
            orange = r > 160 and 60 < g < 175 and b < 70 and r - g > 35
            green = g > 120 and b < 90 and g - r > 30
            if orange or green:
                fill += 1
        if fill >= 3:
            cols += 1
    return round(cols / w, 2)


def _ui_overlay_open(im):
    """世界地图等界面打开时返回 True（避免把 UI 红块误判成怪物血条）。
    注意：不能只看羊皮纸比例——东瘟疫等棕色地形单独也会到 0.6~0.8，会把红血条全过滤掉
    （表现为“看不到怪”、一直转视角/跨点跑）。所以用 map_open（羊皮纸 + 底栏坐标文字）判断。"""
    return map_open(im)


def find_enemy_bars(im):
    """找画面里所有怪物姓名板血条，返回 [(cx, cy, width), ...]（最明显的在前）。
    针对当前 ShaguPlates 姓名板实测：血条是 55~185px 宽、4~18 行高的矩形，左侧为粉红填充
    （r≈130~150, g≈30, b≈45，b>g 是关键：地形红褐色的 b<g），右侧未填充部分是纯黑。
    旧版“深红横条”判定会把红褐地形、挥砍红弧当成怪物血条（导致 Tab 乱选目标/乱转视角），已废弃。"""
    if _ui_overlay_open(im):
        return []
    im = im.convert("RGB")
    W, H = im.size
    px = im.load()
    # 扫描范围放宽：目标在远处/高处时名字板会出现在屏幕很上方（实测 y=100~124）或偏左/偏右，
    # 之前 y0=130、x0=250 会把远处怪的名字板漏掉（→ 误判“视野里没怪”→ 原地转圈）
    x0, x1 = 100, min(1240, W)
    y0, y1 = 50, min(900, H)

    def fill(r, g, b):
        return r >= 110 and g <= 62 and r - g >= 70 and b >= g + 4 and b <= 115 and r - b >= 40

    def black(r, g, b):
        return r <= 18 and g <= 18 and b <= 18

    rows = {}
    for y in range(y0, y1):
        x = x0
        while x < x1:
            r, g, b = px[x, y]
            if fill(r, g, b):
                s = x
                while x < x1 and fill(*px[x, y]):
                    x += 1
                e = x - 1
                if e - s + 1 >= 8:
                    bx = x
                    while bx < x1 and black(*px[bx, y]):
                        bx += 1
                    e2 = bx - 1
                    if 55 <= e2 - s + 1 <= 185:
                        rows.setdefault(y, []).append((s, e2))
                continue
            x += 1

    groups = []
    for y in sorted(rows):
        for (s, e2) in rows[y]:
            for g in groups:
                if g["y1"] == y - 1 and abs(g["s"] - s) <= 3 and abs(g["e2"] - e2) <= 4:
                    g["y1"] = y
                    g["n"] += 1
                    g["xs"].append(s)
                    g["xe"].append(e2)
                    break
            else:
                groups.append({"y0": y, "y1": y, "n": 1, "s": s, "e2": e2, "xs": [s], "xe": [e2]})
    bars = []
    for g in groups:
        n = g["n"]
        if 4 <= n <= 18:
            sx = sorted(g["xs"])[n // 2]
            ex = sorted(g["xe"])[n // 2]
            bars.append((n, (sx + ex) / 2.0, (g["y0"] + g["y1"]) / 2.0, ex - sx + 1))
    if not bars:
        return []
    bars.sort(key=lambda b: (b[0], b[3]), reverse=True)
    return [(b[1], b[2], b[3]) for b in bars]


def find_enemy_bar(im):
    """画面里最明显的一条怪物姓名板血条 (cx, cy, width) 或 None"""
    bars = find_enemy_bars(im)
    return bars[0] if bars else None


def has_enemy_bar(im):
    return find_enemy_bar(im) is not None


def map_parchment_frac(im, box=(420, 300, 980, 820)):
    """世界地图打开时中央区域大部分是羊皮纸棕黄色；野外 3D 画面该比例很低（实测打开 0.7~0.85，野外 0.0~0.42）"""
    px = im.convert("RGB").load()
    n = t = 0
    for y in range(box[1], box[3], 8):
        for x in range(box[0], box[2], 8):
            r, g, b = px[x, y]
            t += 1
            if 80 <= r <= 215 and r > g + 8 and g > b + 8 and r - b > 30 and b < 140:
                n += 1
    return n / t if t else 0.0


BAR_BOX = (500, 932, 760, 962)     # 客户区坐标：地图底栏“鼠标 x,y 玩家 a,b”文字区


def bar_text_count(im):
    """地图底栏黄色坐标文字像素数（地图关闭时世界画面最多 ~60，打开时 ~200）"""
    px = im.convert("RGB").load()
    W, H = im.size
    n = 0
    for y in range(BAR_BOX[1], min(BAR_BOX[3], H), 2):
        for x in range(BAR_BOX[0], min(BAR_BOX[2], W), 2):
            r, g, b = px[x, y]
            if r > 150 and g > 90 and b < 130 and r - b > 60:
                n += 1
    return n


def map_open(im):
    """世界地图是否打开：羊皮纸比例 + 底栏坐标文字同时满足（只看羊皮纸会被棕色地形误判，
    导致不停按 M 开关地图）"""
    if map_parchment_frac(im) < 0.55:
        return False
    return bar_text_count(im) >= 120


def map_is_open(im, prior=None):
    """地图是否打开：先看画面是否羊皮纸底图，再在地图区域找玩家标记（先 prior 附近，找不到全图搜）"""
    if map_parchment_frac(im) < 0.6:
        return False
    mk = find_marker(im, prior, fallback=True)
    if not mk or mk[2] is None:
        return False
    cx, cy = mk[0], mk[1]
    if not (MAP_X0 <= cx <= MAP_X1 and MAP_Y0 <= cy <= MAP_Y1):
        return False
    x = X_A * cx + X_B; y = Y_A * cy + Y_B
    return 0 <= x <= 100.5 and 0 <= y <= 100.5


def ensure_map_open(ch, vis, lp, prior):
    """确保地图打开，返回截图；失败返回 None（战斗中或按键失败）。
    按 M 后轮询最多 ~1.2s，别急着再按一次（连按两次会把刚打开的地图又关掉）。"""
    im = grab(vis)
    for attempt in range(2):
        if map_is_open(im, prior):
            return im
        r = ch.key(K_MAP)
        if not r.get("ok"):
            log("  按 M 失败: %s" % str(r)[:120], lp)
            return None
        t0 = time.time()
        while time.time() - t0 < 1.3:
            time.sleep(0.22)
            im = grab(vis)
            if map_is_open(im, prior):
                return im
        # 地图确实没开（羊皮纸底色没出现）才重按；已出现底色但标记没找到就多等一会儿
        if map_parchment_frac(im) < 0.25:
            continue
        for _ in range(8):
            time.sleep(0.3)
            im = grab(vis)
            if map_is_open(im, prior):
                return im
        return None
    return None


def ensure_map_closed(ch, vis, lp, prior):
    im = grab(vis)
    for _ in range(3):
        if not map_is_open(im, prior):
            return True
        r = ch.key(K_MAP)
        if not r.get("ok"):
            log("  按 M 失败: %s" % str(r)[:120], lp)
        time.sleep(0.7)
        im = grab(vis)
    return not map_is_open(im, prior)


def wait_foreground(hwnd, lp, max_wait=180):
    """确保游戏在前台：不在前台（用户切到别的窗口）就等并尝试切回；NOCA 本身也不会把按键发到别的窗口"""
    t0 = time.time()
    last = 0.0
    said = False
    while noca.foreground()[0] != hwnd:
        if not said:
            log("  游戏窗口不在前台（切到了别的窗口），等待/尝试切回...", lp)
            said = True
        if time.time() - last > 4.0:
            try:
                noca.focus_window(hwnd)
            except Exception:
                pass
            last = time.time()
        if time.time() - t0 > max_wait:
            return False
        time.sleep(0.5)
    if said:
        log("  游戏窗口已回到前台，继续", lp)
    return True


def check_fight(ch, vis, lp):
    """看到红色血条怪：没目标先 Tab 选中（没有则按 C 拉怪）→ 变猎豹 → 连按 1 攻击。
    用户规则：主动打怪先选中怪物，按 C 或 8 拉怪。已有目标（已拉过来/正在打）则直接打。"""
    im = grab(vis)
    if not has_enemy_bar(im):
        return False
    f, s = auto.detect_form(im)
    # 每次开打先 Tab 选一个活着的敌人（旧目标可能已死亡/超距 —— 死尸目标仍显示在目标框里，Tab 会跳过尸体）
    got = False
    for _ in range(2):
        ch.key(K_TAB); time.sleep(0.45)
        if auto.has_target(grab(vis)):
            got = True
            break
    if not got:
        log("  看到红血条但 Tab 选不中（多半在高处/不可达）→ 右转约 115° 绕开", lp)
        ch.drag(105, 0, "right", CENTER[0], CENTER[1], 280)
        time.sleep(0.4)
        return True
    r = ch.key(K_PULL); time.sleep(0.9)
    log("  主动拉怪：Tab 选中 → 按 C 拉怪(%s)（原形态 %s）" % ("成功" if r.get("ok") else str(r)[:80], f), lp)
    if not (f == "cat" and s < 22):
        ch.hotkey(K_FORM_CAT); time.sleep(1.1)
        f2, s2 = auto.detect_form(grab(vis))
        if not (f2 == "cat" and s2 < 22):
            ch.hotkey(K_FORM_CAT); time.sleep(1.0)
    n = 0
    walks = 0
    for rnd in range(7):
        for i in range(3):
            r = ch.key(K_ATTACK); time.sleep(0.75); n += 1
            if not r.get("ok"):
                log("  按 1 失败: %s" % str(r)[:80], lp)
                break
            if not find_enemy_bar(grab(vis)):
                log("  连按 1 x%d 攻击 → 目标血条消失" % n, lp)
                return True
        bar = find_enemy_bar(grab(vis))
        if not bar:
            log("  连按 1 x%d 攻击 → 目标血条消失" % n, lp)
            return True
        # 按了 1 血条还在 = 太远了/没打到 → 把目标转到视野中央，朝它走近一些，再继续攻击
        off = bar[0] - CENTER[0]
        if abs(off) > 120:
            dx = max(-80.0, min(80.0, off * 0.06))
            ch.drag(dx, 0, "right", CENTER[0], CENTER[1], 280)
            time.sleep(0.35)
            bar = find_enemy_bar(grab(vis))
            if not bar:
                continue
        log("  没打到（太远了）→ 朝目标方向走近（血条x=%.0f）" % bar[0], lp)
        r = ch.hold(K_FORWARD, 850); walks += 1
        time.sleep(0.2)
        if not r.get("ok"):
            log("  走近时按 W 失败: %s" % str(r)[:80], lp)
            break
    log("  变猎豹连按 1 x%d 攻击，走近 %d 次" % (n, walks), lp)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tx", type=float); ap.add_argument("ty", type=float)
    ap.add_argument("--stop", type=float, default=1.0, help="距目标多少地图单位内停下")
    ap.add_argument("--max-iters", type=int, default=80)
    ap.add_argument("--step-ms", type=int, default=4000)
    ap.add_argument("--turn-thresh", type=float, default=12.0)
    args = ap.parse_args()

    lp = os.path.join(HERE, "logs", "nav-%s.log" % time.strftime("%Y%m%d-%H%M%S"))
    gw = noca.game_window()
    if not gw: sys.exit("找不到 Wow.exe")
    pid, hwnd, rect, vis = gw
    mn.VIS = vis
    mn.FOREGROUND_HWND = hwnd   # 游戏不在前台时拒绝发任何按键/鼠标（防止误操作浏览器等窗口）
    if noca.foreground()[0] != hwnd:
        noca.focus_window(hwnd)

    ch = mn.Chain(); ch.refresh()
    prior = (821.0, 718.0)   # 2026-12-24 23:57 实测玩家标记（坐标 65,71）
    log("导航开始 -> (%.1f, %.1f)，停止距离 %.1f 单位" % (args.tx, args.ty, args.stop), lp)

    for it in range(args.max_iters):
        if not wait_foreground(hwnd, lp, 180):
            log("游戏窗口长时间不在前台且切不回来，停止导航", lp)
            break
        if not ch.state:
            ch.refresh()
        if not ensure_map_closed(ch, vis, lp, prior):
            log("地图关不掉，刷新状态重试", lp); ch.state = None; time.sleep(0.6); continue
        im0 = grab(vis)
        hp = hp_fraction(im0)
        if hp < 0.42:
            log("血量过低(血条 %.0f%%)，停止导航" % (hp * 100), lp)
            im0.save(os.path.join(HERE, "shots", "nav_lowhp.png"))
            break
        if has_enemy_bar(im0):
            check_fight(ch, vis, lp)
            continue

        # --- 打开地图读位置 ---
        im = ensure_map_open(ch, vis, lp, prior)
        if im is None:
            # 战斗中打不开地图：看看有没有怪，没有就等一下
            log("地图打不开（多半在战斗），检查敌人后重试", lp)
            im0.save(os.path.join(HERE, "shots", "nav_nomap.png"))
            if has_enemy_bar(im0):
                check_fight(ch, vis, lp)
            else:
                time.sleep(1.5)
            continue
        mk = find_marker(im, prior)
        if not mk or mk[2] is None:
            log("地图打开了但找不到玩家标记: %s" % str(mk)[:80], lp)
            im.save(os.path.join(HERE, "shots", "nav_nomarker.png"))
            ensure_map_closed(ch, vis, lp, prior); time.sleep(0.5); continue
        cx, cy, heading, nn, ns = mk
        prior = (cx, cy)
        x = X_A * cx + X_B; y = Y_A * cy + Y_B
        dist = math.hypot(args.tx - x, args.ty - y)
        log("第%02d轮: 坐标(%.1f,%.1f) 朝向 %.0f° 距离 %.1f 单位 HP≈%d%% 形态=%s" % (
            it + 1, x, y, heading, dist, hp * 100, auto.detect_form(im0)[0]), lp)
        if dist <= args.stop:
            log("已到达目标附近（距离 %.2f 单位）" % dist, lp)
            ensure_map_closed(ch, vis, lp, prior)
            break

        wanted = math.degrees(math.atan2(args.tx - x, -(args.ty - y))) % 360
        err = (wanted - heading + 180) % 360 - 180
        ensure_map_closed(ch, vis, lp, prior)
        if abs(err) > args.turn_thresh:
            px = max(-260, min(260, err / TURN_DEG_PER_PX))
            r = ch.drag(px, 0, "right", CENTER[0], CENTER[1], 280)
            log("  朝向 %.0f° -> 方位 %.0f°，误差 %+.0f° → 拖拽 %+.0fpx (%s)" % (
                heading, wanted, err, px, "成功" if r.get("ok") else str(r)[:100]), lp)
            if not r.get("ok"):
                ch.state = None; ch.refresh(); continue
            time.sleep(0.35)
        r = ch.hold(K_FORWARD, args.step_ms)
        if not r.get("ok"):
            log("  按住 W 失败: %s → 刷新状态" % str(r)[:100], lp)
            ch.state = None; ch.refresh(); time.sleep(0.4); continue
        time.sleep(0.25)

    log("导航结束", lp)
    print("LOG:", lp)


if __name__ == "__main__":
    main()
