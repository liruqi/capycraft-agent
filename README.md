# noca-agent

> 用 **NOCA computer controller** + 本地视觉大模型 **Qwen3-VL 4B**（Ollama）驱动的《魔兽世界》（Turtle WoW）自动化助手：自动打怪农场、按地图坐标寻路交任务、**语音 / 自然语言下指令**。

面向 Windows 的单机实验项目：所有「看画面」的判断都由本地截图 + 视觉模型 / 像素规则完成，动作通过 NOCA 的 HTTP 接口发送（键鼠注入），不读内存、不注入游戏进程。

---

## 功能特性

- 🤖 **自动农场（`farm.py`）**：按任务或怪物名自动拉怪、输出、拾取、换点、脱战回血
  - 目标校验：读取目标框名字，只打指定任务怪（名字板 OCR，错字/多字容错）
  - 战斗姿态：名字板偏离屏幕中心自动转身，怪在身后会转圈/后退找回来
  - 精英识别：经 ShaguPlates 姓名板的 `+ / R+ / R` 识别精英，add 到精英直接跑
  - 智能撤退：血量过低或「打不过」（自身掉血速率 ≥ 目标掉血速率）自动逃跑
  - 脱战回血：HP < 90% 时变人形 → 选自己 → 按 `2`、`3` 回血 → 变回猎豹
- 🧭 **寻路交任务（`questrun.py`）**：查 pfQuest 数据库得到交任务 NPC 坐标 → 开世界地图找黄色 `?` 标记 → 底栏悬停 OCR 读玩家坐标 → **NumLock 自动奔跑 + A/D 纠偏**逐轮修正航向
- 🎙️ **语音 / 自然语言控制**
  - 全局热键 **Alt+C** → 弹出原生输入框，同时监听麦克风做中/英文 STT，识别文字实时填入编辑框，可手动修改，`Enter` 执行
  - 全局热键 **Alt+Z** → 暂停 / 恢复任何正在运行的自动任务（暂停时不消耗 `max_seconds`）
- 🗣️ **指令解析（`nlcmd.py`）**：`找npc交任务：[杀戮的理由]`、`找npc：名字`、`打怪：A, B`、`去 77,58`、`回血`、`停`…… 任务名支持同音字、错别字、繁体容错
- 👁️ **纯像素的视觉规则**：红/蓝/黄资源条、目标框纯红血条、ShaguPlates 粉红姓名板、羊皮纸地图判定…… 模型只用来做 OCR，识别结果还要过像素门槛与格式校验，避免小模型「瞎编」
- 🔊 **音频监听（`audio.py`）**：WASAPI 回环采集游戏声音，自适应底噪事件检测（早期用于「声音密集 / 掉血 → 被偷袭」判定）

---

## 工作流程

```mermaid
flowchart LR
    subgraph 输入
        A[Alt+C 语音/文字] --> B[nlcmd 自然语言解析]
        C[命令行参数] --> B
    end
    B --> D{计划类型}
    D -->|turnin / findnpc / goto| E[questrun 地图寻路]
    D -->|farm| F[farm 战斗循环]
    E --> G[pfdb 读 pfQuest 数据]
    G --> H[NPC / 刷新点坐标]
    F --> I[NOCA HTTP API 键鼠动作]
    E --> I
    I --> J[游戏画面]
    J --> K[截图 + 像素规则 + qwen3-vl OCR]
    K --> F
    K --> E
    L[Alt+Z pausectl] -. 暂停/恢复 .-> E
    L -. 暂停/恢复 .-> F
```

**单轮打怪的逻辑**（`farm.py` 主循环）：

1. 截图 → 解析自身 HP（玩家头像框）、目标框状态、屏幕上的所有姓名板
2. 有活目标 → 按名字校验（战斗中/被攻击时跳过）→ 名字板居中 → 按 `C` 拉怪 → 批量按 `1` 输出
3. 没伤害 → `reengage`（转身 / 靠近 / 转圈找怪）
4. 目标死亡 → 多点位右键拾取 → 查任务是否还差 → 继续找 / 换刷新点 / 逃跑
5. 脱战且 HP < 90% → 人形 + `2`、`3` 回血 → 变回猎豹

---

## 环境要求

| 组件 | 说明 |
|---|---|
| 系统 | Windows 10 / 11 (x64)（大量依赖 Win32 API：全局热键、窗口前台、截图） |
| Python | 3.11+（实测 3.13） |
| NOCA controllers `v0.0.1` | 需运行 `computer_controller`（HTTPS `localhost:8000`，自签证书 + Bearer token） |
| Ollama | 本地运行，模型 `qwen3-vl:4b-instruct-q4_K_M`（可用环境变量覆盖） |
| 游戏 | Turtle WoW 客户端（进程 `Wow.exe`），**客户区 1234×1023**（本仓库所有坐标常量基于此标定） |
| 插件 | `pfQuest` / `pfQuest-turtle`（读取任务与刷新点数据）；`ShaguPlates`（姓名板精英后缀） |
| 麦克风 | 语音指令功能需要（缺省时仍可手动打字） |

