# -*- coding: utf-8 -*-
"""相机接收端 —— ESP32-C3 + 240x240 ST7789V3 + 四键（A/B/C/D 全可用）

2026-12-02 UI v4（分层菜单，新屏四键齐全）：

  主界面（自上而下）：
    0..29    顶部状态条：●连接状态（左上） + 第N张（右上）
    30..207  画面
    208..239 按键说明行：「拍照」压 A 键(左)、「菜单」压 D 键(右)
  按键：A=拍照  D=进菜单

  菜单（三项，按 ○ 进子菜单）：
    1 拍照方式      → 子菜单 自动 / 按键      发相机 M 指令
    2 闪光灯亮度    → 子菜单 弱 / 中 / 强     发相机 B 指令
    3 屏幕显示亮度  → 子菜单 弱 / 中 / 强     本机背光 PWM，不经过相机
  菜单按键（三个界面通用）：A=○ 确定/进入  B=↑ 上  C=↓ 下  D=× 返回
  返回是逐层的：子菜单 × → 菜单 × → 主界面。

============================================================
【本文件铁律：不许 print】
ESP32-C3 是原生 USB Serial/JTAG。往 stdout 写的时候，如果主机不在
（拔线、mpremote 退出），底层 usb_serial_jtag_write_bytes 用
portMAX_DELAY 永久等待 —— 程序死在那一行，屏黑、无日志，
和"固件坏了"一模一样。

所以默认一声不吭。要看日志就在板上建个空文件 debug.on。
============================================================

布局（y 坐标）：
     0.. 29   顶部状态条：●连接状态（左） + 第N张（右）
     0..207   画面 —— 照片帧只画这 208 行，正好 13 个 16 行块，
               余数 0，不用处理半块。下面 32 行永不重叠
   208..239   按键说明行：白线分隔，左「拍照」右「菜单」

为什么画面只画 208 行：屏是 240 高，照片帧也是 240 行。底部 32 行
要么盖住画面、要么裁掉画面 —— 必须二选一。这里裁掉底部 13%（盅在
中间，裁掉的是空气），换按键说明常驻可见，且每帧不用重画底部。
"""
import os
import time
import gc
import json
try:
    import ubinascii as _ubinascii
except ImportError:
    import binascii as _ubinascii
import socket
import select
import errno
import network
import machine

import pins
import backlight
from st7789 import ST7789
import fontpack

# ==================== 配置区 ====================
AP_SSID = "BaconESP32-CAM"
AP_PASS = "12345678"
SERVER_IP = "192.168.4.1"
SERVER_PORT = 8888

HDR_VIDEO = 0x01
HDR_PHOTO = 0x02
HDR_STAT = 0x03

# 状态包 payload 长度（不含 HDR 那 1 字节）。**必须和相机端发的完全一致**，
# 多读一个字节，整个 TCP 流就永久错位，之后每个包头都是垃圾。
#   v18（老 ESP32-CAM）：11 字节  ← ★ 2026-12-03 定案：当前用的就是这台
#       adc[0..1] thr[2..3] state[4] mpu_ok[5] vib[6..7] prog[8] mode[9] level[10]
#   v9 （ESP32-S3 备选板）：9 字节，没有 mode/level 两个字节
#       adc[0..1] thr[2..3] state[4] mpu_ok[5] vib[6..7] prog[8]
# ★ 换相机必改这一行。改成 9 配 v18 的实测后果（2026-12-03 17:50 抓到）：
#   每包少读 2 字节，剩下两个被当成下一个包头 → 日志刷「未知包头 0x00」
#   → 相机端判定异常主动掐断 → 每 32 秒断开重连一次，按键"时好时坏"。
STAT_PAYLOAD_N = 11

W, H = 240, 240

# 画面区 / 底部说明行区。改 BOT_Y 就能调整画面和说明行的比例，
# 但 BOT_Y 必须是 ROWS_PER_CHUNK 的整数倍，否则照片帧会多出半块。
ROWS_PER_CHUNK = 16
BOT_Y = 208                # 分隔线画在这里，照片区 0..207（13 个块）
BOT_H = H - BOT_Y          # 32
HINT_TEXT_Y = BOT_Y + 6    # F16 字高 21，214..234，在说明行里垂直居中
CHUNK_BYTES = W * ROWS_PER_CHUNK * 2

# ★ 2026-12-04 照片不再从第 0 行画。
#   原来整帧铺满 0..207，把顶部状态条（0..29）盖掉，只能画完再 force 重画，
#   三张连发时就是「字没了 → 补上 → 又被盖」的反复闪。
#   现在从 32 行起画（16 的倍数，正好落在分隔线下面），顶栏压根不碰，
#   也就永远不需要重画。可见高度 32..207 = 176 行，和原来 30..207 几乎一样。
PHOTO_Y0 = 32
PHOTO_HOLD_MS = 350        # ★ 每张画完停这么久再收下一张，否则三张 150ms 连发看不清

PHOTO_GROUP_S = 10      # 10 秒内的多张照片算一组（「第N张」的窗口）
ACK_MS = 1000           # 每 1s 回一个 'K' 存活字节

IDLE_TIMEOUT_MS = 80    # 等包头的超时；超时就回去扫一次按键
# ★ 2026-12-03 从 150 降到 80：这就是"按键不灵"的主因之一。
#   按键是在这个超时循环里扫的，一轮 150ms + 去抖 30ms，手指按 120ms
#   根本等不到一次稳定采样 —— 表现就是"得按好几下才认"。
#   80ms + 去抖 20ms ≈ 按下 100ms 必认。C3 跑 160MHz，多轮空转无所谓。
DATA_TIMEOUT_MS = 3000  # 读整块图像数据的超时
RETRY_S = 5             # 连不上相机时等多久再试（这段时间按键能用）
# ★ 2026-12-23：放宽链路容错。无线偶发丢包时 TCP 自己会重传（实测 6~8s 内常能恢复），
#   原来 6s/8s 就一刀断开重连，反而把能自愈的链路掐死。放宽给重传留时间。
#   首次发包 25s：显示端软复位后，相机要等 8s 判旧连接静默；若相机的 listen
#   队列里还排着一两条死连接，每条也要占 8s 才轮到我们，15s 不够。
FIRST_PACKET_TIMEOUT_MS = 25000  # 连上后一包都没收到：多久判「假连接」（原 6000）
SILENT_TIMEOUT_MS = 18000        # 收到过包后：多久没有任何包判「相机沉默」（原 8000）

# ★ 2026-12-23 最小修复：全链路非阻塞 + 10ms 短轮询 + 发送队列，不让 send/recv 钉住主循环
EAGAIN_CODES = (errno.EAGAIN, getattr(errno, "EWOULDBLOCK", errno.EAGAIN))
POLL_SLOT_MS = 10        # 每轮 poll 10ms，绝不长 sleep
TX_PRI_MAX = 8           # 指令队列上限（不丢指令，满了丢最旧）
TX_STUCK_MS = 12000      # 队列有货但连续这么久一个字节都发不出去 → 判死线
PHOTO_RECV_MAX_MS = 25000  # 整张照片接收的总上限（只防真断链，正常约 4.3s）
HB_DIAG = True           # 验收打点：[T] 每 500ms 写 diag.log，验收后关
IMG_EXPORT = True        # 手机网页看照片：照片降采样后经 USB 串口吐出（仅 DEBUG 时生效，独立运行零开销）
# ★ 2026-12-25：显示端自带网页（脱离电脑也能在手机上看全彩原图）
#   手机连上相机热点 BaconESP32-CAM 后访问 http://192.168.4.2:8080。
#   不缓存整帧（板上空闲堆仅 ~127KB，缓存 115KB 会把 WiFi 重连挤死），
#   改为「流式转发」：手机打开页面等下一张照片，照片一边写屏一边把
#   240×240 RGB565 原图块直接推给手机，手机用 Canvas 还原全彩。
WEB_PORT = 8080
WEB_ON = True

# 一次握手最多等多久。健康的关联实测都是 1.1~1.4 秒，超过 8 秒就是卡住了，
# 等下去没意义 —— 交给下面的射频重启去救（重启后 1 秒就连上）。
# 这期间不重复 connect、不 disconnect（一打断就前功尽弃）。
CONNECT_PATIENCE_MS = 8000
AP_QUIET_MS = 800        # 扫描完到 connect 之间必须留的安静时间，否则驱动卡死（实测）

MODE_NAMES = ["自动", "按键"]      # 0 = AUTO, 1 = KEY（拍照方式）
LEVEL_NAMES = ["弱", "中", "强"]   # 闪光灯亮度 0/1/2（发相机）
BRIGHT_PWM = (1, 3, 5)             # 显示亮度 0/1/2 → backlight 1..5 档

# ==================== 颜色 ====================
BLACK = 0x0000
WHITE = 0xFFFF
C_ON = 0x07E0      # 绿：已连接 / 选中项
C_WARN = 0xFD20    # 橙：连接中 / 按键模式（提醒"现在要手动按 A 才拍"）
C_RED = 0xF800     # 红：断线 / 连接失败
C_OFF = 0x4208     # 深灰：未选中
C_DIM = 0x9AA6B8   # 说明文字
C_LINE = 0x3186    # 分隔线

# 状态圆点配色索引：0=不画 1=绿 2=橙 3=红
DOT_COLORS = (0, C_ON, C_WARN, C_RED)

# ==================== 运行态 ====================
DEBUG = False
lcd = None

LOCAL_MODE = 0
LOCAL_LEVEL = 1         # 闪光灯亮度（发相机，状态包确认）
LOCAL_BRIGHT = 1        # 显示亮度（本地背光，1=中档，见 BRIGHT_PWM）

# ==================== 设置持久化 ====================
# 三项设置存在板上的 cfg.json 里，断电不丢。
# 屏幕亮度是本机背光，随时改随时生效（离线也行）。
# 拍照方式 / 闪光灯亮度 是相机的设置，离线时只能先存着，
# 等连上相机后自动下发一次（见 run_stream 的 sync_settings）。
ONLINE = False          # 当前有没有连着相机端；离线时菜单照样能开
CFG_FILE = "cfg.json"
PRE_SOCK = None         # 开机抢连留下的 TCP 连接，主循环第一次就用它


def load_cfg():
    """开机读设置。文件不在或读坏了就用默认值，绝不因为配置崩掉。"""
    global LOCAL_MODE, LOCAL_LEVEL, LOCAL_BRIGHT
    try:
        with open(CFG_FILE) as f:
            d = json.load(f)
    except Exception:
        return False
    try:
        if int(d.get("mode", LOCAL_MODE)) in (0, 1):
            LOCAL_MODE = int(d.get("mode", LOCAL_MODE))
        lv = int(d.get("level", LOCAL_LEVEL))
        if 0 <= lv <= 2:
            LOCAL_LEVEL = lv
        br = int(d.get("bright", LOCAL_BRIGHT))
        if 0 <= br <= 2:
            LOCAL_BRIGHT = br
    except Exception:
        return False
    return True


def save_cfg():
    """写设置。写失败不影响当前运行，只是下次开机回到旧值。"""
    try:
        with open(CFG_FILE, "w") as f:
            json.dump({"mode": LOCAL_MODE, "level": LOCAL_LEVEL,
                       "bright": LOCAL_BRIGHT}, f)
        return True
    except Exception as e:
        _log("!! 存设置失败:", e)
        return False
BOT_DIRTY = False        # 底部说明行要不要重画

# ==================== 视图与菜单状态 ====================
VIEW_MAIN = 0
VIEW_MENU = 1
VIEW_SUB = 2
VIEW = VIEW_MAIN

