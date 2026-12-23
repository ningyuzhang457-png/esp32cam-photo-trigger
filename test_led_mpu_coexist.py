# -*- coding: utf-8 -*-
"""
test_led_mpu_coexist.py —— GPIO48 共存验证：WS2812 补光灯 vs MPU SCL
项目：《04 摄像头触发拍照 / 色盅自动拍照》

背景：板载 WS2812 焊死在 GPIO48；MPU 的 SCL 现在也接在 GPIO48。
      v9 砍 MPU 时要求拔掉 47/48 的线，就是怕冲突。
      现在要自动拍照 = MPU 和灯都得用 → 先实测能不能共存。

判定：
  1) MPU 读数全程稳定合理（合矢量 ≈16384 附近） → I2C 没被灯干扰
  2) 灯该亮的时候亮（盯着手看）                  → 灯没被 I2C 拽坏
  两样都好 = 可以合固件。哪个坏了走 B 方案（补光改 GPIO14 外接灯）。
"""

from machine import Pin, SoftI2C
import time, math

i2c = SoftI2C(scl=Pin(48), sda=Pin(47), freq=100000)

def mag():
    d = i2c.readfrom_mem(0x68, 0x3B, 6)
    vals = []
    for i in (0, 2, 4):
        v = (d[i] << 8) | d[i + 1]
        if v > 32767:
            v -= 65536
        vals.append(v)
    return int(math.sqrt(vals[0]**2 + vals[1]**2 + vals[2]**2)), vals

print("== 0) 基线：灯不动，MPU 读数 ==")
m, a = mag()
print("   |a|=%d  accel=%s" % (m, a))

print("== 1) 建 neopixel（GPIO48），MPU 还能读吗 ==")
import neopixel
np = neopixel.NeoPixel(Pin(48, Pin.OUT, value=0), 1)
time.sleep_ms(50)
try:
    m, a = mag()
    print("   OK  |a|=%d" % m)
except Exception as e:
    print("   !! neopixel 初始化后 I2C 挂了: %s" % e)

print("== 2) 灯亮(白96)，MPU 读数 ==")
np[0] = (96, 96, 96); np.write()
time.sleep_ms(300)
try:
    m, a = mag()
    print("   OK  |a|=%d  （盯着灯看：现在应该是白的）" % m)
except Exception as e:
    print("   !! 灯亮着时 I2C 挂了: %s" % e)

print("== 3) 灯灭，MPU 读数 ==")
np[0] = (0, 0, 0); np.write()
time.sleep_ms(200)
try:
    m, a = mag()
    print("   OK  |a|=%d" % m)
except Exception as e:
    print("   !! 灯灭后 I2C 挂了: %s" % e)

print("== 4) 快闪 20 次（模拟连拍），每闪一次读一次 MPU ==")
bad = 0
for i in range(20):
    np[0] = (96, 96, 96); np.write()
    time.sleep_ms(30)
    np[0] = (0, 0, 0); np.write()
    time.sleep_ms(30)
    try:
        m, a = mag()
        if not (500 <= m <= 40000):
            bad += 1
    except Exception as e:
        bad += 1
        print("   第 %d 次读 MPU 失败: %s" % (i + 1, e))
print("   20 次闪+读，异常 %d 次" % bad)

print("== 5) 结束前最后确认 ==")
np[0] = (0, 0, 0); np.write()
time.sleep_ms(100)
m, a = mag()
print("   |a|=%d  accel=%s" % (m, a))

print("")
print("结论:")
if bad == 0:
    print("  I2C 全程稳定 + 灯正常闪 → 共存可行，可以合固件")
    print("  （若刚才第 2 步你肉眼没看到灯亮，说明灯被 I2C 拽坏了 → 也算失败，走 B 方案）")
else:
    print("  I2C 被灯干扰 %d 次 → 共存失败，走 B 方案：补光改 GPIO14 外接 LED" % bad)
