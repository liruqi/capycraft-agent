"""NOCA + 本地 Qwen3-VL 4B 的“截图 → 读屏翻译 → 执行动作”循环。

用法:
  python agent.py look                     截取魔兽窗口，让本地模型读屏并把关键文字翻译成中文（不执行动作）
  python agent.py look --region 120,80,400,500   只截取指定桌面区域 (x,y,w,h) 再读屏翻译
  python agent.py run "目标描述"            规划并执行动作（默认只规划不执行）
  python agent.py run "目标描述" --execute  真正执行动作，最多 --steps 步

参数:
  --steps N       最多步数，默认 5
  --exe NAME      游戏进程名，默认 Wow.exe；--full 用整屏代替游戏窗口
  --no-focus      不自动把游戏窗口切到前台
  --no-grid       不在图上画坐标网格
  --width W       发送给模型的图片宽度，默认 1000
  --ctx N         模型上下文长度，默认 4096
  --model NAME    默认 qwen3-vl:4b-instruct-q4_K_M（可用环境变量 OLLAMA_MODEL 覆盖）
"""
import argparse
import base64
import io
import json
import os
import re
import sys
import time

from PIL import Image, ImageDraw

import cfg
import noca

HERE = os.path.dirname(os.path.abspath(__file__))
OLLAMA = cfg.get("paths.ollama_host", "http://127.0.0.1:11434").rstrip("/")
MODEL = cfg.get("paths.ollama_model", "qwen3-vl:4b-instruct-q4_K_M")
LOGS = os.path.join(HERE, "logs")
os.makedirs(LOGS, exist_ok=True)

BLOCKED_KEYS = {"f4", "alt+f4", "ctrl+alt+del", "win", "lwin", "rwin", "power", "sleep"}
ALLOWED_ACTIONS = {"key", "hotkey", "click", "move", "type", "wait", "done"}


def log(msg, path=None):
    line = time.strftime("%H:%M:%S ") + msg
    print(line, flush=True)
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")


# ---------------- 图片处理 ----------------

def prep_image(im, width=1000, grid=False, origin=(0, 0)):
    """缩放并（可选）画坐标网格。返回 (jpeg_bytes, (w, h))。
    origin 为裁剪区域左上角的桌面坐标；网格刻度标注的是桌面坐标。"""
    w0, h0 = im.size
    w = min(width, w0)
    h = round(h0 * w / w0)
    small = im.resize((w, h), Image.LANCZOS)
    if grid:
        scale = w / w0
        ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        dr = ImageDraw.Draw(ov)
        ox, oy = origin
        gx = 100
        # 垂直网格线（桌面 x 坐标）
        first = (ox // gx + 1) * gx
        x = first
        while x < ox + w0:
            px = int((x - ox) * scale)
            dr.line([(px, 0), (px, h)], fill=(0, 255, 255, 90), width=1)
            dr.text((px + 2, 2), str(x), fill=(255, 255, 0, 230))
            x += gx
        first = (oy // gx + 1) * gx
        y = first
        while y < oy + h0:
            py = int((y - oy) * scale)
            dr.line([(0, py), (w, py)], fill=(0, 255, 255, 90), width=1)
            dr.text((2, py + 2), str(y), fill=(255, 255, 0, 230))
            y += gx
        small = Image.alpha_composite(small.convert("RGBA"), ov).convert("RGB")
    buf = io.BytesIO()
    small.save(buf, "JPEG", quality=85)
    return buf.getvalue(), (w, h)


# ---------------- 模型调用 ----------------

def ask_model(jpeg_bytes, prompt, ctx=4096, num_predict=400, timeout=600):
    import urllib.error
    import urllib.request
    b64 = base64.b64encode(jpeg_bytes).decode("ascii")
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt, "images": [b64]}],
        "stream": False,
        "options": {"temperature": 0, "num_ctx": ctx, "num_predict": num_predict,
                    "repeat_penalty": 1.15, "repeat_last_n": 128, "presence_penalty": 0.6, "top_k": 20},
    }
    req = urllib.request.Request(OLLAMA + "/api/chat", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    t = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read().decode("utf-8"))
    return d["message"]["content"], {
        "wall": round(time.time() - t, 1),
        "prompt_tokens": d.get("prompt_eval_count"),
        "gen_tokens": d.get("eval_count"),
    }