---

## 安装

```powershell
git clone <your-repo-url> noca-agent
cd noca-agent
pip install -r requirements.txt
```

### 1. 启动 NOCA controller

```bat
cd /d D:\Programs\noca-controllers-windows-v0.0.1
start-noca.bat
```

需要 `credentials\service-auth-token` 与 `credentials\server-cert.pem`（由 NOCA 安装时生成）。
目录不同时用环境变量 `NOCA_DIR` 指过去即可（详见下方「配置」）。

### 2. 启动 Ollama

```bat
cd /d D:\Programs\Ollama
set OLLAMA_DEBUG=1
ollama.exe serve
```

确认模型已就绪：`curl http://127.0.0.1:11434/api/tags`。

### 3. 下载语音识别模型

```powershell
python -c "from huggingface_hub import snapshot_download; snapshot_download('Systran/faster-whisper-small', local_dir='models/faster-whisper-small')"
```

- 模型约 483 MB，已加入 `.gitignore`，不入库。
- 访问 HuggingFace 不便时：`$env:HF_ENDPOINT='https://hf-mirror.com'` 再执行上面的命令。
- 若启动报 `preprocessor_config.json` 相关错误，把该文件内容改为：

```json
{"chunk_length": 30, "feature_extractor_type": "WhisperFeatureExtractor", "feature_size": 80, "hop_length": 160, "n_fft": 400, "nb_max_frames": 3000, "padding_side": "right", "padding_value": 0.0, "return_attention_mask": false, "sampling_rate": 16000}
```

---

## 配置

所有路径/地址都可用环境变量覆盖，默认值即开发机布局：

| 环境变量 | 默认值 | 作用 |
|---|---|---|
| `NOCA_DIR` | `D:\Programs\noca-controllers-windows-v0.0.1` | NOCA 安装目录（从中找 `credentials/`） |
| `NOCA_CRED_DIR` | `<NOCA_DIR>\credentials` | 单独指定凭据目录 |
| `NOCA_TOKEN` / `NOCA_TOKEN_FILE` | 读 `credentials/service-auth-token` | Bearer token |
| `NOCA_CA` | `credentials/server-cert.pem` | 自签证书路径（缺失时降级为跳过校验） |
| `NOCA_BASE` | `https://localhost:8000` | controller 地址 |
| `WOW_DIR` | `D:\Games\TurtleWoW` | 游戏目录，`pfdb.py` 从 `Interface/AddOns` 读 pfQuest 数据 |
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | Ollama 服务地址 |
| `OLLAMA_MODEL` | `qwen3-vl:4b-instruct-q4_K_M` | 视觉 / OCR 模型 |
| `WHISPER_DIR` | `models/faster-whisper-small` | faster-whisper 模型目录 |
| `WHISPER_DEVICE` | `auto` | 设 `cpu` 强制 CPU（慢很多）；默认优先 CUDA |
| `WHISPER_CUDA_DIRS` | `D:/Programs/Ollama/lib/ollama/cuda_v12;D:/Programs/Ollama/lib/ollama` | 借用的 CUDA/cuDNN DLL 目录（json 分号分隔） |

`farm.json` 示例（`farm.py --config farm.json`）：

```json
{
  "quest_id": 6042,
  "mobs": ["毒性瘟疫蝙蝠", "巨型瘟疫蝙蝠"],
  "max_seconds": 1800,
  "walk_ms": 3500,
  "travel_walk_ms": 8000,
  "no_verify": false
}
```

---

## 快速上手

### 自动打怪

```bat
:: 按任务 id（从 pfQuest 数据解析目标怪 + 刷新点）
python -W ignore farm.py --quest-id 6042 --max-seconds 1800

:: 直接指定怪名（可多次或逗号分隔）
python -W ignore farm.py --mob 毒性瘟疫蝙蝠 --mob 巨型瘟疫蝙蝠

:: 配置文件
python -W ignore farm.py --config farm.json

:: 不指定目标：随机找附近敌对目标
python -W ignore farm.py --max-seconds 1200
```

常用参数：

