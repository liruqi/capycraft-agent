# noca-agent

> 用 **NOCA computer controller** + 本地视觉大模型 **Qwen3-VL 4B**（Ollama）驱动的水豚乐园 https://capycraft.io/ 自动化助手：自动打怪农场、按地图坐标寻路交任务、**语音 / 自然语言下指令**。

面向 Windows 的单机实验项目：所有「看画面」的判断都由本地截图 + 视觉模型 / 像素规则完成，动作通过 NOCA 的 HTTP 接口发送（键鼠注入），不读内存、不注入游戏进程。

---

## 功能特性

- **自动农场（`farm.py`）**：按任务或怪物名自动拉怪、输出、拾取、换点、脱战回血
  - 目标校验：模型直接读取目标框的怪物名与血量百分比，只打指定任务怪（错字/多字/同音字容错）
  - 战斗状态检测：以**是否还在持续掉血**为准——**自身掉血**（HP 相邻两轮降 >0.6%）、**自己打中目标**（目标掉血）、或**战斗记录文字解析出伤害内容** → 任一信号最近 2s 内出现即算战斗中；HP 停止下降 2s 即脱战（不看血满没满）。战斗记录默认为本地 OCR（RapidOCR，后台线程）**逐行识别文字内容**；**`bridge.mode=on`（且 `bridge.clog_events=true`）时改由 `NocaBridge` 插件直接监听 1.12 战斗记录事件（`CHAT_MSG_COMBAT_*` / `CHAT_MSG_SPELL_*` + 目标血量归零，毫秒级、不依赖聊天 tab、不再跑 OCR）**（颜色分不出来：白字既有“你击中X造成163点伤害”也有“获得了10点能量/效果消失/X死亡了”；红字只有“受到伤害”报错；近战够不着/朝向不对时游戏只有语音提示、战斗记录里没有任何文字，不再解析距离/朝向报错）：只有“击中/造成伤害”类文字算战斗，“获得能量/效果消失/普通聊天”不算；**“X死亡了/你杀死了X” → 之前战斗的目标已死 = 刚脱战**（立即清掉战斗状态、停止后退/按技能，去拾取/回血；除非最近 3s 还在持续掉血 = 同时对抗多个怪，则继续反击）；起手 `c` 精灵火后给 4s 等待窗口，没掉血/没打中就不算战斗；闪躲/招架/格挡/未命中/“没有击中你”归为 `miss`（不算受到伤害/不算战斗，但算“技能打到怪”的关联记录）；“受到…效果的影响”归 `noise`
  - 战斗姿态：未进战斗时名字板偏离屏幕中心自动转身；**起手精灵火 + 技能循环连续执行**——拉怪/开打前先强制确认已在猎豹形态（`ensure_cat_ready`：人形/熊/形态看不清就按猫键并复查资源条；法力不足变不了猫 → 不拉怪不按技能，等回蓝后再打；否则人形按 `1` 只是治疗法术，伤害只剩普通攻击）；**按 `c` 精灵火前必须确认目标框里真的选中了活着的怪**（`ensure_target_for_c`：本地像素 `target_selected_local` 查目标框黄名字/红血条，不靠可能误读的模型缓存——模型偶尔把空目标框报成有目标 HP 100%，按 `c` 空放还误判“目标死亡”；**目标框显示黄色“死亡”字样或红血条空了（`target_dead_local`）→ 不算活目标**，不会对着尸体一直后退+按技能；没选中 → 先 Tab 选最近的怪，Tab 不行再鼠标左键点名字板中心，还是没选中就不按 `c`，避免空放浪费 1.5s 法术 GCD），确认后先按 `c` 精灵火（拉怪后 `PULL_HOLD_SEC=12s` 内不往前走，等怪自己过来），随后豹形态**不再按 `1`（宏）**，改为直接按键循环 **`4`（爪击）×4 次 → `2`（凶猛撕咬）×1 次**，循环往复；战斗中每 **40s** 补一次 `c` 精灵火（占 1.5s 法术 GCD，补完继续循环）；**进入战斗/被怪打后不再左右转**（`combat_lock`：一旦开打，到目标死亡/逃跑放弃前全程不做任何转向/转圈/扫描视角，含目标框短暂为空、战斗中 Tab 换目标之后；缺朝向一律靠按 `S` 后退调整）——若当前是人形/熊，直接按形态键变猎豹并紧接着精灵火/技能循环反击（变身和攻击连成一个动作，不等模型读血量/目标）；**被打之后：最近 `COMBAT_BACK_LATCH_SEC`（=10s，挨打信号间隔 4~8s，避免退两步就断）内挨过打且怪物还没掉血 → 边按当前技能边按 `S` 后退，直到怪物掉血为止（不限步数，`back_until_hit`；不再“最多 3 步”）**——怪物刚掉血（`mob_losing_hp`，`combat.back_hold_sec` 默认 4s）内停止后退原地打；之后若又一直挨打而怪不掉血会再次继续退；没挨打/离得远时绝不后退（越退越远），改为只按循环技能；**目标距离用动作条按键数字颜色判断**（选中目标后：动作条 2/4/5/8 号按钮右上角按键数字**红色=超出距离、白/灰色=在距离内**；`2/4/5` 红 → 怪不在近战距离；`8`（精灵火，30 码）也红 → 连远程也够不着、怪离很远；读不到时退回名字板宽度估算，见 `action_range_state` / `far_range_note`）；**战斗中/起手 `c` 拉到怪后 12s 内绝不主动往前走**（近战怪会自己跑过来，往前走会导致打不到只能挨打）；**刚进入战斗后的 `combat.no_forward_sec`（默认 3s）内也绝不往前走**（包括疑似远程怪判定都先等）；**战斗中够不着怪又离得远（动作条 2/4/5 数字红色；或名字板宽 ≤`combat.far_plate_width`）且 HP 低于回血线 → 不往前走，先变人形给自己回血**（`combat_heal_self`：变人形 → F1 选自己 → 按 `1` 读条 1~2 轮 → Esc 清自己 → 变回猎豹；与脱战回血不同，不会因为“还在挨打”打断，回完再继续打/判断）；唯一允许往前走的情况是**确认疑似远程怪且够不着**——目标头像右上角连击点为 0（像素检测 `combo_points`，最多 5 个红点亮起；有连击点说明已贴身打到这个近战怪，绝不前进）、本场战斗未贴身接触过（`_COMBO["melee_contact"]`）、目标在正前方（否则 2/4/5 变红只是背对问题，靠按 S 后退调朝向），且最近 8s 持续掉血（≥2 次受击且最近 3s 还在掉）+ 动作条判定不在近战距离（2/4/5 红；读不到时看名字板宽 ≤`combat.far_plate_width` 默认 115px）+ 一直打不中，且已过刚进战斗的等待期、HP 不低于回血线（低于线时先回血），才每次小步 `500ms` 往前靠近（间隔 ≥2s，中间继续按技能）；**有连击点/战斗中绝不调用 `reengage` 前进或转身**（近战怪被误判为远程怪而按 W 前进会白挨几秒打）；视野被树木/建筑/地形遮挡时按住左键拖动鼠标调整镜头视角；**44442 循环按了多次（≥3 次）但战斗记录连续 `combat.clog_silent_sec`（默认 6s）没有任何关联记录**（既没有你击中/未命中（闪躲/招架/格挡）/死亡，也没有受到伤害记录）→ 说明怪在屁股后面打你、技能根本没打到 → 同样边按技能边按 `S` 后退（`clog_silent_back`；任何一条关联记录出现 / 目标掉血 / 换目标即清零静默计时，之后每个技能周期都继续退）；**怪物掉血（目标 HP 下降 / 战斗记录“你击中X造成伤害”）后停止后退、原地打**（`mob_losing_hp`，避免引更多怪）；**目标死亡（OCR 战斗记录“X死亡了/你杀死了X”，或目标框显示“死亡”/血条空）后立即按刚脱战处理**（`death_log_clears`：清掉 `engaged/hit_ok/last_hurt_ts/...`、停止后退/按技能、走死亡确认/拾取/回血；除非最近 3s 还在持续掉血 = 同时对抗多个怪，则继续反击，等掉血停了再清）；长时间（4s）没有任何新的掉血/命中/伤害文字会清掉粘滞的战斗标记，不会卡在“按技能/S 后退”的死循环里
  - 精英识别：经 ShaguPlates 姓名板的 `+ / R+ / R` 识别精英，add 到精英直接跑
  - 战斗状态只考虑「打」或「跑」：战斗中不校验任务目标、不拾取、不回血/补 buff；低血量时优先把当前目标打完，战斗结束后再回血、拾取、重新寻找任务目标
  - 智能撤退：血量低于 30% 且目标 HP 高于 90% → 按 `NumLock` 保持自动奔跑拉开距离，脱战后再回血；战斗中（仍在持续掉血/打中目标/战斗记录出现伤害文字）除低血量外**不逃跑、不切换/放弃目标**（打不过、精英 add、打不到都不 Esc/走开，坚持打完）
  - 回血时机：启动脚本、战斗结束、逃跑过程中及脱战后，HP < 90% → 变人形 → 选自己 → 人形态按 `1` 回血 → 变回猎豹（回血优先于寻怪/拾取/buff）；读条期间持续监听战斗记录里的受到伤害文字/自身血量下降，被攻击立即中断并变回猎豹反击
  - 常驻 buff：脱战时（不在战斗/不欠拾取/目标框残留目标也不挡；不要求先回满血）按 `config.json` 的 `buffs.list` 到期自动补（德鲁伊：野性印记 `6`、荆棘术 `g`；预留法师/术士等其他职业）
  - **回血 + 常驻 buff 捆绑在同一次“人形态会话”里**（`human_self_care`）：只要切到人形，就只变一次人形 → `F1` 选自己 → 按 `1` 回血（需要回血时）→ **同一次人形态里顺带按完到期的 buff**（每个等 1.8s 公共冷却）→ `Esc` 清目标 → **只变回一次猎豹**；不再“回血完变回猎豹 → 下一轮补 buff 又变人形”来回变身。回血被打断（被攻击/血量下降）→ 立刻变回猎豹反击、本次不补 buff；只补 buff（不回血）时若变人形失败则稍后重试。**回血时默认把需要人形的常驻 buff 全部顺带刷一遍**（`buffs.refresh_with_heal` 默认 `true`：不管 buff 是否到期，也不看启动 4s 缓冲 / 先拾取 / 补 buff 失败冷却——只要切人形回血就一起按完，彻底避免“回血完变回猎豹、下一轮又变人形补 buff”；设 `false` 则回血只带到期的 buff）
  - **按任务进度只打没打完的怪**（`parse_quest_progress` / `read_quest_progress`）：启动时、击杀后（`quest.progress_kill_cooldown_sec`）、定时（`quest.progress_refresh_sec`）以及换刷新区域前，自动按任务日志键（`L`，`keys.quest_log`）打开任务日志 → 全屏 RapidOCR 读进度行（“已杀死瘟疫幼犬：20/20（完成）”“已杀死瘟疫犬：2/5”“已杀死狂怒的瘟疫犬：0/5”，容忍 OCR 少字/错字、左右两栏被拼成一行）→ 算出**哪些任务目标怪已打完、哪些还要打** → 名字校验列表只留未完成的怪、刷新点/区域（`spawn_points`/`clusters`）只留未完成怪的；**当前位置不在未完成怪刷新区域**（离最近未完成区域 > `quest.area_near_radius` 默认 10 格）→ 日志提示并直接前往最近的未完成区域（整圈没怪换区前、Tab 到的全是已完成怪时都判断）；所有目标怪都完成 → 直接结束自动打怪。读不到进度时保持原目标继续打（不会误停）。`quest.progress_enabled=false` 可关闭
  - **拾取（自动拾取一直开着）**：`loot_corpse` 用直发鼠标右键（`right_click_client`，毫秒级；窗口不在前台/失败才回退 NOCA `/mouse/click`）快速点最可能的 ≤6 个点位（名字板锚点下方 + 屏幕中心前方，每点 0.28s）——自动拾取开着时点中尸体即全部拾取，不再 12 点位慢速试探、也不再用视觉模型读聊天框确认（之前 12 点位 NOCA + 最长 60s 模型请求会卡 ~80s，期间挨打/掉血都干等）；挨打/掉血立刻中断
  - **启动后 / 暂停恢复后自动点开聊天框“战斗记录”tab**（`select_combat_log_tab`：客户区坐标见 `config.json` 的 `chat.combat_log_tab_x/y`，默认 `122,752` 按 1243x1025 校准；用户接管游戏时可能切到“综合/团队”等别的 tab → 战斗记录 OCR 只认“战斗记录”里的文字；`chat.auto_select_combat_log=false` 可关闭；**`bridge.mode=on` 用插件事件时不需要点 tab，会自动跳过**）
