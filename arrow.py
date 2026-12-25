"""任务导航箭头（Questie 风格 3D 指向箭头）识别。

箭头固定在屏幕中央偏下位置，颜色：目标在前方时绿色 (13,221,0)，侧向/后方时橙色 (225,115,0)。
返回箭头指向相对屏幕“正上方”的偏角（度）：0=正前方，正=偏右，负=偏左，±180=正后方。
"""
import math
from PIL import Image

ARROW_BOX = (600, 580, 690, 648)  # 游戏窗口坐标系下的箭头搜索区域 (x0,y0,x1,y1)


def _is_arrow(r, g, b):
    # 绿色（含受光照影响的亮绿/黄绿）
    if g > 170 and r < 145 and b < 70 and g - r > 55:
        return True
    # 橙色
    if r > 180 and 85 < g < 155 and b < 50 and r - g > 45:
        return True
    # 黄色
    if r > 190 and g > 185 and b < 90 and abs(r - g) < 55:
        return True
    return False


def find_arrow(im, box=ARROW_BOX):
    """返回 dict(angle, color, cx, cy, n) 或 None"""
    x0, y0, x1, y1 = box
    reg = im.crop((x0, y0, x1, y1))
    px = reg.load()
    pts = []
    for y in range(reg.height):
        for x in range(reg.width):
            r, g, b = px[x, y]
            if _is_arrow(r, g, b):
                pts.append((x, y, r, g, b))
    if len(pts) < 60:
        return None
    n = len(pts)
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    # 主方向（协方差主轴）
    sxx = sum((p[0] - mx) ** 2 for p in pts) / n
    syy = sum((p[1] - my) ** 2 for p in pts) / n
    sxy = sum((p[0] - mx) * (p[1] - my) for p in pts) / n
    theta = 0.5 * math.atan2(2 * sxy, sxx - syy)
    ax, ay = math.cos(theta), math.sin(theta)
    # 投影
    proj = [((p[0] - mx) * ax + (p[1] - my) * ay, (p[0] - mx) * (-ay) + (p[1] - my) * ax) for p in pts]
    lo, hi = min(p[0] for p in proj), max(p[0] for p in proj)
    span = hi - lo
    if span < 8:
        return None
    # 箭头头部（三角形）那一端像素更多：比较两端的像素数量
    c_lo = sum(1 for p in proj if p[0] <= lo + 0.35 * span)
    c_hi = sum(1 for p in proj if p[0] >= hi - 0.35 * span)
    if c_hi >= c_lo:
        dx, dy = ax, ay
    else:
        dx, dy = -ax, -ay
    # 指向：屏幕坐标 y 向下，正上方为 (0,-1)
    angle = math.degrees(math.atan2(dx, -dy))  # 右为 +，左为 -
    ng = sum(1 for p in pts if p[3] > 170 and p[2] < 145 and p[4] < 70)
    ny = sum(1 for p in pts if p[2] > 190 and p[3] > 185 and p[4] < 90 and abs(p[2] - p[3]) < 55)
    if ng > n / 2:
        color = "green"
    elif ny > n / 2:
        color = "yellow"
    else:
        color = "orange"
    return {"angle": round(angle, 1), "color": color, "cx": round(x0 + mx, 1), "cy": round(y0 + my, 1), "n": n}


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:]:
        print(p, find_arrow(Image.open(p).convert("RGB")))
