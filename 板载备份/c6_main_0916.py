# ============================================================
#  ESP32-C6-LCD-1.3 接收端 —— 实时画面显示
#  流程：连上 S3-CAM 的热点 → TCP 接收 240x240 RGB565 原始帧
#        → 分条带流式写入 ST7789（不做整帧缓冲，省内存）
#
#  配套发射端：s3cam_streamer.py
#  引脚：SCLK=7 MOSI=6 CS=14 DC=15 RST=21 BL=22
# ============================================================

import network, socket, time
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

W, H = 240, 240
ROWS_PER_CHUNK = 16                       # 每批刷 16 行
CHUNK_BYTES = W * ROWS_PER_CHUNK * 2      # 7680 字节
FRAME_BYTES = W * H * 2                   # 115200 字节
# --------------------------------------------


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
        self._cmd(0x3A, [0x55])                  # COLMOD: 16bit RGB565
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


def _try_connect(w, with_pass, timeout_ms=12000):
    """单次连接尝试；with_pass=False 表示按开放网络连（不带密码）"""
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


def connect_wifi():
    w = network.WLAN(network.STA_IF)
    for attempt in range(5):
        # 每轮先彻底复位 STA，否则上一次失败的状态会残留，
        # 表现就是 scan() 返回 0、connect() 报 Wifi Internal State Error
        try:
            w.active(False)
        except Exception:
            pass
        time.sleep_ms(800)
        w.active(True)
        time.sleep_ms(800)

        print("第 %d 次连接 %s ..." % (attempt + 1, AP_SSID))
        ok = _try_connect(w, with_pass=True)
        if not ok:
            st = w.status()
            print("  失败 status=%s" % st)
            # 210 = NO_AP_FOUND_W_COMPATIBLE_SECURITY → 对方可能是开放热点
            if st == 210 or st == 201:
                print("  改用开放网络方式重试...")
                ok = _try_connect(w, with_pass=False)
                if not ok:
                    print("  开放方式也失败 status=%s" % w.status())
        if ok:
            print("wifi ok:", w.ifconfig())
            return w
        time.sleep_ms(500)
    return None


def read_exact(sock, buf, mv, n):
    got = 0
    while got < n:
        r = sock.readinto(mv[got:n])
        if not r:
            raise OSError("connection closed")
        got += r
    return got


def banner(lcd, msg):
    lcd.fill(0x0000)
    lcd.set_window(0, 0, W - 1, H - 1)
    # 用 8x8 点阵写居中文字（framebuf 临时画布）
    import framebuf
    tmp = bytearray(len(msg) * 8 * 2)
    fb = framebuf.FrameBuffer(tmp, len(msg) * 8, 8, framebuf.RGB565)
    fb.fill(0)
    fb.text(msg, 0, 0, 0xFFFF)
    x0 = (W - len(msg) * 8) // 2
    self_row = fb
    win = self_row
    # 逐行写入：把 8 行小图刷到屏幕中间高度
    y0 = H // 2 - 4
    for yy in range(8):
        lcd.set_window(x0, y0 + yy, x0 + len(msg) * 8 - 1, y0 + yy)
        lcd.spi.write(win[yy * len(msg) * 8 * 2:(yy + 1) * len(msg) * 8 * 2])
    lcd.end_window()


def main():
    try:
        spi = SPI(1, baudrate=40_000_000, sck=Pin(PIN_SCK), mosi=Pin(PIN_MOSI))
    except Exception:
        spi = SPI(-1, baudrate=20_000_000, sck=Pin(PIN_SCK), mosi=Pin(PIN_MOSI))

    lcd = ST7789(spi)
    lcd.fill(0x0000)
    print("LCD ready")

    buf = bytearray(CHUNK_BYTES)
    mv = memoryview(buf)

    while True:
        wlan = connect_wifi()
        if wlan is None:
            print("retry wifi in 3s")
            time.sleep(3)
            continue

        try:
            s = socket.socket()
            s.connect((SERVER_IP, SERVER_PORT))
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            print("connected to", SERVER_IP, SERVER_PORT)
        except Exception as e:
            print("connect failed:", e)
            time.sleep(2)
            continue

        frames = 0
        try:
            while True:
                t0 = time.ticks_ms()
                for row in range(0, H, ROWS_PER_CHUNK):
                    read_exact(s, buf, mv, CHUNK_BYTES)
                    lcd.set_window(0, row, W - 1, row + ROWS_PER_CHUNK - 1)
                    lcd.spi.write(buf)
                    lcd.end_window()
                frames += 1
                print("frame", frames, "in", time.ticks_diff(time.ticks_ms(), t0), "ms")
        except Exception as e:
            print("stream error:", type(e).__name__, e)
            try:
                s.close()
            except Exception:
                pass
            time.sleep_ms(500)


main()