- **寻路交任务（`questrun.py`）**：查 pfQuest 数据库得到交任务 NPC 坐标 → 开世界地图、底栏悬停 OCR 读玩家坐标 → **启动后先走直线**：立即用 W 试探+小步右转测出当前朝向，按终点直线方位摆正 → **NumLock 自动奔跑 + A/D 纠偏**（只按一次，没动就停掉改 W 分段）→ **同时后台截地图画 7×8 坐标网格交给视觉模型规划避开高山/峡谷的格子路线**（湖水可走），规划好后**直接画在地图截图上**并暂停，用原生弹窗展示路线图让用户手动确认（Enter/按钮=采用规划路线并从当前位置续接途经点；Esc/关闭=继续直线）→ 奔跑中**人形态按一次 `H` 原野疾驰加速**（右上角 buff 图标在就不重复按，消失才再按）；定期关地图截图让视觉模型看**正前方近处有没有陡坡/大树/岩石**（有则提前侧转 75° 绕行），连续没位移判定**被卡住**时问模型往左/右/后绕并转向前进一段
- **语音 / 自然语言控制**
  - 全局热键 **Alt+C** → 弹出原生输入框，同时监听麦克风做中/英文 STT，识别文字实时填入编辑框，可手动修改，`Enter` 执行；**输入框打开期间自动暂停游戏角色控制**，并把游戏抢走的焦点拉回输入框
  - 全局热键 **Alt+Z** → 暂停 / 恢复任何正在运行的自动任务（暂停时不消耗 `max_seconds`）
- **指令解析（`nlcmd.py`）**：`去做任务 [任务名]`（前往任务目标区域并自动开打）、`去任务区域 [任务名]`（只前往）、`找npc交任务：[杀戮的理由]`、`找npc：名字`、`打怪：A, B`、`打怪：[任务 A] [任务 B]`、`去 77,58`、`回血`、`停`…… 任务名支持同音字、错别字、繁体容错
- **像素规则只用于界面定位**：红/蓝/黄资源条（形态）、ShaguPlates 粉红姓名板、羊皮纸地图判定、主菜单按钮条…… 已删除玩家/目标血条的像素颜色血量识别，血量数字与目标名统一由视觉模型读取
- **音频监听（`audio.py`）**：WASAPI 回环采集游戏声音，自适应底噪事件检测（早期用于「声音密集 / 掉血 → 被偷袭」判定）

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
2. 有活目标 → 按名字校验（战斗中/被攻击时跳过）→ 未进战斗时名字板居中 → **先确认是猎豹形态**（人形/熊/看不清就按猫键并复查；变不了猫=法力不足 → 先不开打，等回蓝）→ 起手按 `c` 精灵火前先确认目标框里真的选中了怪（没选中先 Tab / 鼠标左键点名字板，`ensure_target_for_c`，还是没选中就不按 `c`；之后 12s 内不往前走，等拉到的怪自己跑过来）→ 同一轮开始按 **`4` 爪击×4 → `2` 凶猛撕咬×1** 循环出招（不再按 `1` 宏，也不停在起手后等截图/模型反馈）；每 40s 补一次 `c` 精灵火（近战够不着/朝向不对时游戏只有语音提示、战斗记录里没有文字，不再解析距离/朝向报错；目标死亡后按刚脱战处理，停止后退/攻击去拾取）；拉怪等待期（12s）内/刚进战斗 3s 内如果不小心挨打且怪远、HP 低 → 先变人形回血；战斗中不主动往前走，只有疑似远程怪（连击点=0 + 未贴身接触 + 目标在正前方 + 持续掉血 + 名字板窄 ≤`combat.far_plate_width` + 一直打不中）才小步靠近；目标有连击点则全程不前进
3. **检测到战斗状态立刻连续做三个动作（绝不等模型/截图）**：① 人形/熊 → 变猎豹；② 最近 10s 内挨过打（`COMBAT_BACK_LATCH_SEC`，不是 3s）且怪物还没掉血，**或 44442 循环按了 ≥3 次但战斗记录连续 `combat.clog_silent_sec`（默认 6s）没有任何关联记录（怪在背后/没选中，`clog_silent_back`）** → 边按当前循环技能边按 `S` 后退（**直到怪物掉血/战斗记录重新出现关联记录为止，不限步数**）；③ 紧接着起手精灵火 + 按当前循环技能（`4`×4 → `2`×1）。怪物一掉血（`mob_losing_hp`，`combat.back_hold_sec` 默认 4s）即停止后退原地打；没在挨打/怪在远处时只按循环技能；**战斗中不主动往前走**（进入战斗 3s 内绝不往前；够不着且怪远、HP 低 → 先变人形回血；只有连击点=0 + 未贴身接触 + 目标在正前方 + 持续掉血 + 名字板窄 + 一直打不中 + 不在回血 → 疑似远程怪才小步 `500ms` 靠近）；技能间隔 = 技能条 GCD + 80ms（`config.json` 的 `combat.attack_gcd_ms` / `gcd_margin_ms`），精灵火占 `combat.spell_gcd_ms`（默认 1500ms）法术 GCD，不按空
4. 目标死亡（目标框显示“死亡”/红血条空了，或 OCR 战斗记录“X死亡了/你杀死了X” → 刚脱战；除非还在持续掉血 = 多怪则继续反击）→ 先判断要不要回血 → **快速直发右键拾取**（自动拾取一直开着：≤6 个最可能点位、每点 0.28s，不需要聊天框确认）→ 查任务是否还差 → 继续找 / 换刷新点 / 逃跑
5. **任务进度判断**：脱战空档读任务日志进度（启动 / 击杀后 / 每 `quest.progress_refresh_sec` / 换刷新区域前），只打未完成的怪、只去未完成怪的刷新区域；整圈没怪要换区或 Tab 到的全是已完成怪时，读一次当前地图坐标，若不在未完成怪刷新区域（离最近未完成区域 > `quest.area_near_radius` 格）→ 日志明确提示并直接前往最近的未完成区域；全部目标怪完成 → 结束自动打怪
6. 战斗中 HP < 30% 且目标 HP > 90% → `NumLock` 自动奔跑至脱战，再回血；目标已掉血则优先打完
6. **脱战确认前绝不变回人形加血**；完全脱战（启动/战斗结束/逃跑后/脱战且最近 2s 无战斗信号）时若 HP < 90% 或常驻 buff 到期（野性印记每 28 分钟 / 荆棘术每 9 分钟）→ **同一次人形态会话**：变人形 → 选自己 → 按 `1` 回血（需要时）→ 顺带按 `6`、`g` 补到期 buff → `Esc` → 只变回一次猎豹（不再来回变身）

---

## 环境准备（Windows）

| 组件 | 作用 | 检查方式 |
|---|---|---|
| NOCA controllers `v0.0.1` | 接收键鼠/截图 HTTP 请求（`localhost:8000`） | `python -W ignore cfg.py` 的 `noca_dir`；`python -c "import noca; print(noca.foreground())"` |
| Ollama + `qwen3-vl:4b-instruct-q4_K_M` | 看截图做 OCR（任务名、怪物名、坐标、进度） | `curl http://127.0.0.1:11434/api/tags` |
| Python 3.11+ | 运行脚本 | `python -V` |
| faster-whisper small | 语音指令的本地中英识别 | `models/faster-whisper-small/model.bin` 存在 |
| 水豚乐园客户端 | 游戏本体（进程 `Wow.exe`，**客户区 1234×1023**） | `python -c "import noca; print(noca.game_window())"` |
| pfQuest / pfQuest-turtle | `pfdb.py` 读取任务、目标怪、刷新坐标 | `python -W ignore pfdb.py` |
| ShaguPlates | 姓名板样式（粉红条 + 右侧黑边 + 精英后缀） | 游戏内姓名板可见 |
| 麦克风（可选） | `voicecmd.py` 语音听写 | 无也可手动打字 |

