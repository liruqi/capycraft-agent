> 开发笔记 / 实测记录（按时间倒序追加，含早期标定参数与调试过程）。
> 想快速上手请看 [README.md](README.md)。

# noca-agent：NOCA + 本地 Qwen3-VL 4B 的魔兽世界自动化

## 文件

| 文件 | 作用 |
|---|---|
| `noca.py` | NOCA computer controller 客户端（HTTPS + Bearer token），封装截图、按键、按住键、右键拖拽、点击；`fresh()` 每次动作前刷新 state 避免 `state_stale` |
| `arrow.py` | 识别任务追踪上方的 3D 导航箭头：绿色=目标在前方，黄/橙=在侧后方 |
| `auto.py` | 主循环：走向任务目标 + 遇怪变猫按 1 攻击（观测用 ImageGrab 快速截屏，动作用 NOCA） |
| `mapnav.py` | 地图导航基础：`Chain`（NOCA 动作状态链，失败自动刷新 state 重试一次）、坐标↔像素换算、全图找玩家标记 |
| `navigate.py` | **主用**：按 M 开世界地图读玩家坐标/朝向，右键拖拽转向 + 按住 W 前进，按地图坐标走到目标点；遇怪先 Tab 选中 → 按 C 拉怪 → 变猎豹 → 连按 1 |
| `hunt.py` | 猎杀任务怪循环（[达隆郡的保卫者]）：刷新点之间按地图坐标巡逻、遇怪就打、音频/掉血警报时旋转找怪、后台 OCR 任务进度 x/15 |
| `audio.py` | **音频捕获**（WASAPI 回环，soundcard + numpy）：20ms 帧响度 + 5 频带特征、自适应底噪起点检测、事件 WAV 片段；`--probe/--seconds/--clips/--wav` |
| `agent.py` | 通用“截图→模型读屏翻译→执行动作”循环（`look` 读屏翻译 / `run` 按目标规划执行） |
| `walk.py` | 早期版本（转向用角度，已被 auto.py 取代） |
| `templates/` | 各形态头像模板（humanoid/cat/bear/travel），用于判断当前形态 |

## 运行

```bat
cd /d C:\Users\user\WorkBuddy\2026-12-22-19-41-46\noca-agent

:: 只观察不动作
python -W ignore auto.py --dry

:: 按地图坐标导航到 护理者奥林(79.5, 63.9) 附近 1 单位内
python -W ignore navigate.py 79.5 63.9 --stop 1.0 --max-iters 40 --step-ms 4000

:: 猎杀 [达隆郡的保卫者] 任务怪（考林的十字路口，自动巡逻+打怪+读进度）
python -W ignore hunt.py --max-seconds 900

:: 音频监听：测设备底噪 / 监听 30 秒并存事件片段 / 连续录 10 秒 WAV
python -W ignore audio.py --probe
python -W ignore audio.py --seconds 30 --clips
python -W ignore audio.py --wav audio_clips/rec.wav --seconds 10

:: 自动走向任务目标（遇怪变猎豹按 1，旧版箭头寻路）
python -W ignore auto.py --max-seconds 1200 --step-ms 4000 --dist-every 10

:: 读屏翻译当前画面
python agent.py look
```

前提：NOCA 三个服务在运行（`D:\Programs\noca-controllers-windows-v0.0.1\start-noca.bat`），Ollama 在运行（`D:\Programs\Ollama\start-ollama.bat`），游戏窗口为 `Wow.exe`。

## 按键结论（实测）

