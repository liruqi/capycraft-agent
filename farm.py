"""自动打怪 + 打完后右键拾取（支持指定任务 id / 目标怪名，自动去刷新点找怪）。

逻辑（每轮循环）：
  1) 配置了任务/目标怪时先 OCR 目标框名字：不是任务怪 → Esc 清掉继续 Tab 找；
     Tab 循环最多 6 次都没选到任务怪 → 右转走开一段（不会打周围的杂怪）
  2) 确认目标 → 转身正对目标 → 按 C 精灵火（起手）→ 猎豹形态按技能循环输出：
     4 爪击 ×4 次 → 2 凶猛撕咬 ×1 次 循环（不再按 1 宏）；每 40s 补一次 C 精灵火
     （按键间隔 = GCD + 80ms，不按空；精灵火占 1.5s 法术 GCD）。
     按 c 之前必须确认目标框里真的选中了怪（本地像素判断黄名字/红血条，不靠可能误读的模型缓存）；
     没选中 → 先 Tab 选最近的怪，Tab 不行再鼠标左键点名字板中心；还是没选中就不按 c（避免空放 c 后面都打不到）
  3) 战斗状态（界面模型后台异步读，主循环只取缓存、绝不等模型）：
     - 脱战看“是否还在持续掉血”（HP 停止下降 2s = 脱战，不看血满没满）；战斗记录里的白字/红字都含
       战斗与非战斗信息（“你击中X造成N点伤害”白字算输出；“获得能量/效果消失”不算；红字只有“受到伤害”报错；
       距离/朝向报错不在战斗记录里，只有游戏语音；闪躲/招架/格挡/未命中归类为 miss：
       不算战斗/不算受伤，但算“技能打到怪”的关联记录）。战斗记录来源：`bridge.mode=on`（且 `bridge.clog_events=true`）
       时直接用 NocaBridge 插件监听的 1.12 战斗记录事件（clog：hurt/hit/miss/death，毫秒级、不依赖聊天 tab、不跑 OCR），
       否则回退本地 OCR 逐行解析左下角文字：只有“击中/造成伤害”类文字才算战斗；“X死亡了/你杀死了X”= 之前战斗的目标已死 → 刚脱战（除非还在持续掉血 = 同时对抗多个怪）；近战够不着/朝向不对没有文字记录，距离改用动作条按键数字颜色判断
     - 一旦确认在战斗 → 立即连续动作（keybd_event 直发，毫秒级）：① 人形/熊变猎豹；
       ② 最近在挨打且怪物还没掉血 → 同时按当前循环技能（4 或 2）+ 按 S 后退（直到怪物掉血为止，不限步数）；
       ③ 44442 循环按了多次但战斗记录连续 CLOG_SILENT_SEC(6s) 没有任何关联记录（也没你击中/未命中/报错，
       也没受到伤害）→ 判定怪在屁股后面打你 → 同样边按技能边按 S 后退；战斗记录一出现/目标掉血就停退；
       怪物一掉血（mob_losing_hp）立即停退原地打；战斗中每 40s 补一次精灵火（c）
     - 发现自己掉血（界面后台线程看到 HP 下降 / OCR 看到“受到伤害”）→ 不等本轮模型结果、不等死亡确认/拾取：
       立刻进入快速反击：Tab 选最近的怪（直发，1.2s 重试）→ 44442 循环 + 同时按 S 后退
       （被打就反击+后退，直到怪物掉血为止，不先补精灵火；不再限“最多 3 步”）；
       拾取/死亡确认等同步流程看到正在掉血立即中断
     - 还没进战斗时：拉怪/开打前必须先变猎豹（人形按 1 是治疗法术，伤害只剩普通攻击）；变不了猫（法力不足）
       就等回蓝；名字板偏离中心 → 转身正对；战斗中/起手 c 拉怪后 12s 内不主动往前走
       （近战怪会自己跑过来）；进入战斗后 COMBAT_NO_FORWARD_SEC(3s) 内也绝不往前走；距离用“选中目标后动作条
       2/4/5/8 按键数字颜色”判断（2/4/5 红=不在近战距离，8 红=精灵火 30 码也够不着/怪离很远；白=在距离内；
       读不到再退回名字板宽度估算）；战斗中够不着又离得远且 HP 低 → 先变人形给自己回血（战斗回血不因挨打断，回完变回猎豹继续打）；
       只有持续掉血 + 目标正前方 + 一直没有近战接触（目标头像右上角连击点=0、近战技能红、且本场战斗未贴身打过）
       → 疑似远程怪才小步靠近；目标有连击点（近战怪）/战斗中绝不主动前进、不转身/转圈找；
       没进战斗且没近战接触时没伤害 → reengage（转身/转圈找，等待期内不往前）
  4) 战斗中若出现精英 add（ShaguPlates 名字板等级带 “+” 号）→ 立刻 Esc、转身跑开
  5) 刚打死（上一轮目标还在打，现在目标框空了）→ 先看要不要回血，再在怪死的位置右键拾取（多点位尝试）
  6) 回血 + 常驻 buff 合并成同一次“人形态会话”（human_self_care）：脱战后 HP < 90% 或 buff 到期时，
     只变一次人形 → F1 选自己 → 人形态按 1 回血（等读条期间持续监听战斗记录，被攻击立刻中断并变回猎豹反击）
     → 同一次人形态里顺带按完到期 buff（德鲁伊：野性印记 6、荆棘术 g；每个等 1.8s GCD；预留其他职业）
     → Esc 清目标 → 只变回一次猎豹（不再“回血变回猫 → 下一轮补 buff 又变人形”来回变身）。
     回血必须已脱战（最近 2s 没掉血；启动后观察 2s）；脱战前绝不切人形回血；buff 要求不欠拾取。
     启动/暂停恢复后自动点开聊天框“战斗记录”tab（用户接管时可能切到综合/团队 tab，OCR 只认战斗记录）。
  7) 视野里没怪 → 按 D（A/D 是转向键）分步旋转视角找红血条（约一圈）
  8) 整圈都没怪：
     - 配置了任务/目标怪（--quest / --quest-id / --mob / --config）→ 从 pfQuest / pfQuest-turtle 数据库
       读出目标怪刷新坐标，聚成区域，选离自己最近的区域，用地图坐标 OCR 导航走过去再找；
     - 没配置 → 随机方向往前跑一段再找（周围随机选择敌对目标）
  9) 战斗中只考虑“打”或“跑”，不考虑任务目标/名字/拾取/buff/回血：
     - 低血量(<30%)且目标 HP >90% → 按 NumLock 保持奔跑拉开距离，脱战（5s 没再掉血）后停下回血；
     - 其余低血量情况一律优先把当前目标打完，战斗结束/逃跑后再回血、再找下一个任务目标

用法:
  python -W ignore farm.py --quest "[冬泉熊怪的威胁]" --max-seconds 1800
  python -W ignore farm.py --quest "[冬泉熊怪的威胁]" --quest "[讨厌的蝙蝠]"   # 多任务并行
  python -W ignore farm.py --quest-id 6042 --max-seconds 1800
  python -W ignore farm.py --mob 毒性瘟疫蝙蝠 --mob 巨型瘟疫蝙蝠 --max-seconds 1800
  python -W ignore farm.py --config farm.json --max-seconds 1800
  python -W ignore farm.py --max-seconds 1200          # 无目标参数：周围随机找敌对目标
  python -W ignore farm.py --quest-id 6042 --no-heal   # 关闭脱战回血
"""
import argparse
import base64
import ctypes
import difflib
import io
import json
import math
import os
import re
import sys
import threading
import time
import urllib.request

from PIL import Image

import bridge
import cfg
import mapnav as mn
import noca
import navigate as nv
import pfdb
import pausectl

HERE = os.path.dirname(os.path.abspath(__file__))
OLLAMA = cfg.get("paths.ollama_host", "http://127.0.0.1:11434").rstrip("/")
MODEL = cfg.get("paths.ollama_model", "qwen3-vl:4b-instruct-q4_K_M")

# 动作按键（由 config.json / 游戏 bindings-cache.wtf 解析，查看：python cfg.py）
K_FORWARD = cfg.key("forward")
K_BACKWARD = cfg.key("backward")
K_TURN_L = cfg.key("turn_left")
K_TURN_R = cfg.key("turn_right")
K_MAP = cfg.key("map")
K_AUTORUN = cfg.key("autorun")
K_ATTACK = cfg.key("attack")
K_PULL = cfg.key("pull")
K_TAB = cfg.key("target_nearest")
K_SELF = cfg.key("target_self")
K_HEAL1 = cfg.key("heal1")
K_HEAL2 = cfg.key("heal2")
K_HUMAN_HEAL = K_ATTACK             # 人形态动作条 1 号位是治疗法术（人形回血专用，猫形态攻击不再按 1）
K_CLAW = cfg.key("combo_claw")       # 猎豹形态：4 爪击（攒连击点）
K_BITE = cfg.key("combo_bite")       # 猎豹形态：2 凶猛撕咬（消耗连击点）
K_FAERIE = K_PULL                    # c 精灵火：起手 + 每 40s 补一次（也是拉怪技能）
K_QUEST = cfg.key("quest_log")        # 任务日志（按一下打开，再按一下关闭；读任务进度用）
COMBO_KEYS = (K_CLAW, K_CLAW, K_CLAW, K_CLAW, K_BITE)   # 猎豹输出循环：4×爪击 → 2×凶猛撕咬，循环
COMBO_DESC = "%s(爪击)×4 + %s(凶猛撕咬)×1" % (K_CLAW, K_BITE)

CENTER = (646, 514)            # 客户区坐标（桌面 646,520）
CENTER_DESK = (646, 520)       # 拖拽用的桌面坐标
COORD_CROP = (600, 930, 780, 965)  # 客户区坐标：“玩家 x,y” 局部放大给模型读
OCR_PROMPT = "只输出图中“玩家”后面的两个数字，用英文逗号分隔，如 81,59。不要输出其他内容。"
PX_PER_DEG = 1.1               # 右键拖拽转向：~1.1° 每像素
# 左上角玩家框 + 目标框（客户区坐标；视觉模型一次读取：玩家百分比、目标名、目标百分比）：
#   当前窗口(1243x1025)实测玩家框 x≈62~250、目标框 x≈258~385，y≈55~125
UI_CROP = (60, 50, 440, 140)
UI_PROMPT = ('图中左边是玩家自己的框（框上方黄色名字是玩家名 Vaj，不是目标），右边是目标框（没选中目标时右边为空）。'
             '只输出JSON：{"hp": 左边玩家框血条里的百分比数字, '
             '"target": 右边目标框的怪物名字（右边为空填null，绝对不要填Vaj）, '
             '"target_hp": 右边目标框血条里的百分比数字（右边为空填null）}。不要解释。')
UI_CACHE_SEC = 1.0                 # 非 farm 主循环（如测试/其他脚本）同步读取时的缓存秒数
UI_TIMEOUT = 30
_UI_LAST = {"ts": 0.0, "hp": None, "target_hp": None, "target": None, "ok": False, "ok_ts": 0.0}
_HURT_WALL_TS = 0.0                # 最近一次“看到自己掉血/战斗记录出现受到伤害”的时间（后台线程也会更新；拾取等阻塞流程据此立刻中断）


def note_hurt_wall(ts=None):
    global _HURT_WALL_TS
    _HURT_WALL_TS = time.time() if ts is None else float(ts)


def being_hurt(sec=2.5):
    """最近 sec 秒内是否在掉血/挨打（UI 后台线程看到 HP 下降、OCR 线程识别到受到伤害文字、主循环都会刷新）
    → 拾取/死亡确认/选目标等阻塞流程据此立刻中断，优先 44442 + 后退反击。"""
    return _HURT_WALL_TS > 0.0 and (time.time() - _HURT_WALL_TS) <= sec
_UI_LOCK = threading.RLock()       # 串行化对 Ollama 的界面识别请求
_UI_BG_STARTED = False             # farm 主循环启动后台线程持续刷新界面信息，主循环只读缓存不等模型
_UI_BG_STOP = False
_UI_BG_THREAD = None
_UI_BG_LOG = None
LEVEL_PROMPT = "只输出图中的数字或符号（可能有+、R等字符），不要解释，不要输出其他内容。"
PX_PER_DEG_VIEW = 0.068            # （旧）右键拖拽转向系数：已废弃，改用 A/D 按键转向
DEADZONE_X = 90                    # 名字板离屏幕中心超过这么多像素 → 角色没正对目标，要转身
NO_DMG_DEADZONE = 50               # 目标不掉血时用更严格的“正对”阈值排查朝向
MS_PER_PX_TURN = 0.7               # A/D 按键转向：名字板偏离屏幕中心 px × 0.7ms（约 0.085°/ms、屏幕约 13px/°）
TURN_MIN_MS = 70                   # 单次按键转向最短 70ms（避免 0 时长）
TURN_MAX_MS = 900                  # 单次按键转向最长 900ms（约 75°；大角度靠 face_bar 多轮闭环）
COMBAT_BACK_MS = 550               # 被打后边反击边按 S 后退的时长（怪会追到正面/退过怪身位）
COMBAT_FORM_PRESSES = 3            # 战斗中从人形/熊直接变猎豹反击时，变身键后立即连按 1 的次数（跨过 GCD 保证至少命中一下）
# GCD 按技能条公共冷却配置：猎豹形态技能 GCD 1.0s；比 GCD 多等 50~100ms 再按下一发，避免按在冷却里按空。
# 可在 config.json 的 combat.attack_gcd_ms / combat.gcd_margin_ms 调整（人形/法系技能 GCD 为 1500ms）。
ATTACK_GCD_MS = int(cfg.get("combat.attack_gcd_ms", 1000))
ATTACK_GCD_MARGIN_MS = max(50, min(100, int(cfg.get("combat.gcd_margin_ms", 80))))
ATTACK_INTERVAL = ATTACK_GCD_MS + ATTACK_GCD_MARGIN_MS
FORM_GCD_MS = max(1200, int(cfg.get("combat.form_gcd_ms", 1500)))   # 变猎豹触发 1.5s 公共冷却（比猫技能 1.0s GCD 长，变身完立刻按技能会按空）
SPELL_GCD_MS = max(1000, int(cfg.get("combat.spell_gcd_ms", 1500)))  # 精灵火（法术类）GCD 1.5s，按完 c 要等完再按 4/2
FAERIE_INTERVAL_SEC = max(5.0, float(cfg.get("combat.faerie_interval_sec", 40)))   # 精灵火补一次间隔（秒）
VIEW_TWEAK = 12                    # 左键拖拽调整视角的像素幅度（树木/建筑/地形挡住视线时换角度看；拖拽灵敏，幅度要小）
PULL_GRACE_SEC = 4.0               # 按 C 拉怪后的等待窗口：这段时间内没掉血/没打中也不算战斗
PULL_HOLD_SEC = 12.0               # 起手 c 拉到怪后这段时间内：不往前走、不转身，原地按技能等怪自己过来（近战怪会跑过来）
RANGED_HURT_WINDOW = 8.0           # “持续掉血”统计窗口（秒）
RANGED_HURT_MIN_HITS = 2           # 窗口内至少这么多次受到伤害才算持续掉血（单次挨打/闪避未命中不算）
FAR_PLATE_WIDTH = max(40, min(185, int(cfg.get("combat.far_plate_width", 115))))  # ShaguPlates 名字板宽 55~185px：<= 此值视为目标离得远（近战够不到）
RANGED_APPROACH_MS = 500           # 确认是远程怪/距离远够不到时每次只向前小步（毫秒），不再长按 W 冲过去
RANGED_APPROACH_CD = 2.0           # 两次“小步靠近”的最小间隔（中间继续按技能）
COMBAT_NO_FORWARD_SEC = max(0.0, min(10.0, float(cfg.get("combat.no_forward_sec", 3.0))))  # 刚进入战斗后这段时间内绝不往前走（先等怪自己过来；够不着先变人形回血）
COMBAT_HEAL_CD = 12.0              # 战斗中“怪离得远够不着 → 变人形给自己回血”的最小间隔（秒）
COMBAT_HEAL_ROUNDS = 2             # 战斗中回血最多读条几轮（治疗之触读条 ~3.5s/轮）
COMBAT_RECENT_SEC = 10.0           # 最近这么多秒内挨过打仍按“战斗中”对待（2s/4s 战斗窗口会抖，避免刚挨打又开始往前走）
LOWHP_RUN_TARGET_HP = 0.90         # 自身 HP<30% 且目标 HP>此比例 → NumLock 自动奔跑拉开距离，脱战后再回血
COMBAT_LOG_REFRESH_SEC = 2.0       # 脱战判定主看“是否还在持续掉血”：最近 2s 内自身掉过血 → 仍在战斗中
COMBAT_HIT_SEC = 2.0               # 最近 2s 内自己打中过目标 → 仍在战斗中
COMBAT_IDLE_RESET_SEC = 4.0        # 这么久没有任何新的掉血/命中/伤害文字 → 清掉“曾进入战斗/曾击中”粘滞标记（避免卡死在按 1/后退）
COMBAT_HURT_RECENT_SEC = 3.0       # 最近这么多秒内自己掉过血 → 正在挨打（边反击边按 S 后退）
COMBAT_BACK_HOLD_SEC = max(0.5, min(5.0, float(cfg.get("combat.back_hold_sec", 4.0))))
                                   # 目标刚掉血的这段时间内视为“已经打到怪了”→ 停止按 S 后退；
                                   # 之后若还一直挨打且怪又没掉血 → 继续退（被打就反击+后退，直到怪物掉血为止，不限步数）
COMBAT_BACK_LATCH_SEC = max(COMBAT_HURT_RECENT_SEC, COMBAT_RECENT_SEC)
                                   # 被打一次后这么多秒内都算“还在挨打”→ 继续边反击边按 S 后退（直到怪物掉血为止）；
                                   # 用 10s 而不是 3s：掉血/战斗记录信号间隔就有 4~8s，3s 窗口会退两步就断掉
CLOG_SILENT_SEC = max(2.0, min(15.0, float(cfg.get("combat.clog_silent_sec", 6.0))))
                                   # 44442 技能按了多次、战斗记录里连续这么久没有任何关联记录（既没你击中/未命中/报错，
                                   # 也没挨打）→ 判定怪在背后/没选中 → 边按技能边按 S 后退
CLOG_SILENT_MIN_PRESSES = 3        # 至少按过几次 4/2 技能才用上面的静默判定（避免刚起手 OCR 还没跑完就误退）
CLOG_CROP_RIGHT = 470              # 战斗记录文字区（左下角）：右边到 x=470
CLOG_CROP_TOP = 265                # 距窗口底边 265px
CLOG_CROP_BOTTOM = 140             # 到距底边 140px（避开底部动作条）
CLOG_POLL_SEC = 0.4                # OCR 一轮约 1.5~2.5s，跑完歇这么久再来
CLOG_OCR_MIN_SCORE = 0.45          # OCR 置信度低于此的框丢弃
CLOG_LINE_SIM = 0.62               # 相邻两次 OCR 同一行的相似度阈值（容忍少量识别误差）
CHAT_AUTO_SELECT = bool(cfg.get("chat.auto_select_combat_log", True))
CHAT_TAB_X = int(cfg.get("chat.combat_log_tab_x", 122))   # 聊天框“战斗记录”tab 中心（客户区坐标；1243x1025 校准）
CHAT_TAB_Y = int(cfg.get("chat.combat_log_tab_y", 752))   # 用户接管游戏时可能切到综合/团队 tab → 启动/暂停恢复后自动点回来
BRIDGE_CLOG = bool(cfg.get("bridge.clog_events", True))   # mode=on 且桥接新鲜时用 NocaBridge 战斗记录事件替代 OCR
BRIDGE_CLOG_EVENTS_MAX = int(cfg.get("bridge.events_max", 32))   # 下发插件的 events_max（战斗记录事件多，留足余量）
RES_CROP = (100, 110, 205, 120)    # 玩家头像框资源条（蓝=人形法力 / 黄=猎豹能量 / 红=熊怒气）
HEAL_HP = 0.90                     # 脱战后血量低于该比例就变人形回血
HEAL_STABLE_SEC = 2.0              # 最近一次掉血后超过这么多秒没再掉血 → 可以停下来回血（启动/战斗结束/逃跑后都适用）
HEAL_INTERRUPT_TS = 0.0            # 最近一次“回血期间遭到攻击而中断”的时间（主循环据此立即进入战斗反击）
FORM_KEYS = {"bear": cfg.hotkey("form_bear"), "cat": cfg.hotkey("form_cat")}   # 形态切换热键（默认 Ctrl+F1 熊 / Ctrl+F3 猎豹；再按一次取消形态 → 人形）

GW = None
PID = HWND = RECT = VIS = None
VX = VY = VW = VH = 0


def log(msg, lp=None):
    line = time.strftime("%H:%M:%S ") + msg
    print(line, flush=True)
    if lp:
        with open(lp, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def desk(x, y):
    """客户区坐标 → desktop_px"""
    return int(VX + x), int(VY + y)


# ---------------- 战斗记录文字解析（OCR） ----------------
# 战斗记录/聊天框左下角同时混着多种信息，仅靠颜色无法区分（白字既有“你击中X造成163点伤害”也有
# “获得10点能量/效果消失/X死亡了”；红字有“受到伤害”报错；近战够不着/朝向不对时游戏只有语音提示，
# 战斗记录里没有任何文字——所以不解析距离/朝向报错，距离用动作条按键数字颜色判断），
# 所以用本地轻量 OCR（RapidOCR，纯 CPU，依赖装在项目 .pydeps/ 下，见 README）识别文字内容，后台线程持续跑、
# 主循环只取事件队列绝不阻塞。分类见 classify_log_line：
#   hurt    怪物击中你（受到伤害）  → 被攻击 = 战斗中
#   hit     你击中怪物造成伤害       → 自己输出 = 战斗中
#   noise   获得能量/效果消失/死亡提示/聊天等 → 忽略，不能作为战斗依据
_PYDEPS = os.path.join(HERE, ".pydeps")
_CLOG_OCR = None
_CLOG_OCR_READY = False
_CLOG_LOCK = threading.Lock()
_CLOG_EVENTS = []              # [(ts, kind, line)] 待主循环处理的事件
_CLOG_LINES = []               # 最近一次 OCR 到的行（调试用）
_CLOG_STOP = False
_CLOG_STARTED = False
_CLOG_THREAD = None
_CLOG_LOG = None
_CLOG_RESET = False            # 下一次 OCR 循环先丢弃上一帧（停用后重新启用时防止把旧画面当新行）

# 不匹配“离得太远/超出范围/必须面对目标/不在视野”：近战够不着或朝向不对时游戏只播语音，
# 战斗记录里永远不会有这类文字（旧 too_far/facing 分支都是死代码）
_CLOG_MISS_PAT = re.compile(r"闪躲|躲闪|躲开|招架|格挡|未命中|没有击中|抵抗")
_CLOG_AURA_PAT = re.compile(r"受到.{0,12}效果的影响")
_CLOG_HURT_PAT = re.compile(r"(击中|攻击|打击|重击|碾压|命中)你|对你造成|你受到|你承受|你被.{0,8}(击中|攻击|打击|伤害)")
_CLOG_HIT_PAT = re.compile(r"造成.{0,8}伤害|你击中|你攻击|你打中|你的.{0,16}击中")
_CLOG_DEATH_PAT = re.compile(r"死亡了|死[亡广七王厂户]了|死掉了|杀死了|被击杀|已经死亡")
_CLOG_NOISE_PAT = re.compile(r"获得|能量|法力|怒气|消失|复活")


def _clog_normalize(s):
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "", s or "")


def classify_log_line(s):
    """战斗记录一行文字 → hurt / hit / miss / death / noise
    （判定顺序：未命中→挨打→输出→死亡→噪音；距离/朝向报错没有文字记录，不分类）
    miss（闪躲/招架/格挡/未命中/抵抗）不算受到伤害/不算战斗，但它是“技能确实打到怪”的关联记录：
    44442 循环时战斗记录里只要还有 miss/报错/hit/hurt 就说明怪在正面；完全没有任何关联记录 → 怪在背后 → 后退。"""
    t = _clog_normalize(s)
    if not t:
        return "noise"
    if _CLOG_MISS_PAT.search(t):
        return "miss"       # “发起了攻击。你闪躲开了/没有击中你”：没打到，不算受到伤害/不算战斗
    if _CLOG_AURA_PAT.search(t):
        return "noise"      # “受到了女妖诅咒效果的影响”：中了 debuff 提示，不是挨了一下
    if _CLOG_HURT_PAT.search(t):
        return "hurt"
    if _CLOG_HIT_PAT.search(t) or ("击中" in t and "伤害" in t):
        return "hit"
    if _CLOG_DEATH_PAT.search(t):
        return "death"
    if _CLOG_NOISE_PAT.search(t):
        return "noise"
    return "noise"


# 战斗记录里只要出现下面这些分类，都算“和当前战斗/技能有关的记录”（用于“按了 44442 却毫无记录 = 怪在背后”的判定）
CLOG_RELATED_KINDS = ("hit", "hurt", "miss", "death")


def _clog_sim(a, b):
    na, nb = _clog_normalize(a), _clog_normalize(b)
    if na == nb:
        return 1.0
    if not na or not nb:
        return 0.0
    return difflib.SequenceMatcher(None, na, nb).ratio()


def clog_new_lines(prev, cur):
    """cur 相对 prev 新出现的行：聊天记录向上滚动（旧行上移、新行加在末尾），按相似度对齐前后两帧。
    prev=None 表示首帧（只建立基线，不报事件）。"""
    if not cur or prev is None:
        return []
    if not prev:
        return list(cur)
    maxk = min(len(prev), len(cur), 12)
    for k in range(maxk, 0, -1):
        if all(_clog_sim(prev[len(prev) - k + i], cur[i]) >= CLOG_LINE_SIM for i in range(k)):
            return cur[k:]
    # 对不齐（OCR 抖动/一次滚了多行）：取 cur 中在 prev 里找不到相似行的
    return [ln for ln in cur if max((_clog_sim(ln, p) for p in prev), default=0.0) < CLOG_LINE_SIM]


def _clog_engine():
    global _CLOG_OCR, _CLOG_OCR_READY
    if _CLOG_OCR_READY:
        return _CLOG_OCR
    _CLOG_OCR_READY = True
    try:
        if os.path.isdir(_PYDEPS) and _PYDEPS not in sys.path:
            sys.path.insert(0, _PYDEPS)     # 优先用 .pydeps：系统里若已有残缺同名包（如缺扩展的 pyclipper）不会抢占
        from rapidocr_onnxruntime import RapidOCR
        _CLOG_OCR = RapidOCR()
        log("  战斗记录文字解析就绪：RapidOCR（识别“你击中X造成N点伤害/受到伤害”等文字，Python %s）" % (
            sys.version.split()[0]), _CLOG_LOG)
    except Exception as e:
        _CLOG_OCR = None
        log("  ! 战斗记录文字识别不可用（缺依赖或 Python 版本不匹配；当前 Python %s，运行 `%s -m pip install "
            "--target .pydeps rapidocr_onnxruntime opencv-python-headless pyyaml pyclipper shapely` 见 README）→ "
            "只用自身掉血/目标掉血判断战斗: %s" % (sys.version.split()[0], sys.executable, str(e)[:120]), _CLOG_LOG)
    return _CLOG_OCR