MENU_ITEMS = ("拍照方式", "闪光灯亮度", "屏幕显示亮度")
SUB_OPTIONS = (MODE_NAMES, LEVEL_NAMES, LEVEL_NAMES)

MENU_SEL = 0        # 菜单当前行 0..2
SUB_SEL = 0         # 子菜单当前项
SUB_OWNER = 0       # 哪个菜单项开的子菜单 0..2
MENU_DIRTY = False

# 顶部状态条内容（draw_top 用，force 重画时也以这里为准）
_top_l1 = "开机"
_top_l2 = ""
_top_dot = 0             # 0=无 1=绿 2=橙 3=红
_top_count = 0           # 10 秒窗口内第几张；0 = 不显示
_last_top = None

_pending = []
_last_ack = 0
_ack_bad = 0        # 存活应答连续失败次数，见 pump_buttons 里的说明


def _log(*args):
    if DEBUG:
        print(*args)


# ==================== 现场诊断 diag.log（2026-12-17）====================
# 拍照端在盅里插不了电脑时，靠这个判断"卡在哪一段"：
#   显示端发没发 F（send photo ok） / 相机还活着吗（stat 心跳每 3s 一条）
#   相机上报的状态：st 0=IDLE 1=DARK 2=ARMED 3=BURST 4=SEND 5=LOCKED
#                   mpu 0/1（1=在） adc 0/4095（光敏原始） prog 连拍进度
#   照片到没到（photo arrived）
DIAG_LOG = 'diag.log'
_diag_sig = None
_diag_last_ms = 0


def _diag(s):
    try:
        with open(DIAG_LOG, 'a') as f:
            f.write('%d %s\n' % (time.ticks_ms(), s))
    except Exception:
        pass


def _diag_stat(p):
    """状态包：值变了就写，没变也至少 3 秒留一条心跳。"""
    global _diag_sig, _diag_last_ms
    try:
        st, mpu, prg = p[4], p[5], p[8]
        vib = (p[6] << 8) | p[7]
        adc = (p[0] << 8) | p[1]
        sig = (st, mpu, prg, adc)
        now = time.ticks_ms()
        if sig != _diag_sig or time.ticks_diff(now, _diag_last_ms) >= 3000:
            _diag_sig = sig
            _diag_last_ms = now
            _diag('stat st=%d mpu=%d adc=%d vib=%d prog=%d mode=%d lv=%d'
                  % (st, mpu, adc, vib, prg, p[9], p[10]))
    except Exception:
        pass


# ==================== 链路日志 link.log ====================
# 现场没电脑、屏上又看不出原因时，靠它事后复盘：
# 「扫到 AP 没有」「连了几次」「卡在哪一步」「为什么断」。
# 只记状态切换，不记数据帧，几十条就够。
# ★ 连接尝试期间只在内存里排队（_net），等这一轮结束才落盘（flush_net）——
#   连接瞬间的堆必须干净，别在这里搞文件分配。
LINK_LOG = 'link.log'
LINK_PREV = 'link.prev.log'   # 上一轮的现场，插线也不丢（见 main 里的转存）
LINK_MAX = 6144          # 超过就只留最后 40 行，防止把 Flash 写满
_netbuf = []


def _net(tag):
    """记一条链路事件：进内存队列，debug.on 时顺手打印。"""
    try:
        _netbuf.append("%d %s" % (time.ticks_ms(), tag))
        if len(_netbuf) > 120:
            del _netbuf[0:60]
    except Exception:
        pass
    _log("[net]", tag)


def flush_net():
    """把攒下的事件写进 link.log。只在一轮连接结束后调。"""
    if not _netbuf:
        return
    try:
        try:
            big = os.stat(LINK_LOG)[6] > LINK_MAX
        except OSError:
            big = False

        if big:
            # 太长就裁掉旧的，留最近 40 行
            try:
                with open(LINK_LOG) as f:
                    lines = f.readlines()[-40:]
            except Exception:
                lines = []
            with open(LINK_LOG, 'w') as f:
                for s in lines:
                    f.write(s)
        else:
            try:
                os.stat(LINK_LOG)
                mode = 'a'
            except OSError:
                mode = 'w'
            with open(LINK_LOG, mode) as f:
                for s in _netbuf:
                    f.write(s + "\n")
    except Exception:
        pass
    del _netbuf[:]


# ==================== 按键 ====================
class ButtonScanner:
    """四键扫描，短按/长按各触发一次。去抖 30ms，长按 3s。"""

    def __init__(self):
        self.pins = [machine.Pin(p, machine.Pin.IN, machine.Pin.PULL_UP)
                     for p in (pins.KEY_CONFIRM, pins.KEY_UP,
                               pins.KEY_DOWN, pins.KEY_OFF)]
        self.raw = [False] * 4
        self.stable = [False] * 4
        self.changed = [time.ticks_ms()] * 4
        self.down = [0] * 4
        self.fired = [False] * 4

    def poll(self, now, short_cb, long_cb):
        for i, p in enumerate(self.pins):
            r = (p.value() == 0)
            if r != self.raw[i]:
                self.raw[i] = r
                self.changed[i] = now
            if r != self.stable[i] and \
                    time.ticks_diff(now, self.changed[i]) >= pins.DEBOUNCE_MS:
                self.stable[i] = r
                if r:
                    self.down[i] = now
                    self.fired[i] = False
                elif not self.fired[i]:
                    short_cb(i, now)
            if self.stable[i] and r and not self.fired[i] and \
                    time.ticks_diff(now, self.down[i]) >= pins.LONG_PRESS_MS:
                self.fired[i] = True
                long_cb(i, now)


# ==================== 文本绘制 ====================
def text_w(s, table="F16"):
    total = 0
    for ch in str(s):
        g = fontpack.glyph(table, ch)
        if g:
            total += g[0]
    return total


def _ink_top(g):
    """字模里第一行有墨迹的 y。"""
    if not g:
        return 0
    w, h, mask = g[0], g[1], g[2]
    stride = (w + 7) // 8
    for y in range(h):
        base = y * stride
        for x in range(w):
            if mask[base + (x >> 3)] & (0x80 >> (x & 7)):
                return y
    return 0


def draw_text(x, y, s, table="F16", color=WHITE, bg=BLACK, centered=False):
    """画一行中英混合文本，返回总宽度。centered=True 时 x 当中心线。"""
    s = str(s)
    if not s:
        return 0
    if centered:
        x -= text_w(s, table) // 2

    tops = None
    if all(ord(c) >= 0x2E80 for c in s):
        raw = [_ink_top(fontpack.glyph(table, c)) for c in s]
        m = min(raw)
        tops = [m - t for t in raw]

    cx = x
    for i, ch in enumerate(s):
        g = fontpack.glyph(table, ch)
        if not g:
            continue
        w, h, mask = g[0], g[1], g[2]
        lcd.blit_glyph(cx, y + (tops[i] if tops else 0), (w, h, mask),
                       color, bg)
        cx += w
    return cx - x


def glyph_h(table, s):
    """一串字里最高的那个（用来算垂直居中）。"""
    h = 0
    for ch in str(s):
        g = fontpack.glyph(table, ch)
        if g and g[1] > h:
            h = g[1]
    return h


def _outline(x, y, w, h, c, t=2):
    """空心描边，用来标"当前选中哪一行"。"""
    lcd.fill_rect(x, y, w, t, c)
    lcd.fill_rect(x, y + h - t, w, t, c)
    lcd.fill_rect(x, y, t, h, c)
    lcd.fill_rect(x + w - t, y, t, h, c)


# ==================== 界面：顶部状态条 ====================
def draw_top(force=False):
    """画顶部状态条：●状态（左） + 第N张（右）。

    内容没变就不重画 —— 状态包每秒都来，无脑重画会让照片顶部一直闪。
    ★ 2026-12-04 起照片从 PHOTO_Y0=32 起画，不再覆盖 0..29，所以这里
      一般不需要 force；只有换画面（进/退菜单）时才强制铺一次。
    """
    global _last_top
    key = (_top_l1, _top_l2, _top_dot, _top_count)
    if key == _last_top and not force:
        return
    _last_top = key
    lcd.fill_rect(0, 0, W, 30, BLACK)

    dot = DOT_COLORS[_top_dot]
    if dot:
        lcd.fill_rect(8, 9, 12, 12, dot)
    draw_text(26, 3, _top_l1, "F12", WHITE, BLACK)
    if _top_l2:
        draw_text(26, 16, _top_l2, "F12", C_DIM, BLACK)

    if _top_count:
        s = "第%d张" % _top_count
        draw_text(W - 4 - text_w(s, "F12"), 9, s, "F12", WHITE, BLACK)

    lcd.fill_rect(0, 29, W, 1, C_LINE)


def set_top(line1, line2="", dot=0, force=False):
    """改顶部状态条内容并重画。dot：0=无 1=绿 2=橙 3=红。

    菜单是全屏铺的：这时候直接把状态条画上去会把菜单糊掉，
    所以只记内容不画，等退出菜单时由 draw_main_after_menu() 补画。
    """
    global _top_l1, _top_l2, _top_dot
    _top_l1, _top_l2, _top_dot = line1, line2, dot
    if VIEW != VIEW_MAIN:
        return
    draw_top(force)


def set_photo_count(n):
    """改「第N张」并重画状态条。n=0 表示不显示。"""
    global _top_count
    _top_count = n
    if VIEW == VIEW_MAIN:
        draw_top()


# ==================== 按 A 后的进度提示（2026-12-17）====================
# 用户反映 A 键特别难按，按了不知道是"键没认到"还是"信号没发出去"。
# 就在底部说明行中间那块空白（左「拍照」右「菜单」之间）写一行字：
#   - 按 A 被程序认到：立刻显示「已发信号 等照片」（白）
#       · 照片到了 → 清掉（照片画面 + 顶栏「第N张」就是结果）
#       · 6 秒还没照 → 变「无照片返回」（橙）闪 3 秒
#   - 没连上：显示「未连接无法拍照」（橙）2.5 秒
#   - 发不出去：显示「发送失败」（橙）2.5 秒
# 放底部是因为 208..239 不在照片区，不会被照片盖掉；清提示也不用重画画面。
NOTE_NONE = 0
NOTE_WAIT = 1       # 已发信号，等照片
NOTE_TEMP = 2       # 一次性提示，到点清掉
NOTE_WAIT_MS = 6000
_note_kind = NOTE_NONE
_note_text = ""
_note_color = WHITE
_note_until = 0


def _note_set(kind, text, ms=0, color=WHITE):
    global _note_kind, _note_text, _note_color, _note_until
    _note_kind = kind
    _note_text = text
    _note_color = color
    _note_until = time.ticks_add(time.ticks_ms(), ms) if ms else 0
    if VIEW == VIEW_MAIN:
        draw_bottom()


def _note_on_photo():
    """收到照片帧：不管之前是等待还是超时提示，都清掉（照片本身就是结果）。"""
    global _note_kind, _note_text, _note_until
    if _note_kind != NOTE_NONE:
        _note_kind = NOTE_NONE
        _note_text = ""
        _note_until = 0
        if VIEW == VIEW_MAIN:
            draw_bottom()


def _note_tick():
    """到点处理：等待超时→无照片返回；临时提示→清掉。"""
    global _note_kind, _note_text, _note_until
    if _note_kind == NOTE_NONE or not _note_until:
        return
    if time.ticks_diff(time.ticks_ms(), _note_until) < 0:
        return
    if _note_kind == NOTE_WAIT:
        _note_kind = NOTE_NONE
        _note_text = ""
        _note_set(NOTE_TEMP, "无照片返回", 3000, C_WARN)
    else:
        _note_kind = NOTE_NONE
        _note_text = ""
        if VIEW == VIEW_MAIN:
            draw_bottom()