- 行走：`POST /keyboard/keyDownUp {key:"w", duration_ms:N}` 按住 W 前进；S 后退；右键 `POST /mouse/drag` 水平拖拽转向（约 1.1°/px，在 646,520 处拖拽）
- 地图：按 `M` 开/关世界地图；底部坐标栏显示“玩家 xx,yy”黄色文字，地图上玩家标记=深蓝圆盘+银白箭头（箭头指向=面朝方向）。战斗中按 M 打不开地图
- 地图标定（东瘟疫之地默认“地区”视图，窗口 1292×1045）：`x = 0.0835*px - 3.95`，`y = 0.1247*py - 18.6`；x 每单位≈11.98px，y 每单位≈8.02px
- 形态：`Ctrl+F1` 熊、`Ctrl+F2` 水生、`Ctrl+F3` 猎豹、`Ctrl+F4` 旅行；再按一次同键取消形态
- 攻击/拉怪：动作条 `1`（猫形态近战爪击）；`Tab` 选中最近敌人；`C` 和 `8` 都绑定 `ACTIONBUTTON8`（拉怪技能）→ 主动打怪流程：先 `Tab` 选中 → 按 `C`（或 `8`）拉怪 → `Ctrl+F3` 变猎豹 → 连按 `1`
- 每次动作前必须重新 `GET /screenshot/` 拿新 state_id，否则返回 `state_stale`；失败后要刷新 state 再试
- 音频：NOCA 没有音频接口；用 Python `soundcard` 抓默认扬声器 WASAPI 回环（本机 "Speakers (Realtek(R) Audio)"，48kHz/2ch 下混单声道）。20ms 帧 dBFS + 频带（0-120/120-400/400-1600/1600-5000/5000-12000Hz）。实测静默底噪 -45dB，有声音时底噪可变 -13dB，自适应底噪（最近 2s 中位数）+9dB 且 > -36dBFS 触发事件。合成音测试：880Hz 短音→频带[中=1.00]，150Hz 长音→[低=0.83]
- 音频报警（hunt.py）：2 秒内 ≥2 个音频事件（声音密集）或血量骤降 ≥3% 且画面无红血条 → 判定可能被攻击/ADD → 原地旋转 360° 找怪

## 任务进度 OCR（[达隆郡的保卫者]）
- 追踪栏区域 `(0,155)-(360,215)` 裁剪放大 3 倍，让本地 qwen3-vl 输出“a/15”形式的进度（实测热态 0.6~3s）
- 坑：提示词里若要求“输出 x/15 的 x”或提到“(15)”，模型可能把行里的“(15)”误读成 15/15 直接误判完成 → 改为要求输出完整 “a/15” 并用正则 `(\d+)\s*/\s*15` 抽取 + 校验 0~15

## 已知问题

- 猫形态按 1 只对近身目标有效；不拉怪直接按 1 打不到远处的怪，会一直“遇怪按 1”空转 → 已改为先 Tab 选中 + C 拉怪再打
- 判断地图是否打开：只认玩家标记会误判（标记不在上次位置/地图根本没开都可能）；现用“羊皮纸底色占比 ≥0.6 + 地图区域内找到蓝盘银箭头标记”双条件，并在 prior 附近找不到时全图搜
- 小模型读“距离: xx.x”约 15s/次，读屏翻译整窗约 10~40s（已改用地图坐标导航，不依赖小模型读距离）

## 自动打怪 farm.py

```
python -W ignore farm.py --quest-id 6042 --max-seconds 1800          # 按任务 id 查 pfQuest 目标怪 + 刷新点
python -W ignore farm.py --mob 毒性瘟疫蝙蝠 --mob 巨型瘟疫蝙蝠        # 按怪物名（或 id）
python -W ignore farm.py --config farm.json                          # 用 JSON 配置
python -W ignore farm.py --max-seconds 1200                          # 不配目标：周围随机找敌对目标
```