def _clog_ocr_lines(im):
    """OCR 左下角战斗记录文字区 → 按行分组的文字列表（从上到下）；不可用/失败返回 None。"""
    eng = _clog_engine()
    if eng is None:
        return None
    try:
        w, h = im.size
        x0, x1 = 0, min(w, CLOG_CROP_RIGHT)
        y0, y1 = max(0, h - CLOG_CROP_TOP), max(1, h - CLOG_CROP_BOTTOM)
        if x1 - x0 < 80 or y1 - y0 < 20:
            return None
        crop = im.convert("RGB").crop((x0, y0, x1, y1))
        import numpy as np
        arr = np.ascontiguousarray(np.asarray(crop)[:, :, ::-1])   # RGB → BGR（cv2 约定）
        res, _ = eng(arr)
        if not res:
            return []
        items = []
        for it in res:
            try:
                bb, txt, sc = it[0], str(it[1] or "").strip(), float(it[2])
            except Exception:
                continue
            if not txt or sc < CLOG_OCR_MIN_SCORE:
                continue
            try:
                xs = [float(p[0]) for p in bb]
                ys = [float(p[1]) for p in bb]
            except Exception:
                continue
            items.append((min(xs), (min(ys) + max(ys)) / 2.0, max(ys) - min(ys), txt))
        if not items:
            return []
        items.sort(key=lambda d: (d[1], d[0]))
        hs = sorted(d[2] for d in items)
        tol = max(6.0, 0.55 * hs[len(hs) // 2])      # 同一行多个文字框：垂直中心差在半个行高内合并
        rows = []
        for x, yc, hh, txt in items:
            for r in rows:
                if abs(yc - r[0]) <= tol:
                    r[1].append((x, txt))
                    break
            else:
                rows.append([yc, [(x, txt)]])
        rows.sort(key=lambda r: r[0])
        return [" ".join(t for _, t in sorted(r[1])) for r in rows]
    except Exception:
        return None


def clog_events_for(prev, lines):
    """一次 OCR 结果 → 本次要上报的事件 [(kind, line)]：
    只看新出现的行（clog_new_lines），提取 hurt/hit/miss/death；
    距离/朝向报错不在战斗记录里（只有游戏语音），不解析，也不需要底部行重复上报。"""
    if prev is None:
        return []              # 首帧只建立基线，不把窗口里原本就有的旧文字当成新事件
    events = []
    for ln in clog_new_lines(prev, lines):
        k = classify_log_line(ln)
        if k in ("hurt", "hit", "miss", "death"):
            events.append((k, ln))
    return events


def _clog_bg_loop():
    global _CLOG_LINES, _CLOG_RESET
    prev = None
    while not _CLOG_STOP:
        try:
            if _CLOG_RESET:
                _CLOG_RESET = False
                prev = None
            if pausectl.is_paused():
                time.sleep(0.3)
                continue
            if HWND is not None and noca.foreground()[0] != HWND:
                time.sleep(0.25)          # 游戏不在前台（输入框/切窗口）不截屏
                continue
            lines = _clog_ocr_lines(mn.grab())
            if lines is None:
                time.sleep(1.0)
                continue
            events = clog_events_for(prev, lines)
            ts = time.time()
            if any(k == "hurt" for k, _ln in events):
                note_hurt_wall(ts)
            with _CLOG_LOCK:
                _CLOG_LINES = list(lines)
                for k, ln in events:
                    _CLOG_EVENTS.append((ts, k, ln))
            prev = lines
        except Exception:
            time.sleep(0.5)
        time.sleep(CLOG_POLL_SEC)


def clog_start(lp=None):
    global _CLOG_STOP, _CLOG_STARTED, _CLOG_THREAD, _CLOG_LOG
    _CLOG_LOG = lp
    _CLOG_STOP = False
    if _CLOG_STARTED and _CLOG_THREAD is not None and _CLOG_THREAD.is_alive():
        return
    _CLOG_STARTED = True
    _CLOG_THREAD = threading.Thread(target=_clog_bg_loop, name="clog-ocr", daemon=True)
    _CLOG_THREAD.start()


def clog_stop():
    global _CLOG_STOP, _CLOG_RESET
    _CLOG_STOP = True
    _CLOG_RESET = True


def clog_clear():
    """清空 OCR 事件队列与最近行缓存（桥接接管战斗记录后调用，避免重新回退 OCR 时处理旧事件）。"""
    global _CLOG_LINES
    with _CLOG_LOCK:
        _CLOG_EVENTS.clear()
        _CLOG_LINES = []


def clog_drain():
    """取出并清空自上次调用以来的战斗记录文字事件 [(ts, kind, line), ...]"""
    with _CLOG_LOCK:
        evs = list(_CLOG_EVENTS)
        _CLOG_EVENTS.clear()
    return evs


# ---------------- NocaBridge 战斗记录事件（替代战斗记录 OCR） ----------------
# bridge.mode=on + 快照新鲜 + bridge.clog_events=true 时，不再跑左下角战斗记录 OCR，直接用 NocaBridge 插件从
# 1.12 战斗记录事件（CHAT_MSG_COMBAT_* / CHAT_MSG_SPELL_* + 目标血量归零）发出的 clog 事件（k=hurt/hit/miss/death）。
# 事件名本身带方向（谁打谁），无 OCR 延迟、不依赖聊天 tab；快照过期/插件没装自动回退 OCR（惰性启动线程）。
BR_EVENT_MAX_AGE = 5.0
_BR_EVQ = []            # [(wall_ts, ev_dict)] 共享缓冲：主循环与回血时的 attacked() 都看这里，不丢事件


def clog_from_bridge_active(br):
    """当前是否由桥接事件接管战斗记录（mode=on + 快照新鲜 + bridge.clog_events=true）。"""
    return bool(BRIDGE_CLOG and br.enabled and br.mode == "on" and br.fresh())


def bridge_events_poll(br):
    """轮询桥接快照并把新事件（按 seq 去重）放进共享缓冲 _BR_EVQ；不消费缓冲。
    快照过期时把插件里残留的事件直接丢掉（不当作本轮战斗信号）。"""
    if not (br.enabled and br.mode != "off"):
        return
    br.poll()
    try:
        if not br.fresh():
            br.take_events(max_age=BR_EVENT_MAX_AGE)
            return
        evs = br.take_events(max_age=BR_EVENT_MAX_AGE)
    except Exception:
        evs = []
    if evs:
        ts = time.time()
        for ev in evs:
            if isinstance(ev, dict):
                _BR_EVQ.append((ts, ev))


def bridge_events_take():
    """取走共享缓冲里的全部事件 [(wall_ts, ev_dict)]。"""
    evs = list(_BR_EVQ)
    del _BR_EVQ[:]
    return evs


def _ev_is_hurt(ev):
    """桥接事件是否表示“自己受到伤害”（掉血 player_hurt 或战斗记录 hurt）。"""
    e = ev.get("e") or ""
    return e == "player_hurt" or (e == "clog" and ev.get("k") == "hurt")


def bridge_clog_event(ev, ts):
    """桥接事件 → 战斗记录三元组 (ts, kind, text)；不是 clog 或 kind 非法返回 None。
    kind 与 classify_log_line 一致：hurt / hit / miss / death。"""
    if not isinstance(ev, dict) or (ev.get("e") or "") != "clog":
        return None
    k = str(ev.get("k") or "")
    if k not in CLOG_RELATED_KINDS:
        return None
    return (ts, k, str(ev.get("s") or ""))


def combat_active(now, last_hurt_ts, last_hit_ts, last_log_ts):
    """是否仍在战斗中（脱战判定主看“是否还在持续掉血”，而不是等血量回满）：
    - 自身最近 COMBAT_LOG_REFRESH_SEC(2s) 内还在掉血（last_hurt_ts）→ 仍在挨打 = 战斗中（主依据）；
    - 最近 2s 内自己还打中过目标（last_hit_ts）→ 仍在输出 = 战斗中；
    - 战斗记录文字解析出“造成伤害”类文字（last_log_ts：怪物击中你 / 你击中怪物造成伤害）→ 战斗中；
      “获得能量/效果消失/X死亡了/聊天”已按文字内容过滤，不会刷新 last_log_ts。
    HP 停止下降 2s 即视为脱战，不看血满不满。"""
    if last_hurt_ts > 0.0 and (now - last_hurt_ts) < COMBAT_LOG_REFRESH_SEC:
        return True
    if last_hit_ts > 0.0 and (now - last_hit_ts) < COMBAT_HIT_SEC:
        return True
    return last_log_ts > 0.0 and (now - last_log_ts) < COMBAT_LOG_REFRESH_SEC


# ---------------- 画面检测 ----------------

def _ui_pct(v):
    """模型返回的百分比（"71%" / 71 / "35" / "999/1000"）→ 0..1 比例；解析不了返回 None。
    模型偶尔把原始血量当百分比读出来（"999/1000" 或 "999"）：带分母按 a/b 算比例，单个 >100 按满血 100%。"""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        x = float(v)
    else:
        s = str(v)
        mf = re.search(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)", s)
        if mf and float(mf.group(2)) > 0:
            x = 100.0 * float(mf.group(1)) / float(mf.group(2))
        else:
            m = re.search(r"\d+(?:\.\d+)?", s)
            if not m:
                return None
            x = float(m.group(0))
    if x < 0:
        return None
    if x > 100:
        x = 100.0
    return round(x / 100.0, 3)


def _ui_name(v):
    """模型返回的目标名规整：null/空/含数字一律视为没有名字"""
    if v is None:
        return None
    s = re.sub(r"[\s\"'“”‘’「」《》()（）\[\]{}，。,.!！?？:：]+", "", str(v))
    if not s or s.lower() in ("null", "none", "nil", "nan", "无", "没有", "没有目标"):
        return None
    if re.search(r"\d", s):
        return None
    return s[:12]


def _ui_parse(txt):
    """解析模型 JSON 输出；容忍 markdown 代码块、多余文字、字段缺失"""
    if not txt:
        return None
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(txt).strip())
    obj = None
    m = re.search(r"\{.*\}", s, re.S)
    if m:
        try:
            obj = json.loads(m.group(0))
        except Exception:
            obj = None
    if not isinstance(obj, dict):
        obj = {}
        mh = re.search(r'"hp"\s*:\s*"?([^",}\n]+)', s)
        if mh:
            obj["hp"] = mh.group(1)
        mt = re.search(r'"target"\s*:\s*(null|"([^"]*)"|([^,}\n]+))', s, re.I)
        if mt:
            obj["target"] = mt.group(2) if mt.group(2) is not None else mt.group(1)
        mth = re.search(r'"target_hp"\s*:\s*"?([^",}\n]+)', s)
        if mth:
            obj["target_hp"] = mth.group(1)
        if not obj:
            return None
    return {"hp": _ui_pct(obj.get("hp")),
            "target_hp": _ui_pct(obj.get("target_hp")),
            "target": _ui_name(obj.get("target"))}


def _ui_fetch_locked(im, lp=None):
    """调用一次视觉模型读左上角玩家框 + 目标框并更新 _UI_LAST（调用方需持有 _UI_LOCK）。"""
    global _UI_LAST
    now = time.time()
    last_err = ""
    for _ in range(2):
        try:
            im2 = im.convert("RGB")
            W, H = im2.size
            box = (max(0, UI_CROP[0]), max(0, UI_CROP[1]), min(W, UI_CROP[2]), min(H, UI_CROP[3]))
            c = im2.crop(box)
            c.save(os.path.join(HERE, "shots", "ui_read.png"))
            buf = io.BytesIO()
            c.save(buf, "PNG")
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            payload = {"model": MODEL,
                       "messages": [{"role": "user", "content": UI_PROMPT, "images": [b64]}],
                       "stream": False,
                       "options": {"temperature": 0, "num_ctx": 1024, "num_predict": 64}}
            req = urllib.request.Request(OLLAMA + "/api/chat", data=json.dumps(payload).encode("utf-8"),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=UI_TIMEOUT) as r:
                txt = json.loads(r.read().decode("utf-8"))["message"]["content"]
            data = _ui_parse(txt)
            if data and data.get("hp") is not None:
                prev = _UI_LAST
                _t_ok = time.time()
                if (prev.get("ok") and prev.get("hp") is not None and data.get("hp") is not None
                        and 0.02 < data["hp"] < prev["hp"] - 0.006):
                    note_hurt_wall(_t_ok)          # 后台线程一看到掉血就记下：主循环就算正卡在拾取/等模型也能马上中断
                _UI_LAST = {"ts": _t_ok, "ok": True, "ok_ts": _t_ok,
                            "hp": data["hp"], "target_hp": data["target_hp"], "target": data["target"]}
                if (prev.get("hp") != data["hp"] or prev.get("target") != data["target"]
                        or prev.get("target_hp") != data["target_hp"]):
                    log("  [界面] HP %.0f%% | 目标 %s%s" % (
                        data["hp"] * 100, data["target"] or "无",
                        (" %.0f%%" % (data["target_hp"] * 100)) if data["target_hp"] is not None else ""), lp)
                return _UI_LAST
            last_err = "模型输出无法解析: %r" % str(txt)[:60]
        except Exception as e:
            last_err = str(e)[:90]
        time.sleep(0.2)
    log("  ! 界面识别失败（沿用上次结果）: %s" % last_err, lp)
    _UI_LAST["ts"] = now - UI_CACHE_SEC + 0.5     # 半秒后再重试，避免每轮都卡在失败请求上
    _UI_LAST["ok"] = _UI_LAST["hp"] is not None
    return _UI_LAST


def read_ui(im, lp=None, force=False):
    """视觉模型读左上角玩家框 + 目标框，一次返回：
      hp        自身血量比例 0..1（直接读玩家框里的百分比文字）
      target_hp 目标血量比例 0..1（没有目标为 None）
      target    目标名字（没有目标为 None）
    farm 主循环里后台线程（ui_reader_start）持续刷新，非 force 直接返回最近缓存、绝不阻塞主循环；
    force=True 才同步重读（仅回血/死亡确认/Tab 校验等必须拿到新值的场景）。
    未启动后台线程时（测试/其他脚本）保持原同步读取 + 1s 缓存。模型失败沿用上次结果，不抛异常。"""
    t_call = time.time()
    if not force:
        if _UI_BG_STARTED:
            return _UI_LAST
        if _UI_LAST["ok"] and (t_call - _UI_LAST["ts"]) < UI_CACHE_SEC:
            return _UI_LAST
    with _UI_LOCK:
        if force and _UI_BG_STARTED and _UI_LAST["ok"] and _UI_LAST["ts"] >= t_call:
            return _UI_LAST          # 后台刚好在本次调用开始后读到了新结果 → 直接复用，不重复请求
        return _ui_fetch_locked(im, lp)


def ui_wait_hp(after_ts, timeout=12.0):
    """等后台界面线程产出一帧时间戳 > after_ts 的新结果（不抢 _UI_LOCK / 不自己发模型请求）；
    超时返回 None（调用方沿用上次血量或继续下一轮，避免 force=True 的同步模型请求把主循环卡住）。"""
    if not _UI_BG_STARTED:
        return None
    t0 = time.time()
    while time.time() - t0 < timeout:
        if _UI_LAST.get("ok") and _UI_LAST.get("ok_ts", 0.0) > after_ts:
            v = _UI_LAST.get("hp")
            return float(v) if v is not None else None
        time.sleep(0.2)
    return None


def _ui_bg_loop():
    """后台线程：持续用视觉模型读左上角界面（每轮模型约 2~4s），主循环只取最新缓存，不等模型。"""
    while not _UI_BG_STOP:
        try:
            if pausectl.is_paused():
                time.sleep(0.3)
                continue
            if HWND is not None and noca.foreground()[0] != HWND:
                time.sleep(0.25)      # 游戏不在前台（输入框/切窗口）不截屏
                continue
            im = mn.grab()
            with _UI_LOCK:
                _ui_fetch_locked(im, _UI_BG_LOG)
        except Exception:
            time.sleep(0.5)
        time.sleep(0.05)


def ui_reader_start(lp=None):
    """启动界面异步读取线程（farm main 调用一次）"""
    global _UI_BG_STARTED, _UI_BG_STOP, _UI_BG_THREAD, _UI_BG_LOG
    _UI_BG_LOG = lp
    _UI_BG_STOP = False
    if _UI_BG_STARTED and _UI_BG_THREAD is not None and _UI_BG_THREAD.is_alive():
        return
    _UI_BG_STARTED = True
    _UI_BG_THREAD = threading.Thread(target=_ui_bg_loop, name="ui-reader", daemon=True)
    _UI_BG_THREAD.start()


def ui_reader_stop():
    global _UI_BG_STOP
    _UI_BG_STOP = True


def hp_fraction(im, lp=None, force=False):
    """自身血量比例 0..1（模型读玩家框百分比文字）"""
    v = read_ui(im, lp, force=force).get("hp")
    return v if v is not None else 0.0


def target_hp_frac(im, lp=None, force=False):
    """目标血量比例 0..1（模型读目标框百分比文字；无目标 0.0）"""
    v = read_ui(im, lp, force=force).get("target_hp")
    return v if v is not None else 0.0


def target_alive(im, lp=None, force=False):
    """目标框是否有存活目标（模型读到目标血量 >3% 或目标名）"""
    ui = read_ui(im, lp, force=force)
    thp = ui.get("target_hp")
    if thp is not None:
        return thp >= 0.03
    return bool(ui.get("target"))


def ocr_target_name(im, lp=None, force=False):
    """目标框里的怪物名（模型直接读，与血量同一次调用）"""
    return read_ui(im, lp, force=force).get("target") or ""


# 目标框本地像素检测（客户区 1243x1025 实测：目标框名字黄字 x≈292~353, y≈79~90；红血条 x≈267~379, y≈84~108）：
# 视觉模型偶尔会把“空的/已消失的目标框”误读成有目标（20:43 日志：目标名两次读不出、却报目标框有血条 HP≈100%，
# 随后按 c 空放、6s 后误判“目标死亡”）。本地检测不依赖模型缓存，按 c 精灵火前和判“目标死亡”时都以它为准。
TGT_NAME_BOX = (262, 74, 400, 94)     # 目标框怪物名字（黄字）
TGT_BAR_BOX = (264, 82, 384, 110)     # 目标框红色血条
TGT_DEAD_BOX = (300, 95, 350, 113)    # 目标框“死亡”两字（黄色，名字下方；实测 x≈313~335, y≈97~108）
DEATH_CLEAR_HOLD_SEC = 8.0            # OCR 看到目标死亡后这段时间内，一停止掉血就按“刚脱战”处理
DEATH_ALIVE_FORCE_SEC = 3.0           # 刚脱战后目标框本地读不了（尺寸变了）时，这段时间内强制 alive=False

# 目标头像右上角竖排连击点（猫德/盗贼，最多 5 点；1243x1025 客户区实测 x≈431~455, y≈68~113）：
# 点亮的是红色圆点（未点亮为灰黑色圆点）；注意别跟玩家头像上方那排 1~5 的换装备插件按钮搞混。
# 连击点只由近战打中当前目标攒出、且与目标绑定 → cp>0 是“正在贴身打这个近战怪”的铁证，
# 绝不能当成远程怪往前走；用户要求：跟有连击点数的怪战斗过程中不要主动前进。
CP_BOX = (428, 64, 460, 114)
CP_RED_MIN_PX = 2                     # 单行至少这么多红色像素才算一个点亮圆点


def target_dead_local(im):
    """本地像素判断目标框里显示的目标是否已经死亡（尸体仍被选中/目标框残留）：
    - 名字下方出现黄色“死亡”字样（实测约 60~90 像素，存活时为 0）；
    - 或者有黄色目标名字但红色血条完全空了（实测死亡红像素 0、存活满血约 1470，逐像素统计；
      HP 1% 的残血条也有 ~20 像素，阈值 <8 不会误判）。
    返回 True=已死亡 / False=不是死亡状态 / None=图片尺寸不匹配等读不了（调用方退回模型/OCR）。"""
    px_info = _target_pixels(im)
    if px_info is None:
        return None
    yel, red, dead_txt = px_info
    return bool(dead_txt >= 12 or (yel >= 60 and red < 8))


def _target_pixels(im):
    """目标框区域黄名字像素 / 红血条像素 / “死亡”黄字像素（读不了返回 None）。"""
    try:
        rgb = im.convert("RGB")
        W, H = rgb.size
        if W < TGT_NAME_BOX[2] + 2 or H < TGT_BAR_BOX[3] + 2:
            return None
        px = rgb.load()
        yel = 0
        for y in range(TGT_NAME_BOX[1], TGT_NAME_BOX[3]):
            for x in range(TGT_NAME_BOX[0], TGT_NAME_BOX[2]):
                r, g, b = px[x, y]
                if r >= 180 and g >= 130 and b <= 90 and (r - b) >= 100:
                    yel += 1
        dead_txt = 0
        for y in range(TGT_DEAD_BOX[1], TGT_DEAD_BOX[3]):
            for x in range(TGT_DEAD_BOX[0], TGT_DEAD_BOX[2]):
                r, g, b = px[x, y]
                if r >= 180 and g >= 130 and b <= 90 and (r - b) >= 100:
                    dead_txt += 1
        red = 0
        for y in range(TGT_BAR_BOX[1], TGT_BAR_BOX[3]):
            for x in range(TGT_BAR_BOX[0], TGT_BAR_BOX[2]):
                r, g, b = px[x, y]
                if r >= 95 and g <= 45 and b <= 45 and (r - g) >= 55 and (r - b) >= 50:
                    red += 1
        return yel, red, dead_txt
    except Exception:
        return None


def target_selected_local(im):
    """本地像素判断目标框里是否真的选中了活着的怪（黄名字文字 + 红血条）。
    目标框显示“死亡” / 红血条空了（尸体）→ False（不算活目标，避免对着尸体后退+按技能）。
    返回 True=有选中活目标 / False=没有选中活目标（空的或已死） / None=图片尺寸不匹配等读不了（调用方退回模型结果）。"""
    px_info = _target_pixels(im)
    if px_info is None:
        return None
    yel, red, dead_txt = px_info
    if dead_txt >= 12:
        return False                        # 名字下方明确显示“死亡”
    if yel >= 60 and red < 8:
        return False                        # 有目标名字但血条空 → 尸体（存活目标实测红血条约 1470 像素）
    return bool(yel >= 60 or red >= 60)


def combo_points(im):
    """目标头像右上角竖排亮起的连击点数（0~5）。
    逐行扫描红色点亮圆点并按连续行分组：每个红点约 4~6px 高、相邻点间隔 ~10px，
    所以一段连续红行 = 1 点连击点。实测 1 点时 10 个红像素集中在 y≈73~76，0 点时 0 个；
    灰色未点亮圆点/金色头像边框/紫蓝色帽子均不满足红色阈值。
    NocaBridge（bridge.mode=on 且快照新鲜）优先：直接读 GetComboPoints("target")。"""
    br = bridge.get()
    if br.ok():
        cp = br.target_cp()
        if cp is not None:
            return cp
    try:
        rgb = im.convert("RGB")
        W, H = rgb.size
        if W < CP_BOX[2] + 2 or H < CP_BOX[3] + 2:
            return 0
        px = rgb.load()
    except Exception:
        return 0
    bands = 0
    in_band = False
    for y in range(CP_BOX[1], CP_BOX[3]):
        red = 0
        for x in range(CP_BOX[0], CP_BOX[2]):
            r, g, b = px[x, y]
            if r >= 140 and r - g >= 60 and r - b >= 50 and g <= 130 and (g - b) <= 50:
                red += 1
        lit = red >= CP_RED_MIN_PX
        if lit and not in_band:
            bands += 1
        in_band = lit
    return min(5, bands)


def target_selected(im, lp=None, force=False):
    """目标框里是否真的选中了活着的怪：本地像素优先（可读时直接否决/确认模型缓存），
    本地读不了（窗口尺寸变了等）才退回视觉模型结果。
    NocaBridge（mode=on 且快照新鲜）优先：UnitExists("target") 且未死亡。"""
    br = bridge.get()
    if br.ok():
        return bool(br.target_exists() and not br.target_dead())
    loc = target_selected_local(im)
    if loc is not None:
        return loc
    return target_alive(im, lp, force=force)


def left_click(ch, x, y):
    """鼠标左键单击（desktop_px 坐标；NOCA /mouse/click，选怪用）"""
    r = ch.call("/mouse/click", {"target": {"point": {"space": "desktop_px", "x": int(x), "y": int(y)}},
                                 "button": "left", "count": 1})
    return bool(r.get("ok"))


def ensure_target_for_c(ch, lp, why="按 c 精灵火"):
    """按 c 精灵火前保证目标框里真的选中了怪（本地像素 target_selected；没选中就 Tab / 左键点名字板选怪）。
    c 空放会浪费 1.5s 法术 GCD，后面 4/2 也打不到（20:43 日志：按 c 时目标框其实是空的 → c 空放 → 误判目标死亡）。
    返回 True=已选中（可以按 c）/ False=还是没选中（本轮不要按 c，先别空放）。"""
    im = mn.grab()
    if target_selected(im, lp):
        return True
    log("  ! %s 前目标框里没有选中的怪 → 先选怪（Tab / 鼠标左键点名字板），不空放 c" % why, lp)
    # 1) Tab 选最近的怪（直发优先），最多试 2 次
    for _ in range(2):
        if fast_ready(lp, wait=5) and fast_tap(K_TAB):
            ok_tab = True
        else:
            r = ch.key(K_TAB)
            ok_tab = bool(r.get("ok"))
            if not ok_tab:
                fail_note(ch, r, lp, "按 Tab 选怪")
        time.sleep(0.45)
        im = mn.grab()
        if target_selected(im, lp):
            log("  ✓ Tab 选到目标（目标框已出现名字/血条）→ 再按 %s 精灵火" % K_FAERIE, lp)
            return True
    # 2) Tab 没选到 → 鼠标左键点名字板中心选怪（画面里能看到红血条名字板时）
    bars = nv.find_enemy_bars(im)
    nb = bars[0] if bars else None
    if nb is not None:
        for oy in (0, 6):
            x, y = int(round(nb[0])), int(round(nb[1])) + oy
            dx, dy = desk(x, y)
            if not left_click(ch, dx, dy):
                break
            time.sleep(0.5)
            im = mn.grab()
            if target_selected(im, lp):
                log("  ✓ 鼠标左键点名字板 (%d,%d) 选中目标（目标框已出现名字/血条）→ 再按 %s 精灵火" % (
                    x, y, K_FAERIE), lp)
                return True
    log("  ! 还是没选中目标（目标框里没有怪）→ 本轮不按 %s 精灵火（避免空放浪费 GCD）" % K_FAERIE, lp)
    return False


def click_client(ch, x, y, lp=None):
    """在游戏客户区 (x, y) 处左键单击（切聊天框 tab 等纯界面操作）：直接鼠标事件（SetCursorPos + mouse_event，
    毫秒级，不依赖 NOCA）优先；窗口不在前台/直发失败时回退 NOCA /mouse/click。返回是否成功。"""
    dx, dy = desk(x, y)
    try:
        if noca.foreground()[0] == HWND:
            _user32.SetCursorPos(int(dx), int(dy))
            time.sleep(0.05)
            _user32.mouse_event(0x0002, 0, 0, 0, 0)      # MOUSEEVENTF_LEFTDOWN
            time.sleep(0.06)
            _user32.mouse_event(0x0004, 0, 0, 0, 0)      # MOUSEEVENTF_LEFTUP
            return True
    except Exception as e:
        if lp:
            log("  ! 直发鼠标左键 (%d,%d) 失败: %s → 回退 NOCA" % (x, y, str(e)[:50]), lp)
    try:
        return left_click(ch, dx, dy)
    except Exception:
        return False


def select_combat_log_tab(ch, lp=None, why="启动后"):
    """自动点开聊天框的“战斗记录”tab：用户接管游戏时可能切到“综合/团队”等别的 tab，
    而战斗记录 OCR 只认“战斗记录”里的文字。窗口切到前台后左键单击一次（坐标见 config.json chat.*）。"""
    if not CHAT_AUTO_SELECT:
        return False
    if not ensure_fg(10, lp):
        if lp:
            log("  ! 游戏窗口切不到前台 → 先不切聊天 tab", lp)
        return False
    if lp and (VW, VH) != (1243, 1025):
        log("  ! 聊天 tab 坐标按 1243x1025 校准，当前客户区 %dx%d → 若没切到“战斗记录”请改 config.json chat.combat_log_tab_x/y" % (
            VW, VH), lp)
    ok = click_client(ch, CHAT_TAB_X, CHAT_TAB_Y, lp)
    if lp:
        if ok:
            log("  ✓ %s自动点开“战斗记录”聊天 tab（客户区 %d,%d）" % (why, CHAT_TAB_X, CHAT_TAB_Y), lp)
        else:
            log("  ! %s点击“战斗记录”聊天 tab (%d,%d) 失败（可改 config.json chat.combat_log_tab_x/y）" % (
                why, CHAT_TAB_X, CHAT_TAB_Y), lp)
    return ok


def bar_text_count(im):
    return nv.bar_text_count(im)


def map_open(im):
    """世界地图是否打开（羊皮纸 + 底栏坐标文字，见 navigate.map_open）"""
    return nv.map_open(im)


def menu_open(im):
    """游戏主菜单是否弹出：屏幕中央一列竖直排列的深红色按钮条（实际 7 条：捐赠奖励/选项/
    按键设置/宏命令设置/返回角色选择/退出游戏/返回游戏）。
    按钮是纯深红（g、b ≈ 0，r 约 70~110），而红褐色地形 g≈40、b≈24，必须卡低 g/b，
    否则地形/背包/弹窗里的杂色会被误判成主菜单，Esc 流程还会误报“按了 3 次 Esc 还开着”。"""
    px = im.convert("RGB").load()
    W, H = im.size
    bands = []
    cur = None
    for y in range(430, min(660, H)):
        cnt = 0
        xmin, xmax = W, -1
        for x in range(540, min(680, W)):
            r, g, b = px[x, y]
            if r > 50 and g <= 30 and b <= 30 and (r - g) >= 40:
                cnt += 1
                if x < xmin:
                    xmin = x
                if x > xmax:
                    xmax = x
        # 每个按钮行要有足够宽的连续深红条，避免零散红点/文字/火焰特效凑数
        if cnt >= 55 and (xmax - xmin) >= 90:
            if cur is None or y - cur[1] > 4:
                cur = [y, y]
                bands.append(cur)
            else:
                cur[1] = y
    # 真实按钮条高度约 12~16px；至少 4 条竖直排列的按钮才算主菜单（弹窗/背包/地形不满足）
    solid = [b for b in bands if 7 <= (b[1] - b[0] + 1) <= 34]
    return len(solid) >= 4


def close_menu(ch, lp=None, why=""):
    """主菜单开着就按 Esc 关掉（最多 3 次）。Esc 直发优先（不依赖 NOCA）。返回关闭后主菜单是否已关"""
    for i in range(3):
        if not (fast_ready(lp, wait=3) and fast_tap("escape", 1, 0, lp=lp)):
            ch.key("escape")
        time.sleep(0.45)
        if not menu_open(mn.grab()):
            if i == 0:
                log("  按 Esc 关闭了主菜单%s" % ("（%s）" % why if why else ""), lp)
            else:
                log("  主菜单延迟关闭（第 %d 次 Esc）%s" % (i + 1, "（%s）" % why if why else ""), lp)
            return True
    log("  ⚠ 按了 3 次 Esc 主菜单还开着%s" % ("（%s）" % why if why else ""), lp)
    return False


def press_escape(ch, lp=None, why=""):
    """按 Esc 清目标。注意：没有目标时 Esc 会弹出主菜单 → 必须立刻检测并再按 Esc 关掉，
    否则主菜单会一直挂着挡住战斗视野（以前就是这样）。直发 Esc 优先（不依赖 NOCA）。"""
    r = {"ok": True}
    if not (fast_ready(lp, wait=3) and fast_tap("escape", 1, 0, lp=lp)):
        r = ch.key("escape")
        if not r.get("ok"):
            ch.state = None
            ch.refresh()
            time.sleep(0.3)
            return r
    time.sleep(0.35)
    if menu_open(mn.grab()):
        log("  Esc 清目标时弹出了主菜单%s → 再按 Esc 关闭" % ("（%s）" % why if why else ""), lp)
        close_menu(ch, lp, why or "清目标")
    return r


# ---------------- NOCA 动作封装 ----------------

def right_click(ch, x, y):
    return ch.call("/mouse/click", {"target": {"point": {"space": "desktop_px", "x": int(x), "y": int(y)}},
                                    "button": "right", "count": 1})


def right_click_client(ch, x, y, lp=None):
    """在游戏客户区 (x, y) 处右键单击（拾取尸体）：直接鼠标事件（SetCursorPos + mouse_event，毫秒级，不依赖 NOCA）
    优先；窗口不在前台/直发失败时回退 NOCA /mouse/click。返回是否成功。"""
    dx, dy = desk(x, y)
    try:
        if noca.foreground()[0] == HWND:
            _user32.SetCursorPos(int(dx), int(dy))
            time.sleep(0.03)
            _user32.mouse_event(0x0008, 0, 0, 0, 0)      # MOUSEEVENTF_RIGHTDOWN
            time.sleep(0.05)
            _user32.mouse_event(0x0010, 0, 0, 0, 0)      # MOUSEEVENTF_RIGHTUP
            return True
    except Exception as e:
        if lp:
            log("  ! 直发鼠标右键 (%d,%d) 失败: %s → 回退 NOCA" % (x, y, str(e)[:50]), lp)
    try:
        return bool(right_click(ch, dx, dy).get("ok"))
    except Exception:
        return False


def ensure_fg(max_wait=180, lp=None):
    """游戏窗口不在前台（被别的窗口抢了焦点）时等待并定期尝试切回游戏窗口，最多 max_wait 秒。返回是否在前台"""
    t0 = time.time()
    said = False
    last_try = 0.0
    while noca.foreground()[0] != HWND:
        if not said:
            log("  游戏窗口不在前台（切到了别的窗口），等待/尝试切回...", lp)
            said = True
        if time.time() - t0 > max_wait:
            return False
        now = time.time()
        if now - last_try >= 2.0:
            last_try = now
            try:
                noca.focus_window(HWND)
            except Exception:
                pass
        time.sleep(0.5)
    if said:
        log("  游戏窗口已回到前台，继续", lp)
    return True


def fail_note(ch, r, lp=None, what="动作"):
    """NOCA 动作失败后的处理：只是“游戏窗口不在前台”时动作没发出去、state 仍有效，
    不要清空 state 重新截图（NOCA 截图刷新要 ~4s）；其他错误才重置状态。返回是否值得重试"""
    if r.get("error") == "not_foreground":
        return True
    log("  %s失败: %s" % (what, str(r)[:80]), lp)
    ch.state = None
    ch.refresh()
    return False


# ---------------- 地图 / 坐标 OCR ----------------

def open_map(ch, lp, wait_s=3.5):
    """确保地图打开且底栏坐标文字已出现。返回截图或 None"""
    im = mn.grab()
    if map_open(im):
        return im
    r = ch.key(K_MAP)
    if not r.get("ok"):
        log("  按 M 失败: %s" % str(r)[:80], lp)
        ch.state = None
        ch.refresh()
        time.sleep(0.4)
        return None
    t0 = time.time()
    while time.time() - t0 < wait_s:
        time.sleep(0.25)
        im = mn.grab()
        if map_open(im):
            return im
    return None


def close_map(ch, lp, wait_s=1.8):
    """确保地图关闭（底栏文字消失），最多按两次 M"""
    for _ in range(2):
        im = mn.grab()
        if not map_open(im):
            return True
        r = ch.key(K_MAP)
        if not r.get("ok"):
            log("  关图按 M 失败: %s" % str(r)[:80], lp)
            ch.state = None
            ch.refresh()
            time.sleep(0.4)
        t0 = time.time()
        while time.time() - t0 < wait_s:
            time.sleep(0.22)
            if not map_open(mn.grab()):
                return True
    return not map_open(mn.grab())


def ocr_player_coords(im, lp):
    """读地图底栏“玩家 x,y”，返回 (x, y) 或 None"""
    try:
        c = im.convert("RGB").crop(COORD_CROP)
        c = c.resize((c.width * 3, c.height * 3), Image.LANCZOS)
        buf = io.BytesIO()
        c.save(buf, "PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        payload = {"model": MODEL,
                   "messages": [{"role": "user", "content": OCR_PROMPT, "images": [b64]}],
                   "stream": False, "options": {"temperature": 0, "num_ctx": 512, "num_predict": 12}}
        req = urllib.request.Request(OLLAMA + "/api/chat", data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            txt = json.loads(r.read().decode("utf-8"))["message"]["content"].strip()
    except Exception as e:
        log("  坐标 OCR 失败: %s" % str(e)[:80], lp)
        return None
    m = re.search(r"(\d{1,3})\s*[,，]\s*(\d{1,3})", txt)
    if not m:
        log("  坐标 OCR 未读出: %r" % txt[:30], lp)
        return None
    x, y = int(m.group(1)), int(m.group(2))
    if not (0 <= x <= 100 and 0 <= y <= 100):
        return None
    return x, y


def bridge_shadow_log(br, im, hp, t_hp_ui, alive, tgt_v=None, events_txt="", lp=None):
    """bridge.mode=shadow：把桥接快照与当前视觉/像素读数并排打一行日志（不改任何行为），
    用来确认两边一致后，再把 config.json 的 bridge.mode 改成 on。"""
    bhp = br.hp_pct()
    btgt = br.target_name()
    bthp = br.target_hp_pct()
    bcp = br.target_cp()
    bform = br.form_name()
    bdist = br.target_dist()
    bmelee = br.target_melee()
    bpb = br.target_player_behind()
    btb = br.target_target_behind()
    bpos = br.pos()
    # 视觉/像素侧（主循环本轮已有的读数 + 像素判定；不重复调模型请求）
    cp_v = combo_points(im)
    form_v = form_of(im)
    diffs = []
    b_has_tgt = bool(br.target_exists() and not br.target_dead())
    if b_has_tgt != bool(alive):
        diffs.append("选中 视觉=%s/桥接=%s" % (bool(alive), b_has_tgt))
    if alive and b_has_tgt and tgt_v and btgt:
        if (tgt_v not in btgt) and (btgt not in tgt_v):
            diffs.append("目标名 视觉=%s/桥接=%s" % (tgt_v, btgt))
    if bcp is not None and cp_v != bcp:
        diffs.append("连击 视觉=%s/桥接=%s" % (cp_v, bcp))
    if bform in ("humanoid", "cat", "bear") and form_v != "unknown" and form_v != bform:
        diffs.append("形态 视觉=%s/桥接=%s" % (form_v, bform))
    if bhp is not None and hp > 0.02 and abs(bhp - hp) > 0.06:
        diffs.append("HP 视觉=%.0f%%/桥接=%.0f%%" % (hp * 100, bhp * 100))
    if alive and b_has_tgt and bthp is not None and t_hp_ui is not None and abs(bthp - t_hp_ui) > 0.08:
        diffs.append("目标HP 视觉=%.0f%%/桥接=%.0f%%" % (t_hp_ui * 100, bthp * 100))
    log("  [桥接影子] 桥接: 战斗=%d HP=%s 目标=%s(%s%%) cp=%s 形态=%s 距离=%s 近战=%s 玩家背后=%s 怪背后=%s 坐标=%s 区域=%s"
        " | 视觉: HP=%.0f%% 选中=%d 目标=%s(%s%%) cp=%d 形态=%s | 事件=%s%s" % (
            int(bool(br.in_combat())),
            ("%.0f%%" % (bhp * 100)) if bhp is not None else "-",
            btgt or "无", ("%.0f" % (bthp * 100)) if bthp is not None else "-",
            ("%d" % bcp) if bcp is not None else "-", bform or "-",
            ("%.1f" % bdist) if bdist is not None else "-",
            ("1" if bmelee else "0") if bmelee is not None else "-",
            ("1" if bpb else "0") if bpb is not None else "-",
            ("1" if btb else "0") if btb is not None else "-",
            ("(%.1f,%.1f)" % bpos) if bpos else "-", br.zone() or "-",
            hp * 100, int(bool(alive)), tgt_v or "-",
            ("%.0f" % (t_hp_ui * 100)) if t_hp_ui is not None else "-",
            cp_v, form_v, events_txt or "-",
            ("  ⚠差异: " + "; ".join(diffs)) if diffs else "  ✓一致"), lp)


def read_position(ch, lp):
    """读玩家坐标 (x, y)。NocaBridge（mode=on 且快照新鲜）优先：GetPlayerMapPosition 0~100，免开图/OCR；
    读不到再退回 开图 → OCR → 关图。"""
    br = bridge.get()
    if br.ok():
        pos = br.pos()
        if pos:
            return pos
    im = open_map(ch, lp)
    if im is None:
        return None
    pos = ocr_player_coords(im, lp)
    close_map(ch, lp)
    return pos


# ---------------- 拾取 ----------------

def loot_points(anchor):
    """尸体可能的屏幕位置（客户区坐标）：最后看到的血条位置下方（尸体在名字板下方）+ 屏幕中心（角色正前方）附近。
    游戏自动拾取一直开着：右键点中尸体一次就自动拾取全部，所以只列最可能的少数点位（快速直发右键，不再 12 点位慢慢试探）。"""
    pts = []
    ax, ay = anchor if anchor else CENTER
    for dx, dy in ((0, 45), (0, 70), (-25, 55), (25, 55)):
        pts.append((ax + dx, ay + dy))
    for dx, dy in ((0, 20), (0, 50)):
        pts.append((CENTER[0] + dx, CENTER[1] + dy))
    out = []
    for x, y in pts:
        x = int(x)
        y = int(y)
        if VW > 80 and VH > 120:
            x = max(40, min(VW - 40, x))
            y = max(60, min(VH - 60, y))
        if (x, y) not in out:
            out.append((x, y))
    return out


def loot_corpse(ch, lp, anchor, tag="loot"):
    """在尸体附近快速右键拾取：自动拾取一直开着（右键点中尸体即自动拾取全部），所以直发鼠标右键逐点位快速点
    （毫秒级，失败/不在前台才回退 NOCA），每点间隔 0.28s；正在掉血/挨打立刻中断返回。
    不再用模型读聊天框确认（之前 12 点位 NOCA 右键 + 最长 60s 模型请求会卡 ~80s：这期间挨打/半血都干等，
    而且之前提示“没开自动拾取”是错的，自动拾取一直开着）。"""
    pts = loot_points(anchor)
    log("  右键拾取（自动拾取已开）：锚点 %s，快速点 %d 个点位" % (str(anchor), len(pts)), lp)
    for x, y in pts:
        if being_hurt(2.5):
            log("  ! 拾取期间正在掉血/挨打 → 立刻中断拾取，马上反击", lp)
            return False
        if not ensure_fg(30, lp):
            log("    游戏窗口长时间不在前台 → 中止本次拾取", lp)
            break
        if not right_click_client(ch, x, y, lp):
            log("    右键(%d,%d) 失败 → 试下一个点位" % (x, y), lp)
            continue
        time.sleep(0.28)
    try:
        mn.grab().save(os.path.join(HERE, "shots", "farm_%s_last.png" % tag))
    except Exception:
        pass
    if being_hurt(2.5):
        log("  ! 拾取期间正在掉血/挨打 → 立刻中断拾取，马上反击", lp)
        return False
    return True


# ---------------- 战斗 ----------------

# ---------------- 战斗急速直发按键（绕过 NOCA 每次 2~3s 的往返，做到真正“马上反击”） ----------------
_user32 = ctypes.windll.user32
_VK = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "shift": 0x10,
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "insert": 0x2D, "delete": 0x2E,
    "numlock": 0x90, "capslock": 0x14, "`": 0xC0, "-": 0xBD, "=": 0xBB,
    "[": 0xDB, "]": 0xDD, "\\": 0xDC, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
}
for _i in range(10):
    _VK[str(_i)] = 0x30 + _i
for _c in "abcdefghijklmnopqrstuvwxyz":
    _VK[_c] = ord(_c.upper())
for _i in range(1, 13):
    _VK["f%d" % _i] = 0x6F + _i


def _vk_of(key):
    return _VK.get(str(key).strip().lower())


def fast_ready(lp=None, wait=0):
    """游戏窗口在前台才直接发送按键（否则可等待切回；仍不行返回 False，调用方回退 NOCA）"""
    try:
        if noca.foreground()[0] == HWND:
            return True
        if wait <= 0:
            return False
        return ensure_fg(wait, lp)
    except Exception:
        return False


# keybd_event 参数类型 + 扫描码：keybd_event 传扫描码 0 时部分旧客户端（1.12）会漏认按下/松开；
# 按住时长也要够（1.12 客户端按帧采样，30ms 太短常整下丢失，表现为“自动按 1 放不出技能、攒不上连击点”）。
_user32.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_ulong, ctypes.c_void_p]
try:
    _user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    _user32.mouse_event.argtypes = [ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
except Exception:
    pass
try:
    _user32.MapVirtualKeyW.argtypes = [ctypes.c_uint, ctypes.c_uint]
    _user32.MapVirtualKeyW.restype = ctypes.c_uint
    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.GetAsyncKeyState.restype = ctypes.c_ushort
except Exception:
    pass

_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_EXTENDED = 0x0001
_EXT_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x90}   # 方向键/Ins/Del/NumLock 需扩展键标记
_HELD_VKS = set()          # 脚本按下还没松开的键（异常/中断时补发松开）
_KEY_TAP_HOLD_MS = max(40, min(200, int(cfg.get("combat.key_hold_ms", 80))))   # 按下到松开的时长（默认 80ms）


