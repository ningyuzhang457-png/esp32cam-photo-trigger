# ============================================================
#  ESP32-C6-LCD-1.3 接收端 v5 —— 显示 + 4 按钮控制
#
#  v5 相对 v4 只改显示，配合 S3 的 v7 测试模式：
#    S3 状态包 thr==0 表示它跑在 TEST_MODE="NO_LDR"（跳过光敏）。
#    此时 L 恒为 0 没有意义 → 第一行改显示 "TEST: xxx" 前缀，
#    第二行把 L 换成实时震动强度 v（"MPU=OK v=1234"），方便现场调
#    VIB_THR：晃动时 v 应明显冲高，停住后掉到几百以下。
#    thr!=0（正常模式）显示逻辑与 v4 完全一致。
#  基于 esp32c6_cam_viewer.py 改造，新增四件事：
#    1) 4 个按键（板载 BOOT + 外接 3 个），按下即通过同一条 TCP 回传指令
#    2) 带包头协议：0x01 视频帧 / 0x02 拍照帧 / 0x03 状态包
#    3) 收到 0x02 后"读但不画"实现画面冻结（关键：不能不读，否则 TCP 缓冲
#       塞满会把 S3 的 sendall 堵死，整条链路卡住）
#    4) 【v3】每 ACK_MS 回一个 'K' 存活字节，配合 S3 的静默超时，
#       修 S3 卡死在半开连接上的 bug
#    5) 【v4】把连接过程"上屏"——见下
#
#  v4 相对 v3 只改一件事：连接阶段的可视化。
#    旧(v3)：连 WiFi / WiFi 成功失败 / TCP 连接，全都只有串口 print，
#            屏幕一行都不画。开机到第一个状态包之间是纯黑，于是
#            "正在连""WiFi 连不上""TCP 连不上""连上但没数据"四种
#            完全不同的故障，在屏上长得一模一样 —— 而 S3 上面包板后
#            串口就没了，这块屏是唯一的眼睛。
#    新(v4)：连接全程往底部状态条画字，时间线：
#            C6 boot → WiFi 1/5 → WiFi OK → TCP 8888 ... → TCP OK
#            → 收到状态包后被 "S3: xxx" 覆盖（v3 原逻辑不变）
#            失败时分别停在 WiFi fail st=xxx / WiFi FAIL x5 / TCP FAIL，
#            一眼就能定位卡在哪一环。
#
#  引脚（LCD）：SCLK=7 MOSI=6 CS=14 DC=15 RST=21 BL=22
#  按键：GPIO9(板载BOOT)=直接拍照 / GPIO0=亮光+拍照 / GPIO1=定义亮 / GPIO2=定义暗
#        —— 没接的键会自动跳过，只接 BOOT 也能跑
#  配套发射端：s3cam_streamer_v6.py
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

BUTTONS = [("P", 9)]          # 板载 BOOT —— 直接拍照（不点灯）
if ENABLE_EXT_BUTTONS:
    BUTTONS += [("F", 0),     # 外接 —— 亮光 + 拍照
                ("L", 1),     # 外接 —— 定义「亮」基准
                ("D", 2)]     # 外接 —— 定义「暗」基准

HDR_VIDEO = 0x01
HDR_PHOTO = 0x02
HDR_STAT  = 0x03

# 与 S3 端 STATE_NAME 一一对应（状态包里 state 字段是它的下标）
STATE_NAME = ("IDLE", "DARK", "ARMED", "BURST", "SEND", "LOCKED")
ST_BURST = 3
SHOTS = 3

FREEZE_MS = 5000        # 收到拍照帧后，画面冻结显示多久

# 存活应答节拍：C6 每隔 ACK_MS 往 S3 回一个字节 'K'（无意义，只为报活）。
# 为什么必须发：S3 用 TCP 长连接推状态。如果 C6 重启/掉线，S3 那边的
# socket 会变成"半开"（对端没了但不发 FIN），S3 往这个死连接发 10 字节
# 小包永远不会报错 → S3 察觉不到 → 卡在死连接上再也不 accept 新连接。
# 有了这个应答，S3 就能按"多久没收到对端任何字节"来判死。
ACK_MS = 1000

W, H = 240, 240
ROWS_PER_CHUNK = 16
CHUNK_BYTES    = W * ROWS_PER_CHUNK * 2     # 7680
FRAME_BYTES    = W * H * 2                  # 115200
STATUS_H       = 24
# --------------------------------------------

pending = []            # 中断里只做入队，主循环里消费（irq 里不能做耗时操作）


def _mk_handler(code):
    def h(pin):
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
        sock.send(code.encode())
        print(">> 发出指令:", code)


def run_stream(s, lcd, buf, mv):
    frames = 0
    freeze_until = 0
    adc = 0
    thr = 0
    mpu_ok = 0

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
                freeze_until = time.ticks_add(time.ticks_ms(), FREEZE_MS)
                draw_badge(lcd, "PHOTO")
                if thr == 0:
                    draw_status(lcd, "PHOTO  freeze %ds" % (FREEZE_MS // 1000),
                                "MPU=%s v=%d" % ("OK" if mpu_ok else "NO", vib))
                else:
                    draw_status(lcd, "PHOTO  freeze %ds" % (FREEZE_MS // 1000),
                                "L=%d  MPU=%s" % (adc, "OK" if mpu_ok else "NO"))
                print(">> 收到拍照帧，冻结 %d ms（第 %d 帧）" % (FREEZE_MS, frames))

        elif hdr == HDR_STAT:
            p = read_n(s, 9)
            adc    = (p[0] << 8) | p[1]
            thr    = (p[2] << 8) | p[3]
            state  = p[4]
            mpu_ok = p[5]
            vib    = (p[6] << 8) | p[7]
            prog   = p[8]
            sname = STATE_NAME[state] if state < len(STATE_NAME) else "S%d" % state
            if state == ST_BURST and prog:
                sname = "BURST %d/%d" % (prog, SHOTS)
            print("status: %s | LDR=%d THR=%d | MPU=%s vib=%d"
                  % (sname, adc, thr, "OK" if mpu_ok else "NO", vib))
            # 冻结期内不覆盖画面（免得把 PHOTO 角标盖掉）
            if time.ticks_diff(time.ticks_ms(), freeze_until) >= 0:
                # thr == 0 是 S3 的测试模式标记（TEST_MODE="NO_LDR"）：
                # 这时不看光敏，L 恒为 0 没意义 → 第一行加 TEST: 前缀，
                # 第二行把 L 换成实时震动强度 v，方便现场调 VIB_THR：
                # 晃动时 v 应该明显冲高，停住后掉到几百以下。
                if thr == 0:
                    draw_status(lcd, "TEST: %s" % sname,
                                "MPU=%s v=%d" % ("OK" if mpu_ok else "NO", vib))
                else:
                    draw_status(lcd, "S3: %s" % sname,
                                "L=%d  MPU=%s" % (adc, "OK" if mpu_ok else "NO"))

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
            draw_status(lcd, "S3 lost", "%s, reconnect" % type(e).__name__)
            try:
                s.close()
            except Exception:
                pass
            time.sleep_ms(500)


main()
