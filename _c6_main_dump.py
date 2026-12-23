# ============================================================
#  ESP32-C6-LCD-1.3 接收端 v8 —— 配合 S3「自动触发版」(v12)
#
#  v8 相对 v7 只动状态条，通信协议一字未改：
#
#    ① v7 是"手动版"显示，收到任何状态包都写死 "S3: MANUAL"。
#       可 S3 现在跑的是自动版（v11/v12），有完整六态状态机，
#       屏上还挂着 MANUAL 就等于看不见流程 —— 扣盅到底进没进 DARK、
#       有没有在 BURST、拍完有没有进 LOCKED，全瞎。
#       v8 真正解析状态包的 state 字段：
#           第一行 = 状态名 + 光敏（LIGHT / DARK）
#           第二行 = 震动强度 + MPU 是否在线 + 已拍张数
#
#    ② 状态包字段（S3 侧 emit_status，共 9 字节）：
#           p[0..1] 光敏 0=亮 / 65535=暗
#           p[2..3] 阈值（占位）
#           p[4]    状态 0=IDLE 1=DARK 2=ARMED 3=BURST 4=SEND 5=LOCKED
#           p[5]    MPU 是否可用
#           p[6..7] 震动强度
#           p[8]    已拍张数
#
#  按键沿用 v7：板载 BOOT(GPIO9) = 'F' = 亮光 + 拍照，带 400ms 去抖。
#  注意：framebuf 的 text() 只认 ASCII，状态条不能写中文，写了是乱码。
#  配套发射端：s3cam_streamer_v12.py
# ============================================================
#  v6 相对 v5 改两件事：
#    ① 板载 BOOT 键的指令由 'P' 改为 'F' —— 按下 = 亮光 + 拍照。
#    ② 按键加去抖 BTN_DEBOUNCE_MS = 400。
#       旧版 IRQ 纯下降沿触发、完全没去抖：机械按键一次按下会抖出
#       好几个下降沿，等于一次按下发好几条指令，S3 就跟着拍好几张。
#  v5 相对 v4 只改显示，配合当时 S3 的 v7 测试模式。
#  v4 相对 v3 只改一件事：把连接过程"上屏"（boot→WiFi→TCP 全画字），
#    因为面包板上串口没了，这块屏是唯一的眼睛。
#  v3 起：每 ACK_MS 回一个 'K' 存活字节，配合 S3 的静默超时，
#    修 S3 卡死在半开连接上的 bug。
#
#  引脚（LCD）：SCLK=7 MOSI=6 CS=14 DC=15 RST=21 BL=22
#  按键：GPIO9(板载 BOOT)=亮光+拍照
# ============================================================

import network, socket, time, framebuf
from machine import Pin, SPI, freq

freq(160_000_000)

# ------------------ 配置区 ------------------
AP_SSID     = "BaconESP32-CAM"
AP_PASS     = "12345678"
SERVER_IP   = "192.168.4.1"
SERVER_PORT = 8888

PIN_SCK  = 7
PIN_MOSI = 6
PIN_CS   = 14
PIN_DC   = 15
PIN_RST  = 21
PIN_BL   = 22

# 按键 → 发送给 S3 的指令字符。GPIO 若不可用会打印警告并跳过，不影响其它键
# ⚠ 外接 3 键（GPIO0/1/2）还没接线时是悬空的，可能被干扰误触发 → 先关掉
ENABLE_EXT_BUTTONS = False

# 按键去抖：同一个键 400ms 内只认第一次触发。
# 为什么必须有：机械按键按下瞬间触点会弹跳，产生一串下降沿。IRQ 不去抖
# 就会把一次按下当成好几次 → 连发多条指令 → S3 连拍好几张。实测过这个坑。
BTN_DEBOUNCE_MS = 400

BUTTONS = [("F", 9)]          # 板载 BOOT —— 亮光 + 拍照
if ENABLE_EXT_BUTTONS:
    BUTTONS += [("P", 0),     # 外接 —— 直接拍照（不点灯）
                ("L", 1),     # 外接 —— 定义「亮」基准（手动版用不到）
                ("D", 2)]     # 外接 —— 定义「暗」基准（手动版用不到）

HDR_VIDEO = 0x01
HDR_PHOTO = 0x02
HDR_STAT  = 0x03

# 状态名（必须 ASCII，framebuf 不认中文）
STAT_NAMES = {0: "IDLE", 1: "DARK", 2: "ARMED", 3: "BURST", 4: "SEND", 5: "LOCKED"}

FREEZE_MS = 5000        # 收到拍照帧后，画面冻结显示多久

