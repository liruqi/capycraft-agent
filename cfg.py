"""统一配置：config.json + 环境变量 + 游戏按键绑定（WTF/Account/*/bindings-cache.wtf）。

读取优先级
  路径/模型等：环境变量 > config.json > 内置默认值
  按键（角色→键）：config.json 的 keys 显式值 > 游戏 bindings 里的实际绑定 > 内置默认值

用法
    import cfg
    cfg.get("paths.wow_dir")       # 游戏目录
    cfg.key("forward")             # -> "w"（前进键）
    cfg.hotkey("form_cat")         # -> ["control", "f3"]（hotkey 接口用）
    python -W ignore cfg.py        # 打印当前生效配置 + 每个按键的实际来源（排查环境用）

按键角色（role）与游戏内绑定动作的对应关系见 ROLE_ACTIONS。
"""
import copy
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

DEFAULTS = {
    "paths": {
        "noca_dir": r"D:\Programs\noca-controllers-windows-v0.0.1",
        "wow_dir": r"D:\Games\TurtleWoW",
        "ollama_host": "http://127.0.0.1:11434",
        "ollama_model": "qwen3-vl:4b-instruct-q4_K_M",
        "whisper_dir": "models/faster-whisper-small",
        "whisper_cuda_dirs": [
            "D:/Programs/Ollama/lib/ollama/cuda_v12",
            "D:/Programs/Ollama/lib/ollama",
        ],
        "whisper_device": "auto",
    },
    "game": {
        "process": "Wow.exe",
    },
    "bindings": {
        "enabled": True,     # 从游戏 bindings-cache.wtf 读取实际按键
        "account": "",       # 指定账号目录；留空 = 自动取最近修改的 bindings-cache.wtf
        "file": "",          # 直接指定 bindings-cache.wtf 路径（相对本目录或绝对路径）
    },
    "keys": {
        # 留空 = 自动（游戏绑定优先，读不到用内置默认）；填了 = 强制用这里的键
        "forward": "",
        "backward": "",
        "turn_left": "",
        "turn_right": "",
        "autorun": "",
        "jump": "",
        "target_nearest": "",
        "target_self": "",
        "map": "",
        "attack": "",
        "heal1": "",
        "heal2": "",
        "pull": "",
        "form_bear": "",
        "form_cat": "",
        "form_travel": "",
    },
}

# role -> (WoW 绑定动作名, 内置默认键)
ROLE_ACTIONS = {
    "forward": ("MOVEFORWARD", "w"),
    "backward": ("MOVEBACKWARD", "s"),
    "turn_left": ("TURNLEFT", "a"),
    "turn_right": ("TURNRIGHT", "d"),
    "autorun": ("TOGGLEAUTORUN", "numlock"),
    "jump": ("JUMP", "space"),
    "target_nearest": ("TARGETNEARESTENEMY", "tab"),
    "target_self": ("TARGETSELF", "f1"),
    "map": ("TOGGLEWORLDMAP", "m"),
    "attack": ("ACTIONBUTTON1", "1"),
    "heal1": ("ACTIONBUTTON2", "2"),
    "heal2": ("ACTIONBUTTON3", "3"),
    "pull": ("ACTIONBUTTON8", "c"),
    "form_bear": ("SHAPESHIFTBUTTON1", "ctrl+f1"),
    "form_cat": ("SHAPESHIFTBUTTON3", "ctrl+f3"),
    "form_travel": ("SHAPESHIFTBUTTON4", "ctrl+f4"),
}

# 环境变量 → config.json 里的路径（兼容旧用法）
ENV_PATHS = {
    "NOCA_DIR": "paths.noca_dir",
    "WOW_DIR": "paths.wow_dir",
    "OLLAMA_HOST": "paths.ollama_host",
    "OLLAMA_MODEL": "paths.ollama_model",
    "WHISPER_DIR": "paths.whisper_dir",
    "WHISPER_DEVICE": "paths.whisper_device",
}

_REL_DIRS = ("paths.noca_dir", "paths.wow_dir", "paths.whisper_dir")

