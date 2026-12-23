# -*- coding: utf-8 -*-
"""拍照链路最小测试程序 —— 只做一件事：按 A 发拍照指令，收到照片铺满屏。

为什么要单独写这个：
    camapp.py 功能太多，之前修 D 键时刷回去的是旧版（8ms 发送超时的坑），
    一连上就 ack fail / send fail，照片根本来不及传就被自己掐断。
    这个程序把那套逻辑全绕开，只留最干净的收发动画，用来验证：
      拍照端到底能不能收到 F、能不能拍、能不能把照片发回来。

协议（跟 esp32cam_v18.py 对齐，已核对源码）：
    WiFi: 连热点 BaconESP32-CAM / 12345678
    TCP : 192.168.4.1:8888
    发包: F=拍照  K=保活(相机 8 秒收不到就踢人，必须每秒发)
    收包: 0x02 + 240*240*2 字节 = 一张照片(分块)
          0x03 + 11 字节 = 状态包

屏幕：ST7789 240x240，脚位见 pins.py。
日志：test.log（连接/发送/收图每一步都记，排查用）。
"""
import time
import socket
import network
import machine

import pins
import backlight
import fontpack
from st7789 import ST7789

# ---------------- 配置 ----------------
AP_SSID = "BaconESP32-CAM"
AP_PASS = "12345678"
SERVER_IP = "192.168.4.1"
SERVER_PORT = 8888

W, H = 240, 240
ROWS_PER_CHUNK = 16
CHUNK_BYTES = W * ROWS_PER_CHUNK * 2      # 7680，一块 16 行
STAT_PAYLOAD_N = 11                        # 旧板 v18 状态包

HDR_PHOTO = 0x02
HDR_STAT = 0x03

WHITE = 0xFFFF
BLACK = 0x0000
GREEN = 0x07E0
RED = 0xF800
CYAN = 0x07FF
DIM = 0x18E3

ACK_MS = 1000                    # 保活间隔，必须 < 相机 8000ms 超时
DATA_TIMEOUT = 5.0              # 收数据（含整张照片）超时
HDR_TIMEOUT = 0.05             # 扫包头短超时，超时就回头扫键

lcd = None
_log_f = None


def log(*a):
    """写 test.log，不 print（拔线时 print 会卡死，见 main.py 注释）。"""
    global _log_f
    try:
        if _log_f is None:
            _log_f = open("test.log", "a")
        _log_f.write("%7d " % time.ticks_ms())
        _log_f.write(" ".join(str(x) for x in a) + "\n")
        _log_f.flush()
    except Exception:
        pass


# ---------------- 文本 ----------------
def text_w(s, table="F16"):
    total = 0
    for ch in str(s):
        g = fontpack.glyph(table, ch)
        if g:
            total += g[0]
    return total


def draw_text(x, y, s, table="F16", color=WHITE, centered=False):
    if centered:
        x -= text_w(s, table) // 2
    cx = x
    for ch in str(s):
        g = fontpack.glyph(table, ch)
        if g:
            lcd.blit_glyph(cx, y, (g[0], g[1], g[2]), color, BLACK)
            cx += g[0]
    return cx - x