# 存活应答节拍：C6 每隔 ACK_MS 往 S3 回一个字节 'K'（无意义，只为报活）。
# 为什么必须发：S3 用 TCP 长连接推状态。如果 C6 重启/掉线，S3 那边的
# socket 会变成"半开"（对端没了但不发 FIN），S3 往这个死连接发 10 字节
# 小包永远不会报错 → S3 察觉不到 → 卡在死连接上再也不 accept 新连接。
ACK_MS = 1000

# ============ 接收 socket 超时（2026-09-16 21:45 加） ============
# 为什么必须有：S3 那边一旦在发图途中断掉（比如 sendall 超时被打断），
# C6 会**永远卡在 read_exact 里**等那半张图 —— 主循环进不去，状态条也不再
# 更新，屏上就永远定格在"从上往下刷到一半"的残图上，看起来像死机，
# 而且会让人误判成"照片收不全"（其实是上一张没画完的尸体）。
# 加超时后，卡住 N 秒就抛出去走重连分支，自己恢复。
#
# ★ v8 把 5.0 放到 12.0。理由：实测一张图 115200 字节，正常 400ms 传完，
#   但遇上 WiFi 重传尖峰能拖到 5800ms。原来的 5 秒比这个峰值还短 ——
#   S3 明明还在发，C6 先判超时断开，于是"照片收到了但又断了"。
#   放宽到 12 秒（比 S3 侧 SEND_TIMEOUT_S=10 更宽），先等 S3 自己超时。
#   配套改了 connect_wifi 里的 pm=0（关省电），两头一起治。
#   真正的死连接照样能跳出来：C6 每 1 秒发 'K'，S3 静默 8 秒就断，
#   12 秒封顶也不会永远卡住。
SOCK_TIMEOUT_S = 12.0

W, H = 240, 240
ROWS_PER_CHUNK = 16
CHUNK_BYTES    = W * ROWS_PER_CHUNK * 2     # 7680
FRAME_BYTES    = W * H * 2                  # 115200
STATUS_H       = 24
# --------------------------------------------

pending = []            # 中断里只做入队，主循环里消费（irq 里不能做耗时操作）

_btn_last = {}          # code -> 上次触发时刻(ms)，用于去抖


def _mk_handler(code):
    def h(pin):
        now = time.ticks_ms()
        if time.ticks_diff(now, _btn_last.get(code, -99999)) < BTN_DEBOUNCE_MS:
            return                      # 抖动/连按，忽略
        _btn_last[code] = now
        pending.append(code)
    return h


def init_buttons():
    ok = []
    for code, gp in BUTTONS:
        try:
            p = Pin(gp, Pin.IN, Pin.PULL_UP)
            p.irq(trigger=Pin.IRQ_FALLING, handler=_mk_handler(code))
            ok.append((code, gp))
        except Exception as e:
            print("按键 GPIO%d 初始化失败(可忽略): %s" % (gp, e))
    print("可用按键(code, gpio):", ok)
    return ok


class ST7789:
    def __init__(self, spi):
        self.spi = spi
        self.cs  = Pin(PIN_CS,  Pin.OUT, value=1)
        self.dc  = Pin(PIN_DC,  Pin.OUT, value=0)
        self.rst = Pin(PIN_RST, Pin.OUT, value=1)
        self.bl  = Pin(PIN_BL,  Pin.OUT, value=1)
        self._init()

    def _cmd(self, cmd, data=None):
        self.cs(0)
        self.dc(0)
        self.spi.write(bytes([cmd]))
        if data:
            self.dc(1)
            self.spi.write(bytes(data))
        self.cs(1)

    def _init(self):
        self.rst(1); time.sleep_ms(10)
        self.rst(0); time.sleep_ms(20)
        self.rst(1); time.sleep_ms(150)
        self._cmd(0x01); time.sleep_ms(150)      # SWRESET
        self._cmd(0x11); time.sleep_ms(120)      # SLPOUT
        self._cmd(0x3A, [0x55])                  # COLMOD: RGB565
        self._cmd(0x36, [0x00])                  # MADCTL
        self._cmd(0x21)                          # INVON
        self._cmd(0x13); time.sleep_ms(10)       # NORON
        self._cmd(0x29); time.sleep_ms(20)       # DISPON

    def set_window(self, x0, y0, x1, y1):
        self.cs(0)
        self.dc(0); self.spi.write(b"\x2A")
        self.dc(1); self.spi.write(bytes([x0 >> 8, x0 & 0xFF, x1 >> 8, x1 & 0xFF]))
        self.dc(0); self.spi.write(b"\x2B")
        self.dc(1); self.spi.write(bytes([y0 >> 8, y0 & 0xFF, y1 >> 8, y1 & 0xFF]))
        self.dc(0); self.spi.write(b"\x2C")
        self.dc(1)

    def end_window(self):
        self.cs(1)

    def fill(self, color):
        self.set_window(0, 0, W - 1, H - 1)
        row = bytes([color >> 8, color & 0xFF]) * W
        for _ in range(H):
            self.spi.write(row)
        self.end_window()