def parse_json(text):
    """从模型输出里尽量抠出 JSON 对象"""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.S)
    try:
        return json.loads(t)
    except Exception:
        pass
    start = t.find("{")
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(t)):
        if t[i] == "{":
            depth += 1
        elif t[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(t[start:i + 1])
                except Exception:
                    return None
    return None


# ---------------- 提示词 ----------------

LOOK_PROMPT = """这是《魔兽世界》游戏截图（宽 {w} 高 {h}，桌面坐标）。请用简体中文回答，只输出一个 JSON 对象，不要 markdown、不要解释：
{{"screen":"当前画面在做什么(30字内)","text_zh":"画面中最主要、最显眼的文字的中文翻译或要点（优先任务名、任务描述、NPC对话、弹窗、屏幕中央的提示；忽略左侧任务列表和团队框架里的重复小字），用分号分隔，最多120字，不要重复同一段文字","important":"如果画面中有需要点击或交互的目标，写出它在图中的桌面坐标 x,y（没有就写空字符串）"}}"""

RUN_PROMPT = """你是《魔兽世界》游戏助手。你只能通过截图观察游戏窗口，并输出下一步的一个操作。
总目标：{goal}
已执行的步骤：
{history}
现在是第 {step}/{max_steps} 步。截图是游戏窗口画面（宽 {w} 高 {h}，图中带刻度的网格线标出了桌面坐标：竖线是 x，横线是 y，点击坐标必须使用这套桌面坐标）。
请只输出一个 JSON 对象，不要 markdown、不要解释：
{{"screen":"当前画面情况(30字内)","text_zh":"画面中关键文字的中文翻译或要点(80字内)","action":{{动作}},"reason":"为什么做这个动作(20字内)"}}
动作只能是以下之一：
{{"type":"key","key":"m"}}  按下单个按键，可用：m, enter, escape, space, tab, 1, 2, b, c, l, p
{{"type":"hotkey","keys":["ctrl","v"]}}  组合键
{{"type":"click","x":123,"y":456}}  鼠标左键点击桌面坐标
{{"type":"type","text":"hello"}}  输入英文/数字文本
{{"type":"wait","ms":1500}}  等待画面变化
{{"type":"done"}}  总目标已完成（最后的总结写在 screen 里）
注意：先对照“总目标”和“已执行的步骤”，已经完成的环节不要重复做，直接做目标里的下一步；如果上一步按过某个键但画面没有按预期变化，换一个动作（比如 escape 或 wait）。不要输出与上一步完全相同的动作+理由；不确定时先 wait 或按 escape 关闭弹窗。"""


# ---------------- 核心流程 ----------------

def capture(args, name, region=None):
    """截图并返回 (state_id, Image, origin, crop_rect, note)"""
    gw = noca.game_window(args.exe) if not args.full else None
    if gw:
        pid, hwnd, rect, vis = gw
        if not args.no_focus and noca.foreground()[0] != hwnd:
            ok = noca.focus_window(hwnd)
            time.sleep(0.3)
            note = "已把游戏窗口切到前台" if ok else "游戏窗口未能在前台（可能被系统拦截）"
        else:
            note = "游戏窗口在前台"
        crop = region or vis
    else:
        note = "未找到 %s 窗口，使用整屏" % args.exe
        crop = region or (0, 0) + noca.screen_size()
    sid, im, png = noca.screenshot(name, crop=crop)
    return sid, im, (crop[0], crop[1]), crop, note


def cmd_look(args):
    region = tuple(int(v) for v in args.region.split(",")) if args.region else None
    sid, im, origin, crop, note = capture(args, "look", region)
    jpeg, (w, h) = prep_image(im, args.width, grid=args.grid, origin=origin)
    open(os.path.join(noca.SHOTS, "look_sent.jpg"), "wb").write(jpeg)
    log("截图区域(桌面坐标) x=%d y=%d w=%d h=%d，%s" % (crop[0], crop[1], crop[2], crop[3], note))
    content, st = ask_model(jpeg, LOOK_PROMPT.format(w=w, h=h), ctx=args.ctx, num_predict=220)
    log("模型耗时 %ss，prompt=%s tok，生成=%s tok" % (st["wall"], st["prompt_tokens"], st["gen_tokens"]))
    obj = parse_json(content)
    if obj:
        print("\n【画面】", obj.get("screen", ""))
        print("【翻译/要点】", obj.get("text_zh", ""))
        if obj.get("important"):
            print("【可交互目标坐标】", obj.get("important"))
    else:
        print("\n模型原始输出:\n" + content)
    return obj


def validate_action(act, crop):
    """校验并规范化动作；非法返回 (None, 原因)"""
    if not isinstance(act, dict):
        return None, "action 不是对象"
    t = str(act.get("type", "")).lower()
    if t not in ALLOWED_ACTIONS:
        return None, "不支持的动作类型: %s" % t
    if t == "key":
        k = str(act.get("key", "")).strip().lower()
        if not k or k in BLOCKED_KEYS:
            return None, "按键被禁止或为空: %r" % k
        return {"type": "key", "key": k}, ""
    if t == "hotkey":
        keys = [str(k).strip().lower() for k in (act.get("keys") or []) if str(k).strip()]
        if not keys or any(k in BLOCKED_KEYS for k in keys):
            return None, "组合键被禁止或为空: %r" % keys
        return {"type": "hotkey", "keys": keys}, ""
    if t in ("click", "move"):
        try:
            x, y = float(act.get("x")), float(act.get("y"))
        except Exception:
            return None, "坐标无效"
        cx, cy, cw, ch = crop
        if not (cx <= x <= cx + cw and cy <= y <= cy + ch):
            return None, "坐标 (%s,%s) 超出截图区域 (%s,%s,%s,%s)" % (x, y, cx, cy, cw, ch)
        a = {"type": t, "x": int(round(x)), "y": int(round(y))}
        if t == "click":
            a["button"] = act.get("button", "left")
            a["count"] = int(act.get("count", 1) or 1)
        return a, ""
    if t == "type":
        text = str(act.get("text", ""))
        if not text:
            return None, "text 为空"
        return {"type": "type", "text": text}, ""
    if t == "wait":
        try:
            ms = int(act.get("ms", 1000))
        except Exception:
            ms = 1000
        return {"type": "wait", "ms": max(100, min(ms, 15000))}, ""
    return {"type": "done"}, ""


def execute_action(sid, act):
    t = act["type"]
    if t == "key":
        r = noca.act_key(sid, act["key"], act.get("presses", 1))
    elif t == "hotkey":
        r = noca.act_hotkey(sid, act["keys"])
    elif t == "click":
        r = noca.act_click(sid, act["x"], act["y"], act.get("button", "left"), act.get("count", 1))
    elif t == "move":
        r = noca.act_move(sid, act["x"], act["y"])
    elif t == "type":
        r = noca.act_type(sid, act["text"], 30)
    else:
        return {"ok": True, "skipped": True}
    return r


def fmt_action(a):
    t = a.get("type")
    if t == "key":
        return "按 %s" % a["key"]
    if t == "hotkey":
        return "组合键 %s" % "+".join(a["keys"])
    if t == "click":
        return "点击 (%d,%d)" % (a["x"], a["y"])
    if t == "move":
        return "移动鼠标到 (%d,%d)" % (a["x"], a["y"])
    if t == "type":
        return "输入 %r" % a["text"]
    if t == "wait":
        return "等待 %dms" % a["ms"]
    return str(a)


def cmd_run(args):
    log_path = os.path.join(LOGS, "agent-%s.log" % time.strftime("%Y%m%d-%H%M%S"))
    log("目标: %s | 执行=%s | 最多 %d 步" % (args.goal, "是" if args.execute else "否(仅规划)", args.steps), log_path)
    history = []
    last = None
    for step in range(1, args.steps + 1):
        name = "step%02d" % step
        sid, im, origin, crop, note = capture(args, name)
        jpeg, (w, h) = prep_image(im, args.width, grid=args.grid, origin=origin)
        open(os.path.join(noca.SHOTS, name + "_sent.jpg"), "wb").write(jpeg)
        hist_txt = "\n".join(history[-6:]) if history else "（无）"
        prompt = RUN_PROMPT.format(goal=args.goal, history=hist_txt, step=step, max_steps=args.steps, w=w, h=h)
        try:
            content, st = ask_model(jpeg, prompt, ctx=args.ctx, num_predict=350)
        except Exception as e:
            log("第 %d 步模型调用失败: %s" % (step, e), log_path)
            break
        obj = parse_json(content) or {}
        act_raw = obj.get("action", {})
        act, err = validate_action(act_raw, crop)
        log("第%d步 [%s] 截图 %dx%d | 模型 %.1fs (%s tok→%s tok)" % (
            step, note, crop[2], crop[3], st["wall"], st["prompt_tokens"], st["gen_tokens"]), log_path)
        log("  画面: %s" % obj.get("screen", "?"), log_path)
        log("  翻译: %s" % obj.get("text_zh", "?"), log_path)
        if err:
            log("  动作非法: %s | 原始: %s" % (err, json.dumps(act_raw, ensure_ascii=False)[:200]), log_path)
            log("  原始输出: %s" % content[:300].replace("\n", " "), log_path)
            history.append("%d. 画面:%s → 动作非法(%s)" % (step, obj.get("screen", "?"), err))
            continue
        log("  动作: %s | 理由: %s" % (fmt_action(act), obj.get("reason", "")), log_path)
        if act["type"] == "done":
            log("  模型判断目标已完成。", log_path)
            break
        if not args.execute:
            history.append("%d. 画面:%s → 计划:%s" % (step, obj.get("screen", "?"), fmt_action(act)))
            continue
        act_key_str = json.dumps(act, sort_keys=True)
        screen_txt = str(obj.get("screen", ""))
        if last and last[0] == act_key_str and last[1] == screen_txt:
            log("  画面与动作都和上一步相同，视为卡住，停止。", log_path)
            break
        last = (act_key_str, screen_txt)
        if act["type"] == "wait":
            time.sleep(act["ms"] / 1000.0)
            res = {"ok": True}
        else:
            res = execute_action(sid, act)
        ok = bool(res.get("ok", res.get("success", True)))
        log("  执行结果: %s" % ("成功" if ok else "失败 " + json.dumps(res, ensure_ascii=False)[:200]), log_path)
        history.append("%d. 画面:%s → 执行:%s → %s" % (step, obj.get("screen", "?"), fmt_action(act), "成功" if ok else "失败"))
        time.sleep(1.2)
    log("结束。日志: %s" % log_path, log_path)


def main():
    ap = argparse.ArgumentParser(description="NOCA + 本地 Qwen3-VL 4B：截图读屏翻译与执行动作")
    sub = ap.add_subparsers(dest="cmd")
    p_look = sub.add_parser("look", help="读屏并翻译当前画面")
    p_run = sub.add_parser("run", help="按目标规划并执行动作")
    p_run.add_argument("goal")
    p_run.add_argument("--execute", action="store_true", help="真正执行动作（默认只规划）")
    p_run.add_argument("--steps", type=int, default=5)
    for p in (p_look, p_run):
        p.add_argument("--exe", default="Wow.exe")
        p.add_argument("--full", action="store_true")
        p.add_argument("--no-focus", action="store_true")
        p.add_argument("--no-grid", dest="grid", action="store_false")
        p.add_argument("--width", type=int, default=1000)
        p.add_argument("--ctx", type=int, default=4096)
        p.add_argument("--region", default=None, help="x,y,w,h 桌面坐标区域")
    args = ap.parse_args()
    if args.cmd == "look":
        cmd_look(args)
    elif args.cmd == "run":
        cmd_run(args)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