def show(msg, color=WHITE, y=108):
    """照片区中间写一行状态。"""
    lcd.fill_rect(0, 32, W, BOT_Y - 32, BLACK)
    draw_text(W // 2, y, msg, "F16", color, centered=True)


# ---------------- 读数据 ----------------
def read_exact(sock, buf, mv, n):
    got = 0
    while got < n:
        r = sock.readinto(mv[got:n])
        if not r:
            raise OSError("closed")
        got += r


def read_n(sock, n):
    b = b""
    while len(b) < n:
        r = sock.recv(n - len(b))
        if not r:
            raise OSError("closed")
        b += r
    return b


# ---------------- 按键 ----------------
KEY_A = machine.Pin(pins.KEY_CONFIRM, machine.Pin.IN, machine.Pin.PULL_UP)   # A=5


def a_pressed():
    """A 键按下（低电平）的下降沿，带简单去抖。"""
    if KEY_A.value() == 0:
        time.sleep_ms(30)
        if KEY_A.value() == 0:
            while KEY_A.value() == 0:      # 等松开，防连发
                time.sleep_ms(10)
            return True
    return False


BOT_Y = 208


def main():
    global lcd
    try:
        with open("test.log", "w") as f:
            f.write("=== photo_test boot ===\n")
    except Exception:
        pass
    log("boot")

    # 屏幕先亮
    lcd = ST7789()
    lcd.fill(BLACK)
    backlight.init(5)
    show("正在连接热点...", CYAN)

    # WiFi
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    wlan.connect(AP_SSID, AP_PASS)
    t0 = time.ticks_ms()
    while not wlan.isconnected():
        if time.ticks_diff(time.ticks_ms(), t0) > 10000:
            log("wifi TIMEOUT")
            show("连不上热点", RED)
            return
        time.sleep_ms(100)
    log("wifi ok", wlan.ifconfig()[0])
    show("连上了 正在连相机", CYAN)

    # TCP
    s = socket.socket()
    s.settimeout(3)
    try:
        s.connect((SERVER_IP, SERVER_PORT))
    except Exception as e:
        log("tcp FAIL", repr(e))
        show("相机连不上", RED)
        return
    log("tcp ok")
    show("已连接 按A拍照", GREEN, y=100)
    draw_text(W // 2, 132, "收到照片会显示在这里", "F16", DIM, centered=True)

    buf = bytearray(CHUNK_BYTES)
    mv = memoryview(buf)
    last_ack = 0
    shot = 0

    try:
        while True:
            # 保活：相机 8 秒收不到就踢，必须定期发 K
            now = time.ticks_ms()
            if time.ticks_diff(now, last_ack) >= ACK_MS:
                last_ack = now
                try:
                    s.settimeout(0.5)
                    s.send(b"K")
                except Exception as e:
                    log("ack FAIL", repr(e))
                    raise

            # 扫 A 键 → 发拍照
            if a_pressed():
                log("按A 发拍照 F")
                show("拍照中...", CYAN)
                try:
                    s.settimeout(0.5)
                    s.send(b"F")
                except Exception as e:
                    log("send F FAIL", repr(e))
                    raise
                draw_text(W // 2, 132, "已发指令 等照片", "F16", DIM, centered=True)

            # 扫包头
            s.settimeout(HDR_TIMEOUT)
            try:
                h = s.recv(1)
            except OSError:
                h = b""
            if not h:
                continue
            hdr = h[0]
            log("hdr", hex(hdr))

            if hdr == HDR_PHOTO:
                s.settimeout(DATA_TIMEOUT)
                log("收照片 开始")
                for row in range(0, H, ROWS_PER_CHUNK):
                    read_exact(s, buf, mv, CHUNK_BYTES)
                    lcd.window(0, row, W - 1, row + ROWS_PER_CHUNK - 1)
                    lcd.spi.write(buf)
                    lcd.cs.value(1)
                shot += 1
                log("收照片 OK 第", shot, "张")
                # 顶部记数，不盖照片主体
                lcd.fill_rect(0, 0, W, 24, BLACK)
                draw_text(W - 6, 4, "第%d张" % shot, "F12", GREEN, centered=False)
                # F12 右对齐要自己算，这里简单放左边
                draw_text(6, 4, "第%d张" % shot, "F12", GREEN)

            elif hdr == HDR_STAT:
                s.settimeout(DATA_TIMEOUT)
                p = read_n(s, STAT_PAYLOAD_N)
                # state=p[4]  mode=p[9]  level=p[10]
                log("状态 state=%d mode=%d lvl=%d" % (p[4], p[9], p[10]))
            else:
                log("未知包头", hex(hdr))
    except Exception as e:
        log("EXCEPTION", repr(e))
        show("断线", RED)
    finally:
        try:
            s.close()
        except Exception:
            pass
        log("end")