# 底部状态条：24 行，黑白文字（避免 RGB565 字节序问题，只画黑底白字）
_status_buf = bytearray(W * STATUS_H * 2)
_status_fb  = framebuf.FrameBuffer(_status_buf, W, STATUS_H, framebuf.RGB565)


def draw_status(lcd, line1, line2=""):
    _status_fb.fill(0x0000)
    _status_fb.text(line1, 2, 3, 0xFFFF)
    if line2:
        _status_fb.text(line2, 2, 14, 0xFFFF)
    lcd.set_window(0, H - STATUS_H, W - 1, H - 1)
    lcd.spi.write(_status_buf)
    lcd.end_window()


def draw_badge(lcd, txt, x=4, y=4):
    # 左上角小角标，用来标出这是一张按钮触发的照片
    w = len(txt) * 8
    tmp = bytearray(w * 12 * 2)
    f = framebuf.FrameBuffer(tmp, w, 12, framebuf.RGB565)
    f.fill(0x0000)
    f.text(txt, 0, 2, 0xFFFF)
    lcd.set_window(x, y, x + w - 1, y + 11)
    lcd.spi.write(tmp)
    lcd.end_window()


def _try_connect(w, with_pass, timeout_ms=12000):
    t = time.ticks_ms()
    try:
        if with_pass:
            w.connect(AP_SSID, AP_PASS)
        else:
            w.connect(AP_SSID)
    except OSError as e:
        print("  connect 抛错:", e)
    while not w.isconnected():
        if time.ticks_diff(time.ticks_ms(), t) > timeout_ms:
            return False
        time.sleep_ms(200)
    return True


def connect_wifi(lcd=None):
    w = network.WLAN(network.STA_IF)
    for attempt in range(5):
        try:
            w.active(False)
        except Exception:
            pass
        time.sleep_ms(800)
        w.active(True)
        time.sleep_ms(800)

        if lcd:
            draw_status(lcd, "WiFi %d/5 ..." % (attempt + 1), AP_SSID)
        print("第 %d 次连接 %s ..." % (attempt + 1, AP_SSID))
        ok = _try_connect(w, with_pass=True)
        if not ok:
            st = w.status()
            print("  失败 status=%s" % st)
            if lcd:
                draw_status(lcd, "WiFi fail st=%s" % st, "retry open mode")
            if st == 210 or st == 201:
                print("  改用开放网络方式重试...")
                ok = _try_connect(w, with_pass=False)
                if not ok:
                    print("  开放方式也失败 status=%s" % w.status())
        if ok:
            print("wifi ok:", w.ifconfig())
            # ★ v8 关键修复：关掉 WiFi 省电（modem sleep）。
            #   省电模式下 STA 会周期性关射频，收包延迟出现 100~300ms 甚至
            #   秒级的尖峰，还会触发重传。S3 一张图 115200 字节，一旦碰上
            #   尖峰就卡住，超过 socket 超时直接断链。实测症状正是
            #   "有时 400ms 传完、有时 5800ms 传到一半断掉"。
            try:
                w.config(pm=0)
                print("  WiFi 省电已关闭 (pm=0)")
            except Exception as e:
                print("  关闭省电失败（可忽略）: %s" % e)
            if lcd:
                draw_status(lcd, "WiFi OK", "IP " + w.ifconfig()[0])
            return w
        time.sleep_ms(500)
    if lcd:
        draw_status(lcd, "WiFi FAIL x5", "S3 powered? AP on?")
    return None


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


_last_ack = 0

def pump_buttons(sock):
    """把中断入队的按键转成 TCP 指令发出去；顺带按节拍回一个存活字节"""
    global _last_ack
    now = time.ticks_ms()
    if time.ticks_diff(now, _last_ack) >= ACK_MS:
        _last_ack = now
        try:
            sock.send(b"K")
        except Exception as e:
            print("!! 存活应答发送失败: %s" % e)
    while pending:
        code = pending.pop(0)
        try:
            sock.send(code.encode())
            print(">> 发出指令:", code)
        except Exception as e:
            print("!! 指令发送失败（连接可能已断，剩下的等重连后再发）:", e)
            break