- 窗口/客户区：截图用 `mn.grab()`（客户区 1234×1023），点击/拖拽用 desktop_px（窗口可见区原点 (0,6)）。
- 地图打开判定：羊皮纸占比 ≥0.55 **且** 底栏坐标文字（客户区 500,932~760,962 黄色像素）≥120；只看羊皮纸会被东瘟疫棕色地形误判（0.81）导致不停按 M 开关地图。
- 转向找怪：A/D 是 TURNLEFT/TURNRIGHT；`scan_rotate` 用 `keyDownUp("d", 420ms)` ×10 步 ≈ 整圈，每步截图查红血条。
- 去别处找：`pfdb.py` 从 `pfQuest/db/quests.lua`、`pfQuest-turtle/db/quests-turtle.lua` 取 `obj.U` 目标怪 id，从 `units.lua`/`units-turtle.lua` 取 `coords` 刷新坐标（x,y 与地图底栏“玩家 x,y”同坐标系），按 9 单位聚成区域（保留 ≥5 点的区域），选最近未去过的区域，用 `travel_to`（W 前进 + M 开图 OCR 玩家坐标 + 位移测向 + 右键拖拽转向）走过去。
- 坐标 OCR：客户区裁剪 `(600,930,780,965)` 放大 3 倍，qwen3-vl instruct 读“玩家 x,y”，实测 (65,57) 正确、约 3s。
- 目标校验（只打任务怪）：配置了任务/目标怪时，`--quest-id 6042` 解析出目标怪名（毒性瘟疫蝙蝠/巨型瘟疫蝙蝠）后，Tab 选中目标 → 裁剪目标框顶部名字（客户区 `TNAME_CROP=(263,77,372,95)`，黄色文字掩码成白底黑字 ×4）→ qwen3-vl OCR 名字 → `name_matches`（容忍多字/少字，但“瘟疫蝙蝠”不会误判成“毒性瘟疫蝙蝠”）→ 不匹配就继续 Tab，6 次都不匹配就 Esc + 右转走开；`--no-name-check` 可关闭该校验。
- 目标框位置（客户区实测自 1234×1023）：框体 x 258~373, y 83~109 是血条（`TBAR=(260,84,372,108)`，满宽 112px，红色填充跨度/112 = 目标HP比例）；顶部 y 79~92 是黄色名字；`target_alive` = 红色填充 >2%。
- 战斗节奏：确认目标 → 按 `C` 拉怪 → 按 `1`（约 0.55s/次）。按 1 后截图看目标HP/自身HP：目标HP掉 ≥1px 或自身HP掉 → 视为已进入战斗（`engaged`），之后**原地打不走动**；连续 2 次按 1 都没伤害（游戏提示“太远了”）→ `approach_target`（按名字板偏离屏幕中心的角度右键拖拽转向 → 按住 W 850ms 靠近）再打；走 12 次仍没进战斗 → Esc 放弃并走开；已进战斗后连续 20 次没伤害（怪跑/免疫/够不到）→ Esc 放弃并走开。
- 精英 add 识别：当前姓名板插件是 ShaguPlates，它把精英标在姓名板等级文字后（精英 `54+`、稀有精英 `R+`、稀有 `R`）。`find_enemy_bars` 找所有姓名板（血条 = 粉红填充 r≈130~150/g≈30/b≈45 且 **b>g** + 右侧纯黑未填充，宽 55~185、高 4~18 行；旧的“深红横条”判定会把红褐地形/挥砍红弧当血条，已废弃）。战斗中每个不在当前目标位置（±70px）的姓名板 → 裁剪血条左侧等级区 `(sx-48, cy-9, sx-1, cy+8)` 掩码 ×6 → OCR 等级文字，含 `+` 即精英 → `flee()`：Esc 清目标 → 右键拖拽 164px 转身 ~180° → 连按 W 跑 7s。同一只 add 20s 内/130px 内不重复 OCR；走位/放弃后 `leave_area`。
- 血量 <30% 也改为先 `flee(8s)` 再停。
- 离线验证（历史截图）：目标框 HP 读取 17%/35%/88% 与截图一致；名字 OCR 读对“毒性瘟疫蝙蝠”；等级 OCR 读对“54”→普通；新血条检测在纯地形截图（无怪）返回空、在有怪的截图准确找到 120px 宽血条。

## 2026-12-25 补充：正对目标 / 转身 / 后退 + 脱战回血 + 抗掉线