_MOD_NAMES = {"CTRL": "control", "SHIFT": "shift", "ALT": "alt"}
_NAMED_KEYS = {
    "SPACE": "space",
    "TAB": "tab",
    "ESCAPE": "escape",
    "NUMLOCK": "numlock",
    "ENTER": "enter",
    "BACKSPACE": "backspace",
    "UP": "up",
    "DOWN": "down",
    "LEFT": "left",
    "RIGHT": "right",
    "DELETE": "delete",
    "INSERT": "insert",
    "HOME": "home",
    "END": "end",
    "PAGEUP": "pageup",
    "PAGEDOWN": "pagedown",
    "PRINTSCREEN": "printscreen",
    # 小键盘数字/运算键在 NOCA 里命名不一致，不做映射（用到时在 config.json 的 keys 手动写）
}


# ---------------- 配置加载 ----------------

def config_path():
    """config.json 路径；可用环境变量 NOCA_AGENT_CONFIG 覆盖。"""
    return os.environ.get("NOCA_AGENT_CONFIG") or os.path.join(HERE, "config.json")


def _merge(dst, src):
    for k, v in (src or {}).items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _merge(dst[k], v)
        else:
            dst[k] = v


_cache = None


def load(reload=False):
    """返回合并后的配置 dict（带缓存）。"""
    global _cache
    if _cache is not None and not reload:
        return _cache
    c = copy.deepcopy(DEFAULTS)
    p = config_path()
    if os.path.isfile(p):
        try:
            with open(p, encoding="utf-8") as f:
                _merge(c, json.load(f))
        except Exception as e:
            print("[cfg] 读取 %s 失败: %s（改用默认值/环境变量）" % (p, e), file=sys.stderr)
    for env, dotted in ENV_PATHS.items():
        v = os.environ.get(env)
        if v:
            d, k = dotted.split(".")
            c[d][k] = v
    env_dirs = os.environ.get("WHISPER_CUDA_DIRS")
    if env_dirs:
        c["paths"]["whisper_cuda_dirs"] = [x.strip() for x in re.split(r"[;\n]+", env_dirs) if x.strip()]
    for dotted in _REL_DIRS:
        d, k = dotted.split(".")
        v = c[d].get(k) or DEFAULTS[d][k]
        if not os.path.isabs(v):
            v = os.path.join(HERE, v)
        c[d][k] = v
    _cache = c
    return c


def get(dotted, default=None):
    """读取配置项，如 cfg.get("paths.wow_dir")、cfg.get("game.process", "Wow.exe")。"""
    cur = load()
    for part in dotted.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return default if cur is None else cur


# ---------------- 游戏按键绑定 ----------------

def _wow_key_to_noca(token):
    """WoW bindings-cache 的键名 → NOCA 键名（"W"→"w"、"CTRL-F3"→"control+f3"）；不认识的返回 None。"""
    if not token:
        return None
    parts = token.strip().upper().split("-")
    mods = []
    for m in parts[:-1]:
        mm = _MOD_NAMES.get(m)
        if not mm:
            return None
        mods.append(mm)
    base = parts[-1]
    if re.fullmatch(r"[A-Z0-9]", base):
        k = base.lower()
    elif re.fullmatch(r"F(?:[1-9]|1[0-2])", base):
        k = base.lower()
    elif base in _NAMED_KEYS:
        k = _NAMED_KEYS[base]
    else:
        return None
    return "+".join(mods + [k])


def _norm_key(spec):
    """把用户写的键（"D" / "Ctrl+F3" / "A"）规范成小写 NOCA 形式（"d" / "control+f3"）。"""
    if not spec:
        return ""
    alias = {"ctrl": "control", "ctl": "control", "option": "alt"}
    parts = [alias.get(p.strip().lower(), p.strip().lower()) for p in str(spec).split("+") if p.strip()]
    return "+".join(parts)


