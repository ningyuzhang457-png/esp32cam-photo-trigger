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
import socket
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

W, H = 240, 240

# 画面区 / 底部说明行区。改 BOT_Y 就能调整画面和说明行的比例，
# 但 BOT_Y 必须是 ROWS_PER_CHUNK 的整数倍，否则照片帧会多出半块。
ROWS_PER_CHUNK = 16
BOT_Y = 208                # 分隔线画在这里，照片区 0..207（13 个块）
BOT_H = H - BOT_Y          # 32
HINT_TEXT_Y = BOT_Y + 6    # F16 字高 21，214..234，在说明行里垂直居中
CHUNK_BYTES = W * ROWS_PER_CHUNK * 2

PHOTO_GROUP_S = 10      # 10 秒内的多张照片算一组（「第N张」的窗口）
ACK_MS = 1000           # 每 1s 回一个 'K' 存活字节

IDLE_TIMEOUT_MS = 150   # 等包头的超时；超时就回去扫一次按键
DATA_TIMEOUT_MS = 3000  # 读整块图像数据的超时
RETRY_S = 5             # 连不上相机时等多久再试（这段时间按键能用）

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


def _log(*args):
    if DEBUG:
        print(*args)


# ==================== 链路日志 link.log ====================
# 现场没电脑、屏上又看不出原因时，靠它事后复盘：
# 「扫到 AP 没有」「连了几次」「卡在哪一步」「为什么断」。
# 只记状态切换，不记数据帧，几十条就够。
# ★ 连接尝试期间只在内存里排队（_net），等这一轮结束才落盘（flush_net）——
#   连接瞬间的堆必须干净，别在这里搞文件分配。
LINK_LOG = 'link.log'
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
    照片帧是整帧铺满 0..191 的，会盖掉状态条，所以照片上屏后必须
    force=True 强制重画。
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

    BOT_DIRTY = False


# ==================== 界面：菜单（两层） ====================
def _icon_bar():
    """底部按键图标行：○(红)=确定 ↑=上 ↓=下 ×=返回。菜单和子菜单共用。"""
    lcd.fill_rect(0, 210, W, 1, WHITE)
    icons = (("○", C_RED), ("↑", WHITE), ("↓", WHITE), ("×", WHITE))
    for i, (s, c) in enumerate(icons):
        draw_text(30 + i * 60, 214, s, "F16", c, BLACK, centered=True)


def _value_of(owner):
    """菜单第 owner 项当前生效值的文字。"""
    if owner == 0:
        return MODE_NAMES[LOCAL_MODE]
    if owner == 1:
        return LEVEL_NAMES[LOCAL_LEVEL]
    return LEVEL_NAMES[LOCAL_BRIGHT]