- 屏幕中心改为按客户区实时计算：`CENTER=(VW//2, VH//2)`（1234×1023 → (617,511)），`CENTER_DESK=(VX+VW//2, VY+VH//2)`；之前写死的 646 偏右 29px。判断“正对目标”以屏幕中心为准。
- 姿态（`farm.py`）：
  - `face_bar(ch, lp, bar)`：右键拖拽把目标名字板转到屏幕中心 ±90px（`DEADZONE_X`）= 转身正对。拖拽像素 = 偏离像素 × `PX_PER_DEG_VIEW(0.068)`，上限 ±150px；每轮转完重新测名字板位置，闭环最多 4 轮（不依赖精确标定）。
  - 战斗每轮按 1 之前：`tbar = nearest_bar(bars, last_bar)`，若 `|tbar.x - CENTER.x| > 90` → `face_bar` 后 `continue`（连续最多 2 次 `face_streak`，防止来回转不打怪）。确认目标（0 步）按 C 拉怪前也先 `face_bar`。
  - `reengage(ch, lp, last_bar)`（按 1 连续 2 次没伤害时）：名字板偏离 → 正对（face）；名字板居中 → 按 W 850ms 靠近（walk）；看不到名字板（怪在屁股后面）→ `find_bar_by_turning` 原地每步右拖 44px（≈48°）转圈找（turn）；整圈没有 → 按 S 450ms 后退再转 4 步找（back）→ 再 W 800ms 前进找（none）。累计 `fix_n>=14` 或 `presses>=150` → Esc 放弃 + `leave_area`。
  - 脱战回血/逃跑后若形态是 humanoid/bear → 战前 `ensure_form("cat")`（每 6s 最多试一次；没法力变不了就用当前形态打）。
- 脱战回血（`heal_self`）：触发条件 = `not alive and not was_fighting and not need_loot and 0.02 < hp < heal_hp(0.90)`（并有 30s 失败冷却）。流程：`form_of(im)` 读玩家头像框资源条颜色判断形态（`RES_CROP=(100,110,205,120)`：蓝=人形法力 / 黄=猎豹能量 / 红=熊怒气 / unknown）→ 变人形（猫按 Ctrl+F3 取消，熊 Ctrl+F1 取消）→ 按 `f1` 选自己 → 按 `2` → 等 3.7s（兼容瞬发 HoT 或最长 3.5s 读条）→ 按 `3` → 等 3.4s 看 HP，循环最多 5 轮；期间 HP 反而掉 >5% → 判为被打断直接停 → `Esc` 清掉自己这个目标 → `Ctrl+F3` 变回猎豹。参数：`--no-heal`、`--heal-hp 0.90`、farm.json 的 `heal_hp`/`no_heal`。
- 低血量：战斗中 HP<30% → 先 `flee(8s)`，之后由回血接手（不再直接退出）；回血失败且 HP<30% 才停。拾取期间若窗口长时间不在前台（单点等 30s）中止本次拾取。
- 稳定性：
  - `noca.call` 连接失败（被拒/超时）重试 3 次后返回 `{"ok":false,"error":"noca_unreachable"}`，不再抛异常崩脚本；`Chain.refresh` 失败返回 None；主循环 `ch.refresh()` 返回 None 时记日志等 3s 重试。
  - `Chain.call` 发现游戏窗口不在前台时，先 `focus_window` 尝试切回（每 0.35s 一次，最多 `fg_wait=4s`），仍不行才返回 `not_foreground`；`ensure_fg(max_wait, lp)` 同样每 2s 尝试切回一次。`fail_note`：`not_foreground` 时不清空 state（NOCA `/screenshot/` 刷新实测约 4s，之前每次失焦失败都白等 4s）。
  - `ensure_form` 按键后 1.3s / 再 0.9s 确认两次，避免变身动画慢时误判多按一次把形态切回去。
- 实测（2026-12-25 17:29，游戏内）：`ensure_form` 猫→人形 Ctrl+F3 成功；F1 选自己；按 2 → 3 后 HP 97%→99%；Esc + Ctrl+F3 变回猎豹成功。`form_of` 离线：`cur_now.png`=cat、`farm_now1.png`=humanoid。
- 未验证（需实机跑）：按 2/3 在血量明显偏低时的实际回血量、face_bar 拖拽系数收敛速度、怪在身后时转圈找怪效果。