| 参数 | 说明 |
|---|---|
| `--quest-id ID` | 按任务查目标怪与刷新坐标（`pfdb.py` 读 pfQuest Lua 数据） |
| `--mob 名字` | 目标怪名字或 id，可重复 / 逗号分隔 |
| `--config FILE` | JSON 配置（优先级低于命令行） |
| `--max-seconds N` | 最多运行时长（暂停时间不计入） |
| `--no-name-check` | 关闭目标名 OCR 校验（默认只打配置的任务怪） |
| `--no-verify` | 拾取不做聊天框 OCR 确认（已开自动拾取时更快） |
| `--no-heal` / `--heal-hp 0.90` | 关闭脱战回血 / 修改回血阈值 |
| `--walk-ms` / `--travel-walk-ms` / `--travel-iters` | 找怪、转场步长 |
| `--stop-ms N` | 调试：只跑 N 毫秒就退出 |

### 语音 / 自然语言控制台

```bat
:: 常驻：Alt+C 弹窗（语音听写 / 打字），Alt+Z 暂停/恢复
python -W ignore voicecmd.py --listen

:: 不弹窗，直接执行一条命令
python -W ignore voicecmd.py "找npc交任务：[杀戮的理由]"
```

支持的指令（中文 / 英文均可，语音识别有错字也能容错）：

| 说法 | 动作 |
|---|---|
| `找npc交任务：[杀戮的理由]` / `turn in quest [xxx]` | 查 pfQuest 找交任务 NPC → 打开地图 → 寻路过去 |
| `找npc：纳萨诺斯·凋零者` / `find npc xxx` | 查 NPC 坐标并寻路过去 |
| `打怪：毒性瘟疫蝙蝠, 巨型瘟疫蝙蝠` / `farm xxx` | 启动自动农场 |
| `去 77,58` / `go to 7758` | 寻路到地图坐标 |
| `回血` / `heal` | 立即执行回血流程 |
| `停` / `stop` | 停止当前任务 |

- 语音模型自动判别中英文；中间结果实时覆盖显示，断句后定稿追加。
- 一旦手动改过编辑框，后续语音不再覆盖输入内容（状态栏仍显示听到的文字）。
- `python -W ignore nlcmd.py --dry "找npc交任务：[杀路的理由]"` 只解析、不操作游戏，适合调试。

### 手动暂停 / 恢复

```bat
python -W ignore pausectl.py --status
python -W ignore pausectl.py --pause
python -W ignore pausectl.py --resume
python -W ignore pausectl.py --toggle
```

运行 `voicecmd.py --listen` 时 **Alt+Z** 已全局绑定，无需另起监听。
状态保存在 `logs/paused.flag`，`farm.py` / `questrun.py` 每轮都会调用 `pausectl.wait_if_paused()`。

### 单独寻路

```bat
python -W ignore questrun.py turnin 杀戮的理由 --log logs/questrun.log
python -W ignore questrun.py goto 77 58
```

### 其他工具

| 命令 | 用途 |
|---|---|
| `python -W ignore navigate.py <x> <y> [--stop 1.0]` | 早期地图坐标导航（右键拖拽转向版本；转向已改用 A/D，新代码优先 `questrun.py`） |
| `python -W ignore nav_ocr.py <x> <y>` | 用 OCR 读底栏坐标的导航实验版 |
| `python -W ignore hunt.py --max-seconds 900` | 猎杀「达隆郡的保卫者」循环（音频/掉血报警时旋转找怪 + 任务进度 OCR） |
| `python -W ignore auto.py --dry` | 观察模式：走向任务目标 + 遇怪变猫按 1（早期箭头导航） |
| `python -W ignore audio.py --probe` / `--seconds 30 --clips` / `--wav out.wav --seconds 10` | WASAPI 回环音频检测 / 录片段 |
| `python -W ignore stt.py --file xxx.wav` | 离线识别 wav；`--seconds 8` 直接监听麦克风 8 秒 |
| `python agent.py look` / `python agent.py run "目标" [--execute]` | 通用「读屏翻译 / 小模型规划动作」实验入口 |

---

## 目录结构

```text
noca-agent/
├── farm.py          ⭐ 自动农场主程序（打怪 / 拾取 / 回血 / 换点 / 逃跑）
├── questrun.py      ⭐ 按任务/NPC/坐标寻路的执行器（NumLock 奔跑 + A/D 纠偏）
├── voicecmd.py      ⭐ 语音/文字控制台（Alt+C 弹窗 + STT + 派发）
├── nlcmd.py         ⭐ 自然语言 → 结构化计划（中英文、错字容错）
├── stt.py           faster-whisper 本地语音识别 + 麦克风 VAD 采集
├── pausectl.py      Alt+Z 全局暂停开关（状态文件 + 监听）
├── noca.py          NOCA HTTP 客户端 + 窗口/前台/截图工具（Win32）
├── mapnav.py        NOCA 状态链 `Chain`、地图坐标↔像素换算、玩家标记检测
├── navigate.py      姓名板检测 `find_enemy_bars`、地图判定、右键拖拽导航
├── nav_ocr.py       OCR 读底栏坐标的导航实验版
├── pfdb.py          读 pfQuest / pfQuest-turtle Lua 数据（任务、目标怪、刷新坐标）
├── auto.py          早期的箭头寻路 + 打怪主循环
├── hunt.py          早期「达隆郡的保卫者」猎杀循环（含音频报警）
├── audio.py         WASAPI 回环音频事件检测
├── agent.py         截图 → qwen3-vl 读屏翻译 / 规划动作
├── walk.py          最早的原型（已被 auto.py 取代）
├── farm.json        farm 配置示例
├── requirements.txt
├── templates/       形态头像模板（humanoid / cat / bear / travel / aquatic）
├── NOTES.md         开发过程、实测标定与排错记录
└── README.md
```