# ==================== 界面：底部说明行 ====================
# 按键在屏幕下方从左到右 A B C D。实测四键比"屏宽四等分"更靠两侧，
# 所以锚点比 30/210 再外推 10px —— 20/220，左右各留 4px 边距。
# 还是对不齐就直接改这两个数（"拍照"中心最小 16、"菜单"中心最大 224，再外就出屏）。
HINT_KEY_A_X = 20          # A 键中心
HINT_KEY_D_X = 220         # D 键中心


def draw_bottom():
    """208..239：一条白线 + 按键说明行。

    「拍照」压在 A 键上方，「菜单」压在 D 键上方 —— 文字位置就是手指位置，
    中间大片留白区分两个动作，比连成一句好认。

    照片帧只画 0..207，所以这行不会被画面冲掉，画一次就一直在。
    """
    global BOT_DIRTY
    lcd.fill_rect(0, BOT_Y, W, BOT_H, BLACK)
    lcd.fill_rect(0, BOT_Y, W, 1, WHITE)

    draw_text(HINT_KEY_A_X, HINT_TEXT_Y, "拍照", "F16", WHITE, BLACK,
              centered=True)
    draw_text(HINT_KEY_D_X, HINT_TEXT_Y, "菜单", "F16", WHITE, BLACK,
              centered=True)

    # 按 A 后的进度提示（底部中间空白；颜色区分等待/失败）
    if _note_text:
        draw_text(W // 2, HINT_TEXT_Y, _note_text, "F16", _note_color, BLACK,
                  centered=True)

    BOT_DIRTY = False


# ==================== 界面：菜单（两层） ====================
def _icon_bar():
    """底部按键图标行：○(红)=确定 ↑=上 ↓=下 ×=返回。菜单和子菜单共用。"""
    lcd.fill_rect(0, 210, W, 1, WHITE)
    icons = (("○", C_RED), ("↑", WHITE), ("↓", WHITE), ("×", WHITE))
    for i, (s, c) in enumerate(icons):
        draw_text(30 + i * 60, 214, s, "F16", c, BLACK, centered=True)


MENU_ROWS = (48, 98, 148)      # 菜单三行的 y
MENU_STEP = 50                 # 每行的清除高度（行高 44 + 6px 行距）
SUB_STEP = 52                  # 子菜单每项的高度（块 44 + 8）

# ★ 全屏重绘是「按键不灵」的元凶之一（2026-12-03 修）
#   原来 draw_menu / draw_sub 第一句都是 lcd.fill(BLACK)：
#   240x240x2 = 115KB 走 20MHz SPI 光传输就 46ms，加上逐字 blit 的实际开销，
#   一次整屏重绘 150~300ms。这期间主循环完全扫不到按键 —— 连着按就丢。
#   现在只有「刚切到这一屏」才整屏铺黑，换行/换项只重画受影响的那一两行。
_menu_full = True      # 下一次画菜单要整屏重来（视图切换时置 True）
_menu_sig = None       # 上次画菜单时的内容快照，用来算哪几行变了
_sub_sig = None


def _menu_row(i):
    """画菜单第 i 行：先清这一条，再画焦点框 + 标签 + 当前值。"""
    y = MENU_ROWS[i]
    lcd.fill_rect(0, y, W, MENU_STEP, BLACK)
    if MENU_SEL == i:
        _outline(4, y, W - 8, 44, C_ON)
    fg = WHITE if MENU_SEL == i else C_DIM
    draw_text(14, y + 11, MENU_ITEMS[i], "F16", fg, BLACK)

    v = _value_of(i)
    vw = text_w(v, "F16")
    draw_text(W - 30 - vw, y + 11, v, "F16", C_ON, BLACK)
    draw_text(W - 22, y + 11, ">", "F16", C_DIM, BLACK)