## 2026-12-25 修复：没选中目标却被判成“已选中目标”（误报血条 + 名字 OCR 瞎编）

- 现象：日志每 5s 一条 `✗ 当前选中目标 '2025年4月10日' 不是任务怪 → Esc`，其实当时没有任何目标；过一会儿又 `✓ 目标 毒性瘟疫蝙蝠（HP≈100%）`。
- 根因 1：`target_hp_frac` 判定红色血条用 `r>=100, g<70, b<70`，没选中目标时 TBAR=(260,84,372,108) 露出的是东瘟疫**红褐色地形 (104,55,29)**（g≈55、b≈30）→ 整块被当成满血血条（thp=1.0、alive=True）。真实目标框血条填充是**纯红**（(120,0,0)/(209,0,0)，g、b 都是 0）。
  - 修复：改为 `r>=85 and g<=25 and b<=25 and r-g>=60`，且要求 ≥2 行各有 ≥2 个红像素才算血条。离线验证：`_now_tf/pre_heal_test/heal_test_*` 等 12 张无目标截图全部 thp=0、alive=False；唯一有活目标的 `farm_now2_mn.png`（地图半透明盖着）thp=1.00、alive=True；实机当前画面（无目标）alive=False。
- 根因 2：`ocr_target_name` 不管名字行有没有字都送模型，空掩码（全白）时 qwen3-vl 会瞎编成日期 “2025年4月10日/2025年4月1日”。
  - 修复：`target_name_pixels(im)` 先数 TNAME_CROP 里的黄色文字像素（有目标 255~572，无目标 0~342 的地图文字），`<25` 直接返回 ""、不调模型（实测 0.00s）；OCR 结果含数字也判为无效；主循环步骤 0 若 `alive` 但黄字像素 `<25` → 记日志 + Esc 清掉重来，不会再去打“假目标”。
- 另：目标框“死亡”状态（`cur_now.png`：有黄字 572、血条空 thp=0）仍判 alive=False，正常走死亡→拾取。

## 2026-12-25 修复：进战斗不还手 / 转身失灵 / 攻击太慢（NOCA 每次调用 ~2-3s）