def _vk_scan(vk):
    try:
        return int(_user32.MapVirtualKeyW(int(vk), 0)) & 0xFF
    except Exception:
        return 0


def _send_key(vk, up=False):
    """发送单个键按下/松开（带扫描码 + 扩展键标记），并记录按下状态"""
    vk = int(vk)
    scan = _vk_scan(vk)
    flags = (_KEYEVENTF_KEYUP if up else 0) | (_KEYEVENTF_EXTENDED if vk in _EXT_VKS else 0)
    _user32.keybd_event(vk, scan, flags, None)
    if up:
        _HELD_VKS.discard(vk)
    else:
        _HELD_VKS.add(vk)


def _vk_down(vk):
    _send_key(vk, up=False)


def _vk_up(vk):
    _send_key(vk, up=True)


def fast_release_stuck(lp=None, force_mods=True):
    """补发松开可能卡住的键：Ctrl/Shift/Alt 修饰键（force_mods 时无条件补发）+ 攻击键 1 + 后退 S +
    脚本记录为还按着的键。切窗口/热键中断会丢 keyup，游戏会以为键一直按着：之后按 1 变成 Ctrl+1 或
    被当作“还按着”直接忽略 → 自动放不出技能（只剩普攻）、攒不上连击点（手动按 1 正常）。
    返回补发松开的键名列表；检测到系统里确实按下（卡住）的键才写日志。"""
    fixed = []
    if force_mods:
        for name in ("ctrl", "shift", "alt"):
            vk = _vk_of(name)
            if vk is None:
                continue
            try:
                down = bool(_user32.GetAsyncKeyState(vk) & 0x8000)
            except Exception:
                down = False
            _vk_up(vk)                 # 无论系统状态如何都补发一次 KEYUP，清掉游戏侧残留
            if down:
                fixed.append(name)
    _rel = []
    for _k in (K_ATTACK, K_BACKWARD, K_CLAW, K_BITE, K_FAERIE):
        _k = str(_k)
        if _k and _k not in _rel:
            _rel.append(_k)
    for name in _rel:
        vk = _vk_of(name)
        if vk is None:
            continue
        try:
            down = bool(_user32.GetAsyncKeyState(vk) & 0x8000)
        except Exception:
            down = False
        if down or vk in _HELD_VKS:
            _vk_up(vk)
            fixed.append(name)
    for vk in list(_HELD_VKS):
        _vk_up(vk)
        fixed.append("vk:%#x" % vk)
    if fixed and lp is not None:
        log("  ! 发现按键卡住未松开（%s）→ 已补发松开（避免按技能变成 Ctrl+键 / 不被游戏识别）" % "+".join(fixed), lp)
    return fixed


def fast_release_all(lp=None):
    """松开所有脚本按下尚未松开的键 + 修饰键（脚本退出/异常时调用）"""
    for vk in list(_HELD_VKS):
        _vk_up(vk)
    return fast_release_stuck(lp, force_mods=True)


def fast_tap(key, presses=1, interval_ms=0, hold_ms=None, lp=None):
    """直接发送单键连按（keybd_event + 扫描码到前台游戏窗口，毫秒级，无 NOCA 2~3s 往返）。
    hold_ms = 每次按下保持时长（默认 _KEY_TAP_HOLD_MS=80ms；太短客户端采样不到整下丢失）；
    interval_ms = 两次按下的间隔（GCD+余量），避免按空。返回 False 表示按键映射未知，由调用方回退 NOCA。"""
    vk = _vk_of(key)
    if vk is None:
        return False
    if hold_ms is None:
        hold_ms = _KEY_TAP_HOLD_MS
    fast_release_stuck(lp)
    for i in range(presses):
        _vk_down(vk)
        try:
            time.sleep(max(0.01, hold_ms / 1000.0))
        finally:
            _vk_up(vk)
        if i + 1 < presses:
            rest = (interval_ms - hold_ms) / 1000.0
            if rest > 0:
                time.sleep(rest)
    return True


def fast_hold(key, ms, lp=None):
    """直接按住单键 ms 毫秒后松开（keybd_event 直发，绕过 NOCA 2~3s 往返）。返回 False 表示按键映射未知。"""
    vk = _vk_of(key)
    if vk is None:
        return False
    fast_release_stuck(lp)
    _vk_down(vk)
    try:
        time.sleep(max(0.02, ms / 1000.0))
    finally:
        _vk_up(vk)
    return True


def fast_hotkey(keys, hold_ms=None, lp=None):
    """直接发送组合键（如 ctrl+f3 变猎豹），返回 False 表示无法映射 → 回退 NOCA。
    try/finally 保证修饰键一定松开（切窗/异常也补发 KEYUP，防止 Ctrl 卡住让后续按 1 失效）。"""
    vks = [_vk_of(k) for k in keys]
    if not vks or any(v is None for v in vks):
        return False
    if hold_ms is None:
        hold_ms = _KEY_TAP_HOLD_MS
    fast_release_stuck(lp)
    pressed = []
    try:
        for v in vks[:-1]:
            _vk_down(v)
            pressed.append(v)
            time.sleep(0.04)
        _vk_down(vks[-1])
        pressed.append(vks[-1])
        time.sleep(max(0.05, hold_ms / 1000.0))
    finally:
        for v in reversed(pressed):
            _vk_up(v)
        fast_release_stuck(None, force_mods=True)    # 再补一次修饰键松开，确保游戏侧没残留 Ctrl/Shift/Alt
    return True


def fast_attack_step(attack_key, presses, interval_ms, back_key=None, back_ms=0, lp=None):
    """战斗中一步动作：按 1 攻击（保持 _KEY_TAP_HOLD_MS，间隔 GCD+余量），同时按住 S 后退 back_ms（真正边打边退）。
    全程直接键鼠事件、毫秒级完成，不等 NOCA 往返/模型；try/finally 保证 1 和 S 都松开（不卡键）。
    返回 False 表示按键映射缺失 → 调用方走 NOCA 兜底。"""
    vk_a = _vk_of(attack_key)
    if vk_a is None:
        return False
    vk_b = _vk_of(back_key) if (back_key and back_ms > 0) else None
    fast_release_stuck(lp)
    t0 = time.time()
    down_a = False
    try:
        presses = max(1, int(presses))
        for i in range(presses):
            _vk_down(vk_a)
            down_a = True
            time.sleep(_KEY_TAP_HOLD_MS / 1000.0)
            _vk_up(vk_a)
            down_a = False
            if i == 0 and vk_b is not None:
                # 第一下先按出去（避免移动中按不出技能），紧接着按住 S 后退
                _vk_down(vk_b)
                back_release = time.time() + back_ms / 1000.0
            if i + 1 < presses:
                target = t0 + (i + 1) * interval_ms / 1000.0
            elif vk_b is not None:
                target = back_release
            else:
                break
            while True:
                now = time.time()
                if vk_b is not None and now >= back_release:
                    _vk_up(vk_b)
                    vk_b = None
                if now >= target:
                    break
                nxt = target
                if vk_b is not None:
                    nxt = min(nxt, back_release)
                time.sleep(max(0.0, min(0.05, nxt - now)))
    finally:
        if down_a:
            _vk_up(vk_a)
        if vk_b is not None:
            _vk_up(vk_b)
    return True


def press_skill(ch, lp, key):
    """按单个技能键（NOCA 兜底，合并直发按键不可用时）：失败刷新状态。"""
    r = ch.key(str(key))
    if not r.get("ok"):
        log("  按 %s 失败: %s" % (key, str(r)[:80]), lp)
        ch.state = None
        ch.refresh()
        time.sleep(0.3)
        return False
    return True


def press_key_fast(ch, lp, key, what="按键"):
    """按单个功能键：直发 keybd_event 优先（毫秒级，不依赖 NOCA，窗口不在前台/映射未知才回退 NOCA）。
    回血/补 buff 的 F1、1、6、g、Esc 全部走这里，NOCA 动作接口挂掉也能变人形/补 buff。返回是否成功。"""
    key = str(key)
    if fast_ready(lp, wait=5) and fast_tap(key, 1, 0, lp=lp):
        return True
    r = ch.key(key)
    if not r.get("ok"):
        fail_note(ch, r, lp, what + "：按 %s " % key)
        time.sleep(0.3)
        return False
    return True


# ---------------- 猎豹输出循环（4 爪击 ×4 → 2 凶猛撕咬 ×1）+ 精灵火 c ----------------
# 用户要求：猎豹形态不再按 1（宏打不出连击点），直接按技能键 4 爪击 4 次 + 2 凶猛撕咬 1 次循环；
# 起手按 c 精灵火，然后走循环；战斗中每 40s 补一次精灵火。
_COMBO = {"i": 0, "need_faerie": True, "last_faerie_ts": 0.0, "last_faerie_try": 0.0,
          "spell_ts": 0.0, "melee_contact": False}


def combo_need_open():
    """新目标/重新开打：标记起手精灵火，把连击循环重置回第一下爪击(4)，清掉“近战接触”粘滞标记。"""
    _COMBO["need_faerie"] = True
    _COMBO["i"] = 0
    _COMBO["melee_contact"] = False


def note_melee_contact():
    """本场战斗已确认贴身打过这个目标（攒到连击点 / 近战技能在射程内）→ 不再当成远程怪主动前进。"""
    _COMBO["melee_contact"] = True


def combo_next_key():
    """当前该按的技能键：4,4,4,4,2 循环。"""
    return COMBO_KEYS[_COMBO["i"] % len(COMBO_KEYS)]


def combo_advance():
    """刚按完一个技能 → 轮到循环里的下一个键。"""
    _COMBO["i"] = (_COMBO["i"] + 1) % len(COMBO_KEYS)


def spell_gcd_wait():
    """刚按过精灵火（法术 GCD 1.5s）后还要等的秒数；没按过/已过 → 0。"""
    ts = _COMBO.get("spell_ts", 0.0)
    if ts <= 0.0:
        return 0.0
    return max(0.0, ts + (SPELL_GCD_MS + ATTACK_GCD_MARGIN_MS) / 1000.0 - time.time())


def faerie_cast(ch, lp=None, reset=False, why="起手"):
    """按 c 精灵火（直接按键优先、毫秒级；兜底 NOCA）。成功记录时间并占法术 GCD；
    reset=True（起手新目标）时连击循环重置回爪击(4)。返回是否成功。
    按 c 之前必须先确认目标框里真的选中了怪（ensure_target_for_c：本地像素判定；没选中先 Tab / 左键点名字板），
    没选中就不按 c（避免空放浪费 1.5s 法术 GCD，后面 4/2 也打不到）。"""
    now = time.time()
    _COMBO["last_faerie_try"] = now
    if not ensure_target_for_c(ch, lp, why="%s %s 精灵火" % (why, K_FAERIE)):
        _COMBO["last_faerie_try"] = time.time()
        return False
    ok = False
    if fast_ready(lp, wait=5) and fast_tap(K_FAERIE, 1, 0, lp=lp):
        ok = True
    else:
        r = ch.key(K_FAERIE)
        ok = bool(r.get("ok"))
        if not ok:
            fail_note(ch, r, lp, "按 %s 精灵火" % K_FAERIE)
    if ok:
        now = time.time()
        _COMBO["last_faerie_ts"] = now
        _COMBO["spell_ts"] = now
        _COMBO["need_faerie"] = False
        if reset:
            _COMBO["i"] = 0
        log("  ✦ 按 %s 精灵火（%s）→ 循环 %s（每 %.0fs 补精灵火）" % (
            K_FAERIE, why, COMBO_DESC, FAERIE_INTERVAL_SEC), lp)
    return ok


def faerie_maybe(ch, lp=None):
    """需要时按 c 精灵火：新目标起手（need_faerie）或距上次 ≥ FAERIE_INTERVAL_SEC(40s)。
    返回 True 表示本轮按了精灵火（占法术 GCD，本轮不再按 4/2，等下轮）。"""
    now = time.time()
    need_open = bool(_COMBO["need_faerie"])
    due = _COMBO["last_faerie_ts"] > 0.0 and (now - _COMBO["last_faerie_ts"]) >= FAERIE_INTERVAL_SEC
    if not need_open and not due:
        return False
    if not need_open and (now - _COMBO["last_faerie_ts"]) < 1.2:
        return False
    if need_open and (now - _COMBO["last_faerie_ts"]) < 1.2:
        _COMBO["need_faerie"] = False       # 起手 c 刚按过（拉怪处已按），不重复按
        return False
    if (now - _COMBO.get("last_faerie_try", 0.0)) < 1.2:
        return False                        # 失败后限频重试，避免每轮狂按
    return faerie_cast(ch, lp, reset=need_open, why="起手" if need_open else "%.0fs 补" % FAERIE_INTERVAL_SEC)


try:
    from pypinyin import lazy_pinyin as _pinyin
except Exception:
    _pinyin = None


def _norm_name(s):
    return re.sub(r"[\s\W_]+", "", s or "")


def _same_syllable(x, y):
    """同一字，或同音字（OCR 把“瘟”读成“温”）。"""
    if x == y:
        return True
    if _pinyin is None:
        return False
    try:
        return _pinyin(x)[0] == _pinyin(y)[0]
    except Exception:
        return False


def _anchored_pinyin_sim(a, b):
    """等长怪物名的容错相似度（同音字也算对）。
    只在首 2 字和尾 2 字都对得上、且长度 ≥5 时启用，这样“巨型温控蝙蝠”能认成“巨型瘟疫蝙蝠”，
    而“毒性瘟疫蝙蝠”不会混成“巨型瘟疫蝙蝠”。"""
    if len(a) != len(b) or len(a) < 5:
        return 0.0
    if not (a[:2] == b[:2] and a[-2:] == b[-2:]):
        return 0.0
    same = sum(1 for x, y in zip(a, b) if _same_syllable(x, y))
    return same / float(len(a))


def name_matches(name, targets):
    """OCR 出来的目标名是否匹配某个任务怪名（容忍 OCR 多字/少字/同音错字，防“毒性/巨型”混淆）"""
    a = _norm_name(name)
    if not a:
        return False
    for t in targets:
        b = _norm_name(t)
        if not b:
            continue
        if a == b or b in a:
            return True
        if len(a) >= 0.75 * len(b) and difflib.SequenceMatcher(None, a, b).ratio() >= 0.7:
            return True
        if _anchored_pinyin_sim(a, b) >= 0.8:
            return True
    return False


