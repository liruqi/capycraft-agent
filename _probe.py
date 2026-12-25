import base64, io, json, os, sys, time, urllib.request
from PIL import Image

src = r"C:\Users\user\WorkBuddy\2026-12-22-19-41-46\.tmp-noca\now.png"
im = Image.open(src).convert("RGB")
crop = im.crop((0, 0, 1033, 836))
w = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
h = round(crop.height * w / crop.width)
small = crop.resize((w, h), Image.LANCZOS)
buf = io.BytesIO(); small.save(buf, "JPEG", quality=85)
b64 = base64.b64encode(buf.getvalue()).decode()
print("img", small.size, len(buf.getvalue()) // 1024, "KB")

prompt = """这是《魔兽世界》游戏窗口截图。请用简体中文回答，只输出一个 JSON 对象，不要 markdown：
{"screen":"当前画面在做什么(20字内)","text_zh":"画面中关键英文/任务文字的中文翻译或要点(60字内)","action":{"type":"key","key":"m"}}
可用动作：key(按键,如 m/enter/escape)、hotkey(组合键,如 ctrl+v)、click(x,y)、type(文本)、wait(毫秒)、done。
若任务已完成输出 {"type":"done"}。"""

t = time.time()
payload = {
    "model": os.environ.get("OLLAMA_MODEL", "qwen3-vl:4b-instruct-q4_K_M"),
    "messages": [{"role": "user", "content": prompt, "images": [b64]}],
    "stream": False,
    "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 300},
}
req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=600) as r:
        d = json.loads(r.read().decode())
except urllib.error.HTTPError as e:
    print("HTTP", e.code, e.read().decode("utf-8", "replace")[:600]); sys.exit(1)
print("wall %.1fs" % (time.time() - t))
print("prompt_tokens", d.get("prompt_eval_count"), "gen_tokens", d.get("eval_count"), "total_ms", round(d.get("total_duration", 0) / 1e6))
print("content:", d["message"]["content"])