- 实机排查结论：
  1. **NOCA 每个动作接口调用约 2~3s（动作后截屏生成新 state）**：`/keyboard/keyPress` 实测 2.9~3.1s，`/mouse/*`、`hold` 同理。旧 `press_one` 每次调用只按 1 下 → 实际约 1 次 / 3.5s。
     - 现在 `Chain.key(key, presses, interval_ms)` 支持连按+间隔；`press_one` 一次调用按 `ATTACK_BATCH=5` 次、`ATTACK_INTERVAL=1000ms`（实测 presses=2/3/interval=1000 → 3.9/4.9s，含 ~1.9s 固定开销）→ 平均约 0.85 次/秒。`presses` 计数也按批量累计。
  2. **右键拖拽转向不可用**：实测右键拖拽 6px 镜头就转 60~90° 且带俯仰；16px 把名字板从 x=888 甩到 727 再甩出画面；旧系数 0.068 完全不对，导致 `face_bar`/`find_bar_by_turning` 频繁“跟丢”“没名字板”原地转圈。
     - 改为 A/D 转向键：`MS_PER_PX_TURN=0.7`（ms/屏幕像素，实测 ~0.085°/ms），`TURN_MIN_MS=70 / TURN_MAX_MS=900`，`face_bar` 闭环 4 轮，`find_bar_by_turning(steps=10, step_ms=400)`。`rotate_cam` 保留函数名但内部改按键。
     - NOCA 动作后画面渲染有 0.5~0.8s 滞后（hold 完立刻抓图名字板还没画出来）：转向后 `sleep(0.75)`，`_grab_bars` 空结果再隔 0.5s 重试 2 次；`scan_rotate` 同。
  3. **名字板扫描范围太窄**：远处/高处怪的名字板会出现在 y=100~125、x 很小处，旧 `find_enemy_bars` 只扫 x 250..1260、y 130..850 → 漏检 → 误判“视野没怪”。放宽为 x 100..1240、y 50..900；离线回放全部 1234×1023 截图：无怪图仍为 []，有怪图位置不变。
  4. **进战斗被非任务怪打却不还手**：截图里的目标是「瘟疫犬」（精英龙框，4252HP，不是任务怪）→ 名字校验不匹配就 Esc，下一次 Tab 又选到它，死循环站桩挨打（期间还误触发过“脱战回血”变身人形读条）。
     - 新增 `in_combat`：相邻两轮 HP 掉 >1.2% 记 `last_hurt_ts`，5s 内算战斗中。
     - 战斗中：目标框有活目标且 `in_combat` → **不做名字校验直接反击**（日志“正在被攻击…先反击”）；没目标但 `in_combat` → 步骤 3 允许 `(bars or in_combat)` 并 `acquire_target(None)` 选最近的怪反击。
     - 回血门槛加 `not in_combat` 且启动后 5s 内不回血（避免开局被偷袭时变人形）。
     - 低血 <30%：`alive or was_fighting or in_combat` → 逃跑。
     - **打不过就跑**：开打 ≥8s 且目标 >35% 血时比较每秒掉血比例 `dh=(fight_hp0-hp2)/elapsed`、`dt=(fight_thp0-t_hp2)/elapsed`；`dh>=0.005 且 dh*1.5>=dt` → 判定打不过（精英）→ `flee`。
     - 任意一批按 1 完全没伤害（`hit_presses>=1`）→ 立刻 `reengage`；`reengage` 里 last_bar 过期找不到时退回“画面里最明显的名字板”而不是原地转圈；“已正对但够不到”按名字板高度加长靠近时间（1000~2400ms）。
     - `flee` 改为按实际跑动毫秒累计（否则 7s 里只能按 2 次 W 实际跑 2.4s）。
- 实机验证（18:38 跑 100s）：`✓ 已转身正对目标（名字板 x 485→611）` → 按 C → 两批共按 1 十次把 4252HP 的 毒性瘟疫蝙蝠 打到 0（`✓ 已进入战斗（目标HP 57%）` → `目标死亡（累计击杀 1）`）；掉血 98%→92% 被正确识别为战斗中；死后右键 12 点位拾取，但聊天框 OCR 只读到 '否' 判为未确认（自动拾取若已开可加 `--no-verify`）。


## 2026-12-25 自然语言 / 语音控制（voicecmd + nlcmd + stt + pausectl + questrun）

| 文件 | 作用 |
|---|---|
| `voicecmd.py` | 常驻控制台：全局热键 **Alt+C** 弹原生 Win32 输入框（ctypes 实现，不依赖 tkinter）；同时监听麦克风 → `stt` 实时把听到的文字填进编辑框（可手动修改），Enter 执行 / Esc 取消 |
| `nlcmd.py` | 自然语言解析 + 派发（中/英）：`找npc交任务：[任务名]`、`找npc：名字`、`打怪：怪名[,怪名]`、`去 x,y`、`回血`、`停`；任务名支持错别字/同音字/繁体容错（opencc + pypinyin + difflib） |
| `stt.py` | faster-whisper small 本地语音识别（中英自动判别）：优先 CUDA float16（借 `D:////Programs////Ollama////lib////ollama////cuda_v12` 的 cuBLAS DLL），失败回退 CPU int8；`MicListener` 自适应底噪 VAD 断句 + 说话中每 ~1s 出中间结果（GPU 热态 ~0.25-0.8s/句，1s 片段 0.11s） |
| `pausectl.py` | 全局暂停开关 **Alt+Z**（Alt+A 与微信截图冲突故弃用）：状态文件 `logs/paused.flag`；`wait_if_paused()` 供 farm/questrun 每轮调用（暂停时停手等待，恢复继续，不计入 max_seconds）；Alt+Z 注册失败时退回 WH_KEYBOARD_LL 低级键盘钩子 |
| `questrun.py` | 执行 `turnin`/`findnpc`/`goto`：查 pfQuest 交任务 NPC 坐标 → 开世界地图找“?”图标 → 鼠标悬停底栏 OCR 玩家坐标 → **NumLock 自动奔跑 + A/D 纠偏**逐轮修正 → 血量保护 → 关图到 NPC 旁 |