运行时生成（已在 `.gitignore`）：`shots/`（调试截图）、`logs/`（日志与暂停标志）、`models/`（语音模型）、`test_audio/`、`audio_clips/`。

---

## 关键技术说明

- **NOCA 调用很慢**：每个动作接口约 **2~3 秒**（动作后控制器会重新截屏并生成新的 `state_id`）。因此：
  - 攻击用批量连按：`/keyboard/keyPress {presses: 5, interval_ms: 1000}`，约 0.85 次/秒；
  - 每个动作前必须重新 `GET /screenshot/` 拿新鲜 `state_id`，否则返回 `state_stale`（`mapnav.Chain` 自动刷新重试一次）。
- **渲染滞后 0.5~0.8s**：按完键立刻截图可能还是旧画面 → 转向/行走后 `sleep(0.75)`，找不到目标再重试抓图。
- **转向用 A/D 键盘**：右键拖拽极敏感（6px 就转 60~90° 且带俯仰），已废弃；实测 `d` 600ms ≈ 135°，即约 **4.4~5.5 ms/°**。`questrun.py` 用「前后两次坐标求方位差」闭环纠偏。
- **坐标读取**：地图底栏的「玩家 x,y」**只有鼠标悬停在地图上才显示**；裁剪后送 qwen3-vl OCR。OCR 若出现「超速」跳变（位移 > 间隔×1.3+1.8 单位）直接当误读丢弃。
- **目标血量**：目标框血条只认**纯红**填充（`r≥85, g≤25, b≤25, r-g≥60` 且 ≥2 行各 ≥2 px）——否则空框会露出红褐地形被误判成满血。
- **目标名字**：顶部黄色文字像素数 < 25 直接判「没目标」，不调用模型（避免空输入时小模型编造文字）；OCR 结果含数字视为无效。
- **姓名板**：ShaguPlates 样式 = 粉红填充 + 右侧纯黑未填充，宽 55~185、高 4~18；精英在等级文字后带 `+` / `R+` / `R`。
- **战斗状态 `in_combat`**：相邻两轮自身 HP 掉 > 1.2% 即视为正在挨打 → 跳过名字校验直接反击、阻止误触发回血。
- **打不过就跑**：开打 ≥ 8s 且目标仍 > 35% 血，比较双方每秒掉血比例，自身掉得快 → `flee()`。
- **Esc 弹主菜单**：没目标时按 Esc 会弹出主菜单 → `clear_target()` 检测到中央深红按钮横条（≥3 条）会自动再按一次 Esc 关掉。
- **形态识别**：玩家头像框资源条颜色 —— 蓝=人形 / 黄=猎豹 / 红=熊（裁剪 `(100,110,205,120)`）。

更细致的标定过程与实测数据见 [NOTES.md](NOTES.md)。

---

## 已知限制

- **界面标定**：所有截图坐标、裁剪区域基于客户区 **1234×1023**（桌面偏移 `(0,6)`），换分辨率 / UI 缩放需重新标定 `farm.py` / `navigate.py` / `questrun.py` 中的常量。
- **仅适配**：Turtle WoW + 简体中文客户端 + pfQuest / ShaguPlates 插件（英文客户端、其它服务端版本需另调）。
- **未完成**：
  - 到达 NPC 后的自动对话、点「完成任务」、选奖励（`questrun.interact_target` 目前只会关地图并截图）；
  - 长距离穿越怪物密集区的稳定寻路（目前会被打断后逃跑，可考虑沿途清怪或绕路点）。
- **依赖视觉模型**：`qwen3-vl:4b` 偶尔会读错字，代码里用像素门槛、格式校验、多次重试来兜底，但仍可能误判。
- **F1 冲突**：若 `F1` 被其它插件占用（例如「天赋模拟器」），回血流程会弹窗；此时 `2`、`3` 仍可生效，建议释放 F1。

---

## 免责声明

本项目仅供个人学习、自动化测试与 AI Agent 技术研究，请勿用于违反游戏服务条款的商业或破坏性用途。使用自动化脚本存在被封号的风险，一切后果由使用者自行承担。
