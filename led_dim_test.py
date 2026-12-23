# ============================================================
#  补光灯亮度调节 —— 板载 WS2812 @ GPIO48
# ------------------------------------------------------------
#  只干一件事：按板上的 IO0 键，灯一档一档变亮 / 变暗。
#  不碰摄像头、不碰 WiFi —— 专门用来找出"拍出来不过曝"的那一档。
#
#  按键：板上 IO0 键（丝印 IO0，靠 USB 口那一侧）
#        ★ 上电瞬间别按住它，会进烧录模式（表现=灯不亮、串口没动静）
#
#  档位：8 档，从 8/255（几乎看不见）到 255/255（最亮）
#        默认停在第 5 档 = 96，跟现在拍照固件用的是同一个值
#
#  用法：插电 → 自检 + 扫一遍范围 → 每按一下走一档
#        每档亮 0.8 秒后自动灭（省电、少发热）
# ============================================================

import time
from machine import Pin

LED_PIN   = 48
LED_N     = 1
BTN_PIN   = 0
DEBOUNCE  = 40
HOLD_MS   = 800

LEVELS    = [8, 16, 32, 64, 96, 140, 192, 255]
START_IDX = 4          # = 96，跟旧固件一致


class Ws2812:
    """WS2812 单线驱动：优先 neopixel，没有就退回 machine.bitstream"""

    def __init__(self, pin_no, n=1):
        self.ok = False
        self.mode = "none"
        self.n = n
        self.pin = Pin(pin_no, Pin.OUT, value=0)
        try:
            import neopixel
            self.np = neopixel.NeoPixel(self.pin, n)
            self.mode = "neopixel"
            self.ok = True
            return
        except Exception as e:
            print("  neopixel 不可用: %s" % e)
        try:
            from machine import bitstream
            self.bs = bitstream
            self.mode = "bitstream"
            self.ok = True
        except Exception as e:
            print("  bitstream 也不可用: %s" % e)

    def set(self, r, g, b):
        if not self.ok:
            return
        r &= 0xFF
        g &= 0xFF
        b &= 0xFF
        if self.mode == "neopixel":
            for i in range(self.n):
                self.np[i] = (r, g, b)
            self.np.write()
            return
        bit = bytearray()
        for c in (g, r, b):
            for i in range(7, -1, -1):
                bit.append(1 if (c >> i) & 1 else 0)
        buf = bytes(bit) * self.n
        try:
            self.bs(self.pin, 0, (400, 850, 800, 450), buf)
        except TypeError:
            self.bs(self.pin, "800khz", buf)
        except Exception as e:
            print("WS2812 发送失败:", e)

    def white(self, lv):
        self.set(lv, lv, lv)

    def off(self):
        self.set(0, 0, 0)


def fmt(i):
    lv = LEVELS[i]
    return "[%d/%d] %3d/255  (%d%%)" % (i + 1, len(LEVELS), lv, round(lv * 100 / 255))


led = Ws2812(LED_PIN, LED_N)
btn = Pin(BTN_PIN, Pin.IN, Pin.PULL_UP)

print("")
print("======== 补光灯亮度调节 ========")
print("驱动通道 : %s" % led.mode)
print("按键 IO%d 原始读数: %d  (1=没按, 0=按着)" % (BTN_PIN, btn.value()))
if not led.ok:
    print("!! 灯驱动不可用 → 板载灯点不亮")

# ---- 自检：红绿蓝白，确认灯是好的 ----
for nm, rgb in (("红", (255, 0, 0)), ("绿", (0, 255, 0)),
                ("蓝", (0, 0, 255)), ("白", (255, 255, 255))):
    led.set(*rgb)
    time.sleep_ms(280)
led.off()
time.sleep_ms(200)

# ---- 从最暗到最亮扫一遍，先让人看清范围 ----
print("--- 范围预览：从最暗到最亮 ---")
for i in range(len(LEVELS)):
    led.white(LEVELS[i])
    time.sleep_ms(180)
led.off()
print("--- 预览结束 ---")

idx = START_IDX
lit_now = False
lit_until = 0
last_btn = 1
print("当前: %s   ← 按 IO0 键切档" % fmt(idx))
print("")

while True:
    v = btn.value()

    # 下降沿 + 去抖 + 等松手（不然按住会一路切到底）
    if last_btn == 1 and v == 0:
        time.sleep_ms(DEBOUNCE)
        if btn.value() == 0:
            idx = (idx + 1) % len(LEVELS)
            print("→ %s" % fmt(idx))
            led.white(LEVELS[idx])
            lit_now = True
            lit_until = time.ticks_add(time.ticks_ms(), HOLD_MS)
            while btn.value() == 0:
                time.sleep_ms(10)

    last_btn = btn.value()

    # 到点就灭
    if lit_now and time.ticks_diff(time.ticks_ms(), lit_until) >= 0:
        led.off()
        lit_now = False

    time.sleep_ms(10)