### 运行

```bat
:: 常驻：Alt+C 弹窗（语音/打字，Enter 执行），Alt+Z 暂停/恢复
python -W ignore voicecmd.py --listen

:: 也可以命令行直接执行 / 只看解析
python -W ignore voicecmd.py "找npc交任务：[杀戮的理由]"
python -W ignore nlcmd.py --dry "找npc交任务：[杀路的理由]"
python -W ignore questrun.py turnin 杀戮的理由 --log logs/questrun.log
python -W ignore pausectl.py --status | --pause | --resume | --toggle
```

- 语音模型：`models/faster-whisper-small/`（483MB，已下载，不入 git）；可用环境变量 `WHISPER_DIR` / `WHISPER_DEVICE=cpu` 覆盖。
- 弹窗：打开即监听麦克风；中间结果实时覆盖显示，断句后定稿追加；手动改过编辑框后不再自动覆盖（状态栏仍显示听到的内容）。
- 测试：SAPI 合成 4 段中英测试音（`test_audio/`）→ STT 全对并正确解析：`找NPC交任务，杀戮的理由，`→任务 [杀戮的理由](#6022)交任务 NPC 纳萨诺斯·凋零者 (26.5,74.7)；`Go to 7758.`→(77,58)；`Stop.`→stop；`去打毒性瘟疫蝙蝠。`→farm。
- Alt+C 弹窗显示、语音填字（--demo 模拟）、Enter 派发、Esc 取消、Alt+Z 暂停翻转（RegisterHotKey WM_HOTKEY 属线程消息，需在 GetMessage 循环处理）均已实测。

### 寻路实测与注意（2026-12-25 晚）

- 坐标读取：底栏“鼠标 x,y 玩家 a,b”**只有鼠标停在地图上才显示**；玩家坐标裁剪 `(606,930,724,958)`×4 → qwen3-vl OCR（热态 ~1s，首次加载模型 ~16s）。开图/悬停/等待渲染（≥1.6s）要做足，否则 OCR 会读出错误数字。
- 转向：A/D 键盘转向实测 `d` 600ms ≈ +135°（约 4.4-5.5 ms/°）；直行 2.5s ≈ 0.5~1 地图单位（约 0.3~0.4 单位/秒）。
- NumLock 自动奔跑实测可开（按一次持续跑、配合 A/D 边跑边转）；但**无法直接读 NumLock 状态** → 进入时按一次后隔 1s 读两次坐标确认在动，不动再按一次，仍不动退回 W 分段跑。
- 安全：每轮读玩家头像血量，<`HP_ABORT`(0.72) 判为引到怪 → 停跑、Esc 清目标、转身跑开；OCR 读数若“超速”（位移 > 间隔×1.3+1.8 单位）当误读丢弃。
- Esc：没目标/没开窗口时按 Esc 会弹出主菜单 → `clear_target()` 后检查主菜单特征（中央深红按钮横条 ≥3 条），开着就再按一次 Esc 关掉。
- 实跑：角色从 (50,65) 沿方位纠偏推进到 (46,69)（目标 26.5,74.7）；途经毒性瘟疫蝙蝠/瘟疫犬区被打断，自动逃跑 + 紧急回血（HP 6%→97%）后脱险；该角色回血时 F1 被“天赋模拟器-1”插件占用会弹窗（不影响 2、3 技能回血）——后续应改用不冲突的选自己按键或在角色设置里保留 F1。
- 未完成：走到 NPC 后的对话/交任务点击（`questrun.interact_target` 目前只关图截图），以及长距离穿越怪区的稳定寻路（可考虑沿途怪清掉/绕路点/呼出坐骑）。