> 所有路径都写在仓库根目录的 [`config.json`](#配置-configjson) 里，改完用 `python -W ignore cfg.py` 检查。

### 1. 安装并启动 NOCA controllers

1. 取得 `noca-controllers-windows-v0.0.1` 发行包，解压到例如 `D:\Programs\noca-controllers-windows-v0.0.1`：
   ```text
   noca-controllers-windows-v0.0.1\
     browser_controller.exe  computer_controller.exe  terminal_controller.exe
     run_executables.bat     start-noca.bat           stop-noca.bat
     credentials\            service-auth-token  server-cert.pem  server-key.pem
   ```
   仓库里的 [`noca-controllers/`](noca-controllers/) 存放了该发行包自带的两个启停脚本原样副本（`start-noca.bat`、`stop-noca.bat`），缺文件时可拷回去对照。
2. 启动（双击或在 cmd 中运行）：
   ```bat
   cd /d D:\Programs\noca-controllers-windows-v0.0.1
   start-noca.bat
   ```
   - `start-noca.bat` 会设置 `NOCA_SERVICE_AUTH_TOKEN_FILE` / `NOCA_SERVICE_TLS_*_FILE` 等环境变量，再调 `run_executables.bat` 依次拉起 **8000 Computer Interaction**、**8001 Browser Use**、**8002 Terminal Use** 三个服务；若 8000/8001/8002 已在监听则直接退出（不会重复重启）。
   - 停止：`stop-noca.bat`（按进程名结束三个 controller）。
   - 第一次运行若弹出 Windows 防火墙提示，允许「专用网络」即可；这些服务只应监听本机回环，不要映射到公网。
3. 验证端口与权限：
   ```powershell
   netstat -an | findstr ":8000 "
   python -W ignore -c "import noca; print(noca.BASE, len(noca.TOKEN)); print(noca.foreground())"
   ```
   能打印 `https://localhost:8000 43` 以及一个窗口句柄即正常（token 从 `credentials\service-auth-token` 读取，自签证书为 `credentials\server-cert.pem`）。
4. 安装位置不同：修改 `config.json` 的 `paths.noca_dir`（或环境变量 `NOCA_DIR`）；凭据在别处时用 `NOCA_CRED_DIR` / `NOCA_TOKEN_FILE` / `NOCA_CA` 单独指定。

### 2. 安装 Ollama 并拉取视觉模型

```powershell
# 安装 Ollama for Windows 后（默认监听 127.0.0.1:11434）
ollama pull qwen3-vl:4b-instruct-q4_K_M
ollama serve            # 若托盘版已在运行则无需重复
curl http://127.0.0.1:11434/api/tags     # 应列出 qwen3-vl:4b-instruct-q4_K_M
```

- 模型约 3GB，需独显显存 ≥ 4GB 左右；CPU 推理也能跑，但每次 OCR 会很慢。
- 换模型 / 换地址：改 `config.json` 的 `paths.ollama_model` / `paths.ollama_host`（或 `OLLAMA_MODEL` / `OLLAMA_HOST`）。
- 语音识别会借用 Ollama 目录里的 CUDA 运行库（默认 `D:/Programs/Ollama/lib/ollama/cuda_v12`、`D:/Programs/Ollama/lib/ollama`）。Ollama 装在别处时把 `paths.whisper_cuda_dirs` 改成实际路径；实在没有 GPU 库则把 `paths.whisper_device` 设为 `"cpu"`（能跑，但一句要 5–10 秒）。

### 3. 安装 Python 依赖

```powershell
cd /d <仓库目录>\noca-agent
python -V                 # 3.11+（实测 3.13）
pip install -r requirements.txt
```

- 必需：`Pillow`、`numpy`、`SoundCard`、`faster-whisper`、`huggingface_hub`
- 可选：`pypinyin`（任务名同音字容错）、`opencc-python-reimplemented`（繁简转换，需取消 requirements 注释）、`pywin32`（只用于合成测试音）
- **战斗记录文字识别（自动打怪 `farm.py` 推荐；桥接事件不可用时的回退）**：本地轻量 OCR RapidOCR（离线 CPU，每帧约 2s，后台线程跑；没装也能跑，只是无法从战斗记录文字判断输出/受击/朝向报错）。**`bridge.mode=on` 且 `bridge.clog_events=true` 时战斗记录由 NocaBridge 插件事件提供，不需要装 OCR、也不会启动 OCR 线程**：
  ```
  pip install --target .pydeps rapidocr_onnxruntime opencv-python-headless pyyaml pyclipper
  ```
  装在项目下的 `.pydeps/`（已 `.gitignore`），`farm.py` 启动时把 `.pydeps` 插到 `sys.path` 最前面加载（避免系统里不完整的包抢占）；不想装可删掉 `.pydeps`。
  - **`.pydeps` 里的二进制扩展（pyclipper/shapely 等 `.pyd`）与 Python 小版本绑定**：用哪个解释器跑 `farm.py`，就要用同一个解释器装（例如 `python` 是 3.13、`py -3.12` 是 3.12，两个都用就各装一次：`py -3.12 -m pip install --upgrade --target .pydeps pyclipper shapely`）。装错版本时日志会写 `! 战斗记录文字识别不可用…No module named 'pyclipper._pyclipper'`，此时只降级为“靠掉血/目标掉血判断战斗”，不影响回血/打怪。
- 验证：`python -W ignore cfg.py` 能正常输出配置表。

### 4. 下载语音识别模型（不用语音可跳过）

```powershell
python -c "from huggingface_hub import snapshot_download; snapshot_download('Systran/faster-whisper-small', local_dir='models/faster-whisper-small')"
```

- 约 483 MB，`models/` 已在 `.gitignore`，不入库。
- 访问 HuggingFace 不便时先 `$env:HF_ENDPOINT='https://hf-mirror.com'` 再执行。
- 若启动报 `preprocessor_config.json` 相关错误，把该文件内容改为：
  ```json
  {"chunk_length": 30, "feature_extractor_type": "WhisperFeatureExtractor", "feature_size": 80, "hop_length": 160, "n_fft": 400, "nb_max_frames": 3000, "padding_side": "right", "padding_value": 0.0, "return_attention_mask": false, "sampling_rate": 16000}
  ```
- 快速验证：`python -W ignore stt.py --seconds 6`（对着麦克风说一句话，返回识别文本）；或 `python -W ignore stt.py --file some.wav`。

### 5. 准备游戏客户端与插件

1. **游戏目录**：水豚乐园（`Wow.exe`），把路径写进 `config.json` → `paths.wow_dir`（默认 `D:\Games\TurtleWoW`）。
2. **必需插件**（放入 `Interface\AddOns\`）：
   - `pfQuest` 与 `pfQuest-turtle`：`pfdb.py` 直接解析其 `db\quests*.lua`、`db\units*.lua`（任务目标、怪物刷新点、NPC 名称与坐标）。没有它们仍可用 `farm.py --mob 怪名`，但 `--quest` / `--quest-id`、`找npc交任务：[任务名]` 不可用。
   - `ShaguPlates`：姓名板样式（粉红血条 + 右侧纯黑 + 等级区精英后缀 `+ / R+ / R`），`farm.py` 的姓名板/精英检测按它适配。
   - `NocaBridge`（可选、强烈推荐）：`AddOns\NocaBridge\` 单 Lua 插件，把战斗/目标/距离/坐骑/坐标/连击点/形态/buff 写到 `CustomData\noca_state.json`，供 `bridge.py` 读取（见「NocaBridge 插件与桥接协议」）。**新装插件需重启游戏一次**；没装/没收到快照时脚本自动沿用原视觉/OCR，不影响使用。
3. **窗口与画面**：
   - 游戏设为**窗口化**，客户区必须为 **1234×1023**（本仓库所有截图裁剪坐标、血条/姓名板像素阈值都按它标定；桌面偏移 `(0,6)` 时全屏窗口在 1280×1024 桌面上正好是这个尺寸）。换分辨率或 UI 缩放需要重调 `farm.py` / `navigate.py` / `questrun.py` 顶部的像素常量。
   - 游戏语言：简体中文（OCR 提示词按中文写）；关闭会遮挡画面的插件提示。
   - 开启**名称板/敌对姓名板**（默认 `V` 循环切换，保证打怪时能看到怪头上的名字和血条）。
   - **保持游戏内“自动拾取”开启**（脚本默认按已开启处理：直发右键点中尸体即自动拾取全部，快速试 ≤6 个最可能点位，不再读聊天框确认；`--no-verify` 仅为兼容旧命令保留）。
   - 游戏窗口保持在前台（被别的窗口抢焦点时程序会尝试切回，切不回去则返回 `not_foreground` 停手）。
4. **按键**：程序默认按**游戏默认键位**操作——`W/S` 前进/后退、`A/D` 左右转向、`NumLock` 自动奔跑、`M` 世界地图、`Tab` 选最近敌人、`1` 人形态回血（猫形态输出不再用 `1`）、`4` 爪击 / `2` 凶猛撕咬（猎豹输出循环 4×4+2×1）、`C` 精灵火（起手 + 每 40s 补）、`F1` 选自己、`Ctrl+F1`/`Ctrl+F3` 形态切换、`6` 野性印记、`g` 荆棘术。
   - 启动时会**自动读取 `WTF\Account\<账号>\bindings-cache.wtf`**（`config.json` 里 `bindings.account` 留空 = 自动取最近修改的账号文件），把每个绑定动作映射成 NOCA 键名，所以你在游戏里改键位，脚本会跟着变。
   - 同一个动作绑了多个键（如 `W` 和 `↑` 都是 `MOVEFORWARD`）时，优先用与内置默认相同的那个，其次单字母/数字键。
   - 想强制指定某个键，就在 `config.json` 的 `keys` 里填（如 `"forward": "w"`）；`bindings.enabled` 设为 `false` 可完全忽略游戏绑定。

### 6. 环境自检

```powershell
python -W ignore cfg.py
```

输出应类似：

```text
配置文件: ...\noca-agent\config.json (已加载)

[paths]
  noca_dir           D:\Programs\noca-controllers-windows-v0.0.1
  wow_dir            D:\Games\TurtleWoW
  ollama_host        http://127.0.0.1:11434
  ollama_model       qwen3-vl:4b-instruct-q4_K_M
  whisper_dir        ...\noca-agent\models/faster-whisper-small
  ...

[bindings]
  文件: D:\Games\TurtleWoW\WTF\Account\<账号>\bindings-cache.wtf

[keys]  角色 → 生效键（来源）
  forward         w              游戏绑定
  backward        s              游戏绑定
  turn_left       a              游戏绑定
  turn_right      d              游戏绑定
  autorun         numlock        游戏绑定
  ...
```

- `[bindings]` 显示「未找到」时，按键会回退到 `config.json` 的 `keys` 或内置默认（仍然可用，只是游戏改键不会同步）。
- 再确认一次游戏窗口：`python -W ignore -c "import noca; print(noca.game_window())"`，返回的 `visible_rect` 末尾两项应为 `1234, 1019` 左右（客户区宽 1234）。

---

## 配置（config.json）

仓库根目录的 [`config.json`](config.json) 是唯一的环境配置文件（路径、模型、按键）；环境变量（兼容旧用法）优先级更高。
> 注意区分：`config.json` = **环境配置**；`farm.json` = `farm.py --config` 用的**单次运行参数**示例，两者无关。

```json
{
  "paths": {
    "noca_dir": "D:\\Programs\\noca-controllers-windows-v0.0.1",
    "wow_dir": "D:\\Games\\TurtleWoW",
    "ollama_host": "http://127.0.0.1:11434",
    "ollama_model": "qwen3-vl:4b-instruct-q4_K_M",
    "whisper_dir": "models/faster-whisper-small",
    "whisper_cuda_dirs": ["D:/Programs/Ollama/lib/ollama/cuda_v12", "D:/Programs/Ollama/lib/ollama"],
    "whisper_device": "auto"
  },
  "game": { "process": "Wow.exe" },
  "bindings": { "enabled": true, "account": "", "file": "" },
  "keys": { "forward": "", "backward": "", ... }
}
```

### 路径 / 服务

| 配置项 | 环境变量 | 默认 | 说明 |
|---|---|---|---|
| `paths.noca_dir` | `NOCA_DIR` | `D:\Programs\noca-controllers-windows-v0.0.1` | NOCA 安装目录（从中找 `credentials/`） |
| `paths.wow_dir` | `WOW_DIR` | `D:\Games\TurtleWoW` | 游戏目录（`pfdb.py` 读 `Interface/AddOns`） |
| `paths.ollama_host` | `OLLAMA_HOST` | `http://127.0.0.1:11434` | Ollama 地址 |
| `paths.ollama_model` | `OLLAMA_MODEL` | `qwen3-vl:4b-instruct-q4_K_M` | 视觉 / OCR 模型 |
| `paths.whisper_dir` | `WHISPER_DIR` | `models/faster-whisper-small`（相对本目录） | 语音模型目录 |
| `paths.whisper_device` | `WHISPER_DEVICE` | `auto` | `auto`=优先 GPU；`cpu`=强制 CPU |
| `paths.whisper_cuda_dirs` | `WHISPER_CUDA_DIRS`（分号分隔） | Ollama 自带 `cuda_v12` 目录 | STT 借用的 cuBLAS/cuDNN 目录 |
| `game.process` | — | `Wow.exe` | 游戏进程名 |
| `bindings.enabled` | — | `true` | 是否从游戏 `bindings-cache.wtf` 读取按键 |
| `bindings.account` | — | `""` | 指定账号目录名；留空 = 取最近修改的 |
| `bindings.file` | — | `""` | 直接指定 `bindings-cache.wtf` 路径 |

### 聊天框 tab（`chat`）

| 配置项 | 默认 | 说明 |
|---|---|---|
| `chat.auto_select_combat_log` | `true` | `farm.py` 启动后、暂停恢复后自动左键点一次聊天框“战斗记录”tab（用户接管游戏时可能切到综合/团队 tab，战斗记录 OCR 只认“战斗记录”）；`bridge.mode=on` 用插件事件时自动跳过 |
| `chat.combat_log_tab_x` | `122` | “战斗记录”tab 中心的窗口**客户区** x 坐标（按 1243x1025 校准；换 UI 布局/分辨率/聊天框位置时改） |
| `chat.combat_log_tab_y` | `752` | 同上，y 坐标 |

点击优先用直接鼠标事件（`SetCursorPos + mouse_event`，不依赖 NOCA），窗口不在前台/失败才回退 NOCA `/mouse/click`；点击前会把游戏窗口切回前台。

### 状态桥 NocaBridge（`bridge`）

插件把实时游戏状态写进 `<wow_dir>\CustomData\noca_state.json`，`bridge.py` 读取后供 `farm.py` / `questrun.py` 使用。
`mode` 默认 `shadow`（只输出 `[桥接影子] … | 视觉 … ✓一致/⚠差异` 对比日志，不改任何行为）；确认一致后改为 `on`
（HP / 目标 / 连击点 / 形态 / 战斗 / 坐标优先用桥接，**战斗记录 OCR 由插件 `clog` 事件替代**；快照过期或读不到自动回退旧视觉/OCR——OCR 线程会惰性启动）。

| 配置项 | 默认 | 说明 |
|---|---|---|
| `bridge.enabled` | `true` | 是否启用桥接；`false` 完全停用（不读文件、不发命令） |
| `bridge.mode` | `"shadow"` | `shadow`=只对比日志；`on`=使用桥接数据（含 `clog` 战斗记录事件替代 OCR）；`off`=同停用 |
| `bridge.clog_events` | `true` | `mode=on` 时用插件 `clog` 事件（hurt/hit/miss/death）替代战斗记录 OCR；`false` = 即使 `mode=on` 也继续用 OCR |
| `bridge.events_max` | `32` | 启动时下发给插件的 `events_max`（快照保留最近事件条数 4~64，战斗记录事件较密故比插件默认 24 大） |
| `bridge.state_file` | `""` | 留空 = 自动按顺序找 `CustomData/noca_state.json`、`Imports/noca_state.txt` |
| `bridge.cmd_file` | `""` | 留空 = `CustomData/noca_cmd.txt`（反向命令通道） |
| `bridge.timeout_sec` | `1.5` | 快照文件多久没更新算过期（过期即回退旧逻辑） |
| `bridge.log_interval_sec` | `5.0` | 影子对比日志间隔（秒） |
| `bridge.rate_in` / `bridge.rate_out` | `0.1` / `0.3` | 启动时通过反向命令 `set` 下发给插件：战斗内 / 脱战写快照间隔（秒） |
| `bridge.facing_use` | `false` | `true` 时寻路直接用桥接朝向（需先用对照日志校准下面两项） |
| `bridge.facing_sign` / `bridge.facing_offset_deg` | `1` / `0.0` | `heading = sign × GetPlayerFacing() + offset` |

**已完成接入（`mode=on` 时生效）**：

- `farm.py`：自身 HP、目标 HP、目标是否选中、连击点 `GetComboPoints`、形态 `GetShapeshiftForm`、`UnitAffectingCombat` 战斗状态、坐标 `read_position`；
  另外 `player_hurt` 事件直接记“正在挨打”（`last_hurt_ts`/`hurt_hist`），不用等视觉模型或战斗记录 OCR；
  **`clog` 事件（hurt/hit/miss/death）完全替代战斗记录 OCR**：`farm.py` 不再启动 OCR 线程、不点“战斗记录”聊天 tab，
  同一套 `last_hurt_ts / hit_ok / silent_since / last_death_log_ts` 逻辑照常消费插件事件（回血会话的 `attacked()` 也优先看桥接事件，
  只查看共享缓冲不消费，事件仍留给主循环处理）。快照过期/插件没加载时自动停用桥接事件并惰性启动 OCR 回退。
- `questrun.py`：`read_pos` 直接用桥接坐标（不再开图/悬停/OCR，导航每轮更快更稳）；`nav_to` 起点优先用桥接坐标；
  `align_to_target` 在有 `GetPlayerFacing` 时打一行 `🧭 桥接朝向对照 … vs 实测 … → 差 …` 供校准（校准后设 `facing_use=true` 免去“走一步测朝向”）。

### 任务进度（`quest`）

| 配置项 | 默认 | 说明 |
|---|---|---|
| `quest.progress_enabled` | `true` | 读任务日志 OCR 任务进度：把已完成的目标怪从名字校验里去掉；刷新点/区域只取未完成怪；全部完成则结束自动打怪 |
| `quest.progress_refresh_sec` | `60` | 定时重读任务进度的间隔（秒） |
| `quest.progress_kill_cooldown_sec` | `20` | 击杀后至少间隔这么久再读进度（避免每杀一只都读） |
| `quest.area_near_radius` | `10.0` | 当前坐标到最近未完成怪刷新区域的距离（格）：超过它算“不在需要打的任务怪区域”→ 直接前往最近的未完成区域 |

读进度时按任务日志键（`keys.quest_log`，默认 `l`）打开任务日志 → 全屏截图 RapidOCR → 解析 “已杀死X：n/m（完成）/ X n/m” 进度行 → 再按一次 `l` 关闭；若按第一下后画面里没有任务日志（说明原本开着被关掉了）会自动再按一次重读。读不到/OCR 不可用就保持原目标继续打，不会误停。任务进度变化后 `visited` 重置，区域列表按未完成怪的刷新点重新聚类。

另外几个 NOCA 连接项不走 `config.json`，仍用环境变量：`NOCA_CRED_DIR`（凭据目录，默认 `<noca_dir>\credentials`）、`NOCA_TOKEN` / `NOCA_TOKEN_FILE`、`NOCA_CA`、`NOCA_BASE`（默认 `https://localhost:8000`）。

### 动作按键（`keys`）

`keys` 每个角色的值留空表示「自动」；填写则**强制**使用该键（可写 `a`、`1`、`ctrl+f3` 等，大小写不限）。
自动顺序：**游戏绑定（`bindings-cache.wtf`）→ 内置默认**。

| 角色 | 对应游戏绑定动作 | 内置默认 | 用途 |
|---|---|---|---|
| `forward` | `MOVEFORWARD` | `w` | 前进 / 靠近目标 |
| `backward` | `MOVEBACKWARD` | `s` | 后退（怪贴脸/找回来） |
| `turn_left` | `TURNLEFT` | `a` | 左转（把目标转回正前方） |
| `turn_right` | `TURNRIGHT` | `d` | 右转（同上 / 找怪转圈） |
| `autorun` | `TOGGLEAUTORUN` | `numlock` | 自动奔跑（寻路） |
| `jump` | `JUMP` | `space` | 卡住时跳一下 |
| `sprint` | —（用户自定义） | `h` | 原野疾驰：人形态加速奔跑（`questrun.py` 寻路时按一次，右上角 buff 图标消失才再按） |
| `target_nearest` | `TARGETNEARESTENEMY` | `tab` | 选中最近的敌人 |
| `target_self` | `TARGETSELF` | `f1` | 选中自己（回血） |
| `map` | `TOGGLEWORLDMAP` | `m` | 开关世界地图 |
| `quest_log` | `TOGGLEQUESTLOG` | `l` | 开关任务日志（读任务进度：哪些任务怪已打完/没打完） |
| `attack` | `ACTIONBUTTON1` | `1` | 人形态治疗（回血按这个键；猎豹形态输出不再按 1） |
| `combo_claw` | `ACTIONBUTTON4` | `4` | 猎豹形态：爪击（循环里连按 4 次攒连击点） |
| `combo_bite` | `ACTIONBUTTON2` | `2` | 猎豹形态：凶猛撕咬（4 次爪击后按 1 次消耗连击点） |
| `heal1` | `ACTIONBUTTON2` | `2` | 其它回血技能 1（可选） |
| `heal2` | `ACTIONBUTTON3` | `3` | 其它回血技能 2（可选） |
| `pull` | `ACTIONBUTTON8` | `c` | 精灵火：起手拉怪 + 战斗中每 40s 补一次（`combat.faerie_interval_sec`） |
| `form_bear` | `SHAPESHIFTBUTTON1` | `ctrl+f1` | 熊形态（与 `form_bear` 再按一次取消 → 人形） |
| `form_cat` | `SHAPESHIFTBUTTON3` | `ctrl+f3` | 猎豹形态（再按一次取消 → 人形） |
| `form_travel` | `SHAPESHIFTBUTTON4` | `ctrl+f4` | 旅行形态（保留） |
| `buff_motw` | `ACTIONBUTTON6` | `6` | 德鲁伊：野性印记（常驻 buff） |
| `buff_thorns` | —（不查游戏绑定） | `g` | 德鲁伊：荆棘术（常驻 buff） |
| `buff_mage_intellect` | — | `""`（空=停用） | 预留：法师常驻 buff |
| `buff_warlock_1` | — | `""`（空=停用） | 预留：术士常驻 buff |

`buff_thorns` 不读取游戏绑定：缓存里 `G` 可能绑着 `TARGETLASTHOSTILE` 之类动作，所以直接按角色名取内置默认 `g`（要改就在 `keys.buff_thorns` 里填）。

> 说明：`Esc`（清目标 / 关菜单）与全局热键 `Alt+C`（语音弹窗）、`Alt+Z`（暂停）不参与这套映射。
> 注意游戏默认 `Alt+Z` 是「隐藏界面」，而 `Alt+Z` 被我们的全局暂停热键拦截，按下只切换暂停、不会隐藏界面。

### 常驻 buff（`buffs`）

`config.json` 的 `buffs.enabled` 总开关，`buffs.list` 是调度列表。`farm.py` 在**没有活目标、不在战斗、不欠拾取**的脱战空档检查：距上次补超过 `interval_sec` 就补；补的时候若 `requires_humanoid` 为真会走 `human_self_care`：变人形 → `F1` 选自己 → 按顺序按键（中间等 1.5s GCD）→ `Esc` 清目标 → 变回猎豹。**和脱战回血共用同一次人形态会话**：回血时（`buff_care_plan`）默认把 `requires_humanoid` 的常驻 buff 全部带到同一次人形态里，在回完血后、变回猎豹前顺带一起按完（不管到期与否/启动缓冲/是否欠拾取；`buffs.refresh_with_heal=false` 可改回只带到期的）；只补 buff 不回血时才按到期判断 + 窗口门槛，也只变一次人形、只变回一次猎豹。

| 字段 | 说明 |
|---|---|
| `name` | 显示名（同时作为调度记录键） |
| `cls` | 职业标记（`druid` / `mage` / `warlock` …，仅供识别） |
| `role` | 对应 `cfg.py` 的按键角色；`keys` 里填键可覆盖 |
| `key` | 直接写键（`role` 为空或取不到键时生效） |
| `interval_sec` | 多久补一次（秒）；野性印记 30 分钟 → 1680，荆棘术 10 分钟 → 540 |
| `requires_humanoid` | 是否需要先变人形再施放（德鲁伊在猫/熊形态不能施放） |
| `enabled` | 是否启用该条 |

**默认已启用**：野性印记（`6`）、荆棘术（`g`）。**预留位**：法师 / 术士条目默认 `enabled: false` 且未配键——后面定了是什么 buff、在哪个键上，只要把 `keys` 和对应条目的 `key`/`role` 填好、`enabled` 改 `true` 即可，不用改代码。
> 说明：目前是**按时间补**（在 buff 到期前提前刷新）。若被驱散/死亡复活导致提前消失，最迟会等到下一次 `interval_sec` 到期才补上。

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
:: 按任务名（支持 [ ]、错别字、同音字；可多个 --quest 并行收集目标怪）
python -W ignore farm.py --quest "[冬泉熊怪的威胁]" --max-seconds 1800
python -W ignore farm.py --quest "[冬泉熊怪的威胁]" --quest "[讨厌的蝙蝠]" --max-seconds 1800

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
| `--quest 名称` | 按任务名查目标怪与刷新坐标（支持 `[ ]`、错别字、同音字；可重复指定多个任务并行） |
| `--quest-id ID` | 按任务 id 查目标怪与刷新坐标（`pfdb.py` 读 pfQuest Lua 数据） |
| `--mob 名字` | 目标怪名字或 id，可重复 / 逗号分隔 |
| `--config FILE` | JSON 配置（优先级低于命令行） |
| `--max-seconds N` | 最多运行时长（暂停时间不计入） |
| `--no-name-check` | 关闭目标名 OCR 校验（默认只打配置的任务怪） |
| `--no-verify` | 兼容旧参数（拾取已改为快速直发右键，不再读聊天框确认） |
| `--no-heal` / `--heal-hp 0.90` | 关闭脱战回血 / 修改回血阈值 |
| `--no-buff` | 关闭脱战自动补常驻 buff（默认按 `config.json` 的 `buffs.list` 补） |
| `--walk-ms` / `--travel-walk-ms` / `--travel-iters` | 找怪、转场步长 |
| `--stop-ms N` | 调试：只跑 N 毫秒就退出 |

### 语音 / 自然语言控制台

```bat
:: 常驻：Alt+C 弹窗（语音听写 / 打字），Alt+Z 暂停/恢复
python -W ignore voicecmd.py --listen

:: 不弹窗，直接执行一条命令
python -W ignore voicecmd.py "找npc交任务：[杀戮的理由]"
python -W ignore voicecmd.py -c "找npc交任务 [讨厌的蝙蝠]"
python -W ignore voicecmd.py -c "去做任务 [哈米亚的请求]"

:: 先执行一条自然语言指令，再进入常驻监听（Alt+C 仍可用）
python -W ignore voicecmd.py --listen -c "去 77,58"
```

支持的指令（中文 / 英文均可，语音识别有错字也能容错）：

| 说法 | 动作 |
|---|---|
| `去做任务 [哈米亚的请求]` / `do quest [xxx]` | 查 pfQuest 任务**目标怪刷新区域**（击杀目标 + 物品目标的掉落怪）→ 寻路到离当前位置最近的区域 → **到位后自动启动 `farm.py` 打这个任务** |
| `去任务区域 [哈米亚的请求]` / `quest area [xxx]` | 同上，但**只前往区域**、到位后不自动打怪 |
| `找npc交任务：[杀戮的理由]` / `turn in quest [xxx]` | 查 pfQuest 找交任务 NPC → 打开地图 → 寻路过去 |
| `找npc：纳萨诺斯·凋零者` / `find npc xxx` | 查 NPC 坐标并寻路过去 |
| `打怪：毒性瘟疫蝙蝠, 巨型瘟疫蝙蝠` / `farm xxx` | 启动自动农场 |
| `打怪：[冬泉熊怪的威胁] [讨厌的蝙蝠]` / `farm [任务A] [任务B]` | 按任务名自动农场，多个任务并行（目标怪合并） |
| `去 77,58` / `go to 7758` | 寻路到地图坐标 |
| `回血` / `heal` | 立即执行回血流程 |
| `停` / `stop` | 停止当前任务 |

- **物品收集类任务也能做**：`pfdb.quest_mobs()` 除了击杀目标（`obj.U`），还会把物品目标（`obj.I`）在 `db/items*.lua` 里的**掉落来源怪**算进目标怪（例如 `[哈米亚的请求]` 的目标物品“哈米亚的钥匙”掉自“渗透者哈米亚”），所以 `去做任务` / `打怪：[任务名]` 不再只支持击杀类任务。
- 任务区域按刷新点聚类（半径 4.5 格，只取刷新点最多的地图），执行时读一次当前地图坐标选**最近**的区域；完全没有目标怪刷新点的任务（纯对话/纯对象）会退回“任务目标对象 / 接任务 / 交任务”坐标并写明。目标区域离当前坐标 > 60 格时会提示可能不在同一张地图。

- 语音模型自动判别中英文；中间结果实时覆盖显示，断句后定稿追加。
- 一旦手动改过编辑框，后续语音不再覆盖输入内容（状态栏仍显示听到的文字）。
- **Alt+C 弹窗打开即暂停自动任务**（`logs/typing.flag`）：`farm.py` / `questrun.py` 在 `wait_if_paused()` 停住不再发按键，也不再把游戏窗口切回前台；按 `Enter` 执行 / `Esc` 取消后自动恢复。若此前已用 `Alt+Z` 手动暂停，关闭输入框后仍保持暂停。
- 关闭输入框后回描焦点由弹窗自行保护：若残留的自动动作把 `Wow.exe` 切回前台，会立刻把输入框拉回前台并聚焦。
- `python -W ignore nlcmd.py --dry "找npc交任务：[杀路的理由]"` 只解析、不操作游戏，适合调试；`nlcmd.py` 同样支持 `-c "..."`。

### 手动暂停 / 恢复

```bat
python -W ignore pausectl.py --status
python -W ignore pausectl.py --pause
python -W ignore pausectl.py --resume
python -W ignore pausectl.py --toggle
```

运行 `voicecmd.py --listen` 时 **Alt+Z** 已全局绑定，无需另起监听。
手动暂停状态保存在 `logs/paused.flag`；Alt+C 输入框的临时暂停单独保存在 `logs/typing.flag`（输入框关闭自动清除，异常残留可用 `python pausectl.py --typing-resume` 清理）。`farm.py` / `questrun.py` 每轮都会调用 `pausectl.wait_if_paused()`。`farm.py` 在暂停 ≥1s 恢复后会自动重新点开聊天框“战斗记录”tab（暂停期间手动切过 tab 也能继续 OCR 战斗记录；`bridge.mode=on` 用插件 `clog` 事件时不依赖聊天 tab，自动跳过）。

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

## NocaBridge 插件与桥接协议（v1）

`Interface\AddOns\NocaBridge\`（`NocaBridge.toc` + `NocaBridge.lua`，无依赖，约 770 行）把实时游戏状态与战斗记录事件写成 JSON 文件；
`bridge.py` 读取并对外提供 `in_combat()` / `target_*()` / `pos()` 等接口；`farm.py` / `questrun.py` 由 `bridge.mode` 决定是否采用。

### 文件通道

| 文件（相对游戏根目录） | 方向 | 写入方式 | 说明 |
|---|---|---|---|
| `CustomData/noca_state.json` | 插件 → 脚本 | Nampower `WriteCustomFile(name, text, "w")`（临时文件+改名，原子） | 单行 UTF-8 JSON 快照；战斗中每 100ms、脱战每 300ms 覆盖写一次（事件触发时 ≥30ms 间隔立即写） |
| `Imports/noca_state.txt` | 插件 → 脚本 | Nampower/SuperWoW `ExportFile` 兜底（Nampower 不可用时） | 同内容；`bridge.py` 自动按顺序找这两个路径 |
| `CustomData/noca_cmd.txt` | 脚本 → 插件 | `bridge.send_cmd()` 先写 `.tmp` 再 `os.replace` | 反向命令；插件每 250ms `ReadCustomFile` 轮询，内容变化才处理 |

反向命令是单行 JSON（`id` 用于回执匹配，插件的回执写到快照 `cmd` 字段）：`{"id":17,"op":"ping"}`

| `op` | 参数 | 作用 |
|---|---|---|
| `ping` | — | 追加 `pong` 事件并在 `cmd` 字段回 `{"id","ok":1,"op":"ping"}` |
| `set` | `rate_in` / `rate_out`（秒） / `events_max`（条） | 调刷新节奏（`rate_in` 0.03~2、`rate_out` 0.05~5、`events_max` 4~64）；farm 启动时自动下发 |
| `dump` | — | 立刻写一次快照 |
| `off` / `on` | — | 暂停 / 恢复写快照（`off` 期间仍写最后一次回执） |

自定义命令：`/nocabridge`（或 `/nb`）`status | dump | on | off | ping`（聊天框打印状态）。
反向通道**不提供任何游戏操作**（按键/移动仍由 Python 通过 `keybd_event` 直接发），避免插件替脚本做决策。

### 快照（单行 JSON，示例已展开）

```json
{
 "v":1,"addon":"NocaBridge","ver":"1.1.0","seq":12873,"boot":"1735800000-12345","t":12345.68,"wall":1735800123,
 "caps":{"np":"4.2.0","sw":"1.5 by Balake","xp":1,"wf":"np","err":0},
 "player":{"name":"角色名","dead":0,"ghost":0,"hp":812,"hpmax":1000,"hp_pct":81.2,
   "power":120,"powermax":300,"ptype":"energy","lvl":60,"form":3,"form_name":"cat",
   "mounted":0,"mount_id":0,"combat":1,"combat_t0":12341.2,"moving":1,
   "x":34.28,"y":66.12,"geo":1,"zone":"悲伤沼泽","subzone":"","mapinfo":"",
   "facing":103.4,"facing_rad":1.80},
 "target":{"exists":1,"name":"缝合傀儡","guid":"0x…","hp":310,"hpmax":1000,"hp_pct":31.0,
   "dead":0,"combat":1,"can_attack":1,"lvl":58,"cls":"亡灵","class":"normal","cp":3,
   "dist":4.2,"melee":1,"p_behind":1,"t_behind":0,"tt_is_me":1},
 "loot":{"open":0,"items":0},
 "buffs":[{"id":963,"tex":"Interface\\Icons\\…","left":12.3}],
 "events":[{"seq":5521,"t":12341.2,"e":"combat_start"}],
 "cmd":{"id":17,"ok":1,"op":"ping"}
}
```

字段口径（都可以单独用）：

| 字段 | 来源 | 说明 |
|---|---|---|
| `player.combat` | `UnitAffectingCombat("player")` | 1=战斗中；`events` 里另有 `combat_start` / `combat_end`（毫秒级进出战斗时间） |
| `player.hp/hpmax/hp_pct` | `UnitHealth` / `UnitHealthMax` | 百分比 0~100（1 位小数） |
| `player.form/form_name` | `GetShapeshiftForm()` | 0=caster(人形) 1=bear 2=aquatic 3=cat 4=travel 5=moonkin 6=tree |
| `player.mounted/mount_id` | `GetUnitField("player","mountDisplayId")`（Nampower 2.8+） | >0 即坐骑状态，值为坐骑显示 ID |
| `player.x/y/geo` | `GetPlayerMapPosition("player")×100` | 0~100 地图坐标（与 pfQuest 刷新点同系）；`geo=1` 才有效（副本/读不到为 0，Python 回退旧坐标）。坐标读到 0,0 且世界地图没开时，插件限频调 `SetMapToCurrentZone()` 对齐 |
| `player.zone/subzone/mapinfo` | `GetRealZoneText()` / `GetSubZoneText()` / `GetMapInfo()` | 区域名；地图 id 由 Python 用 pfdb 的 zones 名表映射 |
| `player.facing/facing_rad` | `GetPlayerFacing()` | 原始弧度 + 换算成度（方向以实测校准，见下） |
| `target.exists/name/guid` | `UnitExists` / `UnitName` / `GetUnitGUID` | 当前目标（`exists=0` 时其他字段省略） |
| `target.hp/hpmax/hp_pct/dead/combat` | `UnitHealth*` / `UnitIsDead` / `UnitAffectingCombat("target")` | 目标血量与状态 |
| `target.cp` | `GetComboPoints("target")` | 连击点 0~5（不再靠像素判红点） |
| `target.dist` | `UnitXP("distanceBetween","player","target")` | 精确距离（码）；UnitXP 不可用时为 `null` |
| `target.melee` | `UnitXP("distanceBetween","player","target","meleeAutoAttack") == 0` | 1=真的够得着（近战范围内），不靠动作条数字颜色猜 |
| `target.p_behind` / `target.t_behind` | `UnitXP("behind","player","target")` / `UnitXP("behind","target","player")` | 玩家在怪背后 / 怪在玩家背后（被绕背），区分“背对”与“被绕背” |
| `loot.open/items` | `LootFrame:IsShown()` / `GetNumLootItems()` | 拾取框是否打开 |
| `buffs[]` | `GetPlayerBuffTexture/TimeLeft/ID` | 每个 buff 的 `id`（SuperWoW）、`tex`、`left` 剩余秒数 |
| `events[]` | 事件回调 | 最近 `events_max`（默认 24）条；`seq` 递增，Python 按 `seq` 去重；`t` 为 `GetTime()`（相对登录秒） |

事件类型：`hello`、`combat_start`、`combat_end`、`target_changed`、`player_hurt`（掉血，带 `hp/dmg`）、`player_dead`、`player_alive`、
`form_changed`、`loot_opened`、`loot_closed`、`zone_changed`、`pong`，以及 **`clog`（战斗记录事件，替代 OCR）**：
`{"seq":9001,"t":12341.9,"e":"clog","k":"hit|hurt|miss|death","s":"你击中缝合傀儡造成163点伤害。"}`。

#### `clog` 战斗记录事件（插件侧映射）

插件注册 1.12 的 `CHAT_MSG_*` 战斗记录事件（与聊天框当前显示哪个 tab 无关、与中文/英文客户端语言无关的“事件名方向”为主、文字为辅），
统一发成 `e="clog"`，`k` 与 `farm.py` 的 `classify_log_line` 完全一致（`s` 只用于日志展示，Python 只按 `k` 分类）：

| 客户端事件 | 触发 | 发成 |
|---|---|---|
| `CHAT_MSG_COMBAT_SELF_HITS` | 你近战/白字击中怪；也含摔落/溺水/营火自伤（文字带“你受到/你承受/you suffer/you take” → hurt） | `hit`（自伤为 `hurt`） |
| `CHAT_MSG_COMBAT_SELF_MISSES` | 你近战未命中/被闪躲/招架/格挡 | `miss` |
| `CHAT_MSG_COMBAT_CREATURE_VS_SELF_HITS` | 怪近战击中你 | `hurt` |
| `CHAT_MSG_COMBAT_CREATURE_VS_SELF_MISSES` | 怪没打中你（你闪躲/招架/格挡） | `miss` |
| `CHAT_MSG_SPELL_SELF_DAMAGE` | 你的伤害法术命中 / 被抵抗、未命中、闪躲 | `hit` / `miss`（文字含 闪躲/招架/格挡/未命中/抵抗/免疫/miss/dodge/parry/block/resist/evade/immune） |
| `CHAT_MSG_SPELL_CREATURE_VS_SELF_DAMAGE` | 怪的伤害法术打你 / 被你抵抗、闪躲 | `hurt` / `miss` |
| `CHAT_MSG_SPELL_PERIODIC_SELF_DAMAGE` | 你身上 DoT 跳伤害（带“伤害/damage/suffer”）；“你受到了…效果的影响”等 debuff 提示忽略 | `hurt` |
| `CHAT_MSG_SPELL_PERIODIC_CREATURE_DAMAGE` | 怪身上 DoT 跳伤害（你的月火等） | `hit` |
| `CHAT_MSG_SPELL_DAMAGESHIELDS_ON_SELF` | 荆棘术等伤害盾反弹伤害 | `hit` |
| `CHAT_MSG_COMBAT_HOSTILE_DEATH` | 附近敌对目标死亡（“X死亡了。/X dies.”） | `death` |
| `CHAT_MSG_COMBAT_MISC_INFO` | 仅当文字是死亡提示时 | `death` |
| `UNIT_HEALTH("target")` | 目标血量归零 / `UnitIsDead("target")`（同一 GUID 只发一次，不依赖聊天文字） | `death` |

`clog` 同一种 `k` 最短间隔 0.05s（同帧多段伤害合并成一条，避免刷满事件队列）；`/nb off` 暂停写快照期间也会停止转发 `clog`。

### Python 侧（`bridge.py`）

```powershell
python -W ignore bridge.py status          # 最新快照摘要（--json 打印原始 JSON）
python -W ignore bridge.py watch 10        # 连续 10 秒每秒打印一行
python -W ignore bridge.py ping            # 发 ping 等回执（验证反向通道）
python -W ignore bridge.py set rate_in=0.05 rate_out=0.2 events_max=32
python -W ignore bridge.py dump | off | on
```

接口：`bridge.get()` 单例 → `poll()`、`fresh()`（文件 mtime ≤ `timeout_sec`）、`ok()`（enabled + mode=on + fresh）、`use()`（enabled + 非 off + fresh）、
`in_combat()`、`hp_pct()`、`target_exists()`、`target_name()`、`target_hp_pct()`、`target_dead()`、`target_cp()`、`target_dist()`、`target_melee()`、
`target_player_behind()`、`target_target_behind()`、`pos()`、`zone()`、`form_name()`、`mounted()`、`facing()`、`buffs()`/`buff_ids()`/`has_buff_id(id)`、
`take_events(max_age=2.0)`、`send_cmd(op, wait=…)`。

### 校准朝向（可选）

`GetPlayerFacing()` 与寻路方位角（0=北、顺时针，`questrun.bearing`）的换算：`heading = facing_sign × facing + facing_offset_deg`。
默认 `facing_use=false`：寻路仍用“走一步实测朝向”，只在日志打 `🧭 桥接朝向对照 X°（GetPlayerFacing=…）vs 实测 Y° → 差 Z°`。
按一次导航日志的差值设好 `facing_sign`（1 或 -1）和 `facing_offset_deg`，再把 `facing_use` 改 `true`，寻路就不用试探走一步、直接按桥接朝向转。

### 首次启用步骤

1. 确认 `D:\Games\TurtleWoW\Interface\AddOns\NocaBridge\` 下 `NocaBridge.toc`、`NocaBridge.lua` 存在；**重启游戏客户端**（新插件目录需重启才加载；`/reload` 不行）。
2. 进世界后 `python -W ignore bridge.py status`：应显示 `文件 …\CustomData\noca_state.json（0.xs 前更新，新鲜）` 以及 HP/目标/坐标/区域；打一下怪再看「最近事件」应出现 `clog:hit` / `clog:hurt` / `clog:miss` / `clog:death`（`--json` 可看原始 `k/s`）。
3. `config.json` 的 `bridge.mode` 先保持默认 `shadow` 跑一场战斗，看日志 `[桥接影子] 桥接: … | 视觉: … ✓一致`（`事件=` 里会显示 `clog:hit` 等插件事件名）；确认一致后改成 `on` 重启 `farm.py`。
   切到 `on` 后启动日志会打印 `战斗记录来源：NocaBridge 插件事件 clog（mode=on，不启动战斗记录 OCR、不点聊天 tab）`，日志里“受到伤害 / 你击中目标 / 目标死亡”来自插件事件（毫秒级）；
   若启动时没收到快照或中途快照过期，会自动退回 OCR（日志提示 `战斗记录 OCR 已停用：改由 NocaBridge 插件事件 clog 接管` 或自动启动 OCR 线程）。
4. 没收到快照时，farm 启动日志会提示 `桥接 NocaBridge: 已启用（mode=…）但还没收到快照 …`，所有功能自动沿用旧视觉/OCR 逻辑。

## 目录结构

```text
noca-agent/
├── config.json      ⭐ 环境配置（NOCA/游戏/Ollama/语音模型路径 + 按键）
├── cfg.py           ⭐ 统一配置加载：config.json + 环境变量 + 游戏 bindings-cache.wtf
├── farm.py          ⭐ 自动农场主程序（打怪 / 拾取 / 回血 / 换点 / 逃跑）
├── questrun.py      ⭐ 按任务/NPC/坐标寻路的执行器（NumLock 奔跑 + A/D 纠偏）
├── voicecmd.py      ⭐ 语音/文字控制台（Alt+C 弹窗 + STT + 派发）
├── nlcmd.py         ⭐ 自然语言 → 结构化计划（中英文、错字容错）
├── bridge.py        ⭐ NocaBridge 状态桥读取端（读 CustomData/noca_state.json，发反向命令，CLI 诊断）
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
├── requirements.txt Python 依赖
├── noca-controllers/   NOCA v0.0.1 发行包的启停脚本副本
│   ├── start-noca.bat  启动 8000/8001/8002 三个 controller（设 token/TLS 环境变量后调 run_executables.bat）
│   └── stop-noca.bat   停止三个 controller
├── templates/       形态头像模板（humanoid / cat / bear / travel / aquatic）
├── NOTES.md         开发过程、实测标定与排错记录
└── README.md
```

运行时生成（已在 `.gitignore`）：`shots/`（调试截图）、`logs/`（日志与暂停标志）、`models/`（语音模型）、`test_audio/`、`audio_clips/`。

---

## 关键技术说明

- **NOCA 调用很慢，挂了也不能拖死主循环**：每个动作接口约 **2~3 秒**（动作后控制器会重新截屏并生成新的 `state_id`）。以前默认超时 40s × 3 次重试，NOCA 一旦挂起，单个请求会卡 2 分钟，主循环完全不动（日志里只有 `[界面] HP`，既不回血也不补 buff、不变人形）。现在：
  - `noca.call` 默认 `timeout=10s`、最多重试 2 次；`Chain.refresh` 用 `timeout=5s` 只试 1 次，失败后 15s 内不再等（直接按“NOCA 不可用”处理）；`Chain.key/hold` 超时也缩短到 8s 左右。
  - 回血/补 buff/形态切换的按键（`F1`、`1`、`6`、`g`、`Esc`、`Ctrl+F3`/`Ctrl+F1`）全部改为 **`keybd_event` 直发优先**（`press_key_fast`/`fast_hotkey`，毫秒级，窗口在前台即可用），直发不可用才回退 NOCA；NOCA 挂了照样能变人形、回血、补 buff。
  - 回血读血量只读界面后台线程的缓存（`ui_wait_hp` 等一帧 `ok_ts` 晚于读条结束的新结果，最多 12s，不抢模型锁、不自己同步发模型请求）；读不到新帧就跳过本轮、不误判。
  - 因此：
  - 攻击改为**技能循环**：猎豹形态不按 `1`（宏攒不上连击点），每次按循环里的下一个技能键——`4` 爪击 ×4 次 → `2` 凶猛撕咬 ×1 次 → 从 `4` 重新开始（`COMBO_KEYS`，按键角色 `combo_claw` / `combo_bite`）；每个技能间隔 = `combat.attack_gcd_ms`（猎豹默认 `1000`）+ `combat.gcd_margin_ms`（默认 `80`），由直接 `keybd_event` 毫秒级发出（不再等 NOCA 往返）；起手及每 `combat.faerie_interval_sec`（默认 `40s`）按 `c` 精灵火，之后等完 `combat.spell_gcd_ms`（默认 1.5s 法术 GCD）再继续循环；
  - 每个动作前必须重新 `GET /screenshot/` 拿新鲜 `state_id`，否则返回 `state_stale`（`mapnav.Chain` 自动刷新重试一次）。
- **战斗急反不走 NOCA**：检测到战斗状态后，变猎豹/按循环技能（`4`/`2`）/精灵火 `c`/按 `S` 后退用 `keybd_event` 直接发给前台游戏窗口（毫秒级，无需等 NOCA 的 2~3s 往返），技能之间按 `last_attack_ts` 严格隔 GCD+余量；人形/熊变猎豹也在同一轮紧接着完成。仅在窗口失焦/按键无法映射时才回退 NOCA。
  - 直发按键带**扫描码**（`MapVirtualKeyW` + `KEYEVENTF_EXTENDEDKEY`）且每次按下保持 `combat.key_hold_ms`（默认 `80ms`）：之前 `bScan=0` 且只按 `28~30ms`，1.12 客户端按帧采样经常整下丢失 → 自动按技能按空、攒不上连击点。
  - 每次直发前后/主循环每轮都调用 `fast_release_stuck`：无条件补发 `Ctrl/Shift/Alt` 的 KEYUP，并检查 `GetAsyncKeyState` 补发仍按住的技能键（`1/4/2/c`）和 `S` 松开（日志会写“发现按键卡住未松开”）；`fast_hotkey`/`fast_attack_step` 用 `try/finally` 保证一定松开，脚本结束再 `fast_release_all`。切窗口/热键中断丢 keyup 时修饰键卡在游戏里，之后按技能会变 `Ctrl+键` 或被忽略。
  - **变猎豹有 1.5s 公共冷却**（猫技能 GCD 只有 `1.0s`，`combat.form_gcd_ms` 默认 `1500`）：任何变猫路径都记 `note_cat_form()`，按技能前 `cat_gcd_wait()` 补足等待，变身完不会立刻按空。
  - **精灵火有 1.5s 法术 GCD**：按完 `c` 记 `spell_ts`，`spell_gcd_wait()` 等到 `combat.spell_gcd_ms`（默认 1500）+ 余量后再按 `4/2`，避免精灵火后的第一下技能被 GCD 吃掉。
- **渲染滞后 0.5~0.8s**：按完键立刻截图可能还是旧画面 → 转向/行走后 `sleep(0.75)`，找不到目标再重试抓图。
- **转向用 A/D 键盘**：右键拖拽极敏感（6px 就转 60~90° 且带俯仰），已废弃；实测 `d` 600ms ≈ 135°，即约 **4.4~5.5 ms/°**。`questrun.py` 用「前后两次坐标求方位差」闭环纠偏。**单次转向按键只按 ~`TURN_STEP_MS=100ms`**（`turn_press` 把一次转向拆成多步短按、每步间隔 60ms，`turn_towards`/主循环/避障绕行/逃跑都走它）——一次长按 600~850ms 实测误差极大（日志：右转 801ms 后实际朝向几乎没变，或转过头）。
- **坐标读取**：地图底栏的「玩家 x,y」**只有鼠标悬停在地图上才显示**；裁剪后送 qwen3-vl OCR。OCR 若出现「超速」跳变（位移 > 间隔×1.3+1.8 单位）直接当误读丢弃。
- **地图路线规划（找 NPC / goto 时）**：启动后**先沿直线朝目标走**，同时后台把世界地图截图裁出地图区，叠加 7 列（A-G，x 每 10 单位）× 8 行（1-8，y 每 12 单位）的青色网格并圈出起点 S/终点 T，发给 `qwen3-vl`（`think:false`，小图 JPEG）让它输出**相邻格子序列**（如 `["C6","D6","D7","C7","B7"]`）；相比让它直接报坐标，格子选择题更稳。解析后校验：首格=起点格、末格=终点格、每步上下左右相邻、总路程 ≤ 直线 3.2 倍（或 +30 单位）；只在拐弯格生成途经点（格中心），最后用真实目标坐标。**规划完成后把格子连线+途经点直接画在地图截图上**，暂停奔跑，用 Windows 原生 Win32 弹窗（ctypes，无 tkinter 依赖）展示路线图，让用户手动确认：Enter/【采用规划路线】→ 从当前位置投影续接后续途经点；Esc/关闭/【继续直线】→ 继续直走。校验失败/模型没答好就不弹窗、不影响直线寻路；弹窗 180s 未确认默认继续直线。提示词明确「高山/山脊/峡谷不可通行，平地/道路/湖泊水面可通行」。
- **视觉避障（画面检测）**：模型直接从地图上认地形不可靠（手绘纹理无统一颜色特征），但看游戏画面能分辨「正前方紧挨着的是什么」。奔跑中每 `VISION_EVERY=4` 轮（至少隔 9s）先直发 `M` 关掉地图截一帧（否则画面被地图挡住）→ 让模型从 A 开阔地/道路、B 陡坡/山壁、C 大树干/树根、D 岩石/墙/建筑、E 水面 中选一个 → 选 B/C/D 就再问 `left/right/back`，提前转约 75° 并按住 W 走 1.4s 绕开，然后重开地图继续。**连续 2 轮坐标没位移 = 被卡住**时同样关图截图（带「已经走不动被卡住」的上下文）问 `left/right/back`，停自动奔跑 → 转向 + 前进一段 → 恢复自动奔跑 + 重开地图继续；模型不回话则左右交替兜底。自动奔跑连卡 2 次仍未动会切成 W 分段前进（`hold`）防 NumLock 失效。
- **寻路按钮/转向直发**：`questrun.py` 的开关地图、跳跃、绕行转向前进优先用 `farm.fast_tap`（`keybd_event` 直发，毫秒级），窗口不在前台或按键映射不到时回退 NOCA。
- **血量/目标框交给模型读（异步后台线程）**：玩家框与目标框不再用血条像素颜色估算；裁剪左上角两框送 `qwen3-vl`，一次返回 JSON（自身 HP 百分比、目标名、目标 HP 百分比）。`farm.py` 启动后由后台线程持续刷新（每轮约 2~4s），**主循环只读最近缓存，战斗动作/按 1/后退绝不等模型返回**；只在死亡确认、Tab 校验等必须拿新值的地方同步强制重读；回血读当前血量走缓存、按 `1` 后等后台线程的新一帧（`ui_wait_hp`），不抢模型锁。提示词说明左侧玩家名（`Vaj`）不是目标，避免无目标时误把玩家名当成怪。
- **姓名板**：ShaguPlates 样式 = 粉红填充 + 右侧纯黑未填充，宽 55~185、高 4~18；精英在等级文字后带 `+` / `R+` / `R`。
- **战斗状态 `in_combat`**：以“是否还在持续掉血”为准（2s 窗口，`combat_active`）：① 自身掉血（HP 相邻两轮降 >0.6%）；② 自己打中目标（目标掉血，降幅 >1.5% 或持续下降）；③ 战斗记录文字解析出的“伤害文字”（`last_log_ts`）。HP 停止下降 2s 即脱战，不看血满没满。长时间（`COMBAT_IDLE_RESET_SEC=4s`）没有任何新证据会清掉 `engaged/hit_ok` 粘滞标记，防止目标在射程外时永远锁在战斗状态。
  - **战斗记录来源（`bridge.mode=on` + `bridge.clog_events=true` + 快照新鲜时由插件事件接管，否则回退 OCR）**：
    - **插件事件（默认推荐）**：`NocaBridge` 监听 `CHAT_MSG_COMBAT_*` / `CHAT_MSG_SPELL_*` 战斗记录事件 + 目标血量归零，发 `clog` 事件（`k=hurt/hit/miss/death`，见「NocaBridge 插件与桥接协议」）；`farm.py` 用 `bridge_events_poll()` 把事件放进共享缓冲 `_BR_EVQ`（`seq` 去重），主循环按 `bridge_clog_event()` 转成与 OCR 相同的 `(ts, kind, text)` 三元组走同一套逻辑；`attacked()`（回血被打断）也查 `_BR_EVQ` 里的 `player_hurt` / `clog hurt`。此时不启动 OCR 线程、不点聊天 tab，桥接失效才惰性启动 OCR 回退、恢复后自动停用并清空 OCR 队列。
    - **OCR 回退** `_clog_bg_loop` / `classify_log_line`：后台线程每 ~3s 截一次左下角文字区 `(0, h-265, 470, h-140)`（已避开动作条，文字区在 h-240~h-158 附近），用本地 **RapidOCR**（纯 CPU，依赖装在项目 `.pydeps/`，见“安装 Python 依赖”）识别成行，与上一帧按相似度对齐找出新行（`clog_new_lines`，聊天记录向上滚动；容忍 OCR 少字/错字；OCR 不可用时自动降级为只用掉血/目标掉血，不影响其他功能）。分类（`classify_log_line`，按文字内容而非颜色）：
    - `hit`：“你击中X造成N点伤害”/“你…造成…伤害”（白字也算 → 自己确实在输出 → `hit_ok=True`、`last_our_hit_ts`，战斗中）
    - `hurt`：“X击中你造成N点伤害”/“对你造成”/“你受到…伤害”（→ `last_hurt_ts`，被攻击=战斗中）。“发起了攻击。你闪躲开了/招架了/格挡了/没有击中你”归 `miss`（不算挨打/不算战斗，避免误判持续掉血/乱走位；但它是“技能确实打到怪”的关联记录，会重置“按了 44442 却毫无记录”的静默计时）；“你受到了…效果的影响（诅咒/疾病等 debuff）”归 `noise`
    - `death`：“X死亡了/你杀死了X/被击杀/死掉了”（含 OCR 错字“死广了”等）→ **之前战斗的目标已死 = 刚脱战**：`death_log_clears(now, last_hurt_ts)` 若最近 3s 没在持续掉血则清掉战斗状态（`engaged/hit_ok/last_hurt_ts/...`）并停止后退/按技能、走死亡确认/拾取/回血；若仍在持续掉血（同时对抗多个怪）则继续反击，等掉血停止（`DEATH_CLEAR_HOLD_SEC=8s` 窗口内）再清。目标框本地像素 `target_dead_local`（黄色“死亡”字样 / 黄名字但红血条空了）同样判死，不等 OCR
    - `noise`：“获得了N点能量/效果从你身上消失了/普通聊天/时间戳”等 → 忽略，绝不当作战斗依据；距离/朝向报错不在战斗记录里（只有语音），不解析
  - **检测到战斗后不等模型立刻：变猎豹 → 起手精灵火 `c` → `4`×4 + `2`×1 循环反击**；`S` 后退在“最近 10s 内挨过打（`COMBAT_BACK_LATCH_SEC`）”且怪物还没掉血时走，**直到怪物掉血为止（不限步数；`back_until_hit`）**；另外 **44442 循环按了 ≥3 次但战斗记录连续 `combat.clog_silent_sec`（默认 6s）没有任何关联记录 → 怪在背后 → 也按 `S` 后退**（`clog_silent_back(now, silent_since, silent_presses)`：起点在按 4/2 时记录、任何关联记录 `hit/hurt/miss/death`、目标掉血、换目标/击杀都会清零）：怪物掉血（目标 HP 下降 / 战斗记录“你击中”）后 `COMBAT_BACK_HOLD_SEC`（`combat.back_hold_sec` 默认 4s）内停止后退原地打，之后又一直挨打而怪不掉血会继续退；没在挨打/离得远时只按循环技能。**发现自己掉血 → 马上 44442 循环 + 按 S 后退反击，别等**：界面后台线程（`_ui_fetch_locked` 看到 HP 下降）/ OCR 线程（识别到“受到伤害”文字）/ 主循环都会刷新 `_HURT_WALL_TS`（`being_hurt(2.5)` 可查），主循环每轮开头同步为 `last_hurt_ts` → 即使 `hit_ok` 之前为真也立刻进入 `fast_fight`：不先补精灵火（`c` 占 1.5s GCD）、Tab 改用直发按键且挨打时 1.2s 重试（不再等 4s / NOCA 2~3s）、同时 `fast_attack_step` 按 4/2 + 按 S 后退；**目标是否选中/是否死亡以本地像素为准**：`target_selected_local` 要黄名字+红血条，**目标框显示“死亡”/红血条空了（`target_dead_local`）→ 不算活目标**，避免对着尸体一直后退+按技能；读不了才退回模型/OCR 死亡记录（`death_clear_ts` 3s 内强制 `alive=False`）；`alive`、死亡确认、Tab 校验、按 `c` 前都用它；OCR 战斗记录“X死亡了/你杀死了X”且最近没在持续掉血 → 刚脱战，立即清战斗状态并停止后退/攻击（`death_log_clears`；仍在掉血则视为同时对抗多个怪继续反击）；**死亡确认和拾取在正在掉血时直接跳过/中断**（`loot_corpse` 每个点位前检查 `being_hurt`；自动拾取一直开着 → 直发右键快速点 ≤6 个点位，不再用模型读聊天框确认），`need_loot` 在战斗中/挨打时先不捡。**战斗中不主动往前走**：c 拉怪后 12s 内原地等怪过来；**刚进入战斗 `combat.no_forward_sec`（默认 3s）内绝不往前走**；**最近 `COMBAT_RECENT_SEC`（10s）内挨过打即使 2s 战斗窗口刚过期也按“战斗中”对待**（不会刚被怪打就又开始往前走；够不着且怪远、HP 低同样先变人形回血）；**距离判断用动作条按键数字颜色**（`action_range_state(im)`：2/4/5/8 红=超出距离、白=在距离内；2/4/5 红=`out_melee` 不在近战距离，8 也红=`out_all` 连精灵火 30 码也够不着/怪离很远；读不到退回名字板宽度）；**战斗中够不着且怪离得远（动作条 2/4/5 红/名字板宽 ≤`combat.far_plate_width`）且 HP < 回血线 → 不往前走，先变人形给自己回血**（`combat_heal_self` 1~2 轮治疗之触，不会因挨打中断，回完变回猎豹；12s 内不重复回血）；只有疑似远程怪（`ranged_mob_evidence`：目标头像右上角连击点 `combo_points`=0 且本场战斗没贴身接触过 `_COMBO["melee_contact"]=False`、目标在正前方 `facing_ok=True`、最近 8s ≥2 次受击且最近 3s 还在掉血 + 动作条判定不在近战距离（或名字板宽 ≤`combat.far_plate_width` 默认 115px）+ 还没打中过目标）且过了 3s 等待期、血量不低于回血线（或刚回过血）才每次小步 500ms 靠近（间隔 2s）；有连击点（`combo_points(im)>0`，亮起红点，最多 5 点；注意不是玩家头像上方那排换装备插件 1~5）→ 铁定是近战怪，`r_ok` 恒为 False、`reengage` 也禁止前进/转身；拉怪等待（12s）期间怪远且 HP 低也会先变人形回血（`heal_self`，被打断则立刻转反击）。脱战确认前绝不切人形回血，连续 `2s` 无掉血/命中/伤害文字才允许回血。
  - **启动时丢弃旧战斗记录**：OCR 后台线程或桥接事件缓冲在加载模型/查任务库期间积累的上一场战斗记录（“你击中/受到伤害”）在主循环开始前用 `clog_drain()` / `br.take_events()` 全部丢弃，否则第一轮会被误判成刚开打并对旧目标反击。
- **打不过就跑**：开打 ≥ 8s 且目标仍 > 35% 血，比较双方每秒掉血比例，**自身掉血速度至少是目标的 1.6 倍**（`outmatched`）才 `flee()`；双方掉血速度差不多（目标快死了）绝不逃。
- **Esc 弹主菜单**：没目标时按 Esc 会弹出主菜单 → `menu_open()` 用「中央一列至少 4 条宽的深红按钮条」判定（要求 g/b ≤ 30、r−g ≥ 40 且行宽 ≥ 90px，避开红褐色地形、背包和弹窗杂色），确认后自动再按一次 Esc 关掉；背包/弹窗打开时按 Esc 只是关闭它们，不会被误判成主菜单卡住。
- **形态识别**：玩家头像框资源条颜色 —— 蓝=人形 / 黄=猎豹 / 红=熊（裁剪 `(100,110,205,120)`）。

更细致的标定过程与实测数据见 [NOTES.md](NOTES.md)。

---

## 已知限制

- **界面标定**：所有截图坐标、裁剪区域基于客户区 **1234×1023**（桌面偏移 `(0,6)`），换分辨率 / UI 缩放需重新标定 `farm.py` / `navigate.py` / `questrun.py` 中的常量。
- **仅适配**：水豚乐园 + 简体中文客户端 + pfQuest / ShaguPlates 插件（英文客户端、其它服务端版本需另调）。
- **未完成**：
  - 到达 NPC 后的自动对话、点「完成任务」、选奖励（`questrun.interact_target` 目前只会关地图并截图）；
  - 长距离穿越怪物密集区的稳定寻路（目前会被打断后逃跑，可考虑沿途清怪或绕路点）。
- **依赖视觉模型**：`qwen3-vl:4b` 偶尔会读错字，代码里用像素门槛、格式校验、多次重试来兜底，但仍可能误判。
- **变人形/回血/补 buff 不走 NOCA**：`ensure_form` 按形态键、`press_key_fast`（F1/1/6/g/Esc）都先用 `keybd_event` 直发；`human_self_care`（`heal_self` / 需要人形的 `apply_buffs` 都走它）的当前形态、血量优先取本地截图 + 模型缓存，避免一次慢请求把整个流程卡在“日志说该变人形了但一直没变”；回血+补 buff 合并成一次变身（一次人形会话）。
- **F1 冲突**：若 `F1` 被其它插件占用（例如「天赋模拟器」），回血流程会弹窗；建议释放 F1（或在 `config.json` 的 `keys.target_self` 改键）。

---

## 免责声明

本项目仅供个人学习、自动化测试与 AI Agent 技术研究，请勿用于违反游戏服务条款的商业或破坏性用途。使用自动化脚本存在被封号的风险，一切后果由使用者自行承担。