def draw_menu():
    """菜单第一层：三项，右侧显示当前值，末尾 > 表示能进子菜单。

    A(○) 进子菜单，B(↑)/C(↓) 换行，D(×) 回主界面。
    焦点用绿框标，当前值用绿字 —— 焦点和取值一眼分开。
    """
    global MENU_DIRTY
    lcd.fill(BLACK)

    draw_text(W // 2, 4, "设置", "F28C", WHITE, BLACK, centered=True)
    if not ONLINE:
        # 离线也能改，但拍照方式和闪光灯亮度要连上才生效。
        # 标题右侧标一下，免得用户以为改了没反应是坏了。
        s = "未连接"
        draw_text(W - 8 - text_w(s, "F16"), 10, s, "F16", C_WARN, BLACK)
    lcd.fill_rect(10, 42, W - 20, 1, C_LINE)

    rows = (48, 98, 148)
    for i in range(3):
        y = rows[i]
        if MENU_SEL == i:
            _outline(4, y, W - 8, 44, C_ON)
        fg = WHITE if MENU_SEL == i else C_DIM
        draw_text(14, y + 11, MENU_ITEMS[i], "F16", fg, BLACK)

        v = _value_of(i)
        vw = text_w(v, "F16")
        draw_text(W - 30 - vw, y + 11, v, "F16", C_ON, BLACK)
        draw_text(W - 22, y + 11, ">", "F16", C_DIM, BLACK)

    _icon_bar()
    MENU_DIRTY = False


def draw_sub():
    """子菜单第二层：标题是菜单项名，选项竖排，选中项绿底黑字。

    A(○) 选中并生效后回菜单，B(↑)/C(↓) 换项，D(×) 回菜单。
    """
    global MENU_DIRTY
    lcd.fill(BLACK)

    draw_text(W // 2, 4, MENU_ITEMS[SUB_OWNER], "F16", WHITE, BLACK,
              centered=True)
    lcd.fill_rect(10, 36, W - 20, 1, C_LINE)

    opts = SUB_OPTIONS[SUB_OWNER]
    y0 = 48 if len(opts) == 3 else 68
    for i, name in enumerate(opts):
        y = y0 + i * 52
        on = (SUB_SEL == i)
        bg = C_ON if on else C_OFF
        fg = BLACK if on else WHITE
        lcd.fill_rect(12, y, W - 24, 44, bg)
        th = glyph_h("F16", name)
        draw_text(W // 2, y + (44 - th) // 2, name, "F16", fg, bg,
                  centered=True)

    _icon_bar()
    MENU_DIRTY = False


def _value_index(owner):
    """菜单第 owner 项当前生效值在 SUB_OPTIONS 里的下标。"""
    if owner == 0:
        return LOCAL_MODE
    if owner == 1:
        return LOCAL_LEVEL
    return LOCAL_BRIGHT


def draw_main_hint():
    """主界面画面区中间那行提示。

    菜单是整屏铺黑的，退出时中间 30..207 不重画就是一片黑 —— 用户会以为屏坏了。
    这里按连接状态给不同提示，照片来了自然盖掉。
    离线时说清楚「拍不了」，别让用户按 A 按半天以为键坏了。
    """
    lcd.fill_rect(0, 30, W, BOT_Y - 30, BLACK)
    if ONLINE:
        draw_text(W // 2, 110, "按 A 拍照", "F16", C_DIM, BLACK, centered=True)
    else:
        draw_text(W // 2, 104, "未连接", "F16", C_WARN, BLACK, centered=True)
        draw_text(W // 2, 128, "无法拍照", "F16", C_DIM, BLACK, centered=True)


def draw_main_after_menu():
    """从菜单退回主界面：补画状态条、提示、底部说明行。"""
    global MENU_DIRTY
    draw_top(force=True)
    draw_main_hint()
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
            _wlan = w
            return w
    except Exception:
        pass

    for i in range(3):
        gc.collect()
        try:
            w.active(True)
            _wlan = w
            time.sleep_ms(600)
            return _wlan
        except Exception as e:
            _log("  WiFi 激活第 %d 次失败:" % (i + 1), e)
            time.sleep_ms(1200)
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
            time.sleep_ms(600)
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
        time.sleep_ms(700)
        w.active(True)
        time.sleep_ms(1200)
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
    time.sleep_ms(600)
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
        time.sleep_ms(AP_QUIET_MS)
        return True

    if _last_scan_n == 0:
        _unwedge(w)
        if ap_alive(w):
            time.sleep_ms(AP_QUIET_MS)
            return True
    return False


_conn_t0 = 0             # 从哪一刻起一直处于「连接中」
_retry_ms = RETRY_S * 1000   # 这一轮失败后等多久（还在握手就只等 1s）

# WLAN.status() 的几个值（MicroPython ESP32）
ST_IDLE = 1000
ST_CONNECTING = 1001
ST_GOT_IP = 1010
# 201=找不到AP 202=密码错 203=连接失败 204=握手超时
ST_BAD = (201, 202, 203, 204, 210)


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
    set_top("已连接", ip, 1, force=True)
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
    time.sleep_ms(1200)
    try:
        w.connect(AP_SSID, AP_PASS)
    except Exception as e:
        _net("relink connect err %r" % (e,))
    t = time.ticks_ms()
    while _status(w) != ST_GOT_IP:
        if time.ticks_diff(time.ticks_ms(), t) > wait_ms:
            _net("relink timeout st=%d" % _status(w))
            return False
        time.sleep_ms(100)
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
        set_top("连接失败", "检查拍摄端", 3, force=True)
        return None

    st = _status(w)

    # --- 已经连上了 ---
    if st == ST_GOT_IP:
        _conn_t0 = 0
        return _after_connected(w)

    # --- 正在握手：接着等，绝不重发 ---
    if st == ST_CONNECTING:
        now = time.ticks_ms()
        if _conn_t0 == 0:
            _conn_t0 = now
            _net("associating (continue)")
        waited = time.ticks_diff(now, _conn_t0)
        if waited > CONNECT_PATIENCE_MS:
            # 等满耐心还没成 —— 状态机已经死在半路了，只有重启射频能救。
            _net("assoc timeout %dms -> radio restart" % waited)
            _radio_restart(w)
            set_top("连接失败", "检查拍摄端", 3, force=True)
            _retry_ms = 1500
            return None
        set_top("连接中", AP_SSID, 2, force=True)
        _retry_ms = 700
        return None

    # --- 其它过渡态（这版固件会冒出 3 这种值）：等一下再看 ---
    if st not in (ST_IDLE,) and st not in ST_BAD:
        _net("transient status=%d, wait" % st)
        _retry_ms = 500
        return None

    # --- 空闲 / 明确失败：找 AP → 安静一下 → 发起连接 ---
    _conn_t0 = 0
    if not _look_for_ap(w):
        # 刚失败过的扫描偶尔会返回空表，别急着下结论：等 1.5 秒再扫一次
        _net("scan: no " + AP_SSID + " (retry)")
        time.sleep_ms(1500)
        if not _look_for_ap(w):
            set_top("连接失败", "检查拍摄端", 3, force=True)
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
        time.sleep_ms(600)

    set_top("连接中", AP_SSID, 2, force=True)
    _connect_once(w)
    _conn_t0 = time.ticks_ms()
    _retry_ms = 700
    return None



# ==================== 收包 ====================
def read_hdr(sock):
    """读一个包头字节。超时返回 None（说明链路上暂时没数据）。

    这样主循环才有机会回去扫按键 —— 否则 recv 一阻塞，
    相机不发数据的时候几颗键全成摆设。
    """
    try:
        b = sock.recv(1)
    except OSError:
        return None
    if not b:
        raise OSError("connection closed")
    return b[0]


def read_n(sock, n):
    b = b""
    while len(b) < n:
        r = sock.recv(n - len(b))
        if not r:
            raise OSError("connection closed")
        b += r
    return b


def read_exact(sock, buf, mv, n):
    got = 0
    while got < n:
        r = sock.readinto(mv[got:n])
        if not r:
            raise OSError("connection closed")
        got += r
    return got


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


def _send(sock, data, what):
    """发一条指令。失败就清空队列并返回 False（让上层断开重连）。"""
    global _pending
    try:
        sock.send(data)
        _log(">> 发出:", what)
        return True
    except Exception as e:
        _log("!! 发送失败:", what, e)
        _pending.clear()
        return False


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
    global _last_ack, BOT_DIRTY, MENU_DIRTY, LOCAL_MODE, LOCAL_LEVEL
    global LOCAL_BRIGHT, VIEW, MENU_SEL, SUB_SEL, SUB_OWNER

    scanner.poll(time.ticks_ms(), _on_short, _on_long)

    # 存活应答只在连着的时候发
    if sock is not None:
        now = time.ticks_ms()
        if time.ticks_diff(now, _last_ack) >= ACK_MS:
            _last_ack = now
            try:
                sock.send(b"K")
            except Exception as e:
                _log("!! 存活应答失败:", e)
                return False

    while _pending:
        code = _pending.pop(0)

        if code == "PHOTO":
            if sock is None:
                # 离线按拍照：发了也没人收。不能静默 —— 屏上直接说清楚，
                # 不然用户会以为按键坏了。
                _log(">> 离线，拍照无效")
                if VIEW == VIEW_MAIN:
                    draw_main_hint()
            elif not _send(sock, b"F", "拍照"):
                return False

        elif code == "MENU":          # 主界面 D：进菜单
            VIEW = VIEW_MENU
            MENU_SEL = 0
            MENU_DIRTY = True
            _log(">> 进菜单")

        elif code == "EXIT":          # 菜单 D：回主界面
            VIEW = VIEW_MAIN
            draw_main_after_menu()
            _log(">> 退出菜单")

        elif code == "SUB_BACK":      # 子菜单 D：回菜单
            VIEW = VIEW_MENU
            MENU_DIRTY = True
            _log(">> 退出子菜单")

        elif code == "ENTER":         # 菜单 A：进子菜单
            SUB_OWNER = MENU_SEL
            SUB_SEL = _value_index(SUB_OWNER)
            VIEW = VIEW_SUB
            MENU_DIRTY = True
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

    return True


def redraw_if_dirty():
    """按需重画界面。菜单优先 —— 它是整屏铺的，先画底部会被它盖掉。"""
    global MENU_DIRTY, BOT_DIRTY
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
        if time.ticks_diff(time.ticks_ms(), t) >= ms:
            return
        time.sleep_ms(30)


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


def run_stream(s, buf, mv, scanner):
    """接收循环：读包头 → 拍照帧 / 状态包"""
    global LOCAL_MODE, LOCAL_LEVEL, BOT_DIRTY
    global VIEW, MENU_DIRTY, _top_count, ONLINE

    photo_count = 0
    group_expire = 0
    synced = False          # 本次连接有没有把板上设置推给相机
    got_data = False        # 这条连接有没有收到过任何包（判"假连接"用）
    t_start = time.ticks_ms()

    ONLINE = True
    while True:
        if not pump_buttons(s, scanner):
            return

        now = time.ticks_ms()
        # 「第N张」10 秒窗口过了就清掉
        if _top_count and time.ticks_diff(now, group_expire) >= 0:
            set_photo_count(0)

        redraw_if_dirty()

        hdr = read_hdr(s)
        if hdr is None:
            # 空闲超时。回去扫按键，别在这儿干等。
            # ★ 但「连上了却一直没数据」不能无限等：相机同一时刻只服务一个客户端，
            #   上一个连接没死干净（最长 8s 才超时）时，新连接会连上但收不到任何包，
            #   屏上就停在「已连接」却没画面 —— 用户看到的就是"连不上"。
            #   6 秒一包都没有，就当这条链路是假的，断开重来。
            if not got_data and time.ticks_diff(time.ticks_ms(), t_start) > 6000:
                raise OSError("连上但相机不回话")
            continue

        got_data = True

        # 拿到包头说明整块数据正在路上：把超时放宽，免得读一帧读到一半
        # 被 150ms 的空闲超时掐断，那样每帧都会断线重连。
        s.settimeout(DATA_TIMEOUT_MS / 1000.0)

        if hdr in (HDR_VIDEO, HDR_PHOTO):
            is_photo = (hdr == HDR_PHOTO)
            show = (VIEW == VIEW_MAIN)

            # 每一块都必须读走（哪怕不显示），否则下一帧的包头就错位了
            for row in range(0, H, ROWS_PER_CHUNK):
                read_exact(s, buf, mv, CHUNK_BYTES)
                if show and row < BOT_Y:
                    lcd.window(0, row, W - 1, row + ROWS_PER_CHUNK - 1)
                    lcd.spi.write(buf)
                    lcd.cs.value(1)

            if is_photo:
                now = time.ticks_ms()
                if time.ticks_diff(now, group_expire) >= 0:
                    photo_count = 1
                else:
                    photo_count += 1
                group_expire = time.ticks_add(now, PHOTO_GROUP_S * 1000)
                # 计数不管菜单开没开都要记，退出菜单才不会显示旧值
                _top_count = photo_count

                if show:
                    # 顺序有讲究：照片整帧铺满会把顶部状态条盖掉，
                    # 必须强制重画；底部也一起。
                    draw_top(force=True)
                    draw_bottom()
                _log(">> 收到照片，10秒内第", photo_count, "张")

        elif hdr == HDR_STAT:
            # v18 的状态包实际是 12 字节：HDR(1) + 11 字节 payload
            #   [0..1] adc   [2..3] thr   [4] state   [5] mpu_ok
            #   [6..7] vib   [8] prog    [9] mode    [10] level
            # 源码注释里写的 [12] fbsize 其实压根没发出去，payload 只有 11 字节。
            #
            # ★ 必须精确读满 11 字节，绝对不能用 recv(3) 去"探"：
            #   握手时 v18 会连发两个状态包（一个握手 + 一个 state 变化），
            #   两个包在 TCP 缓冲里粘在一起，recv(3) 就会多吞掉下一个包的 HDR，
            #   从此永久错位。真机实测表现：一路"未知包头 0x0F / 0xFF / 0x00"
            #   （0x0FFF 正是 adc=4095 的高低字节），然后连接被对端掐断。
            p = read_n(s, 11)
            extra_mode = p[9]
            extra_level = p[10]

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


# ==================== 入口 ====================
def main():
    global lcd, DEBUG, ONLINE

    try:
        os.stat("debug.on")
        DEBUG = True
    except OSError:
        DEBUG = False

    try:
        machine.freq(160_000_000)
    except Exception:
        pass

    # ★★ 顺序不能换：先激活 WiFi，再初始化屏幕和缓冲 ★★
    #   WiFi 初始化要一大块连续内存，屏幕 + 115KB 收图缓冲一开，堆就碎了，
    #   active(True) 必然 OSError('WiFi Out of Memory')，然后 5 秒重启死循环。
    #   真机踩过，屏的表现就是「一直黑屏重启」。
    _wlan_obj()

    # 每次开机重建链路日志：只留这一轮的记录，不用翻旧账，也不会越写越长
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
    _log("LCD ready")

    # ★★ 屏幕亮了，这才抢 TCP ★★（2026-12-02）
    #   相机同一时刻只服务一个客户端。越晚连越容易撞上"上一条没死干净的连接"，
    #   表现就是 socket.connect 一直 ETIMEDOUT、屏上停在「连接中」。
    #   但再急也不能挡着屏幕 —— 只给 3 秒，连不上就交给主循环慢慢来。
    global PRE_SOCK
    try:
        _w0 = _wlan_obj()
        if _w0 is not None and _status(_w0) == ST_GOT_IP:
            set_top("连接中", SERVER_IP, 2, force=True)
            _s = socket.socket()
            _s.settimeout(3)
            try:
                _s.connect((SERVER_IP, SERVER_PORT))
                _s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                PRE_SOCK = _s
                _net("boot-tcp ok")
            except Exception as e:
                _net("boot-tcp fail %r" % (e,))
                try:
                    _s.close()
                except Exception:
                    pass
    except Exception as e:
        _net("boot-tcp EXC %r" % (e,))

    scanner = ButtonScanner()

    buf = bytearray(CHUNK_BYTES)
    mv = memoryview(buf)

    while True:
        # 开机抢连的那条连接还在，直接用 —— 省掉一次容易失败的握手
        s = None
        if PRE_SOCK is not None:
            s = PRE_SOCK
            PRE_SOCK = None
            _net("use boot-tcp")
            try:
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                s.settimeout(IDLE_TIMEOUT_MS / 1000.0)
                _after_connected(_wlan)
                _log("reuse boot socket")
            except Exception as e:
                _net("boot-tcp unusable %r" % (e,))
                try:
                    s.close()
                except Exception:
                    pass
                s = None

        if s is None:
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

        if s is None:
            set_top("连接中", SERVER_IP, 2, force=True)
            s = _tcp_open(3)
            if s is None:
                s = _tcp_open(3)
            if s is None:
                _net("tcp fail x2 -> relink")

                # ★★ 两次都超时，别干等 ★★（2026-12-02）
                #   相机是 listen(2) + 单线程：只要上一条连接还挂在它那儿，
                #   新 SYN 就只在半连接队列里排队，排队超时就是 ETIMEDOUT(116)。
                #   显示端重启时来不及发 FIN，所以那条"死连接"要等相机静默 8 秒
                #   才被清掉 —— 这段时间怎么重试都进不去。
                #   主动断一次 WiFi 会发 RST，相机立刻 close 掉它、回去 accept，
                #   实测断完重连 1 秒内就能建上。比等 8 秒便宜得多。
                set_top("重连中", SERVER_IP, 2, force=True)
                if _relink(_wlan):
                    s = _tcp_open(4)
            if s is None:
                _net("tcp give up")
                _log("connect failed")
                set_top("连接失败", "检查拍摄端", 3, force=True)
                flush_net()
                pump_offline(scanner, 4000)
                continue
            set_top("已连接", SERVER_IP, 1, force=True)
            _log("connected to", SERVER_IP, SERVER_PORT)

        try:
            run_stream(s, buf, mv, scanner)
        except Exception as e:
            ONLINE = False
            _log("stream error:", type(e).__name__, e)
            _net("stream lost %s %s" % (type(e).__name__, e))
            set_photo_count(0)
            set_top("断线", "重连中", 3, force=True)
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
        time.sleep_ms(500)