def nameplate_elite(im, bar, lp=None):
    """看姓名板血条左侧的等级文字判断是否精英。ShaguPlates 会在等级后加后缀：
    精英="55+"、稀有精英="R+"、稀有="R"。返回 True/False/None(OCR 失败)"""
    cx, cy, w = bar
    sx = int(round(cx - w / 2.0))
    box = (sx - 48, int(round(cy)) - 9, sx - 1, int(round(cy)) + 8)
    try:
        c = im.convert("RGB").crop(box)
        px = c.load()
        m = Image.new("L", c.size, 255)
        mp = m.load()
        for y in range(c.height):
            for x in range(c.width):
                r, g, b = px[x, y]
                mx = max(r, g, b)
                mn = min(r, g, b)
                if mx >= 120 and mx - mn >= 50:
                    mp[x, y] = 0
        big = m.resize((m.width * 6, m.height * 6), Image.LANCZOS)
        big.save(os.path.join(HERE, "shots", "plate_level_mask.png"))
        buf = io.BytesIO()
        big.save(buf, "PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        payload = {"model": MODEL,
                   "messages": [{"role": "user", "content": LEVEL_PROMPT, "images": [b64]}],
                   "stream": False, "options": {"temperature": 0, "num_ctx": 512, "num_predict": 8}}
        req = urllib.request.Request(OLLAMA + "/api/chat", data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            txt = json.loads(r.read().decode("utf-8"))["message"]["content"].strip()
    except Exception as e:
        log("  等级 OCR 失败: %s" % str(e)[:80], lp)
        return None
    elite = ("+" in txt) or ("＋" in txt)
    if lp:
        log("  姓名板等级 OCR %r → %s" % (txt[:10], "精英！" if elite else "普通"), lp)
    return elite


def check_adds(im, bars, target_bar, seen, lp):
    """战斗中检查画面里新出现的姓名板有没有精英。bars: 全部血条；target_bar: 当前目标的血条；
    seen: 已检查过的 [(cx, cy, t, elite)]（同一只怪移动后不重复 OCR）。返回 True=发现精英"""
    now = time.time()
    seen[:] = [s for s in seen if now - s[2] < 20.0]
    for b in bars:
        if target_bar is not None and math.hypot(b[0] - target_bar[0], b[1] - target_bar[1]) <= 70:
            continue
        hit = None
        for s in seen:
            if math.hypot(b[0] - s[0], b[1] - s[1]) <= 130:
                hit = s
                break
        if hit is not None:
            hit[0], hit[1], hit[2] = b[0], b[1], now
            if hit[3]:
                return True
            continue
        el = nameplate_elite(im, b, lp)
        seen.append([b[0], b[1], now, bool(el)])
        if el:
            return True
    return False


def nearest_bar(bars, anchor, maxd=170):
    """离 anchor 最近的血条（找不到足够近的返回 None）"""
    if not bars:
        return None
    if anchor is None:
        return bars[0]
    b = min(bars, key=lambda q: math.hypot(q[0] - anchor[0], q[1] - anchor[1]))
    return b if math.hypot(b[0] - anchor[0], b[1] - anchor[1]) <= maxd else None


# ---------------- 姿态：转身正对目标 / 后退 ----------------
# 转向一律用 A/D 转向键（纯水平转动），不要用鼠标右键拖拽：
# 实测右键拖拽灵敏度极高（几像素就把镜头甩出几十度、还会带俯仰），16px 拖拽名字板直接飞出画面。

def _turn_hold(ch, lp, key, ms, why="转向"):
    r = ch.hold(key, ms)
    if not r.get("ok"):
        fail_note(ch, r, lp, why + "按 %s " % key.upper())
        return False
    # 屏幕刷新有滞后：动作返回后立刻截图可能还是旧画面/名字板尚未画出来（实测 +0.4s 才出现、+0.8s 稳定）
    time.sleep(0.75)
    return True


def _grab_bars(retry=2):
    """截图找名字板；屏幕刷新有延迟时重试几次（间隔 0.5s）"""
    for i in range(retry + 1):
        bars = nv.find_enemy_bars(mn.grab())
        if bars or i == retry:
            return bars
        time.sleep(0.5)
    return []


def rotate_cam(ch, lp, px, why="转向"):
    """按 A/D 键水平转向：px>0 目标在右侧→按 D 右转；px<0 → 按 A 左转。ms = |px|*MS_PER_PX_TURN"""
    ms = int(max(TURN_MIN_MS, min(TURN_MAX_MS, abs(px) * MS_PER_PX_TURN)))
    return _turn_hold(ch, lp, K_TURN_R if px > 0 else K_TURN_L, ms, why)


def adjust_view(ch, lp, dx=0, dy=0):
    """按住左键拖动鼠标调整镜头视角（只转镜头，不改变角色朝向）：
    视野被树木/建筑/地形挡住，或卡住走不动时换个角度看目标/找路。"""
    r = ch.drag(dx, dy, "left", CENTER_DESK[0], CENTER_DESK[1], 260)
    if not r.get("ok"):
        fail_note(ch, r, lp, "调整视角（左键拖拽）")
        return False
    time.sleep(0.35)
    return True


def combat_view_tweak(ch, lp, n):
    """战斗中按 1 没伤害时，每隔一轮用左键拖拽调整镜头视角（视野被树木/建筑/地形遮挡时换角度看目标）。
    n 为修正次数：奇数才动，4 个方向循环（抬高 → 右扫 → 俯视 → 左扫）。返回是否执行了调整。"""
    if n % 2 != 1:
        return False
    step = (n // 2) % 4
    dx, dy = [(0, VIEW_TWEAK), (VIEW_TWEAK, 0), (0, -VIEW_TWEAK), (-VIEW_TWEAK, 0)][step]
    if adjust_view(ch, lp, dx, dy):
        log("  视野可能被树木/建筑/地形遮挡 → 按住左键拖动鼠标调整视角（dx=%+d, dy=%+d）" % (dx, dy), lp)
        return True
    return False


def face_bar(ch, lp, bar, rounds=4, deadzone=DEADZONE_X):
    """按 A/D 把目标名字板转到屏幕中间 = 角色转身正对目标。
    每轮转完重新测量名字板位置（闭环收敛，不依赖精确标定）。返回对正后的 bar；跟丢返回 None"""
    cur = bar
    for _ in range(rounds):
        dx = cur[0] - CENTER[0]
        if abs(dx) <= deadzone:
            return cur
        if not rotate_cam(ch, lp, dx, "转身正对"):
            return None
        bars = _grab_bars()
        # 一次转向可能移动很多像素（甚至 >maxd），优先匹配原名字板，找不到就退回画面里最明显的名字板
        nb = nearest_bar(bars, cur, maxd=520) or (bars[0] if bars else None)
        if nb is None:
            return None
        cur = nb
    return cur if abs(cur[0] - CENTER[0]) <= deadzone + 60 else None


def find_bar_by_turning(ch, lp, steps=10, step_ms=400):
    """原地按 D 小步右转找敌人名字板（每步约 34°，10 步约一整圈）。找到返回 bar，否则 None"""
    for _ in range(steps):
        if not _turn_hold(ch, lp, K_TURN_R, step_ms, "转身找目标"):
            return None
        bars = _grab_bars()
        if bars:
            return bars[0]
    return None


def outmatched(dh, dt):
    """是否“确实打不过”：自己每秒掉血比例 dh 至少是目标每秒掉血比例 dt 的 1.6 倍（双方都要真的在掉血）。
    关键：目标几乎不掉血（dt≈0）是朝向/距离问题不能逃；掉血速度和目标差不多甚至目标死得更快
    （dh≈dt，例如 45%→38% vs 73%→66%）也绝不能逃——那是快打死了，之前误判逃跑把 1% 血的怪放跑了。"""
    return dt >= 0.003 and dh >= 0.005 and dh >= dt * 1.6


def hurt_hist_note(hist, ts, min_gap=1.5, keep=15.0):
    """记录一次“受到伤害”时间戳：同一击可能同时被 HP 掉血和战斗记录 OCR 各看到一次 → min_gap 内只记一次；
    清掉 keep 秒之前的历史。返回最近 RANGED_HURT_WINDOW 内的受击次数。"""
    if not hist or ts - hist[-1] >= min_gap:
        hist.append(ts)
    hist[:] = [t for t in hist if ts - t <= keep]
    return len([t for t in hist if ts - t <= RANGED_HURT_WINDOW])


def ranged_mob_evidence(now, hit_ok, hurt_hist, last_hurt_ts, bar, far_note=None,
                        cp=0, melee_contact=False, facing_ok=True):
    """是否“疑似远程怪 / 怪离得远够不到”：还没贴身打中过目标 + 持续掉血（最近 8s ≥2 次受击且最近 3s 还在掉）
    + 目标确实在正前方且不在近战距离：far_note 非空（由动作条 2/4/5/8 按键数字颜色判定，读不到再退回名字板宽度估算）。
    关键排除项（11:20 缝合傀儡是近战怪却因为“近战技能红=背对它”被误判成远程怪，主动按 W 前进挨打）：
      - cp>0：目标头像右上角已经攒出猫德连击点 → 一定是近战怪，绝不前进；
      - melee_contact：本场战斗曾贴身打到过它/近战技能在射程内 → 粘滞判为近战怪；
      - not facing_ok：目标不在正前方，动作条 2/4/5 变红是“背对/朝向”问题而非距离远 → 靠按 S 后退调整，不前进。
    只有以上都排除后仍持续挨打 + 一直够不着，才允许战斗中主动小步往前走。
    返回 (ok, 原因说明)。"""
    if cp > 0 or melee_contact:
        return False, ""
    if hit_ok:
        return False, ""
    if not facing_ok:
        return False, ""
    hurts = [t for t in hurt_hist if now - t <= RANGED_HURT_WINDOW]
    if last_hurt_ts <= 0.0 or (now - last_hurt_ts) > 3.0 or len(hurts) < RANGED_HURT_MIN_HITS:
        return False, ""
    if far_note is None:
        if not mob_far(bar):
            return False, ""
        far_s = "目标名字板宽 %dpx(<=%d 视为较远)" % (int(float(bar[2])), FAR_PLATE_WIDTH)
    elif not far_note:
        return False, ""
    else:
        far_s = far_note
    return True, "近 %.0fs 受到 %d 次伤害、%s" % (RANGED_HURT_WINDOW, len(hurts), far_s)


def far_range_note(im, bar):
    """目标是否不在近战距离（返回原因说明；在近战距离/读不到返回 ""）。
    优先用动作条 2/4/5/8 按键数字颜色（红=超出距离；8 红=30 码外怪离很远），读不到再退回名字板宽度估算。"""
    state, _c = action_range_state(im)
    if state == "melee":
        return ""
    if state == "out_all":
        return "动作条按键数字 2/4/5/8 全红（连精灵火 30 码也够不着，怪离很远）"
    if state == "out_melee":
        return "动作条按键数字 2/4/5 红色、8 白色（不在近战距离，但在 30 码内）"
    if mob_far(bar):
        return "名字板宽 %dpx<=%d（动作条数字没读出，按名字板估算离得远）" % (int(float(bar[2])), FAR_PLATE_WIDTH)
    return ""


def mob_far(bar):
    """目标离得远（ShaguPlates 名字板宽 <= FAR_PLATE_WIDTH，近战够不到）；看不到名字板时返回 False。"""
    if bar is None or len(bar) < 3:
        return False
    return float(bar[2]) <= FAR_PLATE_WIDTH


# ---- 动作条按键数字颜色 → 目标距离（比名字板宽度可靠；需已选中目标） ----
# 选中目标后，动作条按钮右上角的按键数字：不在射程 → 红色；在射程/战斗中 → 白(灰)色。
# 2/4/5 是猎豹近战技能：红 = 怪不在近战距离；8 是精灵火（30 码）：红 = 连远程也够不着，怪离很远。
# 坐标（1243x1025 客户区实测）：按钮行底边向上约 40px，第 2 个按钮数字中心 x≈200，间隔≈40.55px。
AB_LABEL_X0 = 200.5               # 第 2 个按钮按键数字中心 x（客户区坐标）
AB_LABEL_PITCH = 40.55            # 相邻按钮间距
AB_LABEL_HALF_W = 9               # 数字框半宽
AB_LABEL_Y_ABOVE_BOTTOM = 47      # 数字框上边距窗口底边
AB_LABEL_H = 14                   # 数字框高度
AB_MELEE_SLOTS = (2, 4, 5)        # 近战技能按钮（红 = 不在近战距离）
AB_RANGED_SLOT = 8                # 精灵火按钮（红 = 30 码也够不着）


def action_label_color(im, slot):
    """动作条第 slot 个按钮右上角按键数字颜色：'red'=超出距离（红字）、'white'=在距离内（白/灰字）、'unknown'=读不到。"""
    w, h = im.size
    cx = int(round(AB_LABEL_X0 + (slot - 2) * AB_LABEL_PITCH))
    x0, x1 = max(0, cx - AB_LABEL_HALF_W), min(w, cx + AB_LABEL_HALF_W)
    y1 = h - (AB_LABEL_Y_ABOVE_BOTTOM - AB_LABEL_H)
    y0 = h - AB_LABEL_Y_ABOVE_BOTTOM
    if x1 <= x0 or y1 <= y0:
        return "unknown"
    reg = im.convert("RGB").crop((x0, y0, x1, y1))
    red = light = 0
    for r, g, b in reg.getdata():
        if r >= 145 and r - g >= 55 and r - b >= 40 and g <= 120:
            red += 1
        elif min(r, g, b) >= 115 and max(r, g, b) - min(r, g, b) <= 40:
            light += 1
    if red >= 6 and red >= light:
        return "red"
    if light >= 6:
        return "white"
    return "unknown"


def action_range_state(im):
    """用动作条 2/4/5/8 按键数字颜色判断目标距离（需已选中目标才准确；没选中目标时数字都是灰白）：
      'melee'     2/4/5 白（在近战距离内）
      'out_melee' 2/4/5 红、8 白（不在近战距离，但在精灵火 30 码内）
      'out_all'   8 也红（连精灵火 30 码也够不着 → 怪离很远）
      'unknown'   读不到/颜色矛盾（调用方可退回名字板宽度估算）
    返回 (state, detail_dict)。"""
    c = {k: action_label_color(im, k) for k in (2, 4, 5, 8)}
    whites = sum(1 for k in AB_MELEE_SLOTS if c[k] == "white")
    reds = sum(1 for k in AB_MELEE_SLOTS if c[k] == "red")
    if whites >= 2:
        return "melee", c
    if reds >= 2:
        return ("out_all" if c[AB_RANGED_SLOT] == "red" else "out_melee"), c
    if c[AB_RANGED_SLOT] == "red":
        return "out_all", c
    if c[AB_RANGED_SLOT] == "white" and reds == 0 and whites == 0:
        return "unknown", c
    return "unknown", c


def no_forward_window(now, combat_enter_ts):
    """刚进入战斗后的 COMBAT_NO_FORWARD_SEC 秒内 → 绝不往前走（先等怪自己跑过来；够不着先变人形回血）。"""
    return COMBAT_NO_FORWARD_SEC > 0.0 and combat_enter_ts > 0.0 and (now - combat_enter_ts) < COMBAT_NO_FORWARD_SEC


def death_log_clears(now, last_hurt_ts, hurt_window=None):
    """战斗记录 OCR 到“目标死亡了/你杀死了X” → 说明刚脱战（停止后退/停止攻击/去拾取/回血）。
    例外：还在持续掉血（最近 hurt_window 秒内受过伤、或后台线程刚看到掉血）→ 可能同时对抗多个怪，继续战斗。
    返回 True=按刚脱战处理。"""
    hurt_window = COMBAT_HURT_RECENT_SEC if hurt_window is None else hurt_window
    if last_hurt_ts > 0.0 and (now - last_hurt_ts) < hurt_window:
        return False
    if being_hurt(hurt_window):
        return False
    return True


def recently_in_combat(now, combat_lock, last_hurt_ts):
    """在战斗中，或最近 COMBAT_RECENT_SEC 秒内挨过打 → 仍按“战斗中”对待（不往前走/够不着先变人形回血；
    避免战斗状态 2s/4s 窗口刚过期、下一击还没到的空档里又开始往前走）。"""
    return bool(combat_lock) or (last_hurt_ts > 0.0 and (now - last_hurt_ts) < COMBAT_RECENT_SEC)


def mob_losing_hp(now, last_drop_ts, hold=None):
    """怪物最近是否掉过血（自己确实打到目标了）：目标 HP 下降 / 战斗记录“你击中X造成伤害”都会刷新 last_drop_ts。
    掉血后 COMBAT_BACK_HOLD_SEC 内算“已经打到怪” → 停止按 S 后退（被打就反击+后退，直到怪物掉血为止）。"""
    hold = COMBAT_BACK_HOLD_SEC if hold is None else hold
    return last_drop_ts > 0.0 and (now - last_drop_ts) < hold


def back_until_hit(now, last_hurt_ts, last_drop_ts, hurt_window=None):
    """被打之后这一轮要不要边反击边按 S 后退（直到怪物掉血为止，不再限“最多 3 步”）：
      - 最近 hurt_window(COMBAT_BACK_LATCH_SEC=10s) 没挨过打 → 不退（怪不打我们了/脱战了，别越退越远）；
        用 10s 而不是 3s：掉血/战斗记录信号间隔就有 4~8s（血条每掉 1% 才报一次），3s 窗口会退一两步就断掉；
      - 怪物刚掉过血（mob_losing_hp）→ 已经打到怪了 → 停止后退，原地按技能打。
    之前用 `not hit_ok` / `back_steps < 3`：一场长时间打不中（被恐惧/怪在背后）的战斗退 3 步后就再也不退，
    而且 hit_ok 一旦置 True 只要还挨打就不会被清 → 被怪一直从背后打也不按 S。"""
    hurt_window = COMBAT_BACK_LATCH_SEC if hurt_window is None else hurt_window
    if last_hurt_ts <= 0.0 or (now - last_hurt_ts) >= hurt_window:
        return False
    if mob_losing_hp(now, last_drop_ts):
        return False
    return True


def clog_silent_back(now, silent_since, presses):
    """44442 循环时战斗记录里一直没有任何关联记录 → 判定怪在屁股后面打你 → 边按技能边按 S 后退：
      - silent_since：本轮连续按 4/2、且战斗记录没有任何关联记录（你击中/未命中/需要面对/受到伤害/死亡）的起点；
        任何一条关联记录出现、或目标掉血、换目标/击杀 → 调用方把 silent_since 清 0；
      - 按过至少 CLOG_SILENT_MIN_PRESSES(3) 次技能、且静默超过 CLOG_SILENT_SEC(6s) 才退（OCR 有 1.5~3s 延迟，
        太短会误退）；之后每个技能周期都会继续边打边退，直到战斗记录重新出现（怪转到正面）或目标掉血。"""
    if silent_since <= 0.0 or presses < CLOG_SILENT_MIN_PRESSES:
        return False
    return (now - silent_since) >= CLOG_SILENT_SEC


def reengage(ch, lp, last_bar_xy, no_walk=False):
    """按 1 没伤害时修正姿态/位置（先排查朝向，绝不一上来就跑）：
      - 名字板在视野里但偏离中心 → 转身正对（怪在角色侧面）
      - 名字板已在屏幕中间（已正对）→ 够不到 → 按住 W 靠近（no_walk=True 时只原地等，不往前走）
      - 视野里看不到名字板 → 目标多半在背后/侧后：先快速转身约 180° 再看，找到就正对；
        整圈都没有 → 先按 S 后退一点再找，最后按 W 前进找（no_walk=True 时跳过最后的前进）
    返回 (new_bar_xy, what)，what ∈ face/walk/turn/back/stay/none"""
    bars = nv.find_enemy_bars(mn.grab())
    # 注意：last_bar 可能是上一只怪的旧位置（离当前名字板 >maxd），找不到时要退回“画面里最近的任意名字板”，
    # 否则明明有名字板却当成“视野里没有”去原地转圈
    tb = (nearest_bar(bars, last_bar_xy, maxd=260) if last_bar_xy else None) or (bars[0] if bars else None)
    if tb is not None:
        if abs(tb[0] - CENTER[0]) > NO_DMG_DEADZONE:
            nb = face_bar(ch, lp, tb, deadzone=NO_DMG_DEADZONE)
            return ((nb[0], nb[1]) if nb else None), "face"
        if no_walk:
            return (tb[0], tb[1]), "stay"      # 刚进战斗/拉怪等待中：已正对但不往前走，原地继续按技能等怪过来
        # 已经正对但够不到（怪太远）→ 向前走靠近；名字板越靠上（纵向离中心越远）通常越远 → 走久一点
        dy = max(0, CENTER[1] - tb[1])
        ms = int(min(2600, max(1100, 1000 + (dy - 100) * 4)))
        if fast_ready(lp, wait=5) and fast_hold(K_FORWARD, ms):
            pass                                   # 直接按住 W：毫秒级，不绕 NOCA 往返
        else:
            r = ch.hold(K_FORWARD, ms)
            if not r.get("ok"):
                fail_note(ch, r, lp, "靠近目标：按 W ")
                time.sleep(0.3)
        time.sleep(0.2)
        nb = nearest_bar(nv.find_enemy_bars(mn.grab()), tb, maxd=320)
        if nb is None:
            nb = tb
        return (nb[0], nb[1]), "walk"
    # 看不到名字板：目标很可能在背后/侧后（正在被它打）→ 先快速转身约 180° 直面它，比慢慢扫一圈快得多
    if _turn_hold(ch, lp, K_TURN_R, 850, "转身找目标（约 180°）"):
        bars = _grab_bars()
        if bars:
            nb = bars[0]
            if abs(nb[0] - CENTER[0]) > NO_DMG_DEADZONE:
                nb = face_bar(ch, lp, nb, deadzone=NO_DMG_DEADZONE) or nb
            return (nb[0], nb[1]), "turn"
    # 半圈还没看到 → 剩下的半圈用小步补扫
    nb = find_bar_by_turning(ch, lp, steps=6, step_ms=350)
    if nb is not None:
        if abs(nb[0] - CENTER[0]) > NO_DMG_DEADZONE:
            nb = face_bar(ch, lp, nb, deadzone=NO_DMG_DEADZONE) or nb
        return (nb[0], nb[1]), "turn"
    # 整圈都没看到 → 退后一点再找（怪可能贴脸/卡在背后视角盲区）
    r = ch.hold(K_BACKWARD, 450)
    if not r.get("ok"):
        fail_note(ch, r, lp, "后退：按 S ")
    time.sleep(0.25)
    nb = find_bar_by_turning(ch, lp, steps=4, step_ms=350)
    if nb is not None:
        if abs(nb[0] - CENTER[0]) > NO_DMG_DEADZONE:
            nb = face_bar(ch, lp, nb, deadzone=NO_DMG_DEADZONE) or nb
        return (nb[0], nb[1]), "back"
    if no_walk:
        nb = nearest_bar(nv.find_enemy_bars(mn.grab()), None)
        return ((nb[0], nb[1]) if nb else None), "none"
    r = ch.hold(K_FORWARD, 800)
    if not r.get("ok"):
        fail_note(ch, r, lp, "前进找目标：按 W ")
    time.sleep(0.25)
    nb = nearest_bar(nv.find_enemy_bars(mn.grab()), None)
    return ((nb[0], nb[1]) if nb else None), "none"


# ---------------- 脱战回血（变人形 → F1 选自己 → 2 → 3） ----------------

def form_of(im):
    """看玩家头像框资源条颜色判断形态：蓝=人形(法力)，黄=猎豹(能量)，红=熊(怒气)，unknown=看不清/空条。
    NocaBridge（bridge.mode=on 且快照新鲜）优先：GetShapeshiftForm() → caster/cat/bear/travel/..."""
    br = bridge.get()
    if br.ok():
        f = br.form_name()
        if f in ("humanoid", "cat", "bear", "travel", "aquatic", "moonkin", "tree"):
            return f
    reg = im.convert("RGB").crop(RES_CROP)
    px = reg.load()
    blue = yellow = red = 0
    for y in range(reg.height):
        for x in range(reg.width):
            r, g, b = px[x, y]
            if b >= 70 and b - r >= 35 and b >= g:
                blue += 1
            elif r >= 100 and g >= 90 and b <= 80 and abs(r - g) <= 50:
                yellow += 1
            elif r >= 100 and g <= 75 and b <= 75 and r - g >= 45:
                red += 1
    if yellow >= 8 and yellow >= blue and yellow >= red:
        return "cat"
    if blue >= 8 and blue >= red:
        return "humanoid"
    if red >= 8:
        return "bear"
    return "unknown"


_CAT_FORM_TS = 0.0      # 最近一次按变身键变猎豹的时间（用于等变身 1.5s 公共冷却）


def note_cat_form():
    """记录刚刚按下变猎豹键：之后 FORM_GCD_MS 内按 1 放不出技能。"""
    global _CAT_FORM_TS
    _CAT_FORM_TS = time.time()


def cat_gcd_wait():
    """距变身 1.5s 公共冷却结束还要等多少秒（没变身/已过 → 0）"""
    if _CAT_FORM_TS <= 0.0:
        return 0.0
    return max(0.0, _CAT_FORM_TS + (FORM_GCD_MS + ATTACK_GCD_MARGIN_MS) / 1000.0 - time.time())


def ensure_form(ch, lp, want, tries=6):
    """确保处于 want 形态（humanoid / cat）。按对应形态键：猫/熊再按一次 = 取消形态变人形。
    按键后分两次确认（1.3s / 2.2s），避免变身动画慢时误判而多按一次把形态又切回去。
    返回最终 form_of 结果"""
    f = form_of(mn.grab())
    for _ in range(tries):
        if f == want:
            return f
        if want == "humanoid":
            if f == "cat":
                key, label = FORM_KEYS["cat"], "取消猎豹形态 → 人形"
            elif f == "bear":
                key, label = FORM_KEYS["bear"], "取消熊形态 → 人形"
            else:
                # 资源条为空看不出形态（熊 0 怒气 / 猎豹 0 能量 / 人形 0 法力）：按熊形态键试一步
                # （熊→人形；人形→熊→再按一次回到人形；若其实是猎豹下轮按猫键取消）
                key, label = FORM_KEYS["bear"], "形态看不清 → 按熊形态键尝试变人形"
        else:  # want == "cat"
            if f == "humanoid":
                key, label = FORM_KEYS["cat"], "变猎豹形态"
            else:
                time.sleep(0.6)
                f = form_of(mn.grab())
                continue
        # 形态键之前先确保游戏窗口在前台（被别的窗口抢焦点时按键会发不出去）
        ensure_fg(15, lp)
        if fast_ready(lp, wait=5) and fast_hotkey(key):
            pass                              # 直发热键（毫秒级，不依赖 NOCA 动作接口）
        else:
            r = ch.hotkey(key)
            if not r.get("ok"):
                if r.get("error") == "not_foreground":
                    ensure_fg(10, lp)
                    continue
                log("  %s（%s）失败: %s" % (label, "+".join(key), str(r)[:60]), lp)
                ch.state = None
                ch.refresh()
                time.sleep(0.5)
                continue
        log("  %s（%s）成功" % (label, "+".join(key)), lp)
        if want == "cat":
            note_cat_form()
        for delay in (1.3, 0.9):
            time.sleep(delay)
            f = form_of(mn.grab())
            if want == "cat" and f == "unknown":
                # 刚变猎豹时能量可能是 0（资源条是空的）→ 看不出黄色；之前是人形，蓝条消失即变身成功
                return "cat"
            if f == want:
                return f
    return f


def ensure_cat_ready(ch, lp, tries=2):
    """拉怪/开打前确保角色处于猎豹形态（按 1 才会放猫形态攻击技能，否则人形按 1 是治疗法术，
    伤害只剩普通攻击）。资源条空（形态 unknown：多半人形无法力/熊 0 怒气）时也按猫形态键尝试；
    仍变不了（法力不足）返回 False，调用方应等回蓝后再拉怪，绝不能在人形下硬开打。"""
    for i in range(tries):
        f = form_of(mn.grab())
        if f == "cat":
            return True
        why = {"humanoid": "（当前人形）", "bear": "（当前熊形态）"}.get(
            f, "（形态看不清：资源条为空，可能人形缺法力 / 熊 0 怒气）")
        if i == 0:
            log("  → 变猎豹（%s）%s" % ("+".join(FORM_KEYS["cat"]), why), lp)
        ensure_fg(15, lp)
        if fast_ready(lp) and fast_hotkey(FORM_KEYS["cat"]):
            note_cat_form()
        else:
            r = ch.hotkey(FORM_KEYS["cat"])
            if not r.get("ok"):
                fail_note(ch, r, lp, "变猎豹")
                time.sleep(0.4)
                continue
            note_cat_form()
        # 等变身动画 + 资源条刷新（刚变猫时能量可能从 0 开始，稍等一下让黄色能量条出现）
        time.sleep(0.9)
        f2 = form_of(mn.grab())
        if f2 == "cat":
            return True
        if f2 == "unknown":
            time.sleep(0.8)
            f2 = form_of(mn.grab())
            if f2 == "cat":
                return True
        if f2 == "humanoid":
            log("  ! 变猎豹未成功（按了猫键仍为人形，可能法力不足）→ 等回蓝后重试", lp)
            time.sleep(0.8)
            continue
        log("  ! 变猎豹后形态仍看不清（%s）→ 重试" % f2, lp)
        time.sleep(0.5)
    return form_of(mn.grab()) == "cat"


def human_self_care(ch, lp, heal_target=None, max_rounds=6, buffs=None, buff_gcd_sec=1.8):
    """同一个“人形态会话”里一次做完：回血 + 补到期常驻 buff —— 只变一次人形、只变回一次猎豹，不来回变身。
    heal_target=None（或 <=0）表示这次只补 buff 不回血；buffs 为空表示只回血（等同旧 heal_self 行为）。
    回血：变人形 → F1 选自己 → 人形态按 1（治疗法术）→ 等读条/生效 → 看血量；直到 HP≥target、或持续没效果/被攻击打断；
    读条期间持续检测战斗记录里的“受到伤害”事件/自身血量下降：一旦被攻击立即中断，记 HEAL_INTERRUPT_TS 并马上变回猎豹。
    没被打断时在同一个形态里顺带按完 buffs（每个等 1.8s 公共冷却）→ Esc 清目标 → 只变回一次猎豹。
    返回 (heal_ok, done_buffs)：heal_ok=是否达到目标血量（只补 buff 时恒 False）；done_buffs=实际按过键的 buff 列表。"""
    global HEAL_INTERRUPT_TS
    buffs = list(buffs or [])
    do_heal = (heal_target is not None) and float(heal_target) > 0.0
    if (not do_heal) and (not buffs):
        return False, []
    pausectl.wait_if_paused(lp, log)

    def attacked():
        # 遭到攻击：优先看桥接事件（player_hurt 掉血 / clog hurt 战斗记录受到伤害），桥接不可用时回退战斗记录 OCR。
        # 只查看共享缓冲 _BR_EVQ 不取走 → hurt/hit/death 等事件留给主循环照常处理。
        br2 = bridge.get()
        if BRIDGE_CLOG and br2.enabled and br2.mode == "on":
            bridge_events_poll(br2)
            if br2.fresh():
                return any(_ev_is_hurt(ev) for _, ev in _BR_EVQ)
        return any(k == "hurt" for _, k, _ in clog_drain())

    hp0 = 0.0
    if do_heal:
        im = mn.grab()          # 只补 buff 时不需要截图（ensure_form 自己会截）
        if _UI_BG_STARTED:
            v = _UI_LAST.get("hp")
            hp0 = float(v) if v is not None else 0.0
            if hp0 <= 0.02:
                hp0 = hp_fraction(im, lp, force=True)      # 缓存还没首帧（极少见）
        else:
            hp0 = hp_fraction(im, lp, force=True)
        log("  回血：当前血量 %.0f%%（形态=%s）→ 变人形、选自己、按 %s 回血%s" % (
            hp0 * 100, form_of(im), K_HUMAN_HEAL,
            ("，同一次人形态里顺带补 buff：%s" % "、".join(
                "%s(按 %s)" % (b["name"], b["key_resolved"]) for b in buffs)) if buffs else ""), lp)
        if attacked():
            HEAL_INTERRUPT_TS = time.time()
            log("  ! 回血前战斗记录出现受到伤害文字（正在战斗/挨打）→ 不变人形，立即反击", lp)
            return False, []
    else:
        log("  脱战补常驻 buff（切一次人形一起做完）：%s" % "、".join(
            "%s(按 %s)" % (b["name"], b["key_resolved"]) for b in buffs), lp)
    f0 = ensure_form(ch, lp, "humanoid")
    if f0 != "humanoid":
        if do_heal and buffs:
            log("  ! 变人形失败（当前形态=%s，可能没法力）→ 本次不回血也不补 buff" % f0, lp)
        elif do_heal:
            log("  ! 变人形失败（当前形态=%s，可能没法力）→ 本次不回血" % f0, lp)
        else:
            log("  ! 补 buff 需要人形，但变人形失败（当前形态=%s，可能没法力）→ 稍后重试" % f0, lp)
        return False, []
    interrupted = False
    if do_heal and attacked():
        interrupted = True
        HEAL_INTERRUPT_TS = time.time()
        log("  ! 回血期间战斗记录出现受到伤害文字（遭到攻击）→ 立即中断回血、变回猎豹反击", lp)
    if not interrupted:
        ensure_fg(15, lp)
        if not press_key_fast(ch, lp, K_SELF, "选自己（%s）" % K_SELF):   # 选自己（直发，不依赖 NOCA）
            log("  ! 选自己（%s）失败 → 仍尝试按键" % K_SELF, lp)
        time.sleep(0.3)
    last = hp0
    stagnant = 0
    if do_heal and not interrupted:
        for i in range(max_rounds):
            if interrupted:
                break
            pausectl.wait_if_paused(lp, log)
            ensure_fg(10, lp)
            t_cast = time.time()
            if not press_key_fast(ch, lp, K_HUMAN_HEAL, "按 %s 回血" % K_HUMAN_HEAL):
                log("  ! 回血：按 %s 失败 → 本轮跳过" % K_HUMAN_HEAL, lp)
                time.sleep(0.5)
                continue
            # 等读条（治疗之触最长 3.5s）+ 生效；拆成小步持续监听战斗记录，被攻击立刻中断，不站着读条挨打
            t_wait = time.time()
            while time.time() - t_wait < 3.7:
                time.sleep(0.2)
                if attacked():
                    interrupted = True
                    HEAL_INTERRUPT_TS = time.time()
                    log("  ! 回血期间战斗记录出现受到伤害文字（遭到攻击）→ 立即中断回血、变回猎豹反击", lp)
                    break
                hp_c = _UI_LAST.get("hp") if _UI_BG_STARTED else None   # 后台线程缓存的新血量：读条期间掉血也是被攻击
                if hp_c is not None and 0.02 < hp_c < hp0 - 0.03:
                    interrupted = True
                    HEAL_INTERRUPT_TS = time.time()
                    log("  ! 回血期间血量下降 %.0f%% → %.0f%%（遭到攻击）→ 立即中断回血、变回猎豹反击" % (
                        hp0 * 100, hp_c * 100), lp)
                    break
            if interrupted:
                break
            if _UI_BG_STARTED:
                # 等后台界面线程刷新出“读条结束/生效之后”的新血量（最多 12s；不抢模型锁、不自己同步发模型请求）
                hp = ui_wait_hp(t_cast + 3.2, timeout=12.0)
                if hp is None:
                    log("  回血第 %d 轮：按 %s 后 12s 内界面模型没刷新出新血量 → 继续下一轮（不判定）" % (
                        i + 1, K_HUMAN_HEAL), lp)
                    continue
            else:
                hp = hp_fraction(mn.grab(), lp, force=True)
                if hp <= 0.02:                    # 偶发读不到 → 再读一次
                    time.sleep(0.35)
                    hp = hp_fraction(mn.grab(), lp, force=True)
            log("  回血第 %d 轮：按 %s 后 HP %.0f%%" % (i + 1, K_HUMAN_HEAL, hp * 100), lp)
            if hp > 0.02 and hp >= heal_target:
                break
            if hp > 0.02 and hp < last - 0.05:
                HEAL_INTERRUPT_TS = time.time()
                log("  ! 回血期间血量反而下降（遭到攻击）→ 停止回血", lp)
                interrupted = True
                break
            if hp > 0.02 and hp <= last + 0.01:
                stagnant += 1
                if stagnant >= 2:
                    log("  ! 连续按 %s 血量没有变化 → 停止回血" % K_HUMAN_HEAL, lp)
                    break
            else:
                stagnant = 0
            if hp > 0.02:
                last = hp
    if interrupted:
        # 被打断：不耽误时间按 Esc（慢），立即直接变回猎豹，让主循环马上进入战斗反击（本次也不再补 buff）
        f_now = form_of(mn.grab())
        if f_now in ("humanoid", "bear"):
            if fast_ready(lp, wait=5) and fast_hotkey(FORM_KEYS["cat"]):
                note_cat_form()
                log("  ! 回血被打断 → 立即变回猎豹（不等 NOCA）", lp)
            else:
                ensure_form(ch, lp, "cat")
        return False, []
    hp = None
    if do_heal:
        im = mn.grab()
        if _UI_BG_STARTED:
            v = _UI_LAST.get("hp")
            hp = float(v) if v is not None else last
        else:
            hp = hp_fraction(im, lp, force=True)
        log("  回血结束：HP %.0f%%%s" % (
            hp * 100, ("（已回到 %d%% 以上）" % int(heal_target * 100)) if hp >= heal_target
            else ("（未到 %d%%）" % int(heal_target * 100))), lp)
    done = []
    if buffs:
        # 已经在人形态、自己也是选中目标（F1 选过）：直接按键补 buff，不再来回变身
        log("  人形态里顺带补常驻 buff：%s" % "、".join(
            "%s(按 %s)" % (b["name"], b["key_resolved"]) for b in buffs), lp)
        for b in buffs:
            pausectl.wait_if_paused(lp, log)
            ensure_fg(10, lp)
            if not press_key_fast(ch, lp, b["key_resolved"], "按 buff 键 %s" % b["key_resolved"]):
                log("  ! 补 buff：按 %s 失败（%s）→ 稍后重试" % (b["key_resolved"], b["name"]), lp)
                continue
            done.append(b)
            time.sleep(buff_gcd_sec)              # 等公共冷却（瞬发法术 1.5s GCD）结束，避免下一个键按不出来
    press_escape(ch, lp, "回血后清自己" if do_heal else "补 buff 后清自己")
    time.sleep(0.25)
    f = ensure_form(ch, lp, "cat")
    if f != "cat":
        log("  ! 变回猎豹失败（当前形态=%s，可能法力不足）；下轮战斗前会再试" % f, lp)
    heal_ok = bool(do_heal and hp is not None and hp >= heal_target - 0.03)
    return heal_ok, done


def heal_self(ch, lp, target=HEAL_HP, max_rounds=6, buffs=None):
    """脱战回血：变人形 → F1 选自己 → 人形态按 1（治疗法术）→ 等读条/生效 → 看血量；
    直到 HP≥target、或持续没效果/被攻击打断 → Esc 清目标 → 变回猎豹。返回是否达到目标血量。
    读条期间持续检测战斗记录文字里的“受到伤害”事件/自身血量下降：一旦被攻击立即中断，记 HEAL_INTERRUPT_TS 并马上变回猎豹。
    buffs（到期常驻 buff 列表）不为空时在同一次人形态里顺带补完，只变一次人形、不来回变身。"""
    ok, _done = human_self_care(ch, lp, heal_target=target, max_rounds=max_rounds, buffs=buffs)
    return ok


def combat_heal_self(ch, lp, target=HEAL_HP, rounds=COMBAT_HEAL_ROUNDS):
    """战斗中怪离得远够不着时：不往前走，先变人形 → F1 选自己 → 人形态按 1 给自己回血（最多 rounds 轮）→
    Esc 清自己 → 变回猎豹。与 heal_self 不同：不会因为“还在挨打/血量下降”就中断（怪在远处打你时正是要回血的时候）。
    返回是否把血量回到 target 以上。"""
    pausectl.wait_if_paused(lp, log)
    ensure_fg(15, lp)
    if ensure_form(ch, lp, "humanoid") != "humanoid":
        log("  ! 战斗回血：变人形失败（可能没法力）→ 不变人形，继续用猎豹形态打", lp)
        ensure_form(ch, lp, "cat")
        return False
    if not press_key_fast(ch, lp, K_SELF, "战斗回血选自己（%s）" % K_SELF):
        log("  ! 战斗回血：选自己（%s）失败 → 仍尝试按 %s 回血" % (K_SELF, K_HUMAN_HEAL), lp)
    time.sleep(0.3)
    hp_last = None
    if _UI_BG_STARTED:
        v = _UI_LAST.get("hp")
        hp_last = float(v) if v is not None else None
    if hp_last is None or hp_last <= 0.02:
        hp_last = hp_fraction(mn.grab(), lp, force=True)
    best = hp_last if hp_last and hp_last > 0.02 else 0.0
    for i in range(max(1, int(rounds))):
        pausectl.wait_if_paused(lp, log)
        ensure_fg(10, lp)
        t_cast = time.time()
        if not press_key_fast(ch, lp, K_HUMAN_HEAL, "战斗回血按 %s" % K_HUMAN_HEAL):
            log("  ! 战斗回血：按 %s 失败 → 放弃本轮" % K_HUMAN_HEAL, lp)
            time.sleep(0.4)
            continue
        # 等治疗之触读条（最长 3.5s）+ 生效；不与怪对拼，只等读条结束
        t_wait = time.time()
        while time.time() - t_wait < 3.7:
            time.sleep(0.2)
        if _UI_BG_STARTED:
            # 等后台界面线程刷新出“读条结束/生效之后”的新血量（最多 8s；不抢模型锁、不自己同步发模型请求）
            hp = ui_wait_hp(t_cast + 3.2, timeout=8.0)
            if hp is None:
                v = _UI_LAST.get("hp")
                hp = float(v) if v is not None else None
        else:
            hp = hp_fraction(mn.grab(), lp, force=True)
        if hp is None or hp <= 0.02:
            log("  战斗回血第 %d 轮：按 %s 后读不到新血量 → 放弃回血" % (i + 1, K_HUMAN_HEAL), lp)
            break
        hp = float(hp)
        log("  战斗回血第 %d 轮：按 %s 后 HP %.0f%%" % (i + 1, K_HUMAN_HEAL, hp * 100), lp)
        if hp > best:
            best = hp
        if hp >= target:
            break
        if i > 0 and hp <= best - 0.05:
            break                              # 血量还在掉（读条被怪打断/打退）→ 别在人类形态硬撑，回猎豹
    press_escape(ch, lp, "战斗回血后清自己")
    time.sleep(0.2)
    f = ensure_form(ch, lp, "cat")
    if f != "cat":
        log("  ! 战斗回血后变回猎豹失败（当前形态=%s，可能法力不足）；下轮战斗前会再试" % f, lp)
    log("  战斗回血结束：HP %.0f%%%s" % (
        best * 100, ("（已回到 %d%% 以上）→ 变回猎豹继续打" % int(target * 100)) if best >= target - 0.03
        else ("（未到 %d%%）→ 变回猎豹继续打" % int(target * 100))), lp)
    return best >= target - 0.03


# ---------------- 常驻 buff（德鲁伊：野性印记 6 / 荆棘术 g；预留法师/术士等其他职业） ----------------

def buff_entries():
    """启用的常驻 buff 列表（config.json 的 buffs.list，按顺序补；键取 cfg 角色对应键，取不到再用条目的 key）。
    预留其他职业：在 cfg.ROLE_ACTIONS / config.json keys 配好按键，再把 buffs.list 里对应条目 enabled 改 true。"""
    if not cfg.get("buffs.enabled", True):
        return []
    out = []
    for e in (cfg.get("buffs.list") or []):
        if not isinstance(e, dict) or not e.get("enabled", True):
            continue
        role = (e.get("role") or "").strip()
        k = cfg.key(role) if role in cfg.ROLE_ACTIONS else ""
        k = k or cfg._norm_key(e.get("key") or "")
        if not k:
            continue
        item = dict(e)
        item["key_resolved"] = k
        item["name"] = (e.get("name") or role or k).strip()
        out.append(item)
    return out


def buff_due(entries, last, now):
    """到期的 buff：距上次补 ≥ interval_sec；从没补过的（last 里没有）立即到期。"""
    due = []
    for b in entries:
        if b["name"] not in last:
            due.append(b)
            continue
        iv = float(b.get("interval_sec") or 600)
        if now - last[b["name"]] >= iv:
            due.append(b)
    return due


def buff_care_plan(buffs, buff_last, t_buff, next_buff, out_of_combat, need_heal, window_ok, hp,
                   refresh_all=True):
    """脱战回血 + 常驻 buff 的合并计划：回血要和常驻 buff 在同一次人形态会话里做完（只变一次人形/变回一次猎豹）。
      - 回血（need_heal）时：只要已脱战、buff 启用，就把所有需要人形的常驻 buff 都塞进本次会话——
        不看是否到期、不看“启动 4s 缓冲 / 先拾取（need_loot）/ 补 buff 失败冷却（next_buff）”。
        （之前按到期 + 窗口门槛：刚启动 4s 内回血 due 为空、或回血完 1 分钟后 buff 才到期 → 回血完变回猎豹，
        下一轮又变人形补 buff = 来回变身；现在只要变人形回血，就顺带把常驻 buff 全刷一遍，refresh_all=False 可关）
      - 只补 buff（不回血）时：只补到期的，仍要求 window_ok（不欠拾取 + 启动 4s 后）+ HP>0.05 + 不在 next_buff 冷却里。
    返回 (buff_window, due, due_care, need_buff)：due=到期的 buff；due_care=本次人形态会话要顺带补的 buff；
    need_buff=只补 buff 不回血。"""
    buff_ready = bool(buffs) and out_of_combat and (hp > 0.05 or need_heal) \
        and (need_heal or t_buff >= next_buff)
    buff_window = bool(buff_ready and (not need_heal) and window_ok)
    due = buff_due(buffs, buff_last, t_buff) if buff_ready else []
    if need_heal and refresh_all and buffs:
        # 切人形回血：顺手把需要人形的常驻 buff 全刷一遍（不管是否到期，避免回完血又为了补 buff 再变一次人形）
        due_care = [b for b in buffs if b.get("requires_humanoid", True)]
    else:
        due_care = due if (need_heal or buff_window) else []
    need_buff = bool(due) and buff_window
    return buff_window, due, due_care, need_buff


def apply_buffs(ch, lp, due):
    """脱战补常驻 buff：需要人形的走 human_self_care（和回血共用同一个人形态会话，只变一次人形/变回一次猎豹）
    → F1 选自己 → 逐个按键（中间等 GCD）→ Esc 清目标；不需要人形的 buff（预留其他职业）直接在猎豹形态按。
    返回实际按过键的 buff 列表（变人形失败/按键失败的不算）。"""
    if not due:
        return []
    if any(b.get("requires_humanoid") for b in due):
        _ok, done = human_self_care(ch, lp, heal_target=None, buffs=due)
        return done
    pausectl.wait_if_paused(lp, log)
    ensure_fg(15, lp)
    if not press_key_fast(ch, lp, K_SELF, "补 buff 选自己（F1）"):   # 选自己，保证 buff 加到自己身上
        log("  ! 补 buff：选自己（%s）失败 → 仍尝试按键" % K_SELF, lp)
    time.sleep(0.25)
    log("  脱战补常驻 buff：%s" % "、".join("%s(按 %s)" % (b["name"], b["key_resolved"]) for b in due), lp)
    done = []
    for b in due:
        pausectl.wait_if_paused(lp, log)
        ensure_fg(10, lp)
        if not press_key_fast(ch, lp, b["key_resolved"], "按 buff 键 %s" % b["key_resolved"]):
            log("  ! 补 buff：按 %s 失败（%s）→ 稍后重试" % (b["key_resolved"], b["name"]), lp)
            continue
        done.append(b)
        time.sleep(1.8)                      # 等公共冷却（瞬发法术 1.5s GCD）结束，避免下一个键按不出来
    press_escape(ch, lp, "补 buff 后清自己")
    return done


def flee(ch, lp, seconds=7.0, why="发现精英怪"):
    """逃跑：Esc 清目标 → 转身约 180° → 按住 W 连续跑，最多 seconds 秒"""
    log("  !! %s → 清目标、转身逃跑" % why, lp)
    press_escape(ch, lp, "逃跑")
    time.sleep(0.2)
    ch.drag(164, 0, "right", CENTER_DESK[0], CENTER_DESK[1], 320)   # 约 180°
    time.sleep(0.25)
    # 注意：每次按 W 的 NOCA 调用自身有 ~2s 开销，所以按“实际跑动毫秒数”累计，而不是按墙上时间
    # （否则 7s 里只能按 2 次 W、实际只跑了 2.4s，根本逃不出攻击范围）
    ran = 0
    want = int(seconds * 1000)
    while ran < want:
        seg = min(1500, want - ran)
        r = ch.hold(K_FORWARD, seg)
        if not r.get("ok"):
            log("  逃跑时按 W 失败: %s" % str(r)[:80], lp)
            ch.state = None
            ch.refresh()
            time.sleep(0.3)
            break
        ran += seg
        time.sleep(0.05)
    log("  逃跑结束（实际跑了 %.1fs）" % (ran / 1000.0), lp)


def escape_by_running(ch, lp, max_wait=25.0):
    """血量过低且目标几乎满血（打不过/危险）：Esc 清目标 → 按 NumLock 保持自动奔跑拉开距离 →
    等脱战（最近一次掉血后 5s 没再掉血）→ 再按一次 NumLock 停下 → 交给主循环脱战回血。
    返回是否确认脱战。"""
    press_escape(ch, lp, "血量过低")
    time.sleep(0.2)
    ensure_fg(15, lp)
    r = ch.key(K_AUTORUN)
    if not r.get("ok"):
        fail_note(ch, r, lp, "自动奔跑（NumLock）")
        return False
    log("  按 NumLock 自动奔跑拉开距离，等脱战（最近一次掉血后 5s 没掉血 = 脱战）...", lp)
    last_hp = None
    last_hurt = time.time()
    t0 = time.time()
    out = False
    hp = 0.0
    while time.time() - t0 < max_wait:
        if pausectl.is_paused():
            log("  ⏸ 自动任务已暂停 → 先停下自动奔跑", lp)
            ch.key(K_AUTORUN)
            paused_for = pausectl.wait_if_paused(lp, log)
            t0 += paused_for
            last_hurt += paused_for
            ensure_fg(15, lp)
            r = ch.key(K_AUTORUN)            # 恢复后继续奔跑
            if not r.get("ok"):
                fail_note(ch, r, lp, "恢复自动奔跑（NumLock）")
            last_hp = None
        time.sleep(1.2)
        hp = hp_fraction(mn.grab(), lp, force=True)
        if hp <= 0.02:
            continue
        if last_hp is not None and hp < last_hp - 0.012:
            last_hurt = time.time()
            log("  仍在被攻击（HP %.0f%% → %.0f%%）→ 继续奔跑" % (last_hp * 100, hp * 100), lp)
        last_hp = hp
        if time.time() - last_hurt >= 5.0:
            out = True
            break
    ensure_fg(10, lp)
    r = ch.key(K_AUTORUN)                    # 再按一次 NumLock 停止自动奔跑
    if not r.get("ok"):
        fail_note(ch, r, lp, "停止自动奔跑（NumLock）")
    if out:
        log("  已脱战（HP %.0f%%）→ 停止奔跑，准备回血" % (hp * 100), lp)
    else:
        log("  %.0fs 内仍没确认脱战 → 先停止奔跑，交给主循环处理" % max_wait, lp)
    time.sleep(0.3)
    return out


def leave_area(ch, lp, turn_ms=350, walk_ms=2000):
    """右转一点并往前走一段，离开当前这片怪（用于没选到任务怪 / 放弃够不到的目标）"""
    r = ch.hold(K_TURN_R, turn_ms)
    if not r.get("ok"):
        log("  走开按 D 失败: %s" % str(r)[:80], lp)
        ch.state = None
        ch.refresh()
        time.sleep(0.3)
    time.sleep(0.2)
    r = ch.hold(K_FORWARD, walk_ms)
    if not r.get("ok"):
        log("  走开按 W 失败: %s" % str(r)[:80], lp)
        ch.state = None
        ch.refresh()
    time.sleep(0.2)


def acquire_target(ch, lp, target_names=None, max_tabs=6, fast=False):
    """Tab 依次选怪；配置了目标怪时 OCR 目标框名字，不是任务怪就继续 Tab。
    fast=True（战斗中被攻击）：不等模型识别/校验名字，Tab 一次选最近目标立刻返回，紧接着变身+按 1 反击。
    返回 (是否找到, 选中的怪名)。找不到时 Esc 清目标。不按 C（由主循环统一拉怪）"""
    if fast:
        if fast_ready(lp, wait=5) and fast_tap(K_TAB):
            log("  战斗中 → Tab 选最近目标（直发按键，不等模型校验）", lp)
            return True, ""
        r = ch.key(K_TAB)
        if not r.get("ok"):
            log("  按 Tab 失败: %s" % str(r)[:80], lp)
            ch.state = None
            ch.refresh()
            time.sleep(0.3)
            return False, ""
        time.sleep(0.35)
        log("  战斗中 → Tab 选最近目标（不等模型校验）", lp)
        return True, ""
    for i in range(max_tabs):
        r = ch.key(K_TAB)
        if not r.get("ok"):
            log("  按 Tab 失败: %s" % str(r)[:80], lp)
            ch.state = None
            ch.refresh()
            time.sleep(0.3)
            continue
        time.sleep(0.45)
        im = mn.grab()
        if not target_selected(im, lp, force=True):     # Tab 换目标后确认真的选中了怪（本地像素优先，读不了才重读模型）
            continue
        nm = ""
        if target_names:
            nm = ocr_target_name(im, lp)            # 复用上面同一次模型结果
            if not nm:
                time.sleep(0.25)
                nm = ocr_target_name(mn.grab(), lp, force=True)
            if not nm:
                log("  目标 #%d 名字 OCR 失败 → 先不校验名字" % (i + 1), lp)
                return True, ""
            if not name_matches(nm, target_names):
                log("  目标 #%d 是 %r，不是任务怪 → 继续 Tab" % (i + 1, nm), lp)
                continue
            log("  Tab 选到任务怪 #%d：%s" % (i + 1, nm), lp)
        return True, nm
    if target_names:
        log("  Tab %d 次都没选到任务怪 → Esc 清目标，换个方向找" % max_tabs, lp)
    else:
        log("  Tab %d 次都没选中活着的怪 → 换个方向找" % max_tabs, lp)
    press_escape(ch, lp, "Tab 未选到任务怪")
    time.sleep(0.3)
    return False, ""


def scan_rotate(ch, lp, steps=10, hold_ms=420):
    """原地按 D（TURNRIGHT）分步旋转视角，约覆盖一整圈；任一步看到红血条就返回 True"""
    for i in range(steps):
        r = ch.hold(K_TURN_R, hold_ms)
        if not r.get("ok"):
            log("  按 D 转向失败: %s" % str(r)[:80], lp)
            ch.state = None
            ch.refresh()
            time.sleep(0.4)
            return False
        time.sleep(0.75)               # 屏幕刷新滞后，等名字板画出来再截图
        if nv.find_enemy_bars(mn.grab()):
            return True
    return False


# ---------------- 前往刷新点 ----------------

def cluster_points(points, radius=4.5):
    """把大量刷新坐标按距离聚成若干区域。返回 [(cx, cy, 点数), ...]（点数多的在前）"""
    groups = []
    for (x, y) in points:
        for g in groups:
            if math.hypot(g[0] - x, g[1] - y) <= radius:
                g[2].append((x, y))
                break
        else:
            groups.append([x, y, [(x, y)]])
    out = []
    for g in groups:
        pts = g[2]
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        out.append((round(cx, 1), round(cy, 1), len(pts)))
    out.sort(key=lambda t: -t[2])
    return out


def pick_cluster(clusters, cur_pos, visited, cooldown=180.0):
    """选离当前位置最近、且最近没去过的刷新区域。返回 (idx, cx, cy, 点数)"""
    now = time.time()
    fresh = [i for i in range(len(clusters)) if now - visited.get(i, -1e9) > cooldown]
    if not fresh:
        visited.clear()
        fresh = list(range(len(clusters)))
    if cur_pos is not None:
        fresh.sort(key=lambda i: math.hypot(clusters[i][0] - cur_pos[0], clusters[i][1] - cur_pos[1]))
    i = fresh[0]
    cx, cy, cnt = clusters[i]
    return i, cx, cy, cnt


def travel_to(ch, tx, ty, lp, max_iters=10, walk_ms=8000, stop=2.5):
    """用“按 W 前进一段 + 开图 OCR 玩家坐标 + 位移测向 + 拖拽转向”走到目标附近。
    返回 "arrived" / "combat"（路上看到怪）/ "stuck" / "timeout" """
    prev = None
    stuck = 0
    if not close_map(ch, lp):
        log("  地图关不掉，本次不前往", lp)
        return "stuck"
    for it in range(max_iters):
        pausectl.wait_if_paused(lp, log)
        im = mn.grab()
        if nv.has_enemy_bar(im):
            return "combat"
        r = ch.hold(K_FORWARD, walk_ms)
        if not r.get("ok"):
            log("  按住 W 失败: %s → 刷新状态" % str(r)[:80], lp)
            ch.state = None
            ch.refresh()
            time.sleep(0.5)
            continue
        time.sleep(0.3)
        if nv.has_enemy_bar(mn.grab()):
            return "combat"
        im_map = open_map(ch, lp)
        if im_map is None:
            log("  地图没打开，稍后重试", lp)
            continue
        pos = ocr_player_coords(im_map, lp)
        if pos is None:
            close_map(ch, lp)
            continue
        x, y = pos
        moved = None
        heading = None
        if prev is not None:
            dx, dy = x - prev[0], y - prev[1]
            moved = math.hypot(dx, dy)
            if moved >= 1.0:
                heading = math.degrees(math.atan2(dx, -dy)) % 360.0
                stuck = 0
            else:
                stuck += 1
                if stuck >= 4:
                    log("  连续 %d 次走不动（可能被地形卡住）→ 结束本次前往" % stuck, lp)
                    close_map(ch, lp)
                    return "stuck"
        dist = math.hypot(tx - x, ty - y)
        log("  前往(%.1f,%.1f) 第%d轮: 坐标(%d,%d) 朝向=%s 位移=%s 距离%.1f" % (
            tx, ty, it + 1, x, y, ("%.0f°" % heading) if heading is not None else "-",
            ("%.1f" % moved) if moved is not None else "-", dist), lp)
        if dist <= stop:
            close_map(ch, lp)
            return "arrived"
        wanted = math.degrees(math.atan2(tx - x, -(ty - y))) % 360.0
        if not close_map(ch, lp):
            log("  地图关不掉，重试", lp)
            continue
        if heading is not None:
            err = (wanted - heading + 180.0) % 360.0 - 180.0
            conf = min(1.0, (moved or 0.0) / 2.2)       # 位移越小朝向越不准（整数坐标量化）
            thresh = 18.0 / max(0.45, conf)
            cap = max(45.0, 140.0 * conf)
            if abs(err) > thresh:
                px = max(-cap, min(cap, err / PX_PER_DEG))
                ch.drag(px, 0, "right", CENTER_DESK[0], CENTER_DESK[1], 280)
                time.sleep(0.3)
        elif prev is not None:
            # 位移为 0（被挡/滑步）：右转换个方向再试
            ch.drag(60, 0, "right", CENTER_DESK[0], CENTER_DESK[1], 280)
            time.sleep(0.3)
        prev = (x, y)
    return "timeout"


# ---------------- 任务进度（读任务日志 OCR：哪些目标怪已打完、哪些没打完；只去未完成怪的刷新区域） ----------------

QUEST_PROGRESS_ENABLED = bool(cfg.get("quest.progress_enabled", True))
QUEST_PROGRESS_REFRESH_SEC = max(15.0, min(600.0, float(cfg.get("quest.progress_refresh_sec", 60))))
QUEST_PROGRESS_DIRTY_MIN_SEC = max(3.0, min(120.0, float(cfg.get("quest.progress_kill_cooldown_sec", 20))))
QUEST_AREA_NEAR_RADIUS = max(3.0, min(40.0, float(cfg.get("quest.area_near_radius", 10.0))))
                                   # 当前坐标到最近“未完成怪刷新区域”的距离（格）：超过它就算不在需要打的怪区域

_QUEST_COUNT_RE = re.compile(r"(\d+)\s*[/／]\s*(\d+)")
_QUEST_PROGRESS_VERB_RE = re.compile(
    r"(?:已?杀死|已?击杀|已?消灭|已?杀掉|已?收集|已?取得|已?获取|已?得到|已?找回|已?解救|已?治疗|已?护送|已?使用)\s*[:：]?\s*")


def _quest_norm_name(s):
    """任务进度里的名字归一化：去空白/标点/括号"""
    return re.sub(r"[\s【】\[\]（）()：:，,。.、!！?？\"'“”‘’\-–—]", "", str(s or "")).lower()


def parse_quest_progress(lines, mob_names):
    """任务日志 OCR 行 → {怪名: {"done": int, "need": int, "complete": bool, "raw": [行]}}
    识别这些进度行：
      “已杀死瘟疫幼犬：20/20（完成）”“已杀死瘟疫犬：2/5”“已杀死狂怒的瘟疫犬：0/5”
      “瘟疫猎犬 6/13”“- 腐肉虫 20/20 (完成)”
    - 一行可能被 OCR 把左右两栏拼在一起（如“冬泉谷 已杀死瘟疫犬：2/5”）：所以对行内每个 (\d+)/(\d+) 都单独解析，
      前一段文字从上一个分数末尾截到本分数；名字优先取“已杀死/已收集…”动词后面那段（不被左栏文字污染）；
      没有动词时整体匹配，整体不够像再试最后一个空白分段（左右合并时左栏名在前）；
    - 与 mob_names 做相似度匹配（OCR 会少字/错字：“已杀死疫幼犬：20/20”仍能匹配“瘟疫幼犬”；按最高相似度，
      “狂怒的瘟疫犬”不会配成“瘟疫犬”）；
    - complete = done>=need 或分数附近（后 10 / 前 8 字符内）有“完成”（排除“未完成”）；
    - 同一怪多行（多个任务都要它）：任一行未完成就算未完成（保守，宁可多打不漏打）。"""
    import difflib
    out = {}
    pairs = [(m, _quest_norm_name(m)) for m in (mob_names or []) if _quest_norm_name(m)]

    def _best_mob(seg):
        seg = str(seg or "").rstrip(":： \t\u3000").strip()
        if not seg:
            return None, 0.0
        if ":" in seg or "：" in seg:
            seg = re.split(r"[:：]", seg)[-1].strip()
        cands = [seg]
        parts = re.split(r"\s+", seg)
        if len(parts) > 1:
            cands.append(parts[-1])
        for cand in cands:
            key = _quest_norm_name(cand)
            if not key:
                continue
            best, best_score = None, 0.0
            for name, nname in pairs:
                r = difflib.SequenceMatcher(None, key, nname).ratio()
                if nname and len(key) >= 2 and (nname in key or key in nname):
                    r = max(r, 0.9)      # 包含关系给 0.9（容忍 OCR 少字）；单字不做包含加成（避免“犬”误配任何带犬的怪）
                if r > best_score:
                    best, best_score = name, r
            if best is not None and best_score >= 0.72:
                return best, best_score
        return None, 0.0

    for raw in (lines or []):
        s = str(raw or "").strip()
        if not s:
            continue
        last_end = 0
        for m in _QUEST_COUNT_RE.finditer(s):
            seg = s[last_end:m.start()]
            last_end = m.end()
            try:
                done, need = int(m.group(1)), int(m.group(2))
            except Exception:
                continue
            if need <= 0 or done < 0 or done > need * 3:
                continue
            vm = None
            for vm in _QUEST_PROGRESS_VERB_RE.finditer(seg):
                pass
            name_seg = seg[vm.end():] if vm is not None else seg
            best, _score = _best_mob(name_seg)
            if best is None:
                continue
            win = s[m.start():m.end() + 10] + s[max(0, m.start() - 8):m.start()]
            complete = (done >= need) or (("完成" in win) and ("未完成" not in win))
            rec = out.get(best)
            if rec is None:
                out[best] = {"done": done, "need": need, "complete": bool(complete), "raw": [s]}
            else:
                rec["complete"] = bool(rec["complete"] and complete)
                if not complete:
                    rec["done"], rec["need"] = done, need
                rec["raw"].append(s)
    return out


def _ocr_full_lines(im, min_score=0.45):
    """RapidOCR 读整张截图（不裁剪）→ 按行合并的文字列表（从上到下）；引擎不可用/失败返回 None。"""
    eng = _clog_engine()
    if eng is None:
        return None
    try:
        import numpy as np
        arr = np.ascontiguousarray(np.asarray(im.convert("RGB"))[:, :, ::-1])
        res, _ = eng(arr)
        if not res:
            return []
        items = []
        for it in res:
            try:
                bb, txt, sc = it[0], str(it[1] or "").strip(), float(it[2])
            except Exception:
                continue
            if not txt or sc < min_score:
                continue
            try:
                xs = [float(p[0]) for p in bb]
                ys = [float(p[1]) for p in bb]
            except Exception:
                continue
            items.append((min(xs), (min(ys) + max(ys)) / 2.0, max(ys) - min(ys), txt))
        if not items:
            return []
        items.sort(key=lambda d: (d[1], d[0]))
        hs = sorted(d[2] for d in items)
        tol = max(6.0, 0.55 * hs[len(hs) // 2])
        rows = []
        for x, yc, hh, txt in items:
            for r in rows:
                if abs(yc - r[0]) <= tol:
                    r[1].append((x, txt))
                    break
            else:
                rows.append([yc, [(x, txt)]])
        rows.sort(key=lambda r: r[0])
        return [" ".join(t for _, t in sorted(r[1])) for r in rows]
    except Exception:
        return None


def quest_log_open(lines):
    """OCR 行里是否看到任务日志窗口（标题“任务日志”/“追踪任务”/“任务：17/20”）"""
    t = " ".join(str(x) for x in (lines or []))
    return ("任务日志" in t) or ("追踪任务" in t) or ("任务：" in t) or ("任务:" in t)


def _tap_quest_log(ch, lp):
    try:
        if fast_ready(lp, wait=2):
            return fast_tap(K_QUEST)
        r = ch.key(K_QUEST)
        return bool(r.get("ok"))
    except Exception:
        return False


def read_quest_progress(ch, lp, mob_names):
    """按任务日志键打开任务日志 → 截图全屏 OCR → 解析每个目标怪的进度 → 再按一次关闭。
    返回 {怪名: {...}}（只含读到的目标怪；读不到/OCR 不可用返回 None）。
    先检测任务日志是否本来就开着：按一下后画面里没有任务日志（说明原本开着被关掉了）→ 再按一次打开重读。"""
    if (not QUEST_PROGRESS_ENABLED) or (not mob_names) or _clog_engine() is None:
        return None
    if not ensure_fg(5, lp):
        return None
    for attempt in range(2):
        if being_hurt(2.5):
            return None
        if not _tap_quest_log(ch, lp):
            log("  ? 任务进度：按任务日志键（%s）失败 → 跳过" % K_QUEST, lp)
            return None
        time.sleep(0.85)
        lines = _ocr_full_lines(mn.grab())
        opened = quest_log_open(lines) if lines is not None else False
        if being_hurt(2.5):
            # 读进度期间正在挨打/进入战斗 → 立刻关掉任务日志回去反击
            _tap_quest_log(ch, lp)
            time.sleep(0.3)
            return None
        if lines is None:
            _tap_quest_log(ch, lp)
            time.sleep(0.3)
            return None
        if not opened:
            # 按了 L 后画面里没有任务日志 → 本来任务日志就是开着的，被这一下关掉了 → 再按一次 L 重新打开
            continue
        prog = parse_quest_progress(lines, mob_names)
        _tap_quest_log(ch, lp)          # 关闭任务日志
        time.sleep(0.4)
        return prog or None
    # 两次都没看到任务日志：最后一下 L 把窗口打开了（第一次是关闭）→ 关掉
    _tap_quest_log(ch, lp)
    time.sleep(0.35)
    return None


def active_area_dist(cur_pos, clusters):
    """当前位置到最近“未完成怪刷新区域”的距离（格）；cur_pos/clusters 缺失返回 None"""
    if cur_pos is None or not clusters:
        return None
    return min(math.hypot(c[0] - cur_pos[0], c[1] - cur_pos[1]) for c in clusters)


def in_active_area(cur_pos, clusters):
    """当前是否在需要打的任务怪（未完成目标怪）刷新区域附近；未知（没坐标/没区域）返回 None"""
    d = active_area_dist(cur_pos, clusters)
    if d is None:
        return None
    return d <= QUEST_AREA_NEAR_RADIUS


# ---------------- 配置 ----------------

def resolve_targets(quest_specs, mob_specs, lp):
    """解析任务（id 或名称，可多个并行）与目标怪 → (target_mobs, spawn_points, resolved_quests)"""
    target_mobs = []
    resolved_quests = []
    for spec in quest_specs or []:
        qid = None
        qlabel = str(spec)
        if isinstance(spec, int) or str(spec).strip().isdigit():
            qid = int(str(spec).strip())
        else:
            hit = pfdb.match_quest_name(str(spec))
            if hit:
                qid, qname, score = hit
                qlabel = "[%s] #%d%s" % (qname, qid, "" if score >= 0.999 else " (容错%.2f)" % score)
            else:
                log("pfQuest 里没找到任务：%s" % spec, lp)
                continue
        try:
            info = pfdb.quest_info(qid)
        except Exception as e:
            log("读取任务 #%s 数据失败: %s" % (qid, str(e)[:100]), lp)
            info = {"id": qid, "name": "", "mobs": []}
        mobs_txt = ", ".join("%s(%d)" % (m["name"] or "?", m["id"]) for m in info["mobs"]) or "无"
        log("任务 #%s %s：目标怪 %s" % (qid, info["name"] or "?", mobs_txt), lp)
        resolved_quests.append(info)
        for m in info["mobs"]:
            if m["id"] not in [x["id"] for x in target_mobs]:
                target_mobs.append(m)
    if mob_specs:
        found = pfdb.find_mobs(mob_specs)
        for m in found:
            if m["id"] not in [x["id"] for x in target_mobs]:
                target_mobs.append(m)
        log("目标怪: %s" % (", ".join("%s(%d, %d 个刷新点)" % (m["name"], m["id"], len(m["coords"])) for m in found) or "未找到"), lp)
    # 只取数量最多的地图（通常是当前所在大陆/副本），避免跨地图刷点
    from collections import Counter
    cnt = Counter(mp for m in target_mobs for (_x, _y, mp) in m["coords"])
    main_map = cnt.most_common(1)[0][0] if cnt else None
    spawn_points = []
    for m in target_mobs:
        mp_pts = [(x, y) for (x, y, mp) in m["coords"] if mp == main_map]
        m["map_points"] = mp_pts          # 该怪在当前地图的刷新点（任务进度刷新时按未完成怪重算区域用）
        spawn_points += mp_pts
    if main_map is not None and cnt:
        log("刷新点所在地图 id=%s（%d 个坐标）" % (main_map, len(spawn_points)), lp)
    return target_mobs, spawn_points, resolved_quests


def main():
    global GW, PID, HWND, RECT, VIS, VX, VY, VW, VH, CENTER, CENTER_DESK, HEAL_INTERRUPT_TS
    ap = argparse.ArgumentParser()
    ap.add_argument("--quest-id", type=int, default=None, help="任务 id（从 pfQuest 数据库查目标怪与刷新点），如 6042")
    ap.add_argument("--quest", action="append", default=[],
                    help="任务名称或 id（支持 [ ]、错别字、同音字），可重复指定多个任务并行动手，如 --quest \"[冬泉熊怪的威胁]\"")
    ap.add_argument("--mob", action="append", default=[], help="目标怪名字或 id，可重复或用逗号分隔，如 --mob 毒性瘟疫蝙蝠")
    ap.add_argument("--config", default=None, help="JSON 配置文件（quest_id / mobs / max_seconds / walk_ms / travel_walk_ms）")
    ap.add_argument("--max-seconds", type=int, default=None, help="最多跑多久（秒），默认 1200")
    ap.add_argument("--walk-ms", type=int, default=None, help="没怪时往前跑一小段的毫秒数，默认 3500")
    ap.add_argument("--travel-walk-ms", type=int, default=None, help="前往刷新点时每轮按住 W 的毫秒数，默认 8000")
    ap.add_argument("--travel-iters", type=int, default=10, help="前往一个刷新点最多走几轮")
    ap.add_argument("--stop-ms", type=int, default=0, help="调试：最多跑多少毫秒后退出（0=不限）")
    ap.add_argument("--no-verify", action="store_true", help="兼容旧参数（拾取已改为快速直发右键，不再读聊天框确认）")
    ap.add_argument("--no-name-check", action="store_true", help="不做目标名 OCR 校验（默认配置了任务/目标怪就会校验，只打任务怪）")
    ap.add_argument("--no-heal", action="store_true", help="不回血（默认 HP<90%% 时启动/战斗结束/逃跑后/脱战都会变人形按 1 回血）")
    ap.add_argument("--heal-hp", type=float, default=None, help="脱战后回血目标血量比例，默认 0.90")
    ap.add_argument("--no-buff", action="store_true", help="脱战不自动补常驻 buff（默认按 config.json 的 buffs.list 补，如德鲁伊野性印记/荆棘术）")
    args = ap.parse_args()

    cfg = {}
    if args.config:
        try:
            with open(args.config, encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception as e:
            sys.exit("读取配置 %s 失败: %s" % (args.config, e))
    max_seconds = args.max_seconds if args.max_seconds is not None else int(cfg.get("max_seconds", 1200))
    walk_ms = args.walk_ms if args.walk_ms is not None else int(cfg.get("walk_ms", 3500))
    travel_walk_ms = args.travel_walk_ms if args.travel_walk_ms is not None else int(cfg.get("travel_walk_ms", 8000))
    quest_specs = []
    if args.quest_id is not None:
        quest_specs.append(args.quest_id)
    cfg_qid = cfg.get("quest_id")
    if cfg_qid is not None:
        for v in (cfg_qid if isinstance(cfg_qid, list) else [cfg_qid]):
            if v not in quest_specs:
                quest_specs.append(v)
    for key in ("quest", "quests"):
        cv = cfg.get(key)
        if cv is None:
            continue
        for v in (cv if isinstance(cv, list) else [cv]):
            if v not in quest_specs:
                quest_specs.append(v)
    for v in args.quest:
        for t in str(v).replace("，", ",").split(","):
            t = t.strip()
            if t and t not in quest_specs:
                quest_specs.append(t)
    mob_specs = []
    for v in (cfg.get("mobs") or []):
        mob_specs.append(v)
    for v in args.mob:
        mob_specs += [t.strip() for t in str(v).replace("，", ",").split(",") if t.strip()]
    no_verify = args.no_verify or bool(cfg.get("no_verify", False))
    heal_hp = args.heal_hp if args.heal_hp is not None else float(cfg.get("heal_hp", HEAL_HP))
    if args.no_heal or bool(cfg.get("no_heal", False)):
        heal_hp = 0.0

    lp = os.path.join(HERE, "logs", "farm-%s.log" % time.strftime("%Y%m%d-%H%M%S"))
    GW = noca.game_window()
    if not GW:
        sys.exit("找不到 Wow.exe")
    PID, HWND, RECT, VIS = GW
    VX, VY, VW, VH = VIS
    # 屏幕中心按当前客户区尺寸重算（判断“是否正对目标”以屏幕中心为准）
    CENTER = (VW // 2, VH // 2)
    CENTER_DESK = (VX + VW // 2, VY + VH // 2)
    mn.VIS = VIS
    mn.FOREGROUND_HWND = HWND
    if noca.foreground()[0] != HWND:
        noca.focus_window(HWND)
        time.sleep(1.0)
    ch = mn.Chain()
    ch.refresh()
    # ---- NocaBridge 桥接（AddOns/NocaBridge → CustomData/noca_state.json）----
    # mode=shadow：只打对比日志，不改现有视觉/OCR 行为；mode=on：HP/目标/连击/形态/战斗/坐标/战斗记录事件优先用桥接
    # （快照过期/没收到自动回退旧视觉/OCR）。先初始化桥接，再决定战斗记录用插件事件还是 OCR。
    br = bridge.get()
    BR_SHADOW_LOG_SEC = float(cfg.get("bridge.log_interval_sec", 5.0) or 5.0)
    last_br_log = 0.0
    br_recent = []          # 最近几条桥接事件名（影子日志展示用）
    if br.enabled and br.mode != "off":
        br.poll()
        try:
            br.send_cmd("set", rate_in=float(cfg.get("bridge.rate_in", 0.1)),
                        rate_out=float(cfg.get("bridge.rate_out", 0.3)),
                        events_max=BRIDGE_CLOG_EVENTS_MAX)
        except Exception:
            pass
        if br.snap:
            log("桥接 NocaBridge: 已收到快照（mode=%s，%.1fs 前更新，插件 v%s）" % (
                br.mode, br.age() or 0.0, br.snap.get("ver")), lp)
        else:
            log("桥接 NocaBridge: 已启用（mode=%s）但还没收到快照 → 需游戏加载 NocaBridge 插件（新装插件要重启游戏）；"
                "未收到时自动沿用原视觉/OCR" % br.mode, lp)
    # 战斗记录来源：mode=on + bridge.clog_events=true + 快照新鲜 → 插件 clog 事件（不跑 OCR、不点聊天 tab）；
    # 否则启动左下角文字 OCR 线程（主循环里桥接失效时惰性启动、恢复后停用）。
    br_clog_ready = clog_from_bridge_active(br)
    if br_clog_ready:
        _st_ev = br.take_events(max_age=10.0)
        if _st_ev:
            log("  （忽略启动前积累的 %d 条桥接事件，避免把上一场战斗当成刚开始打架）" % len(_st_ev), lp)
        log("战斗记录来源：NocaBridge 插件事件 clog（mode=on，不启动战斗记录 OCR、不点聊天 tab）", lp)
    # 启动后自动点开聊天框“战斗记录”tab（用户接管游戏时可能切到别的 tab；只有走 OCR 时才需要）
    if CHAT_AUTO_SELECT and not br_clog_ready:
        select_combat_log_tab(ch, lp, why="启动后")
    # 界面识别（血量/目标框）放后台线程持续刷新：主循环只读最新缓存，战斗动作绝不等模型返回
    try:
        read_ui(mn.grab(), lp, force=True)      # 启动时同步读一次，拿到初始血量供启动回血判断
    except Exception as e:
        log("  启动界面识别失败（后台继续重试）: %s" % str(e)[:80], lp)
    ui_reader_start(lp)
    if not br_clog_ready:
        clog_start(lp)      # 战斗记录文字 OCR 后台线程（持续解析左下角文字 → 受击/输出/死亡事件）
    br_clog_on = br_clog_ready     # 本进程当前是否由桥接事件提供战斗记录（主循环每轮更新）

    target_mobs, spawn_points, resolved_quests = resolve_targets(quest_specs, mob_specs, lp)
    if quest_specs and not resolved_quests:
        sys.exit("指定的任务没在 pfQuest 数据里匹配到：%s" % ", ".join(str(x) for x in quest_specs))
    clusters = cluster_points(spawn_points, 9.0) if spawn_points else []
    clusters = [c for c in clusters if c[2] >= 5] or clusters[:12]
    if clusters:
        log("刷新坐标 %d 个 → 聚成 %d 个区域: %s" % (
            len(spawn_points), len(clusters),
            ", ".join("(%.1f,%.1f)x%d" % c for c in clusters[:8]) + (" ..." if len(clusters) > 8 else "")), lp)
    if not target_mobs:
        log("未配置任务/目标怪 → 周围随机找敌对目标", lp)

    log("自动打怪+拾取开始：模型=%s 窗口=%s 最多 %ds" % (MODEL, VIS, max_seconds), lp)
    t0 = time.time()
    last_bar = None
    presses = 0
    was_fighting = False
    need_loot = False
    loot_anchor = None
    kills = 0
    empty_scans = 0
    cur_pos = None
    visited = {}
    all_target_names = [m.get("name") for m in target_mobs if m.get("name")]
    target_names = list(all_target_names)
    no_name_check = args.no_name_check or bool(cfg.get("no_name_check", False))
    if no_name_check:
        target_names = []
    if target_names:
        log("名字校验开启：只打 %s（Tab 到别的怪会继续换，不会乱打）" % " / ".join(target_names), lp)
    # 任务进度状态（任务日志 OCR：哪些目标怪已打完/没打完 → 只打未完成的怪、只去未完成怪的刷新区域；全部完成则结束）
    quest_prog_on = bool(all_target_names) and (not no_name_check) and QUEST_PROGRESS_ENABLED
    quest_prog_ts = 0.0          # 上次读任务进度的时间
    quest_prog_done = set()      # 明确已完成的目标怪名（done>=need 或行里带“完成”）
    quest_prog_detail = {}       # {怪名: {"done","need","complete","raw"}}
    quest_prog_dirty = False     # 刚击杀/区域变化 → 尽快刷新任务进度
    quest_all_done = False       # 全部目标怪都已完成 → 结束自动打怪

    def refresh_quest_progress(why="定时"):
        """按任务日志键(L)打开任务日志 → 全屏 OCR 读进度 → 算出已完成/未完成的目标怪 → 只保留未完成怪的
        target_names / spawn_points / clusters（visited 重置）。全部完成时 quest_all_done=True。返回是否发生变化。"""
        nonlocal target_names, spawn_points, clusters, visited, quest_prog_ts
        nonlocal quest_prog_done, quest_prog_detail, quest_prog_dirty, quest_all_done
        if not quest_prog_on:
            return False
        quest_prog_ts = time.time()
        quest_prog_dirty = False
        prog = read_quest_progress(ch, lp, all_target_names)
        if not prog:
            log("  ? 任务进度：这次没读到任务日志里的进度（按原目标怪继续打）", lp)
            return False
        old_done = set(quest_prog_done)
        old_names = list(target_names)
        quest_prog_detail = prog
        quest_prog_done = {n for n, v in prog.items() if v.get("complete")} & set(all_target_names)
        new_names = [n for n in all_target_names if n not in quest_prog_done]
        target_names = new_names
        active_mobs = [m for m in target_mobs if m.get("name") not in quest_prog_done]
        new_spawn = []
        for m in active_mobs:
            new_spawn += m.get("map_points") or []
        spawn_points = new_spawn
        new_clusters = cluster_points(spawn_points, 9.0) if spawn_points else []
        new_clusters = [c for c in new_clusters if c[2] >= 5] or new_clusters[:12]
        changed = (quest_prog_done != old_done) or (target_names != old_names) or (new_clusters != clusters)
        clusters = new_clusters
        if changed:
            visited = {}

        def _d(n):
            v = prog.get(n) or {}
            if "need" in v:
                return "%s %d/%d%s" % (n, v["done"], v["need"], "（完成）" if v.get("complete") else "")
            return n
        done_txt = "、".join(_d(n) for n in all_target_names if n in quest_prog_done) or "无"
        todo_txt = "、".join(_d(n) for n in target_names) or "无"
        if not target_names:
            quest_all_done = True
            log("  ✓ 任务进度（%s）：目标怪全部打完（已完成 %s）→ 当前不需要再打任务怪，结束自动打怪" % (why, done_txt), lp)
        else:
            log("  ✓ 任务进度（%s）：已完成 %s；还要打 %s → 只打未完成的怪，只去未完成怪的刷新区域（%d 个刷新点 / %d 个区域）" % (
                why, done_txt, todo_txt, len(spawn_points), len(clusters)), lp)
        return changed
    verified = None        # 当前目标是否已确认：None=未确认，True=已确认（或无需校验）
    verified_name = ""
    engaged = False        # 是否已进入战斗（打中过目标 / 自身掉过血）
    hit_ok = False         # 当前目标是否已成功击中过（目标掉过血）；击中后战斗中停止后退，避免引更多怪
    hit_presses = 0        # 连续按 1 没对目标造成伤害的批次数（自己被怪打不算“有输出”）
    no_dmg_batches = 0     # 同上累计值；用于“目标不掉血 → 先排查朝向/距离”
    back_steps = 0         # 本轮“被打后边反击边按 S 后退”已退步数（仅日志计数；怪掉血即清零，不再设上限）
    last_tab_ts = 0.0      # 战斗中快速 Tab 选最近目标的时间（短时间避免重复 Tab）
    last_attack_ts = 0.0   # 最近一次按 1 的时间：按 GCD+余量节流，避免连续两次落在同一 GCD 里按空
    last_fast_log = 0.0    # 上次输出“检测到战斗状态 → 立即反击”日志的时间
    t_hp_min = None        # 当前目标见过的最高血量基线（None=尚未建立；目标掉血才说明自己打中）
    p_hp_min = None        # 自身血量基线（用于攻击批次内判断自身掉血）
    approach_n = 0
    add_seen = []
    fix_n = 0              # 当前目标“按 1 没伤害”后做姿态/位置修正的次数
    face_streak = 0        # 连续主动转身正对的次数（防止来回转圈不打怪）
    next_heal = 0.0        # 下次允许脱战回血的时间（失败后冷却 5s）
    heal_wait_t0 = 0.0     # 低血等待脱战稳定（最近一次掉血后 2s 没掉血）的起始时间
    last_lowhp_log = 0.0   # 上次输出“低血量优先打完”日志的时间
    last_form_try = 0.0    # 上次尝试变猎豹形态的时间
    last_cat_wait_log = 0.0  # 上次提示“还不能变猎豹（等回蓝）”的时间
    last_noca_log = 0.0     # 上次提示“NOCA 动作/状态接口不可用”的时间
    prev_hp = None         # 上一轮自身血量（检测掉血=正在被攻击）
    last_hurt_ts = 0.0     # 最近一次自身掉血时间
    last_hurt_log = 0.0
    last_log_ts = 0.0      # 最近一次从战斗记录文字解析出“造成伤害”类文字（怪物击中你/你击中怪物）的时间
    last_log_log = 0.0     # 上次输出“战斗记录文字”日志的时间
    death_clear_ts = 0.0   # 最近一次 OCR 看到“目标死亡”且已停止掉血 → 刚脱战（此后短时间强制 alive=False）
    last_death_log_ts = 0.0  # 最近一次 OCR 看到“目标死亡”的时间（之后一停止掉血就按脱战处理）
    last_death_hold_log = 0.0  # 上次输出“目标死亡但仍在掉血”日志的时间
    fight_t0 = 0.0         # 首次打中目标（目标掉血）的时间；“打不过”计时从真正造成伤害开始
    fight_hp0 = None       # 首次打中目标时的自身血量
    fight_thp0 = None      # 首次打中目标时的目标血量
    last_drop_ts = 0.0     # 最近一次目标掉血的时间（用于判断“最近还在稳定输出”）
    last_our_hit_ts = 0.0  # 最近一次“自己打中目标”（目标掉血）的时间：战斗强信号
    last_pull_ts = 0.0     # 最近一次按 C 拉怪的时间（拉怪后短暂等待，没掉血/没打中就不算战斗）
    last_death_ts = 0.0    # 最近一次确认目标死亡的时间（之后若没再掉血，不把刚死那只怪的最后掉血当战斗）
    hurt_hist = []         # 最近受到伤害的时间戳（判断“持续掉血”：只有疑似远程怪才允许战斗中往前走）
    last_ranged_step_ts = 0.0  # 上次“疑似远程怪 → 小步向前靠近”的时间（限频）
    combat_enter_ts = 0.0      # 最近一次进入战斗（in_fight_now 由 False → True）的时间（刚进战斗 COMBAT_NO_FORWARD_SEC 内绝不往前走）
    was_in_fight = False
    last_combat_heal_ts = 0.0  # 上次“战斗中怪离得远 → 变人形给自己回血”的时间（限频）
    silent_since = 0.0         # 连续按 4/2 技能但战斗记录没有任何关联记录的起点（0=无；clog_silent_back → 按 S 后退）
    silent_presses = 0         # 这段静默期间已按 4/2 的次数
    if heal_hp > 0:
        log("回血开启：HP < %d%% 时（启动/战斗结束/逃跑后/脱战）→ 变人形、F1 选自己、人形态按 %s 回血，回完变回猎豹" % (
            int(heal_hp * 100), K_HUMAN_HEAL), lp)
    buffs = [] if (args.no_buff or bool(cfg.get("no_buff", False))) else buff_entries()
    buff_last = {}         # {buff 名: 上次补的时间戳}；没补过的立即到期
    next_buff = 0.0        # 补 buff 失败后的冷却时间
    if buffs:
        log("常驻 buff 开启：%s（脱战无目标时到期自动变人形补，补完变回猎豹）" % "、".join(
            "%s 按 %s 每 %.0f 分钟" % (b["name"], b["key_resolved"], float(b.get("interval_sec") or 600) / 60.0)
            for b in buffs), lp)

    # 启动前（加载模型/查任务库期间）后台 OCR 线程积累的旧战斗记录（上一场战斗的“击中/受到伤害”）全部丢弃：
    # 否则主循环第一轮会把它们当成刚发生的战斗 → 误判“已在战斗/已击中”并对旧目标反击、乱走位。
    _stale_ev = clog_drain()
    if _stale_ev:
        log("  （忽略启动前积累的 %d 条旧战斗记录，避免把上一场战斗当成刚开始打架）" % len(_stale_ev), lp)
    del _BR_EVQ[:]          # 桥接事件缓冲同样从空开始（启动前残留已在上面的初始 poll 里丢弃）
    if quest_prog_on:
        refresh_quest_progress("启动时")

    while time.time() - t0 < max_seconds:
        paused_dur = pausectl.wait_if_paused(lp, log)   # Alt+Z 暂停：停手等待，不消耗运行时长
        t0 += paused_dur
        if paused_dur >= 1.0 and CHAT_AUTO_SELECT:
            # 暂停期间用户可能接管游戏切到别的聊天 tab → 恢复后自动切回“战斗记录”（只有走 OCR 时才需要，桥接事件不依赖 tab）
            br.poll()
            if not clog_from_bridge_active(br):
                select_combat_log_tab(ch, lp, why="暂停恢复后")
        if time.time() - t0 >= max_seconds:
            break
        if quest_all_done:
            log("任务目标怪全部完成 → 结束自动打怪（不在需要打的任务怪区域）", lp)
            break
        if args.stop_ms and (time.time() - t0) * 1000 > args.stop_ms:
            log("调试时长到，退出", lp)
            break
        if not ensure_fg(180, lp):
            log("游戏窗口长时间不在前台且切不回来，停止", lp)
            break
        if not ch.state:
            # 只尝试一次短超时刷新（Chain.refresh 失败后 10s 内不再等）；NOCA 挂了也不阻塞主循环，
            # 继续用本地截图 + 直发按键做回血/补 buff/打怪（不再等 NOCA 2~3s 往返或 40s 超时重试）。
            ch.refresh()
            if not ch.state and time.time() - last_noca_log > 30.0:
                last_noca_log = time.time()
                log("  ! NOCA 动作/状态接口暂不可用 → 继续用本地截图 + 直发按键（回血/补 buff/打怪不受影响）", lp)

        im = mn.grab()
        if map_open(im):
            log("地图开着 → 按 M 关闭", lp)
            if not close_map(ch, lp):
                log("  地图还没关掉，稍后重试", lp)
                time.sleep(0.6)
            continue
        if menu_open(im):
            # 兜底：任何原因（之前某次 Esc 没目标可清 / 手滑）导致主菜单挂着，都立刻关掉，战斗中不挡视野
            log("主菜单开着 → 按 Esc 立即关闭", lp)
            close_menu(ch, lp, "主循环发现")
            continue

        now = time.time()
        # NocaBridge 桥接：轮询快照（mtime 变了才解析）+ 处理插件事件。
        # 事件：player_hurt（掉血）→ 立刻记“正在挨打”（不必等视觉模型/OCR）；clog（战斗记录 hurt/hit/miss/death）
        # → 取代战斗记录 OCR；其余事件展示/记日志。
        br_live = False
        br_ok = False
        br_clog_evs = []        # 本轮桥接 clog 事件 [(ts, kind, text)]（仅桥接接管战斗记录时使用）
        if br.enabled and br.mode != "off":
            br.poll()
            br_live = br.use()
            br_ok = br.ok()
            br_clog_on = clog_from_bridge_active(br)
            if br_live:
                bridge_events_poll(br)      # 新事件放进共享缓冲（attacked() 也可查看）
                for _ts_ev, _ev in bridge_events_take():
                    _e = _ev.get("e") or ""
                    if _e:
                        br_recent.append((_e + ":" + str(_ev.get("k") or "")) if _e == "clog" else _e)
                        if len(br_recent) > 6:
                            del br_recent[0]
                    if _e == "clog":
                        if br_clog_on:
                            _ce = bridge_clog_event(_ev, _ts_ev)
                            if _ce:
                                br_clog_evs.append(_ce)
                        continue
                    if _e == "player_hurt" and br_ok:
                        hurt_hist_note(hurt_hist, now)
                        last_hurt_ts = max(last_hurt_ts, now)
                        note_hurt_wall(now)
                        engaged = True
                        if now - last_hurt_log > 4.0:
                            last_hurt_log = now
                            log("  ! 桥接：受到伤害 dmg=%s（hp=%s）→ 正在被攻击" % (_ev.get("dmg"), _ev.get("hp")), lp)
                    elif _e == "player_dead" and br_ok:
                        if now - last_log_log > 6.0:
                            last_log_log = now
                            log("  ! 桥接：角色死亡（UnitIsDead=1）", lp)
                    elif _e == "combat_end" and br_ok:
                        if now - last_log_log > 6.0:
                            last_log_log = now
                            log("  · 桥接：脱战（UnitAffectingCombat=0）", lp)
        else:
            br_clog_on = False
        # 战斗记录 OCR 线程随来源切换：桥接 clog 事件接管期间停掉（省 CPU、不看聊天框），失效时惰性启动回退
        if br_clog_on:
            if _CLOG_STARTED and not _CLOG_STOP:
                clog_stop()
                clog_clear()
                log("战斗记录 OCR 已停用：改由 NocaBridge 插件事件 clog 接管", lp)
        elif (not _CLOG_STARTED) or _CLOG_STOP:
            clog_start(lp)
        br_combat = bool(br_ok and br.in_combat())
        # 每轮清一次残留按键：切窗口/热键中断丢 keyup 时 Ctrl/Shift/Alt 或 1/S 会卡在游戏里，
        # 之后自动按 1 变成 Ctrl+1 或被忽略 → 放不出技能、攒不上连击点（手动按 1 反而正常）。
        if fast_ready(lp):
            fast_release_stuck(lp)
        # 战斗记录事件（kind=hurt/hit/miss/death）：
        #   - 桥接接管（mode=on + 快照新鲜 + bridge.clog_events=true）→ 用插件 clog 事件（CHAT_MSG_* 战斗记录，毫秒级）；
        #   - 否则回退后台 OCR 线程逐行识别左下角文字（classify_log_line）。
        #   只有“击中/造成伤害”文字才算战斗（白字“你击中X造成N点伤害”算输出；“获得能量/效果消失/X死亡了”不算；
        #   红字只有“受到伤害”算战斗；近战够不着/朝向不对时游戏只有语音提示，战斗记录里没有文字；
        #   “X死亡了/你杀死了X”= 之前战斗的目标已死 → 刚脱战（除非还在持续掉血 = 同时对抗多个怪））。
        for _ts_ev, kind, ln in (br_clog_evs if br_clog_on else clog_drain()):
            if kind in CLOG_RELATED_KINDS:
                # 战斗记录里有和当前打架相关的记录（打中/被击中/需要面对/未命中/死亡）→ 说明技能/战斗还在被记录，
                # 重置“按了 44442 却没有任何关联记录”的静默计时（怪不在背后）
                silent_since = 0.0
                silent_presses = 0
            if kind == "hurt":
                hurt_hist_note(hurt_hist, now)
                last_hurt_ts = max(last_hurt_ts, now)
                note_hurt_wall(now)
                last_log_ts = max(last_log_ts, now)
                engaged = True
                if now - last_hurt_log > 4.0:
                    last_hurt_log = now
                    log("  ! 战斗记录：受到伤害（%s）→ 被攻击，战斗中" % ln[:36], lp)
            elif kind == "hit":
                was_hit = hit_ok
                hit_ok = True
                engaged = True
                last_our_hit_ts = max(last_our_hit_ts, now)
                last_log_ts = max(last_log_ts, now)
                last_drop_ts = max(last_drop_ts, now)
                back_steps = 0              # 打到怪了（怪物已掉血）→ 停止按 S 后退，步数清零（下次再挨打不掉血重新数）
                if (not was_hit) or (now - last_log_log > 10.0):
                    last_log_log = now
                    log("  ✓ 战斗记录：你击中目标（%s）→ 已在输出" % ln[:36], lp)
            elif kind == "death":
                # 之前战斗的目标死了 → 刚脱战（停止后退/攻击/去拾取/回血）；除非还在持续掉血（同时对抗多个怪）。
                # 在这里只记录时间，下面统一判断（OCR 有延迟/可能先挨一下再停血，需要等掉血窗口过期再清）
                last_death_log_ts = max(last_death_log_ts, now)
                last_death_ts = max(last_death_ts, now)
                if now - last_log_log > 6.0:
                    last_log_log = now
                    log("  ✓ 战斗记录：目标死亡（%s）→ 之前战斗的目标已死" % ln[:36], lp)
            elif kind == "miss":
                # 闪躲/招架/格挡/未命中/抵抗：不算战斗/不算受伤，但说明技能确实打到怪了（怪在正面），只重置静默计时
                pass

        # 后台线程（界面模型看到 HP 下降 / OCR 线程识别到“受到伤害”文字）已经记下挨打时间 → 主循环不等本轮模型结果，
        # 立刻按战斗处理（马上 44442 循环 + S 后退，别等）。
        if _HURT_WALL_TS > 0.0 and (now - _HURT_WALL_TS) < 2.5 \
                and (last_hurt_ts <= 0.0 or (now - last_hurt_ts) > 0.8):
            last_hurt_ts = now
            hurt_hist_note(hurt_hist, now)

        # OCR 看到“目标死亡了/你杀死了X” → 说明刚脱战：一停止掉血就立刻清战斗状态、停止后退/攻击，走死亡确认/拾取/回血。
        # 例外：最近 hurt 窗口内还在持续掉血（同时对抗多个怪）→ 不清理，继续反击；等掉血停下来再清。
        if last_death_log_ts > 0.0 and (now - last_death_log_ts) <= DEATH_CLEAR_HOLD_SEC \
                and death_clear_ts < last_death_log_ts:
            if death_log_clears(now, last_hurt_ts):
                death_clear_ts = now
                if was_fighting or engaged or hit_ok:
                    was_fighting = True     # 刚在打的怪死了 → 交给后面的死亡确认/拾取流程
                engaged = False
                hit_ok = False
                last_hurt_ts = 0.0
                last_our_hit_ts = 0.0
                last_drop_ts = 0.0
                last_log_ts = 0.0
                back_steps = 0
                silent_since = 0.0
                silent_presses = 0
                t_hp_min = None
                p_hp_min = None
                log("  ✓ 目标已死亡 → 刚脱战：停止后退/停止攻击，去拾取/回血", lp)
            elif now - last_death_hold_log > 6.0:
                last_death_hold_log = now
                log("  ! 目标已死亡但仍在持续掉血 → 可能同时对抗多个怪，继续反击", lp)

        # 界面信息（血量/目标框）只读后台线程持续刷新的模型缓存 —— 绝不阻塞主循环、不等模型返回。
        # 自身掉血 / 目标掉血（自己打中）都根据缓存的变化更新战斗信号。
        ui = read_ui(im, lp)
        hp = ui.get("hp")
        hp = float(hp) if hp is not None else 0.0
        t_hp_ui = ui.get("target_hp")
        # 目标是否真的选中了活着的怪：本地像素优先（模型偶尔把空目标框误读成有目标 → 按 c 空放/误判目标死亡；
        # 目标框显示“死亡”/红血条空了 → 不算活目标，避免对着尸体一直后退+按技能）
        alive = target_selected(im, lp)
        if alive and death_clear_ts > 0.0 and (now - death_clear_ts) < DEATH_ALIVE_FORCE_SEC \
                and target_dead_local(im) is None:
            alive = False       # 目标框本地读不了（窗口尺寸变了）时信任 OCR 死亡记录 → 按无目标/刚脱战处理
        if br_ok:
            # 桥接（mode=on）：HP / 目标HP 以插件读数为准（100ms 级，不用等视觉模型/像素）
            bhp = br.hp_pct()
            if bhp is not None and bhp > 0.02:
                hp = bhp
            if br.target_exists():
                bthp = br.target_hp_pct()
                if bthp is not None:
                    t_hp_ui = bthp
        elif br_live and (now - last_br_log) >= BR_SHADOW_LOG_SEC:
            last_br_log = now
            try:
                bridge_shadow_log(br, im, hp, t_hp_ui, alive, ui.get("target"), ",".join(br_recent[-4:]), lp)
            except Exception as _be:
                log("  [桥接影子] 对比失败: %s" % str(_be)[:80], lp)
        # 注意：alive 判 False 是为“没选中怪/目标已死”（Tab/左键选怪），不再单靠模型缓存
        if hp > 0.02:
            if prev_hp is not None and prev_hp > 0.02 and hp < prev_hp - 0.006:
                hurt_hist_note(hurt_hist, now)
                last_hurt_ts = now
                note_hurt_wall(now)
                if now - last_hurt_log > 4.0:
                    log("  ! 自身掉血 %.0f%% → %.0f%%（正在被攻击）" % (prev_hp * 100, hp * 100), lp)
                    last_hurt_log = now
            prev_hp = hp
        if alive and t_hp_ui is not None:
            if t_hp_min is None:
                t_hp_min = t_hp_ui
            elif t_hp_ui < t_hp_min - 0.015:
                if not hit_ok:
                    log("  ✓ 已击中目标（目标HP %d%%）→ 停止后退，原地打" % (t_hp_ui * 100), lp)
                hit_ok = True
                engaged = True
                last_our_hit_ts = now
                last_drop_ts = now
                silent_since = 0.0          # 目标掉血了 → 说明技能打到了（怪不在背后）
                silent_presses = 0
                back_steps = 0              # 打到怪了（目标掉血）→ 停止按 S 后退，步数清零
                no_dmg_batches = 0
                fix_n = 0
                t_hp_min = t_hp_ui
                if fight_t0 == 0.0:
                    fight_t0 = now
                    fight_hp0 = hp if hp > 0.02 else (prev_hp if prev_hp and prev_hp > 0.02 else 1.0)
                    fight_thp0 = t_hp_ui

        # 连续 COMBAT_IDLE_RESET_SEC 没有任何新的战斗证据（自身掉血/打中目标/战斗记录伤害文字）→ 清掉
        # “曾进入战斗/曾击中”的粘滞标记，避免目标在射程外（或黄名怪不还手）时被永远锁在战斗状态里
        # 一直按 1/按 S 后退却打不到。
        _ev_last = max(last_hurt_ts, last_our_hit_ts, last_log_ts)
        if (engaged or hit_ok) and (_ev_last <= 0.0 or (now - _ev_last) > COMBAT_IDLE_RESET_SEC):
            engaged = False
            hit_ok = False

        in_combat = combat_active(now, last_hurt_ts, last_our_hit_ts, last_log_ts)  # 自身掉血/打中目标/战斗记录伤害文字
        # 脱战是否稳定：只看自身最近是否还在持续掉血（2s 内没再掉血 = 脱战/安全），不看血量满没满
        stable = (last_hurt_ts <= 0.0) or (now - last_hurt_ts >= HEAL_STABLE_SEC)
        in_fight_now = bool(in_combat or engaged or hit_ok or br_combat)   # 当前处于战斗中（仅真实战斗信号，不含“选了目标/拉过怪”；桥接 mode=on 时含 UnitAffectingCombat）
        hurt_recent = (last_hurt_ts > 0.0) and (now - last_hurt_ts < COMBAT_HURT_RECENT_SEC)   # 最近 3s 真的在挨打（才需要边打边退）
        # 怪物刚掉过血（已经打到怪了）→ 停止按 S 后退，后退计数清零（下次再被打不掉血时重新从第 1 步数）
        if mob_losing_hp(now, last_drop_ts):
            back_steps = 0
        # 已进入战斗（自己掉血 / 打中目标 / 已命中过）→ 之后严禁任何转向动作（转身正对/转身找目标/转圈）：
        # 朝向一律靠按 S 后退调整（已在边按 1 边退）。只选到目标 / 按 C 拉怪 / 怪还在远处走过来时不算战斗，
        # 此时允许转身正对并按住 W 接近目标（否则会一直原地够不着甚至按 S 越退越远）。
        combat_lock = bool(in_fight_now)
        # 最近 COMBAT_RECENT_SEC(10s) 挨过打也算“战斗中”：挨打信号（界面血量/战斗记录）间隔 4~8s，
        # 2s/4s 战斗窗口会一闪一闪的；不稳定的 combat_lock 会让“不转向/不往前走/边打边退”在空档里断掉
        in_fight_recent = recently_in_combat(now, combat_lock, last_hurt_ts)
        if in_fight_now and not was_in_fight:
            combat_enter_ts = now       # 刚进入战斗：之后 COMBAT_NO_FORWARD_SEC 内绝不往前走
        was_in_fight = in_fight_now
        bars = nv.find_enemy_bars(im)
        bar = nearest_bar(bars, last_bar) or (bars[0] if bars else None)

        # 低血量且目标几乎满血（>90%）：硬拼不划算 → 按 NumLock 保持奔跑拉开距离，脱战后回血。
        # 其余低血量情况（目标已掉血 ≤90%）一律优先把当前目标打完 —— 战斗中只考虑“打”或“跑”，不中途分心
        thp_low = t_hp_ui if (hp > 0.02 and hp < 0.30 and alive and t_hp_ui is not None) else 0.0
        if hp > 0.02 and hp < 0.30 and alive and in_fight_now and thp_low > LOWHP_RUN_TARGET_HP:
            im.save(os.path.join(HERE, "shots", "farm_lowhp.png"))
            log("血量过低 %.0f%% 且怪几乎满血（目标HP %.0f%%）→ NumLock 保持奔跑，脱战后再回血" % (
                hp * 100, thp_low * 100), lp)
            escape_by_running(ch, lp)
            verified = None
            was_fighting = False
            need_loot = False
            presses = 0
            hit_presses = 0
            no_dmg_batches = 0
            engaged = False
            hit_ok = False
            fix_n = 0
            face_streak = 0
            approach_n = 0
            back_steps = 0
            t_hp_min = None
            p_hp_min = None
            last_tab_ts = 0.0
            last_bar = None
            cur_pos = None
            empty_scans = 0
            fight_t0 = 0.0
            fight_hp0 = None
            fight_thp0 = None
            next_heal = 0.0
            if heal_hp > 0:
                continue
            log("血量过低且未开启回血 → 停止（保命）", lp)
            break
        elif hp > 0.02 and hp < 0.30 and alive and in_fight_now and now - last_lowhp_log > 10.0:
            last_lowhp_log = now
            log("血量过低 %.0f%% 但目标 HP 已降到 %.0f%% → 优先打完当前目标，打完再回血" % (
                hp * 100, thp_low * 100), lp)

        # ============ 战斗状态：立刻做三个动作（绝不等待模型/截图反馈） ============
        #   ① 人形/熊 → 按形态键变猎豹（已是猎豹则跳过）
        #   ② 最近在挨打且怪物还没掉血 → 按 S 后退一步（直到怪物掉血为止，不限步数；怪一掉血就停退原地打）
        #   ③ 紧接着连按 1 攻击（按 GCD+80ms 的间隔，不按空）
        # 脱战确认前（任何战斗信号存在）绝不变回人形、绝不进入回血。
        # 快反只用于“刚确认到真实战斗信号（掉血/伤害文字）且还没击中过目标”的瞬间反打：
        # 已击中过目标（hit_ok）交给正常循环按批输出并核对目标血量；信号超过 2.5s 就退出快反回正常循环
        # （走 reengage/走向目标），不再站在射程外死按 1+S 无限循环。
        # 发现自己掉血（hurt_recent）→ 不管之前是否打中过（hit_ok），立刻进入快速反击：44442 循环 + 按 S 后退，不等
        fast_fight = bool(in_fight_now) and ((not hit_ok) or hurt_recent)
        if fast_fight:
            _sig = max(last_hurt_ts, last_our_hit_ts, last_log_ts)
            if _sig <= 0.0 or (now - _sig) > (3.0 if hurt_recent else 2.5):
                fast_fight = False
        if fast_fight and (not alive) and (not was_fighting) and (not engaged) and (not hit_ok) \
                and (not hurt_recent) and last_hurt_ts <= last_death_ts:
            # 刚打死目标、当前也没有选中的活目标：刚死那只怪的掉血记录已过期；除非脱战后又被新怪打掉血
            fast_fight = False
        if fast_fight and (not alive) and was_fighting and (t_hp_min is not None or hit_ok or engaged) \
                and (not hurt_recent):
            # 之前确实选到过存活目标、现在目标框缓存读不到存活目标（多为击杀）→ 退出快速循环，
            # 交给后面死亡/拾取流程同步确认；如果只是刚 Tab/缓存还没更新（t_hp_min 为 None），继续快速攻击。
            # 正在掉血/挨打（hurt_recent）时不走这里：优先 Tab 选怪反击，不先等模型确认死亡/拾取
            fast_fight = False
        if fast_fight:
            if now - last_fast_log > 15.0:
                last_fast_log = now
                log("  ! 检测到战斗状态 → 立即变猎豹 + 精灵火/技能循环反击（%s；被打就按 S 后退，直到怪物掉血为止，不等模型）" % COMBO_DESC, lp)
            if alive:
                was_fighting = True     # 有活目标才记“在打”（死亡确认/拾取用）；engaged 只由真实战斗信号设置
            transformed = False
            f_now = form_of(im)
            if f_now in ("humanoid", "bear") and now - last_form_try > 6.0:
                last_form_try = now
                if fast_ready(lp, wait=10) and fast_hotkey(FORM_KEYS["cat"]):
                    transformed = True
                    note_cat_form()                  # 变身走 1.5s 公共冷却：按 1 要等冷却结束再按，避免按空
                    last_attack_ts = time.time()
                    log("  ! 战斗中（形态=%s）→ 立即变猎豹（%s），不等模型" % (
                        f_now, "+".join(FORM_KEYS["cat"])), lp)
                    time.sleep(0.15)
                else:
                    ensure_fg(15, lp)
                    kr = ch.hotkey(FORM_KEYS["cat"])
                    if kr.get("ok"):
                        transformed = True
                        note_cat_form()
                        last_attack_ts = time.time()
                        log("  ! 战斗中（形态=%s）→ 立即变猎豹（%s），不等模型" % (
                            f_now, "+".join(FORM_KEYS["cat"])), lp)
                        time.sleep(0.15)
                    else:
                        fail_note(ch, kr, lp, "战斗变猎豹")
            if (not alive) and (now - last_tab_ts) > (1.2 if hurt_recent else 4.0):
                # 目标框缓存里没目标但仍在战斗（正在挨打）→ 快速 Tab 选最近的怪，不等模型校验名字
                # 正挨打时 Tab 重试间隔缩到 1.2s（之前 4s 才重试，会被黄名怪白打几秒）
                if fast_ready(lp, wait=5) and fast_tap(K_TAB):
                    ok_tab = True
                else:
                    r = ch.key(K_TAB)
                    ok_tab = bool(r.get("ok"))
                    if not ok_tab:
                        fail_note(ch, r, lp, "战斗 Tab 选目标")
                if ok_tab:
                    last_tab_ts = now
                    verified = True
                    verified_name = ""
                    death_clear_ts = 0.0
                    t_hp_min = None
                    p_hp_min = None
                    hit_ok = False
                    back_steps = 0
                    silent_since = 0.0
                    silent_presses = 0
                    presses = 0
                    hit_presses = 0
                    no_dmg_batches = 0
                    fix_n = 0
                    face_streak = 0
                    approach_n = 0
                    combo_need_open()
                    log("  ! 战斗中 → 快速 Tab 选最近目标反击（不转向、不等模型；起手精灵火 + %s）" % COMBO_DESC, lp)
                    if not fast_ready(lp):
                        time.sleep(0.15)
            # 按键频率 = 技能条 GCD + 80ms：距上次按键不足一个 GCD 就等到时间再按（不按空）
            wait_g = max(last_attack_ts + ATTACK_INTERVAL / 1000.0 - time.time(),
                         cat_gcd_wait(), spell_gcd_wait())
            if wait_g > 0.01:
                time.sleep(min(wait_g, 2.0))
            # 起手/每 40s 补精灵火（c）：本轮按 c 占法术 GCD，下轮再按 4/2
            # 正在掉血/挨打时先不补精灵火（c 占 1.5s 法术 GCD）→ 马上 44442 循环 + 按 S 后退反击
            # （刚在 wait_g 里睡过，用最新的挨打时间再确认一次，避免睡醒后补 c 占掉 GCD 不后退）
            hurt_now = being_hurt(COMBAT_HURT_RECENT_SEC) or (last_hurt_ts > 0.0 and (time.time() - last_hurt_ts) < COMBAT_HURT_RECENT_SEC)
            if (not hurt_now) and faerie_maybe(ch, lp):
                if not hit_ok:
                    last_pull_ts = time.time()   # 刚按 c 拉到/开怪：PULL_HOLD_SEC 内不往前走，原地等怪过来
                last_attack_ts = time.time()
                time.sleep(0.05)
                continue
            atk_key = combo_next_key()
            # 正在挨打（最近 10s 挨过打）或“44442 循环但战斗记录没有任何关联记录 → 怪在屁股后面打你”就边按 4/2 边按 S 后退，
            # **直到怪物掉血 / 战斗记录重新出现关联记录为止**（不限步数）；
            # 目标一掉血（mob_losing_hp）立刻停止后退；之后若又一直挨打且怪不掉血 → 继续边打边退
            clog_back = clog_silent_back(time.time(), silent_since, silent_presses)
            do_back = back_until_hit(time.time(), last_hurt_ts, last_drop_ts) or clog_back
            if silent_since <= 0.0:
                silent_since = time.time()
            silent_presses += 1
            back_why = ("44442 循环但战斗记录没有任何关联记录 → 怪在背后/没选中，按 S 后退" if clog_back
                        else "挨打且怪还没掉血，按 S 后退到目标掉血")
            presses += 1
            last_attack_ts = time.time()
            # 直接键鼠事件：按当前循环技能（4 爪击×4 → 2 凶猛撕咬×1）+（挨打/无记录时）同时按住 S 后退
            if fast_ready(lp, wait=5) and fast_attack_step(
                    atk_key, 1, ATTACK_INTERVAL,
                    K_BACKWARD if do_back else None, COMBAT_BACK_MS if do_back else 0, lp=lp):
                combo_advance()
                if do_back:
                    back_steps += 1
                    log("  ! 战斗中 → 边按 %s 边按 S 后退（第 %d 步：%s，不等模型）" % (
                        atk_key, back_steps, back_why), lp)
                time.sleep(0.03)
                continue
            # 兜底：直接按键不可用（窗口不在前台/按键映射未知）→ 走 NOCA
            if do_back:
                r = ch.hold(K_BACKWARD, COMBAT_BACK_MS)
                if r.get("ok"):
                    back_steps += 1
                    log("  ! 战斗中 → 边打边退（按 S 第 %d 步：%s，不等模型）" % (back_steps, back_why), lp)
                else:
                    fail_note(ch, r, lp, "战斗中后退：按 S ")
                time.sleep(0.1)
            if not press_skill(ch, lp, atk_key):
                continue
            combo_advance()
            time.sleep(0.2)
            continue

        # 脱战回血 + 常驻 buff 合并成同一次“人形态会话”（human_self_care）：切到人形就一起做完，
        # 只变一次人形、只变回一次猎豹（之前回血完变回猎豹、下一轮补 buff 又变人形 → 来回变身）。
        # 回血触发：必须确认已脱战（没有任何战斗信号、最近 2s 没掉血/没打中、最近 2s 战斗记录没出现伤害文字、
        # 启动后至少观察 2s、没在打怪、不在拉怪等待窗口）。脱战前绝不切人形回血。
        out_of_combat = (not was_fighting) and (not in_combat) and (not in_fight_now) \
            and (not engaged) and (not hit_ok)
        need_heal = out_of_combat and heal_hp > 0 and hp > 0.02 and hp < heal_hp and stable \
            and (last_log_ts <= 0 or (now - last_log_ts) >= HEAL_STABLE_SEC) \
            and (now - t0) >= HEAL_STABLE_SEC \
            and (last_pull_ts <= 0 or (now - last_pull_ts) >= PULL_GRACE_SEC) \
            and time.time() >= next_heal
        # 常驻 buff：脱战、不欠拾取时到期就补（目标框残留一个脱战选中的目标也不挡：F1 选自己会切走、
        # 结束 Esc 清掉，不能让残留目标挡住 buff）；回血（need_heal）时把到期 buff 一起塞进同一次人形态会话
        # （buff_care_plan：回血不受启动 4s 缓冲/拾取/失败冷却门槛限制，绝不出现“回血完变回猎豹、下一轮又变人形补 buff”）。
        t_buff = time.time()
        buff_window, due, due_care, need_buff = buff_care_plan(
            buffs, buff_last, t_buff, next_buff, out_of_combat, need_heal,
            (not need_loot) and ((now - t0) > 4.0), hp,
            refresh_all=bool(cfg.get("buffs.refresh_with_heal", True)))
        if need_heal or need_buff:
            ok, done = human_self_care(
                ch, lp, heal_target=(heal_hp if need_heal else None),
                max_rounds=6, buffs=(due_care or None))
            t_done = time.time()
            interrupted = HEAL_INTERRUPT_TS > 0 and (time.time() - HEAL_INTERRUPT_TS) < 30.0
            if due_care:
                for b in done:
                    buff_last[b["name"]] = t_done
                if len(done) < len(due_care) and (not interrupted):
                    next_buff = t_done + 30.0     # 有没补上的（按键失败/变人形失败）→ 30s 后重试
            if need_heal:
                if interrupted:
                    # 回血被打断 = 正在战斗 → 立即触发快速反击（不等模型下一次读血量）
                    last_hurt_ts = max(last_hurt_ts, HEAL_INTERRUPT_TS)
                    last_log_ts = max(last_log_ts, HEAL_INTERRUPT_TS)
                    HEAL_INTERRUPT_TS = 0.0
                next_heal = 0.0 if ok else time.time() + 5.0   # 失败（被打断/没效果）→ 5s 后再试，不停机
            continue

        # 任务进度刷新（任务日志 OCR，脱战空档低频做）：刚击杀后（距上次≥kill_cooldown）优先，否则每 refresh_sec；
        # 读完后只打未完成的怪、只去未完成怪的刷新区域；全部完成 → 下一轮开头结束
        if quest_prog_on and out_of_combat and (not need_loot) and (not being_hurt(2.5)) and (not quest_all_done):
            _due_dirty = quest_prog_dirty and ((now - quest_prog_ts) >= QUEST_PROGRESS_DIRTY_MIN_SEC)
            _due_period = (quest_prog_ts <= 0.0) or ((now - quest_prog_ts) >= QUEST_PROGRESS_REFRESH_SEC)
            if _due_dirty or _due_period:
                _changed = refresh_quest_progress("击杀后" if quest_prog_dirty else "定时")
                if quest_all_done:
                    continue            # 下一轮开头 break
                if _changed:
                    continue


        # 0) 有存活目标但还没确认过 → 平时校验名字（非任务怪 Esc）；
        #    战斗中（被攻击/已经打起来）不校验名字、不管是不是任务怪，直接反击
        fresh_pull = False          # 本轮刚按 C 拉怪（紧接着直接攻击，不再等截图/模型反馈）
        just_formed = False         # 本轮刚按过变猎豹键：紧接着直接按 1（不后退、不重复按形态键）
        if alive and verified is None:
            nm = ""
            forced = in_fight_recent   # 已进入战斗/最近挨过打（含刚 Tab 到的怪）→ 不校验名字、不 Esc 换目标，直接打
            if forced:
                log("  ! 战斗中 → 不考虑任务目标/名字，直接反击（不站着挨打）", lp)
            elif target_names:
                nm = ocr_target_name(im, lp)
                if not nm:
                    time.sleep(0.25)
                    nm = ocr_target_name(mn.grab(), lp, force=True)
                if nm and not name_matches(nm, target_names):
                    log("  ✗ 当前选中目标 %r 不是任务怪（要 %s）→ Esc 清掉，继续找" % (nm, " / ".join(target_names)), lp)
                    r = press_escape(ch, lp, "清非任务怪")
                    time.sleep(0.35)
                    presses = 0
                    hit_presses = 0
                    engaged = False
                    hit_ok = False
                    fix_n = 0
                    face_streak = 0
                    back_steps = 0
                    silent_since = 0.0
                    silent_presses = 0
                    t_hp_min = None
                    p_hp_min = None
                    continue
                if not nm:
                    log("  ! 目标名模型两次都没读出 → 目标框有血条，先不校验直接打", lp)
            verified = True
            verified_name = nm
            death_clear_ts = 0.0
            combo_need_open()       # 新目标：起手精灵火(c)，连击循环从爪击(4)重新开始
            presses = 0
            hit_presses = 0
            approach_n = 0
            fix_n = 0
            face_streak = 0
            engaged = False
            hit_ok = False
            back_steps = 0
            silent_since = 0.0
            silent_presses = 0
            add_seen = []
            t_hp_min = None         # 下一轮用后台缓存的目标血量建立基线（避免旧目标血量误判掉血）
            p_hp_min = hp if hp > 0.02 else None
            no_dmg_batches = 0
            fight_t0 = 0.0          # 等真正打中目标（目标掉血）后再开始计时
            fight_hp0 = None
            fight_thp0 = None
            if bar:
                last_bar = (bar[0], bar[1])
            # 目标偏向屏幕一侧（在角色侧面/身后）→ 先转身正对再拉怪，否则打不出伤害
            # 已经进入战斗（正在被怪打）时不再左右转：留给战斗流程“边打边按 S 后退”
            bars0 = bars       # 直接用本轮截图里的姓名板，不再额外截图等待
            nb = (nearest_bar(bars0, last_bar, maxd=300) if last_bar else None) or (bars0[0] if bars0 else None)
            if nb is not None and abs(nb[0] - CENTER[0]) > DEADZONE_X:
                if forced or combat_lock:
                    if face_streak == 0:
                        face_streak = 1
                        log("  ! 战斗中/已开打 → 不做任何转向（调整朝向靠按 S 后退），直接攻击", lp)
                else:
                    nb2 = face_bar(ch, lp, nb)
                    if nb2 is not None:
                        last_bar = (nb2[0], nb2[1])
                        log("  ✓ 已转身正对目标（名字板 x %d → %d，屏幕中间）" % (nb[0], nb2[0]), lp)
            # 拉怪 → 变身 → 按 1 攻击 放在一起连续执行：
            # 1) 脱战状态拉怪前必须先确认变身猎豹：人形按 1 是治疗法术，只会普通攻击、放不出猫形态技能；
            #    变不了猫（多半法力不足）就先不拉怪、不按 1，等回蓝后再打；
            # 2) 已在战斗中（被怪打）不再按 C 拉怪：怪已经在打你了，直接变猎豹+按 1 反击；
            # 3) 平时按 C 拉怪成功后也不 continue，直接落到下面攻击批次按 1。
            if not forced:
                if not ensure_cat_ready(ch, lp):
                    if time.time() - last_cat_wait_log > 8.0:
                        last_cat_wait_log = time.time()
                        log("  ! 还不能变猎豹（多半法力不足）→ 先不拉怪/不放技能，脱战等回蓝后再打", lp)
                    time.sleep(1.0)
                    continue
                im = mn.grab()          # 变身动画后重截，后续形态判断按新画面
            f_now = form_of(im)
            if forced and f_now in ("humanoid", "bear") and time.time() - last_form_try > 6.0:
                last_form_try = time.time()
                if fast_ready(lp, wait=10) and fast_hotkey(FORM_KEYS["cat"]):
                    just_formed = True
                    note_cat_form()
                    log("  变猎豹形态（%s）→ 反击（等变身 1.5s 公共冷却过后再按技能）" % ("+".join(FORM_KEYS["cat"])), lp)
                    time.sleep(0.15)
                else:
                    ensure_fg(10, lp)
                    kr = ch.hotkey(FORM_KEYS["cat"])
                    if kr.get("ok"):
                        just_formed = True
                        note_cat_form()
                        log("  变猎豹形态（%s）→ 反击（等变身 1.5s 公共冷却过后再按技能）" % ("+".join(FORM_KEYS["cat"])), lp)
                        time.sleep(0.15)
                    else:
                        fail_note(ch, kr, lp, "拉怪前变猎豹")
            if forced:
                log("  ✓ 目标%s（战斗状态已确认，HP≈%d%%）→ 起手精灵火(%s) + %s 循环反击" % (
                    (" " + nm) if nm else "（未校验名字）", (t_hp_ui or 0.0) * 100, K_FAERIE, COMBO_DESC), lp)
            else:
                log("  ✓ 目标%s（目标框血条已确认，HP≈%d%%）→ 起手按 %s 精灵火，然后 %s 循环攻击" % (
                    (" " + nm) if nm else "（未校验名字）", (t_hp_ui or 0.0) * 100, K_FAERIE, COMBO_DESC), lp)
                if not faerie_cast(ch, lp, reset=True, why="起手"):
                    time.sleep(0.2)
                    continue
                fresh_pull = True
                was_fighting = True
                last_pull_ts = time.time()     # 起手精灵火后给一个短暂等待窗口；不直接算“已进入战斗”，以实际掉血/打中为准
            hit_presses = 0
            no_dmg_batches = 0
            # 不 continue：落入下面 alive 分支，同一轮立即执行攻击循环（先等精灵火法术 GCD 完再按 4）

        # 1) 已确认且活着的目标 → 按 1 攻击；
        #    还没进战斗时：怪在侧面/身后 → 转身正对；够不到 → 靠近；
        #    战斗中/被怪打之后：不再左右转身！还没打中过 → 边按 1 边按 S 后退（怪会追上来落到正面），
        #    视野被树木/建筑/地形挡住时按住左键拖动鼠标调整视角；
        #    一旦成功击中过目标 → 停止后退，原地打（避免后退引更多怪）；发现精英 add 直接跑
        if alive:
            ensured_cat = False
            if (not in_fight_now) and (not in_fight_recent) and (not fresh_pull):
                # 还没真正开打（刚 Tab 选到/拉怪后怪还没到、没打中也没挨打）：先确保是猎豹形态再按 1
                if not ensure_cat_ready(ch, lp):
                    if time.time() - last_cat_wait_log > 8.0:
                        last_cat_wait_log = time.time()
                        log("  ! 还不能变猎豹（多半法力不足）→ 先不放技能开打，等回蓝后再拉怪", lp)
                    time.sleep(1.0)
                    continue
                ensured_cat = True
            was_fighting = True
            # 脱战回血/被打断后可能还是人形或熊：直接按形态键变猫，紧接着按 1 打 —— 不等截图/模型确认
            # 战斗中/被怪打时尤其如此：变身与攻击连成一个动作（不再 ensure_form 反复截图等待后 continue）
            if (not just_formed) and (not ensured_cat):
                f = form_of(im)
                if (not fresh_pull) and f in ("humanoid", "bear") and time.time() - last_form_try > 6.0:
                    last_form_try = time.time()
                    if fast_ready(lp, wait=15) and fast_hotkey(FORM_KEYS["cat"]):
                        just_formed = True
                        note_cat_form()
                        log("  ! 形态=%s → 变猎豹（%s）→ %s（等变身 1.5s 公共冷却过后再按技能）" % (
                            f, "+".join(FORM_KEYS["cat"]),
                            "反击" if in_fight_now else "攻击"), lp)
                        time.sleep(0.15)
                    else:
                        ensure_fg(15, lp)
                        kr = ch.hotkey(FORM_KEYS["cat"])
                        if kr.get("ok"):
                            just_formed = True
                            note_cat_form()
                            log("  ! 形态=%s → 变猎豹（%s）→ %s（等变身 1.5s 公共冷却过后再按技能）" % (
                                f, "+".join(FORM_KEYS["cat"]),
                                "反击" if in_fight_now else "攻击"), lp)
                            time.sleep(0.15)
                        else:
                            fail_note(ch, kr, lp, "变猎豹")
            tbar = (nearest_bar(bars, last_bar) if last_bar is not None else None) or (bars[0] if bars else None)
            # 拉怪等待窗口只用于抑制战斗中后退；是否已开打只看真实战斗信号（自己掉血/打中目标）
            pull_grace = fresh_pull or (last_pull_ts > 0 and (time.time() - last_pull_ts) < PULL_GRACE_SEC)
            in_fight = in_combat or engaged or hit_ok
            if (not fresh_pull) and tbar is not None:
                last_bar = (tbar[0], tbar[1])
                if (not in_fight) and (not in_fight_recent) and abs(tbar[0] - CENTER[0]) > DEADZONE_X and (face_streak < 2 or (no_dmg_batches > 0 and face_streak < 6)):
                    # 未进战斗时：怪在角色侧面/身后，名字板偏离屏幕中心 → 转身正对（否则拉怪/近身后打不出伤害）
                    face_streak += 1
                    nb = face_bar(ch, lp, tbar)
                    if nb is not None:
                        last_bar = (nb[0], nb[1])
                        if no_dmg_batches > 0:
                            log("  ↻ 目标没掉血且不在正前方（名字板 x=%d，偏离中心 %dpx）→ 判断为朝向不对 → 转身直面目标（x→%d）" % (
                                tbar[0], tbar[0] - CENTER[0], nb[0]), lp)
                        else:
                            log("  ↻ 目标不在正前方（名字板 x=%d，偏离中心 %dpx）→ 转身正对（x→%d）" % (
                                tbar[0], tbar[0] - CENTER[0], nb[0]), lp)
                    else:
                        log("  ↻ 转身正对时目标名字板跟丢 → 下轮重新找", lp)
                    continue
            # 战斗中、怪还没掉血 → 不左右转：被挨打时边按技能边按 S 后退（直到怪物掉血为止，不限步数）；
            # “44442 循环但战斗记录没有任何关联记录（既没打中/未命中/报错，也没挨打）”→ 怪在背后 → 也要按 S 后退；
            # 怪一掉血/记录一出现立刻停止后退原地打；每隔一轮用左键拖拽调整镜头视角（视野被遮挡时换角度）
            clog_back = clog_silent_back(time.time(), silent_since, silent_presses)
            backpedal = clog_back or (
                back_until_hit(time.time(), last_hurt_ts, last_drop_ts)
                and (not fresh_pull) and (not pull_grace) and (not just_formed))
            back_why = ("44442 循环但战斗记录没有任何关联记录 → 怪在背后/没选中，按 S 后退" if clog_back
                        else "挨打且怪还没掉血，按 S 后退到目标掉血")
            if backpedal:
                if fast_ready(lp, wait=0) and fast_tap(K_BACKWARD, 1, 0, COMBAT_BACK_MS):
                    back_steps += 1
                    log("  ! 战斗中 → 按 S 后退调整朝向（第 %d 步：%s）" % (back_steps, back_why), lp)
                else:
                    r = ch.hold(K_BACKWARD, COMBAT_BACK_MS)
                    if r.get("ok"):
                        back_steps += 1
                    else:
                        fail_note(ch, r, lp, "战斗中后退：按 S ")
                time.sleep(0.15)
                combat_view_tweak(ch, lp, fix_n)
            w_form = max(cat_gcd_wait(), spell_gcd_wait(),
                         last_attack_ts + ATTACK_INTERVAL / 1000.0 - time.time())
            if w_form > 0.05:
                time.sleep(min(w_form, 2.0))    # 刚变身/刚按精灵火/距上次技能不足一个 GCD：等冷却结束再按，避免按空
            # 起手/每 40s 补精灵火（c）：本轮按 c 占法术 GCD，下轮再按 4/2
            if faerie_maybe(ch, lp):
                if not hit_ok:
                    last_pull_ts = time.time()   # 刚按 c 拉到/开怪：PULL_HOLD_SEC 内不往前走，原地等怪过来
                last_attack_ts = time.time()
                time.sleep(0.05)
                continue
            atk_key = combo_next_key()
            if silent_since <= 0.0:
                silent_since = time.time()
            silent_presses += 1
            presses += 1
            # 直接按键（毫秒级；间隔由上面的 GCD 等待保证），不再等 NOCA 2~3s 往返
            if fast_ready(lp, wait=0) and fast_tap(atk_key, 1, 0, lp=lp):
                combo_advance()
            else:
                if not press_skill(ch, lp, atk_key):
                    continue
                combo_advance()
            last_attack_ts = time.time()
            time.sleep(0.25)               # 等画面刷新（按完到渲染完成）
            im2 = mn.grab()
            if not target_selected(im2, lp):    # 本地像素判目标框是否还有选中怪（模型缓存不可靠）
                continue                    # 目标没了 → 下一轮走死亡/拾取
            hp2 = hp_fraction(im2)
            t_hp2 = target_hp_frac(im2)
            bars2 = nv.find_enemy_bars(im2)
            b2 = nearest_bar(bars2, last_bar)
            if b2:
                last_bar = (b2[0], b2[1])

            dropped = (t_hp_min is not None and t_hp2 > 0.02 and (t_hp_min - t_hp2) >= 0.015)  # 打中了（目标掉血 ≥1.5%，避免模型整数百分比抖动误判）
            hurt = (p_hp_min is not None and hp2 > 0.02 and hp2 < p_hp_min - 0.012)           # 自己掉血 = 已在战斗中
            if dropped:
                t_hp_min = t_hp2
                last_drop_ts = time.time()
                last_our_hit_ts = last_drop_ts      # 自己确实打中了目标 = 战斗强信号
            elif t_hp_min is None and t_hp2 > 0.02:
                t_hp_min = t_hp2
            if hp2 > 0.02:
                p_hp_min = hp2

            if dropped:
                if not hit_ok and no_dmg_batches > 0:
                    log("  ✓ 已成功击中目标（目标HP %d%%）→ 停止后退，原地打（避免引更多怪）" % (t_hp2 * 100), lp)
                if not engaged:
                    log("  ✓ 已进入战斗（目标HP %d%%%s）→ 原地打，不再走动" % (
                        t_hp2 * 100, ("，自身HP %d%%" % (hp2 * 100)) if hurt else ""), lp)
                engaged = True
                hit_ok = True
                hit_presses = 0
                no_dmg_batches = 0
                fix_n = 0
                face_streak = 0
                approach_n = 0
                if fight_t0 == 0.0:
                    # 首次真正打中目标：从这里开始比较“自己掉血 vs 目标掉血”，
                    # 之前转身/靠近/挨打的时间不算，避免还没碰到怪就被判“打不过”
                    fight_t0 = time.time()
                    fight_hp0 = hp2 if hp2 > 0.02 else (hp if hp > 0.02 else 1.0)
                    fight_thp0 = t_hp2
            else:
                # 关键：目标没掉血时，即使自己正在挨打，也要累计“没输出”次数 → 立刻进入朝向/距离排查
                hit_presses += 1
                no_dmg_batches += 1
                if not engaged and hurt:
                    engaged = True
                    log("  ! 自身掉血但目标HP没掉（目标HP %d%%，自身HP %d%%）→ 已进入战斗：不左右转，边打边按 S 后退让怪追到正面" % (
                        t_hp2 * 100, hp2 * 100), lp)

            # 当前是否仍在战斗中（自身掉血 / 打中目标 / 战斗记录伤害文字，均按 2s 窗口）
            in_combat_now = bool(hurt or dropped or
                                 combat_active(time.time(), last_hurt_ts, last_our_hit_ts, last_log_ts))

            # 战斗中只考虑“打”或“跑（低血量才能跑）”：除非满足上面的低血量逃跑条件，
            # 否则即使判定打不过 / 精英 add / 打不到，也不逃跑、不 Esc 换目标，坚持把当前目标打完。
            # 打不过才跑：只有在“确实持续打中目标”的前提下，比较掉血速度。
            # 目标几乎不掉血（dt≈0）说明是朝向/距离/够不到的问题，不是打不过 → 交给下面的转身/靠近逻辑，
            # 绝不能因为自己一直挨打就判定打不过而逃跑（用户反馈：朝向不对就一直被怪打还跑了）。
            elapsed = time.time() - fight_t0 if fight_t0 else 0.0
            recent_dmg = last_drop_ts > 0 and (time.time() - last_drop_ts) <= 5.0
            if (not in_combat_now) and fight_t0 and recent_dmg and elapsed >= 8.0 and fight_hp0 and fight_thp0 is not None and t_hp2 > 0.35:
                dh = (fight_hp0 - hp2) / elapsed        # 自己每秒掉血比例
                dt = (fight_thp0 - t_hp2) / elapsed     # 目标每秒掉血比例
                if outmatched(dh, dt):
                    log("  !! 打了 %.0fs：自己掉血 %.1f%%/s（%d%%→%d%%），目标掉血 %.1f%%/s（%d%%→%d%%）"
                        " → 确实打不过（精英？）→ 逃跑" % (
                            elapsed, dh * 100, fight_hp0 * 100, hp2 * 100, dt * 100,
                            fight_thp0 * 100, t_hp2 * 100), lp)
                    flee(ch, lp, 7.0, "打不过")
                    next_heal = 0.0
                    verified = None
                    was_fighting = False
                    presses = 0
                    hit_presses = 0
                    no_dmg_batches = 0
                    engaged = False
                    hit_ok = False
                    fix_n = 0
                    face_streak = 0
                    approach_n = 0
                    back_steps = 0
                    silent_since = 0.0
                    silent_presses = 0
                    t_hp_min = None
                    p_hp_min = None
                    last_tab_ts = 0.0
                    last_bar = None
                    cur_pos = None
                    fight_t0 = 0.0
                    fight_hp0 = None
                    fight_thp0 = None
                    continue

            # 精英 add 检查：名字板等级带“+”= 精英（ShaguPlates），发现就直接跑
            adds = [b for b in bars2 if last_bar is None or math.hypot(b[0] - last_bar[0], b[1] - last_bar[1]) > 70]
            if (not in_combat_now) and adds and check_adds(im2, adds, last_bar, add_seen, lp):
                log("  !! 有精英怪 add → 立刻逃跑（放弃当前目标）", lp)
                flee(ch, lp, 7.0, "精英 add")
                next_heal = 0.0
                verified = None
                was_fighting = False
                presses = 0
                hit_presses = 0
                no_dmg_batches = 0
                engaged = False
                hit_ok = False
                fix_n = 0
                face_streak = 0
                approach_n = 0
                back_steps = 0
                silent_since = 0.0
                silent_presses = 0
                t_hp_min = None
                p_hp_min = None
                last_tab_ts = 0.0
                last_bar = None
                cur_pos = None
                fight_t0 = 0.0
                fight_hp0 = None
                fight_thp0 = None
                continue

            # 一整批按技能都没伤害 → 修正姿态/位置（转身正对 / 靠近 / 转圈找 / 后退）
            if hit_presses >= 2:
                if fix_n >= 14 or presses >= 450:
                    if in_fight_recent:
                        log("  连续修正 %d 次目标仍不掉血，但已进入战斗 → 不逃跑/不转向/不换目标，继续按技能打（第 %d 轮）" % (
                            fix_n, presses), lp)
                        fix_n = 0
                        hit_presses = 0
                        no_dmg_batches = 0
                        presses = 0
                        continue
                    log("  连续修正 %d 次目标仍不掉血（可能不可达/卡视角）→ Esc 放弃并走开" % fix_n, lp)
                    press_escape(ch, lp, "放弃不可达目标")
                    time.sleep(0.3)
                    leave_area(ch, lp)
                    verified = None
                    was_fighting = False
                    presses = 0
                    hit_presses = 0
                    no_dmg_batches = 0
                    engaged = False
                    hit_ok = False
                    fix_n = 0
                    face_streak = 0
                    approach_n = 0
                    back_steps = 0
                    silent_since = 0.0
                    silent_presses = 0
                    t_hp_min = None
                    p_hp_min = None
                    last_tab_ts = 0.0
                    last_bar = None
                    fight_t0 = 0.0
                    fight_hp0 = None
                    fight_thp0 = None
                    continue
                fix_n += 1
                tb_now = (nearest_bar(bars2, last_bar, maxd=260) if last_bar else None) or (bars2[0] if bars2 else None)
                now3 = time.time()
                # 起手 c 拉怪后 PULL_HOLD_SEC 内不往前走（怪会自己跑过来）；进入战斗后 COMBAT_NO_FORWARD_SEC 内也绝不往前走；
                # 战斗中默认不往前走、不转身：够不着怪（离得远）→ 先变人形给自己回血；只有“疑似远程怪/离得远够不到”
                # （持续掉血 + 名字板很窄 + 一直打不中）且过了刚进战斗的等待期，才小步向前靠近。
                pull_hold = fresh_pull or (last_pull_ts > 0.0 and (now3 - last_pull_ts) < PULL_HOLD_SEC)
                no_fwd_recent = no_forward_window(now3, combat_enter_ts)
                # 动作条 2/4/5/8 按键数字颜色判定距离（红=超出距离；8 红=精灵火 30 码也够不着，怪离很远）
                far_why = far_range_note(im2, tb_now)
                far_mob = bool(far_why)
                facing_ok = tb_now is not None and abs(tb_now[0] - CENTER[0]) <= NO_DMG_DEADZONE
                can_heal = heal_hp > 0 and hp2 > 0.02 and hp2 < heal_hp
                heal_ready = (now3 - last_combat_heal_ts) >= COMBAT_HEAL_CD
                combat_recent = recently_in_combat(now3, combat_lock, last_hurt_ts)
                # 目标头像右上角的猫德连击点（0~5，点亮红点）：有连击点 = 正在贴身打这个近战怪 →
                # 既不可能是“远程怪”，也绝不在战斗中主动前进（11:20 缝合傀儡就是被误判远程怪按 W 前进挨打）。
                cp = combo_points(im2)
                melee_cp = cp > 0
                melee_contact = bool(_COMBO.get("melee_contact", False))
                if melee_cp or ((not far_why) and combat_recent and alive and tb_now is not None):
                    # 攒到连击点 / 近战技能在射程内 → 本场战斗粘滞记为近战接触，之后怪绕到背后也别误判成远程
                    note_melee_contact()
                    melee_contact = True
                r_ok, r_why = ranged_mob_evidence(now3, hit_ok, hurt_hist, last_hurt_ts, tb_now,
                                                  far_note=far_why, cp=cp, melee_contact=melee_contact,
                                                  facing_ok=facing_ok)
                if hit_ok:
                    # 已击中过目标（目标框HP缓存可能滞后；战斗记录OCR已确认“你击中X造成伤害”）：不再后退、
                    # 不左右转、不往前走、也不用拖镜头调视角 → 原地继续按技能，等目标框HP跟上（4s 没新证据会自动清 hit_ok）
                    fix_n = 0
                elif r_ok and can_heal and heal_ready:
                    # 怪离得远够不着、HP 又低 → 先变人形给自己回血（即使在刚进战斗 3s 等待期内也先回血），回完再决定是否往前
                    last_combat_heal_ts = now3
                    log("  ! 疑似远程怪/够不到（%s，HP %.0f%%）→ 先变人形给自己回血，回完再决定是否小步靠近（第 %d 次）" % (
                        r_why, hp2 * 100, fix_n), lp)
                    combat_heal_self(ch, lp, heal_hp)
                    continue
                elif r_ok and no_fwd_recent:
                    log("  疑似远程怪/够不到（%s）但刚进入战斗 %.0fs 内 → 先不往前走（原地按技能，等怪自己过来；第 %d 次）" % (
                        r_why, COMBAT_NO_FORWARD_SEC, fix_n), lp)
                elif r_ok:
                    if facing_ok and (now3 - last_ranged_step_ts) >= RANGED_APPROACH_CD:
                        last_ranged_step_ts = now3
                        ok_step = False
                        if fast_ready(lp, wait=5) and fast_hold(K_FORWARD, RANGED_APPROACH_MS):
                            ok_step = True
                        else:
                            r = ch.hold(K_FORWARD, RANGED_APPROACH_MS)
                            ok_step = bool(r.get("ok"))
                            if not ok_step:
                                fail_note(ch, r, lp, "靠近远程怪：按 W ")
                        log("  ! 按技能没伤害（目标HP %d%%，自身HP %d%%）→ 疑似远程怪/离得远够不到（%s）→ 小步向前靠近 %dms%s" % (
                            t_hp2 * 100, hp2 * 100, r_why, RANGED_APPROACH_MS,
                            "" if ok_step else " 失败"), lp)
                    elif not facing_ok:
                        log("  疑似远程怪/够不到（%s）但名字板不在正前方 → 不往前走（战斗中不转身）" % r_why, lp)
                    else:
                        log("  疑似远程怪/够不到（%s）→ 刚小步靠近过，本轮继续按技能" % r_why, lp)
                elif combat_recent or melee_cp or melee_contact:
                    if far_mob and can_heal and heal_ready and not melee_cp:
                        last_combat_heal_ts = now3
                        log("  ! 战斗中和怪离得远（%s）且 HP %.0f%% → 不往前走，先变人形给自己回血（第 %d 次）" % (
                            far_why, hp2 * 100, fix_n), lp)
                        combat_heal_self(ch, lp, heal_hp)
                        continue
                    # 已进入战斗（在打/被攻击/最近 10s 内挨过打/已拉怪）或目标身上有连击点：
                    # 绝不往前走、不转身、不转圈（不调 reengage）；怪还没掉血 → 继续边按技能边按 S 后退（直到怪物掉血为止）
                    cp_note = "（有 %d 点连击点 → 近战怪，不主动前进）" % cp if melee_cp else ""
                    log("  按 %s 没伤害（目标HP %d%%，自身HP %d%%）→ 战斗中不转向、不转圈、不往前走%s%s：%s（第 %d 次）" % (
                        atk_key, t_hp2 * 100, hp2 * 100,
                        "（怪离得远但 HP 不低/刚回过血）" if far_mob else "", cp_note,
                        ("继续边按技能边按 S 后退（已退 %d 步，直到目标掉血才停）" % back_steps),
                        fix_n), lp)
                elif pull_hold:
                    if can_heal and heal_ready:
                        last_combat_heal_ts = now3
                        log("  刚用 %s 拉到怪、怪还离得远，自己 HP %.0f%% → 先变人形给自己回血（回完再等怪/继续打）" % (
                            K_FAERIE, hp2 * 100), lp)
                        heal_self(ch, lp, heal_hp)
                        if HEAL_INTERRUPT_TS > 0 and time.time() - HEAL_INTERRUPT_TS < 30.0:
                            # 回血被打断 = 怪已经贴上来开打 → 立即进入快速反击
                            last_hurt_ts = max(last_hurt_ts, HEAL_INTERRUPT_TS)
                            last_log_ts = max(last_log_ts, HEAL_INTERRUPT_TS)
                            HEAL_INTERRUPT_TS = 0.0
                        verified = None
                        was_fighting = False
                        fix_n = 0
                        hit_presses = 0
                        continue
                    log("  目标没掉血 → 刚用 %s 拉到怪，不往前走（原地继续按技能，等怪自己靠近）（第 %d 次）" % (
                        K_FAERIE, fix_n), lp)
                else:
                    # 还没进战斗、也没打中：可能是真的够不到/被挡 → 转身正对 / 转圈找（刚进战斗 3s 内不往前走）
                    if tb_now is not None:
                        dx = tb_now[0] - CENTER[0]
                        if abs(dx) > NO_DMG_DEADZONE:
                            log("  目标没掉血 → 名字板偏%s %dpx，判断为朝向不对 → 转身直面目标（第 %d 次修正）" % (
                                "右" if dx > 0 else "左", abs(dx), fix_n), lp)
                        elif no_fwd_recent:
                            log("  目标没掉血 → 名字板已居中、怪离得远，但刚进入战斗 %.0fs 内 → 不往前走（原地继续按技能，第 %d 次修正）" % (
                                COMBAT_NO_FORWARD_SEC, fix_n), lp)
                        else:
                            log("  目标没掉血 → 名字板已居中、已过拉怪等待（%ds）仍打不到 → 够不到，向前靠近（第 %d 次修正）" % (
                                int(PULL_HOLD_SEC), fix_n), lp)
                    else:
                        log("  目标没掉血 → 画面里看不到目标名字板（可能背对/侧对目标）→ 转身寻找并正对（第 %d 次修正）" % fix_n, lp)
                    nb, what = reengage(ch, lp, last_bar, no_walk=(no_fwd_recent or melee_contact))
                    if nb:
                        last_bar = nb
                    label = {"face": "朝向不对 → 已转身正对目标",
                             "walk": "已正对但够不到 → 向前靠近",
                             "turn": "视野里没目标名字板 → 转身找到并正对",
                             "back": "跟丢目标 → 后退一点再找",
                             "stay": "刚进入战斗/贴身近战怪 → 不往前走，原地继续按技能",
                             "none": "转一圈仍看不到目标 → 前进找"}.get(what, what)
                    log("  按 %s 没伤害（目标HP %d%%）→ %s" % (atk_key, t_hp2 * 100, label), lp)
                hit_presses = 0
            continue

        # 2) 刚打死（上一轮还在打，现在目标框空了）→ 右键拾取
        #    正在掉血/挨打时绝不在这里等模型确认死亡/拾取：先反击（fast_fight 已优先处理；这里再兜底一次）
        if was_fighting and (not being_hurt(2.5)):
            time.sleep(0.18)
            if target_selected(mn.grab(), lp, force=True):  # 本地像素确认目标框还有怪（模型缓存偶尔误报空目标框/误判死亡）
                continue
            kills += 1
            quest_prog_dirty = True      # 刚击杀 → 脱战空档重读任务进度（哪些怪已打完/还要打）
            last_death_ts = time.time()
            log("  目标死亡（本轮共按技能 x%d，累计击杀 %d）" % (presses, kills), lp)
            was_fighting = False
            last_our_hit_ts = 0.0   # 目标已死：清掉“自己打中”信号；保留 last_hurt_ts，最近还挨打就不会立刻变人形回血
            last_log_ts = 0.0
            need_loot = True
            loot_anchor = last_bar or CENTER
            presses = 0
            hit_presses = 0
            no_dmg_batches = 0
            engaged = False
            hit_ok = False
            fix_n = 0
            face_streak = 0
            back_steps = 0
            t_hp_min = None
            p_hp_min = None
            last_tab_ts = 0.0
            verified = None
            silent_since = 0.0
            silent_presses = 0
            empty_scans = 0
            cur_pos = None
            fight_t0 = 0.0
            fight_hp0 = None
            fight_thp0 = None

        if need_loot:
            if (not stable) or in_fight_now or being_hurt(2.5):
                # 还在掉血/战斗中（可能被其他怪打）→ 先不捡；等不再挨打再脱战拾取
                time.sleep(0.15)
                continue
            loot_corpse(ch, lp, loot_anchor)
            need_loot = False
            presses = 0
            last_bar = None
            continue

        # 3) 画面有怪（或已在战斗中，即使当前目标框空/看不到名字板）但没选中目标 → Tab 选怪；
        #    平时只选任务怪；战斗中（combat_lock）只 Tab 最近的怪反击、不挑任务怪、不转身不扫描
        if (bars or combat_lock) and not alive:
            if bars:
                last_bar = (bars[0][0], bars[0][1])
            if combat_lock and target_names:
                log("  ! 战斗中/已开打 → Tab 选最近的怪先反击（不挑任务怪、不转身）", lp)
            ok, nm = acquire_target(ch, lp, None if combat_lock else target_names, fast=combat_lock)
            if ok:
                verified = True
                verified_name = nm
                death_clear_ts = 0.0
                combo_need_open()       # 新选到的目标：起手精灵火(c)，连击循环从爪击(4)重新开始
                presses = 0
                hit_presses = 0
                engaged = False
                hit_ok = False
                fix_n = 0
                face_streak = 0
                approach_n = 0
                back_steps = 0
                silent_since = 0.0
                silent_presses = 0
                t_hp_min = None
                p_hp_min = None
                last_tab_ts = 0.0
                add_seen = []
                empty_scans = 0
                no_dmg_batches = 0
                fight_t0 = 0.0
                fight_hp0 = None
                fight_thp0 = None
            else:
                if combat_lock:
                    log("  ! 战斗中没选到目标 → 不逃跑/不换目标/不转向，继续等当前目标/反击", lp)
                else:
                    if quest_prog_done and clusters:
                        # 任务进度：Tab 到的都是已完成/不需要的怪 → 看当前是否站在未完成怪刷新区域；不在就直接过去
                        if cur_pos is None:
                            pos = read_position(ch, lp)
                            if pos:
                                cur_pos = pos
                                log("当前地图坐标 ≈ (%d, %d)" % pos, lp)
                        if cur_pos is not None and in_active_area(cur_pos, clusters) is False:
                            _d = active_area_dist(cur_pos, clusters)
                            idx, cx, cy, cnt = pick_cluster(clusters, cur_pos, visited)
                            log("  ! 当前不在还要打的任务怪刷新区域（离最近未完成区域 %.1f 格 > %.0f 格）→ 直接前往区域 #%d (%.1f, %.1f)" % (
                                _d, QUEST_AREA_NEAR_RADIUS, idx + 1, cx, cy), lp)
                            res = travel_to(ch, cx, cy, lp, max_iters=args.travel_iters, walk_ms=travel_walk_ms)
                            visited[idx] = time.time()
                            if res == "arrived":
                                log("  已到达刷新区域 (%.1f, %.1f)，开始找怪" % (cx, cy), lp)
                                cur_pos = (cx, cy)
                            elif res == "combat":
                                log("  路上遇到怪 → 先打", lp)
                                cur_pos = None
                            else:
                                log("  本次前往结束（%s）" % res, lp)
                                cur_pos = None
                            continue
                    log("  没选到任务怪 → 右转走开一段再找", lp)
                    leave_area(ch, lp)
            continue

        # 4) 视野里没怪：按 D 分步旋转视角找怪（约一整圈）；战斗中/已开打绝不转视角
        if (not combat_lock) and scan_rotate(ch, lp, 10, 420):
            log("旋转扫描发现红血条", lp)
            empty_scans = 0
            continue

        # 5) 整圈没怪 → 去别处找（按最新任务进度：只去“未完成目标怪”的刷新区域）
        if quest_prog_on and (not quest_all_done) and                 ((quest_prog_dirty and (now - quest_prog_ts) >= QUEST_PROGRESS_DIRTY_MIN_SEC)
                 or (now - quest_prog_ts) >= QUEST_PROGRESS_REFRESH_SEC):
            refresh_quest_progress("换区域前")
            if quest_all_done:
                continue
        if clusters:
            if cur_pos is None or quest_prog_done:
                # 任务进度过滤启用时每次换区域前都读一次真实坐标（cur_pos 可能是到达旧区域的坐标，早就不准了）
                pos = read_position(ch, lp)
                if pos:
                    cur_pos = pos
                    log("当前地图坐标 ≈ (%d, %d)" % pos, lp)
            if quest_prog_done and cur_pos is not None:
                _d = active_area_dist(cur_pos, clusters)
                if _d is not None and _d > QUEST_AREA_NEAR_RADIUS:
                    log("  ! 当前坐标 ≈ (%s) 不在还要打的任务怪刷新区域（离最近未完成区域 %.1f 格 > %.0f 格）→ 直接前往未完成怪区域" % (
                        str(cur_pos), _d, QUEST_AREA_NEAR_RADIUS), lp)
                elif _d is not None:
                    log("  · 当前坐标 ≈ (%s) 就在还要打的任务怪刷新区域附近（最近未完成区域 %.1f 格）" % (
                        str(cur_pos), _d), lp)
            idx, cx, cy, cnt = pick_cluster(clusters, cur_pos, visited)
            log("整圈没怪 → 前往刷新区域 #%d (%.1f, %.1f)（附近 %d 个刷新点%s）" % (
                idx + 1, cx, cy, cnt,
                ("，未完成怪：%s" % " / ".join(target_names)) if (quest_prog_on and target_names) else ""), lp)
            res = travel_to(ch, cx, cy, lp, max_iters=args.travel_iters, walk_ms=travel_walk_ms)
            visited[idx] = time.time()
            if res == "arrived":
                log("  已到达刷新区域 (%.1f, %.1f)，开始找怪" % (cx, cy), lp)
                cur_pos = (cx, cy)
            elif res == "combat":
                log("  路上遇到怪 → 先打", lp)
                cur_pos = None
            else:
                log("  本次前往结束（%s）" % res, lp)
                cur_pos = None
            continue

        # 无目标配置：随机方向往前跑一段再找
        empty_scans += 1
        log("周围没看到怪（连续第 %d 次）→ 往前跑 %dms 再找" % (empty_scans, walk_ms), lp)
        r = ch.hold(K_FORWARD, walk_ms)
        if not r.get("ok"):
            log("  按住 W 失败: %s" % str(r)[:80], lp)
            ch.state = None
            ch.refresh()
            time.sleep(0.5)
            continue
        time.sleep(0.3)
        if empty_scans % 2 == 0 and not combat_lock:
            ch.hold(K_TURN_R, 500)      # 换个方向跑（战斗中/已开打不转向）
            time.sleep(0.3)

    ui_reader_stop()
    clog_stop()
    try:
        fast_release_all(lp)
    except Exception:
        pass
    if quest_all_done:
        log("自动打怪结束：任务目标怪已全部完成（用时 %.0fs，击杀 %d 次）" % (time.time() - t0, kills), lp)
    else:
        log("自动打怪结束：用时 %.0fs，击杀 %d 次" % (time.time() - t0, kills), lp)
    print("LOG:", lp)


if __name__ == "__main__":
    main()