def run_stream(s, lcd, buf, mv):
    """接收循环：读包头 → 视频帧 / 拍照帧 / 状态包

    注意：framebuf.text() 只认 ASCII，状态条一律写英文。
    """
    frames = 0
    freeze_until = 0
    local_shots = 0      # 本机自己数的「已收到几张照片」

    while True:
        # ---- 0) 先处理按键（不阻塞，没按就直接过）----
        pump_buttons(s)

        # ---- 1) 读包头 ----
        hdr = read_n(s, 1)[0]

        if hdr in (HDR_VIDEO, HDR_PHOTO):
            now = time.ticks_ms()
            # 冻结期内收到普通视频帧：照读不误（否则堵住 S3），但不上屏
            show = (hdr == HDR_PHOTO) or (time.ticks_diff(now, freeze_until) >= 0)

            for row in range(0, H, ROWS_PER_CHUNK):
                read_exact(s, buf, mv, CHUNK_BYTES)
                if show:
                    lcd.set_window(0, row, W - 1, row + ROWS_PER_CHUNK - 1)
                    lcd.spi.write(buf)
                    lcd.end_window()

            frames += 1

            if hdr == HDR_PHOTO:
                local_shots += 1
                freeze_until = time.ticks_add(time.ticks_ms(), FREEZE_MS)
                draw_badge(lcd, "PHOTO")
                draw_status(lcd, "PHOTO #%d" % local_shots,
                            "freeze %ds" % (FREEZE_MS // 1000))
                print(">> 收到拍照帧（第 %d 帧 / 第 %d 张照片）" % (frames, local_shots))

        elif hdr == HDR_STAT:
            p = read_n(s, 9)
            ldr_v = (p[0] << 8) | p[1]      # 0=亮 / 65535=暗
            state = p[4]
            mpuok = p[5]
            vib   = (p[6] << 8) | p[7]
            prog  = p[8]                    # S3 报的「已拍张数」
            name  = STAT_NAMES.get(state, "S%d" % state)
            light = "DARK" if ldr_v > 32767 else "LIGHT"
            print("status: %s %s mpu=%d vib=%d shots=%d"
                  % (name, light, mpuok, vib, prog))
            # 冻结期内不覆盖画面（免得把 PHOTO 角标盖掉）
            if time.ticks_diff(time.ticks_ms(), freeze_until) >= 0:
                draw_status(lcd, "%s  %s" % (name, light),
                            "V%d M%d  #%d" % (vib, mpuok, prog))

        else:
            print("!! 未知包头 0x%02X，尝试重新同步" % hdr)


def main():
    try:
        spi = SPI(1, baudrate=40_000_000, sck=Pin(PIN_SCK), mosi=Pin(PIN_MOSI))
    except Exception:
        spi = SPI(-1, baudrate=20_000_000, sck=Pin(PIN_SCK), mosi=Pin(PIN_MOSI))

    lcd = ST7789(spi)
    lcd.fill(0x0000)
    draw_status(lcd, "C6 boot", "LCD ok")
    print("LCD ready")

    init_buttons()

    buf = bytearray(CHUNK_BYTES)
    mv = memoryview(buf)

    while True:
        wlan = connect_wifi(lcd)
        if wlan is None:
            print("retry wifi in 3s")
            time.sleep(3)
            continue

        try:
            draw_status(lcd, "TCP 8888 ...", SERVER_IP)
            s = socket.socket()
            s.connect((SERVER_IP, SERVER_PORT))
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.settimeout(SOCK_TIMEOUT_S)      # 卡住能自己跳出来重连
            draw_status(lcd, "TCP OK", "wait S3 data ...")
            print("connected to", SERVER_IP, SERVER_PORT)
        except Exception as e:
            print("connect failed:", e)
            draw_status(lcd, "TCP FAIL", type(e).__name__)
            time.sleep(2)
            continue

        try:
            run_stream(s, lcd, buf, mv)
        except Exception as e:
            print("stream error:", type(e).__name__, e)
            # 关键：把半张残图清掉。否则重连之后（PREVIEW_MODE=OFF 不推流）
            # 这张残图会一直挂在屏上，让人误以为"照片收不全 / 卡死了"。
            lcd.fill(0x0000)
            draw_status(lcd, "S3 lost", "%s, reconnect" % type(e).__name__)
            try:
                s.close()
            except Exception:
                pass
            time.sleep_ms(500)


main()