def bindings_path():
    """找到实际生效的 bindings-cache.wtf；找不到返回 None。"""
    b = load().get("bindings") or {}
    f = (b.get("file") or "").strip()
    if f:
        p = f if os.path.isabs(f) else os.path.join(HERE, f)
        return p if os.path.isfile(p) else None
    wow = load()["paths"]["wow_dir"]
    acc = (b.get("account") or "").strip()
    if acc:
        p = os.path.join(wow, "WTF", "Account", acc, "bindings-cache.wtf")
        return p if os.path.isfile(p) else None
    cands = glob.glob(os.path.join(wow, "WTF", "Account", "*", "bindings-cache.wtf"))
    if not cands:
        return None
    return max(cands, key=os.path.getmtime)


def parse_bindings(path):
    """解析 bindings-cache.wtf（`bind <KEY> <ACTION>`）→ {ACTION: [noca 键, ...]}。
    同一动作可以绑多个键（如 W 和 ↑ 都是 MOVEFORWARD），全部保留，取值时再挑。"""
    out = {}
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                m = re.match(r"\s*bind\s+(\S+)\s+(\S+)", line)
                if not m:
                    continue
                k = _wow_key_to_noca(m.group(1))
                if k:
                    lst = out.setdefault(m.group(2).upper(), [])
                    if k not in lst:
                        lst.append(k)
    except Exception:
        pass
    return out


def _pick_key(cands, default):
    """一个动作绑了多个键时挑一个：优先内置默认键，其次单字母/数字，再其次其它。"""
    if default in cands:
        return default
    def rank(k):
        base = k.split("+")[-1]
        if re.fullmatch(r"[a-z0-9]", base):
            return (0 if "+" not in k else 2, len(k))
        return (1, len(k))
    return sorted(cands, key=rank)[0]


_bind_cache = {"sig": None, "map": {}}


def game_bindings():
    """当前账号在游戏里保存的按键绑定 {动作名: noca 键}（带 mtime 缓存）。"""
    if not (load().get("bindings") or {}).get("enabled", True):
        return {}
    p = bindings_path()
    if not p:
        return {}
    try:
        st = os.stat(p)
        sig = (p, st.st_mtime_ns, st.st_size)
        if _bind_cache["sig"] != sig:
            _bind_cache["map"] = parse_bindings(p)
            _bind_cache["sig"] = sig
    except Exception:
        return {}
    return _bind_cache["map"]


def key(role, with_source=False):
    """按键角色 → NOCA 键名。with_source=True 时返回 (键, "config"|"game"|"default")。"""
    if role not in ROLE_ACTIONS:
        raise KeyError("未知按键角色: %s（可选: %s）" % (role, ", ".join(ROLE_ACTIONS)))
    action, default = ROLE_ACTIONS[role]
    explicit = _norm_key((load().get("keys") or {}).get(role) or "")
    if explicit:
        val, src = explicit, "config"
    else:
        cands = game_bindings().get(action)
        if cands:
            val, src = _pick_key(cands, default), "game"
        else:
            val, src = default, "default"
    return (val, src) if with_source else val


def hotkey(role):
    """按键角色 → hotkey 接口用的按键列表（如 ["control", "f3"]）。"""
    return key(role).split("+")


# ---------------- CLI 诊断 ----------------

_SRC_LABEL = {"config": "config.json", "game": "游戏绑定", "default": "内置默认"}


def describe():
    c = load()
    p = config_path()
    lines = ["配置文件: %s %s" % (p, "(已加载)" if os.path.isfile(p) else "(不存在，使用内置默认值)")]
    lines.append("")
    lines.append("[paths]")
    for k, v in c["paths"].items():
        lines.append("  %-18s %s" % (k, v))
    lines.append("")
    lines.append("[bindings]")
    bp = bindings_path()
    lines.append("  文件: %s" % (bp or "（未找到 WTF/Account/*/bindings-cache.wtf；改用 config/默认）"))
    lines.append("")
    lines.append("[keys]  角色 → 生效键（来源）")
    for role in ROLE_ACTIONS:
        val, src = key(role, with_source=True)
        lines.append("  %-15s %-14s %s" % (role, val, _SRC_LABEL.get(src, src)))
    return "\n".join(lines)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(describe())