def draw_menu():
    """菜单第一层：三项，右侧显示当前值，末尾 > 表示能进子菜单。

    A(○) 进子菜单，B(↑)/C(↓) 换行，D(×) 回主界面。
    焦点用绿框标，当前值用绿字 —— 焦点和取值一眼分开。

    只重画变化的行：换行时清旧行、画新行（2 x 12KB），
    比整屏 115KB 快一个量级，按键才不会被自己的重绘吃掉。
    """
    global MENU_DIRTY, _menu_full, _menu_sig
    sig = (MENU_SEL, _value_of(0), _value_of(1), _value_of(2))

    if _menu_full or _menu_sig is None:
        lcd.fill(BLACK)
        draw_text(W // 2, 4, "设置", "F28C", WHITE, BLACK, centered=True)
        if not ONLINE:
            # 离线也能改，但拍照方式和闪光灯亮度要连上才生效。
            # 标题右侧标一下，免得用户以为改了没反应是坏了。
            s = "未连接"
            draw_text(W - 8 - text_w(s, "F16"), 10, s, "F16", C_WARN, BLACK)
        lcd.fill_rect(10, 42, W - 20, 1, C_LINE)
        _icon_bar()
        for i in range(3):
            _menu_row(i)
        _menu_full = False
    else:
        old = _menu_sig
        dirty = {MENU_SEL}
        if old[0] != MENU_SEL:
            dirty.add(old[0])
        for i in range(3):
            if old[1 + i] != sig[1 + i]:
                dirty.add(i)
        for i in dirty:
            _menu_row(i)

    _menu_sig = sig
    MENU_DIRTY = False


def _sub_row(i, opts):
    """画子菜单第 i 项：清这一条，再画选中/未选中块。"""
    y = (48 if len(opts) == 3 else 68) + i * SUB_STEP
    lcd.fill_rect(0, y, W, SUB_STEP, BLACK)
    on = (SUB_SEL == i)
    bg = C_ON if on else C_OFF
    fg = BLACK if on else WHITE
    lcd.fill_rect(12, y, W - 24, 44, bg)
    th = glyph_h("F16", opts[i])
    draw_text(W // 2, y + (44 - th) // 2, opts[i], "F16", fg, bg,
              centered=True)


def draw_sub():
    """子菜单第二层：标题是菜单项名，选项竖排，选中项绿底黑字。

    A(○) 选中并生效后回菜单，B(↑)/C(↓) 换项，D(×) 回菜单。
    同样只重画「旧选中 + 新选中」两项。
    """
    global MENU_DIRTY, _menu_full, _sub_sig
    opts = SUB_OPTIONS[SUB_OWNER]
    sig = (SUB_OWNER, SUB_SEL)

    if _menu_full or _sub_sig is None:
        lcd.fill(BLACK)
        draw_text(W // 2, 4, MENU_ITEMS[SUB_OWNER], "F16", WHITE, BLACK,
                  centered=True)
        lcd.fill_rect(10, 36, W - 20, 1, C_LINE)
        _icon_bar()
        for i in range(len(opts)):
            _sub_row(i, opts)
        _menu_full = False
    else:
        dirty = [SUB_SEL]
        if _sub_sig[0] == SUB_OWNER and _sub_sig[1] != SUB_SEL:
            dirty.append(_sub_sig[1])
        for i in dirty:
            _sub_row(i, opts)

    _sub_sig = sig
    MENU_DIRTY = False


def _value_of(owner):
    """菜单第 owner 项当前生效值的文字。"""
    if owner == 0:
        return MODE_NAMES[LOCAL_MODE]
    if owner == 1:
        return LEVEL_NAMES[LOCAL_LEVEL]
    return LEVEL_NAMES[LOCAL_BRIGHT]


def _value_index(owner):
    """菜单第 owner 项当前生效值在 SUB_OPTIONS 里的下标。"""
    if owner == 0:
        return LOCAL_MODE
    if owner == 1:
        return LOCAL_LEVEL
    return LOCAL_BRIGHT


# ==================== 界面：连接阶段提示 ====================
# 主界面中间那片是照片区，没连上的时候本来是黑的 —— 与其黑着让人以为
# 屏坏了，不如大字写清楚"卡在哪一步"。连上以后照片盖上来，这行自然被
# 冲掉，不用管它。
LINK_STAGE = ("正在连接", "寻找相机热点", C_DIM)
_last_hint = None      # 上次画出来的提示内容，没变就不重画（240x178 也要 85KB）


def set_link(msg, detail="", dot=2, top2=None, color=None):
    """统一改「连接阶段」：顶部状态条 + 中间照片区的大字提示。

    msg    中间第一行（F28C 大字）
    detail 中间第二行（F16 小字，说明卡在哪一步）
    top2   顶部第二行内容，默认跟 detail 一样
    color  大字颜色，默认灰；失败时传 C_WARN
    """
    global LINK_STAGE
    LINK_STAGE = (msg, detail, color or C_DIM)
    set_top(msg, detail if top2 is None else top2, dot)
    if VIEW == VIEW_MAIN:
        draw_main_hint()


def draw_main_hint(force=False):
    """主界面画面区中间的提示。

    菜单是整屏铺黑的，退出时中间 30..207 不重画就是一片黑 —— 用户会以为屏坏了。
    没连上的时候这块正好空着，拿来写"卡在哪一步"，比只有一行「未连接」有用：
    扫不到热点 / 建不起通道 / 彻底失败，对应三种完全不同的处理。
    照片来了自然盖掉，所以在线时只留一行淡提示。

    内容没变就不重画：连接重试每轮都会调进来，不清掉这个判断，
    重绘就成了新的按键延迟源（一块 240x178 = 85KB）。
    """
    global _last_hint
    sig = (ONLINE, LINK_STAGE)
    if sig == _last_hint and not force:
        return
    _last_hint = sig

    lcd.fill_rect(0, 30, W, BOT_Y - 30, BLACK)
    if ONLINE:
        draw_text(W // 2, 108, "按 A 拍照", "F16", C_DIM, BLACK, centered=True)
        return
    m, d, c = LINK_STAGE
    draw_text(W // 2, 88, m, "F28C", c, BLACK, centered=True)
    if d:
        draw_text(W // 2, 132, d, "F16", C_DIM, BLACK, centered=True)


def draw_main_after_menu():
    """从菜单退回主界面：补画状态条、提示、底部说明行。"""
    global MENU_DIRTY
    draw_top(force=True)
    draw_main_hint(force=True)      # 菜单把整屏铺黑了，中间必须强制重画
    draw_bottom()
    MENU_DIRTY = False


# ==================== WiFi ====================
# WiFi 对象全程序只建一次。
# ★ 绝对不要在重试循环里反复 active(False)/active(True)：
#   每次重新激活都要一大块连续内存，相机没开机时一直失败一直重开，
#   转十几轮就 OSError('WiFi Out of Memory')，然后 5 秒重启，死循环。
#   真机踩过两次，屏上表现为「一直黑屏重启」。
_wlan = None


def _wlan_obj():
    """拿到（必要时创建）唯一的 WLAN 对象，全程只 active 一次。

    ★ 必须尽早在 main() 开头调 —— WiFi 要一大块**连续**内存。
      要是先开了屏、又开了 115KB 的收图缓冲，堆就碎了，
      active(True) 直接 OSError('WiFi Out of Memory')，然后 5 秒重启转圈。
      实测：先激活 WiFi 再初始化屏 = 稳；反过来 = 必炸。
    """
    global _wlan
    if _wlan is not None:
        return _wlan

    w = network.WLAN(network.STA_IF)

    # main.py 已经在导入本模块之前激活过了 —— 直接复用，别再激活第二次
    # （重复激活会再要一块连续内存，必炸）
    try:
        if w.active():
            try:
                w.config(pm=0)      # 关 WiFi 省电：上行小包不再被 modem-sleep 拖几百 ms
            except Exception:
                pass
            _wlan = w
            return w
    except Exception:
        pass

    for i in range(3):
        gc.collect()
        try:
            w.active(True)
            try:
                w.config(pm=0)
            except Exception:
                pass
            _wlan = w
            _nap(600)
            return _wlan
        except Exception as e:
            _log("  WiFi 激活第 %d 次失败:" % (i + 1), e)
            _nap(1200)
    return None


_last_scan_n = -1        # 最近一次扫描扫到几个 AP（0 = 驱动卡死，房间里不可能一个都没有）


def _scan(w):
    """扫一遍，返回 (有没有目标AP, 扫到几个, 前三个别的名字)。"""
    global _last_scan_n
    try:
        res = w.scan()
    except Exception as e:
        _net("scan err %r" % (e,))
        _log("  scan 失败:", e)
        _last_scan_n = -1
        return False, -1, []
    hit = False
    names = []
    for n in res:
        s = n[0]
        try:
            s = s.decode()
        except Exception:
            pass
        if s == AP_SSID:
            hit = True
        elif len(names) < 3:
            names.append(s)
    _last_scan_n = len(res)
    return hit, len(res), names


def ap_alive(w):
    """扫一眼相机的 AP 在不在。

    不在就压根不要 connect —— 反复 connect 失败同样会耗 WiFi 驱动内存。
    scan 本身很轻，也不改连接状态，拿它当"相机开机了吗"的探针最划算。

    ★ 扫两次：WiFi 刚激活或刚断开的那一刻，第一次 scan 偶尔会返回空表，
      间隔 600ms 再扫一次，代价很小，误判少一半。
    """
    for k in range(2):
        hit, n, names = _scan(w)
        if hit:
            return True
        _net("scan %d: %d ap, 无目标 %s" % (k, n, ",".join(names)))
        if k == 0:
            _nap(600)
    return False


def _radio_restart(w):
    """把射频关一次再开一次 —— 这是唯一能把卡死的 WiFi 救回来的手段。

    ★ 为什么敢用（以前明明因为 OOM 严禁）：
      那是"反复重开"会漏，这里只在连败之后来一次，而且前面先 gc.collect()。
      真机实测：完整环境（字库已载、free=82KB）下关一次再开，free 反而
      涨到 97KB，紧接着 connect 1.1 秒就成。所以不是漏，是驱动把缓存吐回来了。
    """
    global _conn_t0
    _net("radio restart (free=%d)" % gc.mem_free())
    try:
        w.disconnect()
    except Exception:
        pass
    try:
        w.active(False)
        gc.collect()
        _nap(700)
        w.active(True)
        _nap(1200)
    except Exception as e:
        _net("radio restart FAIL %r" % (e,))
        return False
    _conn_t0 = 0
    _net("radio restart done (free=%d)" % gc.mem_free())
    return True


def _unwedge(w):
    """驱动卡死了 —— 扫描返回 0 个 AP。

    正常的屋子里随手一扫都有七八个 AP，一个都扫不到只可能是驱动自己坏了。
    先 disconnect 试一下（便宜），不行就重启射频（贵但管用）。
    """
    _net("unwedge: disconnect")
    try:
        w.disconnect()
    except Exception:
        pass
    _nap(600)
    hit, n, _ = _scan(w)
    if n > 0:
        _net("unwedge: ok after disconnect (%d ap)" % n)
        return True
    _radio_restart(w)
    hit, n, _ = _scan(w)
    _net("unwedge: after restart %d ap" % n)
    return n > 0


def _look_for_ap(w):
    """找相机 AP。找到就顺带留一段安静时间，再让上层去 connect。"""
    if ap_alive(w):
        # ★ 扫描结束后驱动内部还残留扫描上下文，这时候 connect 必卡死。
        #   实测：0ms 间隔 100% 卡死；留 800ms 就稳。
        _nap(AP_QUIET_MS)
        return True

    if _last_scan_n == 0:
        _unwedge(w)
        if ap_alive(w):
            _nap(AP_QUIET_MS)
            return True
    return False


_conn_t0 = 0             # 从哪一刻起一直处于「连接中」
_retry_ms = RETRY_S * 1000   # 这一轮失败后等多久（还在握手就只等 1s）

# WLAN.status() 的几个值（MicroPython ESP32）
# ★ 注意 v1.29.0 / ESP32-C3 上的一个坑（2026-12-03 实测）：
#   network.STAT_IDLE 常量确实是 1000，但**空闲时 status() 实际返回 3**。
#   disconnect 之后连查 6 次都是 3。只有真正在握手才返回 1001，拿到 IP 返回 1010。
#   所以下面判断空闲时不能只认 1000 —— 否则 3 会被当成"未知过渡态"无限等待，
#   表现就是：相机在广播、手机看得到，接收端扫得到邻居却永远不发起 connect。
ST_IDLE = 1000
ST_IDLE_ALT = 3          # 实测空闲值
ST_CONNECTING = 1001
ST_GOT_IP = 1010
# 201=找不到AP 202=密码错 203=连接失败 204=握手超时
ST_BAD = (201, 202, 203, 204, 210)


def _is_idle(st):
    """这一版固件空闲可能是 1000，也可能是 3 —— 都算空闲。"""
    return st == ST_IDLE or st == ST_IDLE_ALT


def _status(w):
    try:
        return w.status()
    except Exception:
        return -1


def _after_connected(w):
    """握手真的成功了：关省电、报 IP、把计时清零。"""
    global _conn_t0, _retry_ms
    _conn_t0 = 0
    _retry_ms = RETRY_S * 1000
    try:
        w.config(pm=0)          # 关省电，否则收包会延迟
    except Exception as e:
        _log("  关省电失败（可忽略）:", e)
    ip = "192.168.4.2"
    try:
        ip = w.ifconfig()[0]
    except Exception:
        pass
    _net("wifi ok ip=" + str(ip))
    # 不在这里写「已连接」：WiFi 拿到 IP 只是前提，TCP 通道建起来才算连上。
    # 主循环建好 TCP 后再 set_link，否则 TCP 重试期间屏上会「已连接」和
    # 「正在连接」来回闪。
    return w


def _tcp_open(timeout=3):
    """建一条到相机的 TCP。成功返回 socket，失败返回 None。

    ★ 一定要先 settimeout 再 connect ★
      不设超时的话，相机那边还挂着上一条没死干净的连接时，connect 会卡在
      SYN 重传里几十秒 —— 屏上停在「连接中」，按键也被这个阻塞拖死。
    """
    s = socket.socket()
    s.settimeout(timeout)
    t = time.ticks_ms()
    try:
        s.connect((SERVER_IP, SERVER_PORT))
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        _net("tcp ok %dms" % time.ticks_diff(time.ticks_ms(), t))
        return s
    except Exception as e:
        _net("tcp FAIL %r %dms" % (e, time.ticks_diff(time.ticks_ms(), t)))
        try:
            s.close()
        except Exception:
            pass
        return None


def _relink(w, wait_ms=12000):
    """断开 WiFi 再连回来。

    这一下会发 RST，相机端那条"显示端已经死了但自己不知道"的旧连接立刻被清掉，
    马上回去 accept 新连接。相机自己判死要等 8 秒，等它太慢。

    ★ 只动 disconnect/connect，不碰 active() ★
      active(False)/active(True) 要重新申请连续内存，堆里有字库必炸。
    """
    if w is None:
        return False
    try:
        w.disconnect()
    except Exception:
        pass
    _nap(1200)
    try:
        w.connect(AP_SSID, AP_PASS)
    except Exception as e:
        _net("relink connect err %r" % (e,))
    t = time.ticks_ms()
    while _status(w) != ST_GOT_IP:
        if time.ticks_diff(time.ticks_ms(), t) > wait_ms:
            _net("relink timeout st=%d" % _status(w))
            return False
        _nap(100)
    _net("relink ok")
    try:
        w.config(pm=0)
    except Exception:
        pass
    return True


def _connect_once(w):
    """发一次连接请求就立刻返回，**等结果交给下一轮**。

    ★ 不要在这里死等。真机实测：相机刚开机、正忙着初始化摄像头的时候，
      一次关联要 8~20 秒才成，中间 status 可能在 202（握手失败）和 1001 之间跳。
      死等会把握手掐掉；死等完再 connect 一次，等于把它打断一次 —— 就再也连不上了。
      所以：发出去就别管它，每 0.7 秒回来看一眼状态，让主循环照常扫键。
    """
    try:
        w.connect(AP_SSID, AP_PASS)
    except OSError as e:
        _net("connect raise %r" % (e,))
        _log("  connect 抛错:", e)


def connect_wifi():
    """推进「连上相机」这件事，非阻塞。连上返回 WLAN，否则返回 None。

    ★ 这里一个像素都不许画 ★（WiFi 分配连续内存时堆越干净越好）

    五条规矩，每条都是真机踩出来的：
      1. WiFi 只激活一次，不主动 active(False)/active(True) —— 反复重开要连续内存，会 OOM 重启。
         唯一例外是 _unwedge：驱动彻底卡死时才关开一次。
      2. status 1001（连接中）时既不 scan 也不 connect：scan 会切走信道，
         connect 会把握手打断。只等着，**最长等满 CONNECT_PATIENCE_MS**。
      3. 耐心期内没连上，才 disconnect 一次复位；期间绝不重复 connect。
      4. 扫描完必须留 AP_QUIET_MS 安静时间再 connect，否则驱动直接锁死（实测 100%）。
      5. 扫描返回 0 个 AP = 驱动坏了（屋里不可能一个 AP 都没有），走 _unwedge。
    """
    global _conn_t0, _retry_ms

    gc.collect()
    w = _wlan_obj()
    if w is None:
        # 连 WiFi 都激活不了（极少见）。别崩，让屏还能用：菜单能进、设置能改。
        _net("wlan activate FAILED")
        set_link("未连接", "检查拍照端电源", 3, color=C_WARN)
        return None

    st = _status(w)
    now = time.ticks_ms()

    # --- 已经连上了 ---
    if st == ST_GOT_IP:
        _conn_t0 = 0
        return _after_connected(w)

    # --- 已发出 connect / 正在握手：耐心期内只等，不扫描、不重发 ---
    # ★ 2026-12-23 实测（COM19 串口 + assoc_probe）：
    #   这块 C3 固件在刚发出 connect 后的 1 秒左右，status() 仍报 1000（空闲），
    #   然后直接跳到 1010，不一定经过 1001。原代码 700ms 后看到 1000 就当成
    #   「空闲，该找 AP 了」，于是 scan 把正在进行的握手打断；再 connect、
    #   再 700ms 后 scan…… 形成「scan 命中 → connect → 再 scan」的无声死循环。
    #   所以只要我们自己刚发过 connect（_conn_t0 != 0），空闲状态也按“握手进行中”等。
    if st == ST_CONNECTING or (_conn_t0 != 0 and _is_idle(st)):
        if _conn_t0 == 0:
            _conn_t0 = now
            _net("associating (continue)")
        waited = time.ticks_diff(now, _conn_t0)
        if waited > CONNECT_PATIENCE_MS:
            # 等满耐心还卡在 1001：这个固件的握手状态死透了。
            # 实测只 disconnect 不够，必须 active(False)/active(True) 重开射频。
            _net("assoc timeout %dms -> radio restart" % waited)
            _radio_restart(w)
            set_link("未连接", "检查拍照端电源", 3, color=C_WARN)
            _retry_ms = 1500
            return None
        set_link("正在连接", "寻找相机热点", 2, top2=AP_SSID)
        _retry_ms = 700
        return None

    # --- 走到这里 = 既没连上、也不在握手：该找 AP 并发起连接了 ---
    #   ★ 这里原来写的是排除法：「不是 ST_IDLE(1000) 就当过渡态，继续等」。
    #     但本固件空闲返回 3，被排除在外 → 每 500ms 空等一轮，一次 connect 都不发。
    #     现象就是相机在广播、手机看得到，接收端也扫得到邻居，却永远连不上。
    #     2026-12-03 实测：手动 disconnect 后 status()==3，直接 connect 1.25 秒拿到 IP。
    #     所以判断改成白名单：只有 1001 才算"别打扰"，其余一律往下推进。
    _conn_t0 = 0
    if not _is_idle(st) and st not in ST_BAD:
        # 不常见，但记一笔：以后要是又冒出别的怪值，日志里能看见
        _net("link: odd status=%d -> proceed anyway" % st)
    if not _look_for_ap(w):
        # ★ 2026-12-03：这里原来还要「等 1.5 秒再扫两遍」，加上前面一共 4 次
        #   全信道扫描。真机实测一次 scan 要 2.5~3 秒，而且是**原子阻塞**，
        #   中途没法扫键 —— 一个失败周期 18 秒，十几秒按键是死的，
        #   用户看到的就是"按键没法用了"。
        #   _look_for_ap 内部已经扫两次（间隔 600ms），足够避开"刚激活首扫为空"
        #   这个坑，所以这里直接放弃本轮，把时间省下来给按键。
        set_link("未连接", "检查拍照端电源", 3, color=C_WARN)
        _net("scan: no " + AP_SSID + " -> give up this round")
        _log("  扫不到", AP_SSID, "（相机没开机？）")
        _retry_ms = RETRY_S * 1000
        return None

    if st in ST_BAD:
        # 上次是明确失败（密码/找不到AP）：先清干净，别带着旧状态连
        try:
            w.disconnect()
        except Exception:
            pass
        _nap(600)

    set_link("正在连接", "寻找相机热点", 2, top2=AP_SSID)
    _connect_once(w)
    _conn_t0 = time.ticks_ms()
    _retry_ms = 700
    return None



# ==================== 非阻塞发送队列 ====================
# ★ 2026-12-23 最小修复：所有发送进队列，主循环每轮按 offset 部分写。
#   指令（M/B/F/P）不丢且优先；'K' 只留最新一份；照片接收态暂停 'K'。
_tx_pri = []        # [(bytes, what)]
_tx_ack = None      # b'K' 单槽
_tx_cur = None      # [剩余 bytes, what]
_tx_last_ok = 0     # 最近一次成功发出字节
_in_photo = False   # 照片接收态（供 pump_buttons 暂停 'K'）


def tx_reset():
    global _tx_pri, _tx_ack, _tx_cur, _tx_last_ok, _in_photo
    _tx_pri = []
    _tx_ack = None
    _tx_cur = None
    _tx_last_ok = time.ticks_ms()
    _in_photo = False


def _send(sock, data, what):
    """入队即返回，绝不阻塞。指令不丢（满则丢最旧），'K' 只留最新。"""
    global _tx_ack
    if data == b"K":
        _tx_ack = b"K"
        return True
    if len(_tx_pri) >= TX_PRI_MAX:
        old = _tx_pri.pop(0)
        _net("tx drop %s" % old[1])
    _tx_pri.append((data, what))
    _diag("enq %s (%r)" % (what, data))
    return True


def _pump_tx(s, allow_ack=True):
    """每轮非阻塞按 offset 部分写；EAGAIN 不算失败，真断链抛异常。"""
    global _tx_cur, _tx_last_ok, _tx_ack
    for _ in range(4):
        if _tx_cur is None:
            if _tx_pri:
                pkt, what = _tx_pri.pop(0)
                _tx_cur = [pkt, what]
            elif allow_ack and _tx_ack is not None:
                _tx_ack = None
                _tx_cur = [b"K", "存活"]
            else:
                break
        try:
            n = s.send(_tx_cur[0])
        except OSError as e:
            if e.args and e.args[0] in EAGAIN_CODES:
                break
            raise
        if n > 0:
            _tx_last_ok = time.ticks_ms()
        if n >= len(_tx_cur[0]):
            _diag("tx ok %s" % _tx_cur[1])
            _tx_cur = None
        else:
            _tx_cur[0] = _tx_cur[0][n:]
            break
    now = time.ticks_ms()
    if _tx_cur is None and not _tx_pri and _tx_ack is None:
        # 队列空闲时把「无进展」计时基准跟着刷新，否则空闲超过 12s 后
        # 新入队的第一条指令若首轮 EAGAIN，会被误判成 TX_STUCK。
        _tx_last_ok = now
        return True
    if time.ticks_diff(now, _tx_last_ok) > TX_STUCK_MS:
        raise OSError("tx stuck > %dms" % TX_STUCK_MS)
    return True


# ==================== 按键 → 动作 ====================
# 四键语义（2026-12-02 UI v4，新屏 C 键是好的，四键全用）：
#     A = ○ 确定 / 进入      B = ↑ 上
#     C = ↓ 下               D = × 返回
# 主界面例外：A = 拍照，D = 进菜单。
def _on_short(i, now):
    """短按分发。i：0=A 1=B 2=C 3=D。"""
    if VIEW == VIEW_MAIN:
        if i == 0:
            _pending.append("PHOTO")
        elif i == 3:
            _pending.append("MENU")
        return

    if i == 0:
        _pending.append("ENTER" if VIEW == VIEW_MENU else "PICK")
    elif i == 1:
        _pending.append("UP")
    elif i == 2:
        _pending.append("DOWN")
    elif i == 3:
        _pending.append("EXIT" if VIEW == VIEW_MENU else "SUB_BACK")


def _on_long(i, now):
    """长按不再承担功能 —— 菜单进出都改成短按了。
    B/C 在菜单里长按也只当一次短按（长按已 fired，短按不再触发）。"""
    pass


# _send 已上移到「非阻塞发送队列」处，入队即返回，不阻塞主循环。


def pump_buttons(sock, scanner):
    """扫按键 + 每 1s 报活 + 把待办动作做掉。

    ★ sock 可以是 None —— 那是「还没连上相机」的离线状态。
      离线时菜单照样能开、能改：三项设置全存进 cfg.json，
      屏幕亮度立刻生效，拍照方式和闪光灯亮度等连上后自动补发。
      所以开机顺序不用讲究，先把屏设好再开相机也行。

    在线时模式/亮度是「本地先改显示 + 下发指令」，
    真实值仍以相机状态包为准 —— 灯在盅里，屏上显示必须等于实际。
    返回 False 表示要断开重连（离线调用永远返回 True）。
    """
    global _last_ack, _ack_bad, BOT_DIRTY, MENU_DIRTY, LOCAL_MODE, LOCAL_LEVEL
    global LOCAL_BRIGHT, VIEW, MENU_SEL, SUB_SEL, SUB_OWNER, _menu_full

    scanner.poll(time.ticks_ms(), _on_short, _on_long)

    # 存活应答只在连着的时候发
    if sock is not None and not _in_photo:
        now = time.ticks_ms()
        if time.ticks_diff(now, _last_ack) >= ACK_MS:
            _last_ack = now
            # ★ 非阻塞：只入队（单槽只留最新），照片接收态暂停发 K。
            #   写不出去由 _pump_tx 的 TX_STUCK_MS 统一判死，不在这里拦主循环。
            _send(sock, b"K", "存活")

    while _pending:
        code = _pending.pop(0)

        if code == "PHOTO":
            if sock is None:
                # 离线按拍照：发了也没人收。不能静默 —— 屏上直接说清楚，
                # 不然用户会以为按键坏了。
                _log(">> 离线，拍照无效")
                _note_set(NOTE_TEMP, "未连接无法拍照", 2500, C_WARN)
            elif not _send(sock, b"F", "拍照"):
                _note_set(NOTE_TEMP, "发送失败", 2500, C_WARN)
                return False
            else:
                # 按键确实被认到了、信号也发出去了 —— 先给个明确回执
                _diag("A pressed -> F sent, wait photo")
                _note_set(NOTE_WAIT, "已发信号 等照片", NOTE_WAIT_MS, WHITE)

        elif code == "MENU":          # 主界面 D：进菜单
            VIEW = VIEW_MENU
            MENU_SEL = 0
            MENU_DIRTY = True
            _menu_full = True         # 从主界面切过来，菜单要整屏重铺
            _log(">> 进菜单")

        elif code == "EXIT":          # 菜单 D：回主界面
            VIEW = VIEW_MAIN
            draw_main_after_menu()
            _log(">> 退出菜单")

        elif code == "SUB_BACK":      # 子菜单 D：回菜单
            VIEW = VIEW_MENU
            MENU_DIRTY = True
            _menu_full = True         # 换过屏，得整屏重铺一次
            _log(">> 退出子菜单")

        elif code == "ENTER":         # 菜单 A：进子菜单
            SUB_OWNER = MENU_SEL
            SUB_SEL = _value_index(SUB_OWNER)
            VIEW = VIEW_SUB
            MENU_DIRTY = True
            _menu_full = True         # 子菜单标题/选项数都可能变，整屏重铺
            _log(">> 进入:", MENU_ITEMS[SUB_OWNER])

        elif code == "UP":
            if VIEW == VIEW_MENU:
                MENU_SEL = (MENU_SEL - 1) % 3
            else:
                SUB_SEL = (SUB_SEL - 1) % len(SUB_OPTIONS[SUB_OWNER])
            MENU_DIRTY = True
            _log(">> 上移")

        elif code == "DOWN":
            if VIEW == VIEW_MENU:
                MENU_SEL = (MENU_SEL + 1) % 3
            else:
                SUB_SEL = (SUB_SEL + 1) % len(SUB_OPTIONS[SUB_OWNER])
            MENU_DIRTY = True
            _log(">> 下移")

        elif code == "PICK":          # 子菜单 A：选中生效，回菜单
            # 三条路都是：先改本地 + 存盘（断电不丢），
            # 能发就立刻发；发不出去就等连上时 sync_settings() 补发。
            if SUB_OWNER == 0:
                LOCAL_MODE = SUB_SEL
                save_cfg()
                if sock is None:
                    _log(">> 离线存下 拍照方式:", MODE_NAMES[LOCAL_MODE])
                elif not _send(sock, b"M" + (b"A" if LOCAL_MODE == 0 else b"K"),
                               "拍照方式 " + MODE_NAMES[LOCAL_MODE]):
                    return False
            elif SUB_OWNER == 1:
                LOCAL_LEVEL = SUB_SEL
                save_cfg()
                if sock is None:
                    _log(">> 离线存下 闪光灯亮度:", LEVEL_NAMES[LOCAL_LEVEL])
                elif not _send(sock, b"B" + bytes([LOCAL_LEVEL]),
                               "闪光灯亮度 " + LEVEL_NAMES[LOCAL_LEVEL]):
                    return False
            else:
                # 屏幕显示亮度是本机背光，不经过相机 —— 离线也立刻生效
                LOCAL_BRIGHT = SUB_SEL
                backlight.set_level(BRIGHT_PWM[LOCAL_BRIGHT])
                save_cfg()
                _log(">> 屏幕显示亮度:", LEVEL_NAMES[LOCAL_BRIGHT])
            VIEW = VIEW_MENU
            MENU_DIRTY = True
            _menu_full = True         # 换过屏，得整屏重铺一次

    return True


def redraw_if_dirty():
    """按需重画界面。菜单优先 —— 它是整屏铺的，先画底部会被它盖掉。"""
    global MENU_DIRTY, BOT_DIRTY
    _note_tick()
    if MENU_DIRTY:
        if VIEW == VIEW_MENU:
            draw_menu()
        elif VIEW == VIEW_SUB:
            draw_sub()
        MENU_DIRTY = False
    elif BOT_DIRTY:
        draw_bottom()


def pump_offline(scanner, ms):
    """离线等 ms 毫秒，但**这段时间按键照扫**。

    以前连不上相机就原地 sleep，那段时间按什么都没反应 ——
    现在没连相机也能进菜单、能改设置，改完存进 cfg.json，
    等连上自动补发给相机。

    ★ 只能在 WiFi 歇着的时候调（没连着相机），不能让它在
      active(False)..active(True) 中间跑，理由见 connect_wifi。
    """
    t = time.ticks_ms()
    while True:
        pump_buttons(None, scanner)
        redraw_if_dirty()
        _web_pump()
        if time.ticks_diff(time.ticks_ms(), t) >= ms:
            return
        time.sleep_ms(30)


_SCANNER = None          # 全局按键扫描器，main() 里赋值；连接流程里的等待靠它扫键


def _nap(ms):
    """等 ms 毫秒，但这段时间按键照扫 —— 不是死等。

    ★ 2026-12-03 修「按键没法用了」：
      相机不在时，一个「找 AP → 建 TCP → 退避」周期里原来全是裸 sleep
      （600+1200+600+700+1200+800+1500+600… 累计十几秒），这段时间
      一次键都不扫，用户按什么都是死的，看着就像"按键坏了"。
      硬件实测四个键电平干净（按 150~500ms 都有完整边沿），问题全在这儿。
      改成 8ms 粒度回头扫一次键，整段等待手感不断。
    """
    if _SCANNER is None:
        time.sleep_ms(ms)
        return
    t = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t) < ms:
        try:
            pump_buttons(None, _SCANNER)
            redraw_if_dirty()
        except Exception:
            pass
        time.sleep_ms(8)


def wait_until_main(scanner):
    """菜单开着就先不去连相机。

    用户正在菜单里调设置，这时候发起重连会把画面抢回去 ——
    菜单被顶掉、状态条跳到「连接中」，等于把人赶出来。
    所以等他按 × 退回主界面，再继续重连。
    """
    while VIEW != VIEW_MAIN:
        pump_buttons(None, scanner)
        redraw_if_dirty()
        time.sleep_ms(30)


def sync_settings(sock):
    """连上之后，把板上存的设置推给相机一次。

    屏是主：用户在屏上设了什么，相机就该是什么。所以开机顺序不重要 ——
    先开屏设好再开相机，设置一样生效。
    只推一次：万一相机不收，界面会跟着状态包回到相机的真实值，
    不会出现「我发 A 它回 K」来回打架。
    """
    if not _send(sock, b"M" + (b"A" if LOCAL_MODE == 0 else b"K"),
                 "同步拍照方式 " + MODE_NAMES[LOCAL_MODE]):
        return False
    if not _send(sock, b"B" + bytes([LOCAL_LEVEL]),
                 "同步闪光灯亮度 " + LEVEL_NAMES[LOCAL_LEVEL]):
        return False
    return True


def _run_stream_old(s, buf, mv, scanner):
    """历史阻塞版，保留作对照，不再调用"""
    global LOCAL_MODE, LOCAL_LEVEL, BOT_DIRTY
    global VIEW, MENU_DIRTY, _top_count, ONLINE

    photo_count = 0
    group_expire = 0
    synced = False          # 本次连接有没有把板上设置推给相机
    got_data = False        # 这条连接有没有收到过任何包（判"假连接"用）
    t_start = time.ticks_ms()
    t_last = t_start        # 最近一次收到包的时间（相机沉默检测）

    ONLINE = True
    if VIEW == VIEW_MAIN:
        draw_main_hint()      # 通道通了：中间换成「按 A 拍照」，别还挂着连接阶段

    # ★ 2026-12-03 修「联网后按键全失灵」：
    #   原来是 read_hdr(s) 直接阻塞 IDLE_TIMEOUT_MS(80ms)，扫键只能跟着 80ms 走。
    #   而去抖要求「同状态连续两次采样、间隔 ≥DEBOUNCE_MS(18ms)」才算数 ——
    #   8xms 的采样间距意味着一次按下必须跨两轮 = 160ms 才被承认，
    #   手上那种 100ms 左右的点按，两轮之间早就松开了，直接被丢掉。
    #   离线时是 pump_offline 的 30ms 循环，所以"离线好、连上就坏"。
    #   现在改成：每次只等 8ms 就回头扫一次键，一段 80ms 的空闲里能扫 10 次。
    key_poll_s = pins.POLL_MS / 1000.0

    while True:
        # ---- 等包头：每 POLL_MS 扫一次键，等满 IDLE_TIMEOUT_MS 还没数据就回去 ----
        t_idle = time.ticks_ms()
        hdr = None
        while True:
            if not pump_buttons(s, scanner):
                return
            redraw_if_dirty()
            hdr = read_hdr(s, key_poll_s)
            if hdr is not None:
                break
            if time.ticks_diff(time.ticks_ms(), t_idle) >= IDLE_TIMEOUT_MS:
                break

        now = time.ticks_ms()
        # 「第N张」10 秒窗口过了就清掉
        if _top_count and time.ticks_diff(now, group_expire) >= 0:
            set_photo_count(0)

        if hdr is None:
            # 空闲。回去重新扫键，别在这儿干等。
            # ★ 但「连上了却一直没数据」不能无限等：相机同一时刻只服务一个客户端，
            #   上一个连接没死干净（最长 8s 才超时）时，新连接会连上但收不到任何包，
            #   屏上就停在「已连接」却没画面 —— 用户看到的就是"连不上"。
            #   FIRST_PACKET_TIMEOUT_MS 一包都没有，就当这条链路是假的，断开重来。
            if not got_data and time.ticks_diff(time.ticks_ms(), t_start) > FIRST_PACKET_TIMEOUT_MS:
                raise OSError("连上但相机不回话")
            # ★ 2026-12-17：相机被拍照指令打挂/重启后会沉默很久，
            #   原来收到过包就再也不判超时，屏永远停在「已连接」但按 A 没反应。
            #   SILENT_TIMEOUT_MS 没有任何包就当它挂了 → 断线重连，屏恢复可操作。
            if got_data and time.ticks_diff(time.ticks_ms(), t_last) > SILENT_TIMEOUT_MS:
                raise OSError("相机沉默")
            continue

        got_data = True
        t_last = time.ticks_ms()

        # 拿到包头说明整块数据正在路上：把超时放宽，免得读一帧读到一半
        # 被 150ms 的空闲超时掐断，那样每帧都会断线重连。
        s.settimeout(DATA_TIMEOUT_MS / 1000.0)

        if hdr in (HDR_VIDEO, HDR_PHOTO):
            is_photo = (hdr == HDR_PHOTO)
            show = (VIEW == VIEW_MAIN)

            # 每一块都必须读走（哪怕不显示），否则下一帧的包头就错位了
            if show:
                # PHOTO_Y0=32 起画，30..31 这两行不在照片覆盖范围内，
                # 不清的话会留着上一张的残影
                lcd.fill_rect(0, 30, W, PHOTO_Y0 - 30, BLACK)
            for row in range(0, H, ROWS_PER_CHUNK):
                read_exact(s, buf, mv, CHUNK_BYTES)
                if show and PHOTO_Y0 <= row < BOT_Y:
                    lcd.window(0, row, W - 1, row + ROWS_PER_CHUNK - 1)
                    lcd.spi.write(buf)
                    lcd.cs.value(1)

            if is_photo:
                _diag("photo arrived (#%d in group)" % (photo_count + 1))
                _note_on_photo()
                now = time.ticks_ms()
                if time.ticks_diff(now, group_expire) >= 0:
                    photo_count = 1
                else:
                    photo_count += 1
                group_expire = time.ticks_add(now, PHOTO_GROUP_S * 1000)
                # 计数不管菜单开没开都要记，退出菜单才不会显示旧值
                _top_count = photo_count

                if show:
                    # 顶栏没被照片盖到（从 PHOTO_Y0 起画），这里只把「第N张」
                    # 刷出来，不再 force 整条重画；底部说明行也在照片区外，不用动。
                    #
                    # ★ 停 PHOTO_HOLD_MS 再收下一张：相机三张只隔 150ms，
                    #   屏画一张要一百多毫秒，不停的话三张挤在一起，眼睛只看到最后一张。
                    #   停的这段时间相机 sendall 会被 TCP 流控挡着等，它等得起。
                    draw_top()
                    time.sleep_ms(PHOTO_HOLD_MS)
                _log(">> 收到照片，10秒内第", photo_count, "张")

        elif hdr == HDR_STAT:
            # 长度按相机实际发的来读（见文件头 STAT_PAYLOAD_N 的注释）。
            # ★ 绝不能"多读几个字节探一探"：TCP 是流，多吞的字节不会还回来，
            #   下一轮就会把 payload 的尾巴当成包头，从此永久错位。
            #   真机表现：包头开始读到 0x00 / 0xFF / 0x0F 这类垃圾值，
            #   read_n 一路卡到 3 秒超时，屏看着像整机卡死。
            p = read_n(s, STAT_PAYLOAD_N)
            _diag_stat(p)

            if STAT_PAYLOAD_N >= 11:
                extra_mode = p[9]
                extra_level = p[10]
                # 相机不认识的值（比如 0xFF）一律当"没上报"，
                # 否则会拿它去索引 MODE_NAMES / LEVEL_NAMES，直接 IndexError。
                if extra_mode >= len(MODE_NAMES):
                    extra_mode = None
                if extra_level >= len(LEVEL_NAMES):
                    extra_level = None
            else:
                # v9 这类精简相机不报 mode/level，本机设置就是唯一真相
                extra_mode = None
                extra_level = None

            if not synced:
                # 握手后的第一个状态包，里面还是相机自己启动时的旧值。
                # 先把板上存的设置推过去，这一包的值**不采用** ——
                # 否则刚推完就被旧值盖回来，界面会闪一下再跳回去。
                # 相机会回新的状态包，那时两边就一致了。
                synced = True
                _log("同步板上设置给相机: 方式=%s 亮度=%s"
                     % (MODE_NAMES[LOCAL_MODE], LEVEL_NAMES[LOCAL_LEVEL]))
                if not sync_settings(s):
                    return
            else:
                changed = False
                if extra_mode is not None and extra_mode != LOCAL_MODE:
                    LOCAL_MODE = extra_mode
                    changed = True
                    _log("<< 相机确认模式 =", MODE_NAMES[LOCAL_MODE])
                if extra_level is not None and extra_level != LOCAL_LEVEL:
                    LOCAL_LEVEL = extra_level
                    changed = True
                    _log("<< 相机确认亮度 =", LEVEL_NAMES[LOCAL_LEVEL])
                if changed:
                    # 模式和亮度只在菜单里看，所以只在菜单开着时要求重画
                    if VIEW != VIEW_MAIN:
                        MENU_DIRTY = True

        else:
            _log("!! 未知包头 0x%02X，尝试重新同步" % hdr)

        # 这一包处理完，超时收回到空闲值，下一轮才有机会去扫按键
        s.settimeout(IDLE_TIMEOUT_MS / 1000.0)


_BAYER4 = (0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5)


def _emit_photo_chunk(buf, idx):
    """手机网页看照片用：把这一块（16 行×240 RGB565）转成 **240×120 1 位黑白**
    （4×4 有序抖动保住灰度层次；隔行取 8 行，水平保持全 240 像素），
    每行 30 字节、每块 8×30=240 字节；base64 后按 `@@IMG:<块号>:<b64>` 打到 USB 串口，
    电脑网页收齐 15 块（120 行）竖直拉回 240×240 显示。
    只读 buf，不碰屏幕、不碰网络；只在 DEBUG（板上 debug.on）时生效。

    ★ 量必须小：这块板的 USB 串口实测只有约 11.5KB/s（2026-12-25 量过，改波特率没用），
      16 位彩色全码要 3.3s/张会把主循环钉死 → 相机 8s 对端超时 → 断连；120×120 灰度
      看清骰子又不够。240×120 1 位黑白每张约 4.8KB ≈ 0.42s 串口 + 0.3s 转码。"""
    if not (DEBUG and IMG_EXPORT):
        return
    try:
        out = bytearray(8 * 30)      # 隔行取 8 行 × 240px/8
        o = 0
        for r in range(0, ROWS_PER_CHUNK, 2):
            base = r * W * 2
            brow = (r & 3) << 2
            t0 = _BAYER4[brow]; t1 = _BAYER4[brow | 1]
            t2 = _BAYER4[brow | 2]; t3 = _BAYER4[brow | 3]
            for bx in range(0, W, 8):
                p = base + bx * 2
                bits = 0
                y = ((buf[p] & 7) << 1) | (buf[p + 1] >> 7)
                bits |= 1 if y > t0 else 0
                p += 2
                y = ((buf[p] & 7) << 1) | (buf[p + 1] >> 7)
                bits |= 2 if y > t1 else 0
                p += 2
                y = ((buf[p] & 7) << 1) | (buf[p + 1] >> 7)
                bits |= 4 if y > t2 else 0
                p += 2
                y = ((buf[p] & 7) << 1) | (buf[p + 1] >> 7)
                bits |= 8 if y > t3 else 0
                p += 2
                y = ((buf[p] & 7) << 1) | (buf[p + 1] >> 7)
                bits |= 16 if y > t0 else 0
                p += 2
                y = ((buf[p] & 7) << 1) | (buf[p + 1] >> 7)
                bits |= 32 if y > t1 else 0
                p += 2
                y = ((buf[p] & 7) << 1) | (buf[p + 1] >> 7)
                bits |= 64 if y > t2 else 0
                p += 2
                y = ((buf[p] & 7) << 1) | (buf[p + 1] >> 7)
                bits |= 128 if y > t3 else 0
                out[o] = bits
                o += 1
        b64 = _ubinascii.b2a_base64(out).decode().strip()
        print('@@IMG:%d:%s' % (idx, b64))
    except Exception:
        pass


def _draw_photo_block(buf, row):
    """局部重画一块照片（只写照片区，不动顶栏与底部键位提示）。"""
    if not (PHOTO_Y0 <= row < BOT_Y):
        return
    lcd.window(0, row, W - 1, row + ROWS_PER_CHUNK - 1)
    lcd.spi.write(buf)
    lcd.cs.value(1)


# ============================================================
#  显示端自带网页（2026-12-25）：手机脱离电脑看 240×240 全彩原图
# ============================================================
# 设计红线：
#   1) 绝不缓存整帧 115200B —— 板上空闲堆约 127KB，缓存会把 WiFi 重连挤死；
#   2) 绝不阻塞 —— 全部非阻塞 + 状态机，每轮主循环只推进一小段；
#   3) 不碰拍照端、不改协议，只在照片块到达时旁路转发一份给手机。
WEB_HTML = (
    "<!doctype html><meta charset=utf-8>"
    "<meta name=viewport content='width=device-width,initial-scale=1'>"
    "<title>色盅拍照 · 全彩</title>"
    "<style>body{margin:0;background:#111;color:#eee;font:16px sans-serif;text-align:center}"
    "canvas{width:min(92vw,480px);height:auto;background:#000;image-rendering:pixelated;border:1px solid #444}"
    "#st{margin:10px;color:#9cf}</style>"
    "<h3>色盅拍照 · 全彩原图</h3><canvas id=c width=240 height=240></canvas><div id=st>连接中…</div>"
    "<script>"
    "const W=240,H=240,N=W*H*2,c=document.getElementById('c'),x=c.getContext('2d'),st=document.getElementById('st');"
    "async function run(){"
    "st.textContent='等下一张照片（按 A 或扣盅）';"
    "let r;try{r=await fetch('/photo')}catch(e){st.textContent='重连中';setTimeout(run,800);return}"
    "let buf=new Uint8Array(0);"
    "try{const rd=r.body.getReader();for(;;){const v=await rd.read();if(v.done)break;"
    "const n=new Uint8Array(buf.length+v.value.length);n.set(buf);n.set(v.value,buf.length);buf=n;"
    "if(buf.length>=N)break}}catch(e){st.textContent='照片中断，重试';setTimeout(run,500);return}"
    "if(buf.length<N){st.textContent='照片不完整，重试';setTimeout(run,500);return}"
    "const im=x.createImageData(W,H);"
    "for(let i=0,j=0;i<W*H;i++,j+=2){const p=(buf[j]<<8)|buf[j+1];"
    "im.data[i*4]=((p>>11)&31)*255/31;im.data[i*4+1]=((p>>5)&63)*255/63;im.data[i*4+2]=(p&31)*255/31;im.data[i*4+3]=255}"
    "x.putImageData(im,0,0);st.textContent='已收到全彩原图';setTimeout(run,300)}"
    "run();</script>"
)
_PHOTO_HEAD = (b"HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\n"
               b"Content-Length: 115200\r\nCache-Control: no-store\r\n"
               b"Connection: keep-alive\r\n\r\n")
_HTML_HEAD = (b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
              b"Cache-Control: no-store\r\nConnection: close\r\n\r\n")

_web_srv = None
_web_cli = None
_web_state = 0       # 0=空闲 1=读请求 2=等照片 3=正在发 _web_tx_buf
_web_after = 0       # 发完后转到的状态（2=照片流 / 0=关闭）
_web_tx_buf = None
_web_tx_off = 0
_web_req = b""


def _web_close():
    global _web_cli, _web_state, _web_tx_buf, _web_tx_off, _web_req
    if _web_cli is not None:
        try:
            _web_cli.close()
        except Exception:
            pass
    _web_cli = None
    _web_state = 0
    _web_tx_buf = None
    _web_tx_off = 0
    _web_req = b""


def _web_pump():
    """每轮主循环调一次，非阻塞。负责监听、收请求、推进待发数据。"""
    global _web_srv, _web_cli, _web_state, _web_after
    global _web_tx_buf, _web_tx_off, _web_req
    if not WEB_ON:
        return
    try:
        if _web_srv is None:
            _web_srv = socket.socket()
            _web_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            _web_srv.bind(("0.0.0.0", WEB_PORT))
            _web_srv.listen(1)
            _web_srv.setblocking(False)
            _net("web listen %d" % WEB_PORT)
    except Exception as e:
        _net("web listen err %s" % e)
        try:
            if _web_srv is not None:
                _web_srv.close()
        except Exception:
            pass
        _web_srv = None
        return

    # 先推进待发（每次最多 4096B，绝不阻塞）
    if _web_state == 3 and _web_tx_buf is not None:
        try:
            n = _web_cli.send(_web_tx_buf[_web_tx_off:_web_tx_off + 4096])
            if n > 0:
                _web_tx_off += n
                if _web_tx_off >= len(_web_tx_buf):
                    _web_tx_buf = None
                    _web_tx_off = 0
                    _web_state = _web_after
                    if _web_state == 0:
                        _web_close()
                        return
        except OSError as e:
            if not (e.args and e.args[0] in EAGAIN_CODES):
                _web_close()
                return
        except Exception:
            _web_close()
            return

    # 接新手机连接（只留一个订阅者，多了会抢照片流）
    if _web_cli is None:
        try:
            c, a = _web_srv.accept()
            c.setblocking(False)
            try:
                c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except Exception:
                pass
            _web_cli = c
            _web_req = b""
            _web_state = 1
            _net("web client %s" % (a,))
        except OSError:
            pass
        except Exception:
            pass
        return

    # 读 HTTP 请求行
    if _web_state == 1:
        try:
            r = _web_cli.recv(512)
            if not r:
                _web_close()
                return
            _web_req += r
            if b"\r\n\r\n" in _web_req:
                line = _web_req.split(b"\r\n", 1)[0]
                _web_req = b""
                if b"/photo" in line:
                    _web_tx_buf = _PHOTO_HEAD
                    _web_tx_off = 0
                    _web_after = 2      # 头发完 → 等下一张照片
                    _web_state = 3
                else:
                    _web_tx_buf = _HTML_HEAD + WEB_HTML.encode()
                    _web_tx_off = 0
                    _web_after = 0      # 页面发完 → 关闭
                    _web_state = 3
        except OSError as e:
            if not (e.args and e.args[0] in EAGAIN_CODES):
                _web_close()
        except Exception:
            _web_close()


def _web_feed(buf):
    """照片块到达时旁路转发一份给订阅中的手机（复制，避免 buf 被下一块复用）。"""
    global _web_tx_buf, _web_tx_off, _web_state, _web_after
    if _web_cli is None:
        return
    if _web_state == 3:
        # 上一块还没发完就来了新块：手机跟不上，断开让它重连等下一张，
        # 绝不覆盖缓冲（否则会把两块拼成半张错图）
        _web_close()
        return
    if _web_state != 2:
        return
    try:
        _web_tx_buf = bytes(buf)
        _web_tx_off = 0
        _web_after = 2
        _web_state = 3
    except Exception:
        _web_close()


def run_stream(s, buf, mv, scanner):
    """非阻塞接收状态机：HDR → STAT / PHOTO；10ms 短轮询，绝不阻塞主循环。"""
    global LOCAL_MODE, LOCAL_LEVEL, BOT_DIRTY
    global VIEW, MENU_DIRTY, _top_count, ONLINE, _in_photo

    photo_count = 0
    group_expire = 0
    synced = False          # 本次连接有没有把板上设置推给相机
    got_data = False        # 这条连接有没有收到过任何包（判"假连接"用）
    t_start = time.ticks_ms()
    t_last = t_start
    tx_reset()
    s.setblocking(False)

    poll = select.poll()
    poll.register(s, select.POLLIN)

    rx_state = "HDR"        # HDR / STAT / PHOTO
    stat_buf = bytearray(STAT_PAYLOAD_N)
    stat_got = 0
    photo_got = 0
    photo_row = 0
    photo_t0 = 0
    is_photo = False
    photo_hold_until = 0
    photo_started = False

    prev_t = time.ticks_ms()
    last_tick_log = prev_t
    max_dt = 0

    ONLINE = True
    if VIEW == VIEW_MAIN:
        draw_main_hint()

    try:
        while True:
            t_loop = time.ticks_ms()
            dt = time.ticks_diff(t_loop, prev_t)
            prev_t = t_loop
            if dt > max_dt:
                max_dt = dt

            # 0) 手机自带网页：非阻塞推进（不碰相机链路）
            _web_pump()

            # 1) 扫键 + 按需重画
            _in_photo = (rx_state == "PHOTO")
            if not pump_buttons(s, scanner):
                return
            redraw_if_dirty()

            # 2) 推进发送队列（照片接收态暂停 K）
            _pump_tx(s, allow_ack=(rx_state != "PHOTO"))

            # 3) 照片显示后的停留用时间戳，不 sleep，期间照常扫键/发队列
            if photo_hold_until and time.ticks_diff(t_loop, photo_hold_until) < 0:
                time.sleep_ms(POLL_SLOT_MS)
                continue
            photo_hold_until = 0

            if _top_count and time.ticks_diff(t_loop, group_expire) >= 0:
                set_photo_count(0)

            # 4) 超时判定
            #   照片接收态也要有总时限：一个字节都不再来时，原实现只在「收到数据」
            #   的分支里检查 photo_t0，会永远停在 PHOTO 态（_in_photo=True 暂停 K，
            #   HDR 的空闲超时也不判）。这里在轮询前统一兜住。
            if rx_state == "PHOTO":
                if time.ticks_diff(t_loop, photo_t0) > PHOTO_RECV_MAX_MS:
                    raise OSError("photo recv timeout")
            elif rx_state == "HDR":
                # 照片接收态不判 HDR 空闲，避免 4.3s 传图期间误断；照片态用上面的总时限
                if not got_data and time.ticks_diff(t_loop, t_start) > FIRST_PACKET_TIMEOUT_MS:
                    raise OSError("连上但相机不回话")
                if got_data and time.ticks_diff(t_loop, t_last) > SILENT_TIMEOUT_MS:
                    raise OSError("相机沉默")

            # 5) 非阻塞收一段；EAGAIN 不算失败
            if not poll.poll(0):
                if HB_DIAG and time.ticks_diff(t_loop, last_tick_log) >= 500:
                    _diag("[T] t=%d maxdt=%dms rx=%s" % (t_loop, max_dt, rx_state))
                    last_tick_log = t_loop
                    max_dt = 0
                time.sleep_ms(POLL_SLOT_MS)
                continue

            try:
                if rx_state == "HDR":
                    b = s.recv(1)
                    if not b:
                        raise OSError("connection closed")
                    hdr = b[0]
                    got_data = True
                    t_last = t_loop
                    if hdr == HDR_STAT:
                        rx_state = "STAT"
                        stat_got = 0
                    elif hdr in (HDR_VIDEO, HDR_PHOTO):
                        rx_state = "PHOTO"
                        is_photo = (hdr == HDR_PHOTO)
                        photo_got = 0
                        photo_row = 0
                        photo_t0 = t_loop
                        photo_started = True
                        if VIEW == VIEW_MAIN:
                            lcd.fill_rect(0, 30, W, PHOTO_Y0 - 30, BLACK)
                    else:
                        _log("!! 未知包头 0x%02X，尝试重新同步" % hdr)

                elif rx_state == "STAT":
                    r = s.recv(STAT_PAYLOAD_N - stat_got)
                    if not r:
                        raise OSError("connection closed")
                    stat_buf[stat_got:stat_got + len(r)] = r
                    stat_got += len(r)
                    t_last = t_loop
                    if stat_got >= STAT_PAYLOAD_N:
                        rx_state = "HDR"
                        _diag_stat(stat_buf)
                        if STAT_PAYLOAD_N >= 11:
                            extra_mode = stat_buf[9]
                            extra_level = stat_buf[10]
                            if extra_mode >= len(MODE_NAMES):
                                extra_mode = None
                            if extra_level >= len(LEVEL_NAMES):
                                extra_level = None
                        else:
                            extra_mode = None
                            extra_level = None

                        if not synced:
                            synced = True
                            _log("同步板上设置给相机: 方式=%s 亮度=%s"
                                 % (MODE_NAMES[LOCAL_MODE], LEVEL_NAMES[LOCAL_LEVEL]))
                            sync_settings(s)     # 入队，不阻塞
                        else:
                            changed = False
                            if extra_mode is not None and extra_mode != LOCAL_MODE:
                                LOCAL_MODE = extra_mode
                                changed = True
                                _log("<< 相机确认模式 =", MODE_NAMES[LOCAL_MODE])
                            if extra_level is not None and extra_level != LOCAL_LEVEL:
                                LOCAL_LEVEL = extra_level
                                changed = True
                                _log("<< 相机确认亮度 =", LEVEL_NAMES[LOCAL_LEVEL])
                            if changed and VIEW != VIEW_MAIN:
                                MENU_DIRTY = True

                elif rx_state == "PHOTO":
                    n = s.readinto(mv[photo_got:CHUNK_BYTES])
                    if not n:
                        raise OSError("connection closed")
                    photo_got += n
                    t_last = t_loop
                    if time.ticks_diff(t_loop, photo_t0) > PHOTO_RECV_MAX_MS:
                        raise OSError("photo recv timeout")
                    if photo_got >= CHUNK_BYTES:
                        _draw_photo_block(buf, photo_row)
                        if is_photo:
                            _emit_photo_chunk(buf, photo_row // ROWS_PER_CHUNK)
                            _web_feed(buf)
                        photo_row += ROWS_PER_CHUNK
                        photo_got = 0
                        if photo_row >= H:
                            rx_state = "HDR"
                            photo_started = False
                            if is_photo:
                                _diag("photo arrived (#%d in group)" % (photo_count + 1))
                                _note_on_photo()
                                now = time.ticks_ms()
                                if time.ticks_diff(now, group_expire) >= 0:
                                    photo_count = 1
                                else:
                                    photo_count += 1
                                group_expire = time.ticks_add(now, PHOTO_GROUP_S * 1000)
                                _top_count = photo_count
                                if VIEW == VIEW_MAIN:
                                    draw_top()
                                    photo_hold_until = time.ticks_add(now, PHOTO_HOLD_MS)
                                _log(">> 收到照片，10秒内第", photo_count, "张")
            except OSError as e:
                if e.args and e.args[0] in EAGAIN_CODES:
                    pass
                else:
                    raise

            if HB_DIAG and time.ticks_diff(t_loop, last_tick_log) >= 500:
                _diag("[T] t=%d maxdt=%dms rx=%s" % (t_loop, max_dt, rx_state))
                last_tick_log = t_loop
                max_dt = 0
            time.sleep_ms(POLL_SLOT_MS)
    except Exception:
        # 失败绝不留半张照片在屏上；手机订阅也一并断开，让它自动重连等下一张
        _web_close()
        if photo_started:
            ONLINE = False
            draw_main_hint(force=True)
        raise


# ==================== 入口 ====================
def main():
    global lcd, DEBUG, ONLINE, _SCANNER, MENU_DIRTY

    try:
        os.stat("debug.on")
        DEBUG = True
    except OSError:
        DEBUG = False

    try:
        machine.freq(160_000_000)
    except Exception:
        pass
    _diag('=== boot ===')

    # ★★ 顺序不能换：先激活 WiFi，再初始化屏幕和缓冲 ★★
    #   WiFi 初始化要一大块连续内存，屏幕 + 115KB 收图缓冲一开，堆就碎了，
    #   active(True) 必然 OSError('WiFi Out of Memory')，然后 5 秒重启死循环。
    #   真机踩过，屏的表现就是「一直黑屏重启」。
    _wlan_obj()

    # ★ 开机先把上一轮的 link.log 转存成 link.prev.log，再新建空的 ★
    #   为什么：排查的常规流程是「现场通电 → 它连不上 → 插电脑读日志」。
    #   但 mpremote 一插上就软复位，main.py 立刻把 link.log 重写成 "boot"，
    #   上一轮的现场正好在这一秒被冲干净 —— 白跑一趟。转存一份，插线也不丢。
    try:
        os.rename(LINK_LOG, LINK_PREV)
    except OSError:
        pass
    try:
        with open(LINK_LOG, 'w') as f:
            f.write("boot\n")
    except Exception:
        pass

    # 先把上次存的设置读出来，背光一开就是用户要的亮度
    if load_cfg():
        _log("读到设置: 方式=%s 闪光灯=%s 显示=%s"
             % (MODE_NAMES[LOCAL_MODE], LEVEL_NAMES[LOCAL_LEVEL],
                LEVEL_NAMES[LOCAL_BRIGHT]))

    # ★★ 屏幕必须排在任何网络动作之前点亮 ★★（2026-12-02 修正）
    #   原来把 TCP 预连放在这儿前面，结果 socket.connect 一慢，屏幕就一直黑着等 ——
    #   用户看到的就是"显示屏黑的"，其实程序活着、WiFi 也通着。
    #   这条规矩以后别再破：先让用户看到画面，再去折腾网络。
    #
    #   2026-12-02 再进一步：屏幕现在由 main.py 提前点亮（那时用户已经在等开机），
    #   这里只**复用**那个对象，不再 ST7789() 重来一遍 —— 省 412ms。
    #   main.py 传过来的 lcd 若为 None（初始化失败），才自己建。
    global lcd
    if lcd is None:
        lcd = ST7789()
    lcd.fill(BLACK)
    backlight.init(BRIGHT_PWM[LOCAL_BRIGHT])   # 必须在 ST7789() 之后，理由见 backlight.py
    set_top("开机", "相机接收端", 0, force=True)
    draw_bottom()
    # 中间那块照片区先写上行内提示，别留一片黑让人以为屏没起来
    # （LINK_STAGE 的初值就是「正在连接 / 寻找相机热点」）
    draw_main_hint(force=True)
    _log("LCD ready")

    # ★ 2026-12-23：删掉开机「抢 TCP」预连（boot-tcp）
    #   相机单线程 serve()，显示端软复位后相机要等 8s 才清掉旧连接。
    #   开机抢连的 SYN 正好撞在这段窗口里，既必然失败，还会占掉相机的
    #   listen 队列位置、把后面的重试一起堵死。统一由主循环建通道。
    scanner = ButtonScanner()
    # ★ 交给全局：连接/重连流程里的 _nap() 靠它扫键。
    #   没这一行，相机不在时那十几秒死等里按键照样是死的。
    _SCANNER = scanner

    buf = bytearray(CHUNK_BYTES)
    mv = memoryview(buf)

    while True:
        s = None
        # 菜单里有人就别抢画面，等他退出来再连
        wait_until_main(scanner)

        wlan = connect_wifi()
        if wlan is None:
            # 连接中（1001）只要等 1s，这时候别写盘；真失败了才落盘
            if _retry_ms >= RETRY_S * 1000:
                _log("wifi 失败，%ds 后重试" % RETRY_S)
                flush_net()
            pump_offline(scanner, _retry_ms)
            continue

        # WiFi 已拿到 IP：只建 TCP，失败就在保持关联的前提下原地重试。
        # ★ 2026-12-23 关键改动：TCP 超时后不再 disconnect/relink WiFi。
        #   相机单线程 serve() 同一时刻只服务一个客户端；显示端软复位后，
        #   相机要等 PEER_TIMEOUT(8s) 才清掉旧连接。这段时间 TCP 超时是
        #   相机还没空出来，不是 WiFi 坏了。以前 x2 失败就 relink，结果
        #   C3 的 WiFi 驱动卡死（relink timeout st=1001 → scan 0 ap），
        #   只能靠断电恢复，越救越死。保持关联和 IP，等相机空出来自然连上。
        set_link("正在连接", "建立数据通道", 2, top2=SERVER_IP)
        while True:
            s = _tcp_open(3)
            if s is not None:
                break
            _net("tcp retry (keep wifi)")
            set_link("正在连接", "相机忙，稍后重试", 2, top2=SERVER_IP)
            pump_offline(scanner, 1200)
            if _status(_wlan) != ST_GOT_IP:
                _net("wifi dropped during tcp retry st=%d" % _status(_wlan))
                s = None
                break
        if s is None:
            flush_net()
            continue
        set_link("已连接", "通道已建立", 1, top2=SERVER_IP)
        _log("connected to", SERVER_IP, SERVER_PORT)

        try:
            run_stream(s, buf, mv, scanner)
        except Exception as e:
            ONLINE = False
            _log("stream error:", type(e).__name__, e)
            _net("stream lost %s %s" % (type(e).__name__, e))
            _diag("stream lost %s %s" % (type(e).__name__, e))
            set_photo_count(0)
            set_link("断线", "正在重连", 3, color=C_WARN)
            if VIEW == VIEW_MAIN:
                # 主界面：清掉照片，换成「未连接 无法拍照」
                draw_main_hint()
                draw_bottom()
            else:
                # 菜单开着就留着 —— 用户可能正在里面调设置，别一把抹掉
                MENU_DIRTY = True

        try:
            s.close()
        except Exception:
            pass
        flush_net()
        pump_offline(scanner, 500)
        _nap(500)
