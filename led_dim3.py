# ============================================================
#  补光灯亮度调节 · 三档版 —— 板载 WS2812 @ GPIO48
# ------------------------------------------------------------
#  张大师 2026-11-04 定：只要三档，档与档之间差得明显。
#
#  为什么是 32 / 110 / 220 这三个数：
#    人眼对亮度不是线性的，是近似对数。直接把 255 三等分成
#    85 / 170 / 255，看起来会像"两档差不多、第三档很亮"。
#    按感知均匀分，落在 32 / 110 / 220 附近，肉眼几乎是三等分。
#
#  按键：板上 IO0 键（靠 USB 口那一侧）
#        ★ 上电瞬间别按住它，会进烧录模式（灯不亮、串口没动静）
#
#  用法：插电 → 红绿蓝白自检 → 弱/中/强 依次亮一遍 → 按 IO0 循环切档
# ============================================================

import time
from machine import Pin

LED_PIN   = 48
LED_N     = 1
BTN_PIN   = 0
DEBOUNCE  = 40
HOLD_MS   = 1200        # 每档亮这么久，够看清差别

LEVELS    = [32, 110, 220]
NAMES     = ["弱", "中", "强"]
START_IDX = 1           # 从"中"开始，接近原来用的 96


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
    return "第%d档 %s  %3d/255  (%d%%)" % (i + 1, NAMES[i], lv, round(lv * 100 / 255))


led = Ws2812(LED_PIN, LED_N)
btn = Pin(BTN_PIN, Pin.IN, Pin.PULL_UP)

print("")
print("==== 补光灯亮度 · 三档版 ====")
print("驱动通道 : %s" % led.mode)
print("按键 IO%d 读数: %d  (1=没按, 0=按着)" % (BTN_PIN, btn.value()))
if not led.ok:
    print("!! 灯驱动不可用 → 板载灯点不亮")

# ---- 自检：红绿蓝白 ----
for nm, rgb in (("红", (255, 0, 0)), ("绿", (0, 255, 0)),
                ("蓝", (0, 0, 255)), ("白", (255, 255, 255))):
    led.set(*rgb)
    time.sleep_ms(260)
led.off()
time.sleep_ms(200)

# ---- 三档依次亮一遍，直接对比 ----
print("--- 三档预览：弱 → 中 → 强 ---")
for i in range(len(LEVELS)):
    led.white(LEVELS[i])
    print("   %s" % fmt(i))
    time.sleep_ms(800)
led.off()
print("--- 预览结束 ---")

idx = START_IDX
lit_now = False
lit_until = 0
last_btn = 1
print("当前: %s   ← 按 IO0 循环切档" % fmt(idx))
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
