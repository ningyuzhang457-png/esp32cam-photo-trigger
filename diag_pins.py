# diag_pins.py — ESP32-S3-CAM 16针小板 GPIO 电气诊断
# 目的：找出哪根脚上挂着 I2C 上拉（= MPU 模块的 SDA/SCL），并发现短路/未供电
# 判读：
#   浮空=1 且 下拉后仍=1  → 外部强上拉(4.7k) = I2C 总线脚
#   浮空=1 且 下拉后=0    → 弱上拉/浮空
#   浮空=0 且 上拉后=0    → 对 GND 短路（接错线）
#   光敏 IO1：暗环境读 0，亮读 1

from machine import Pin, SoftI2C
import time

CANDS = [1, 14, 41, 42, 47, 48]

def lvl(p, mode):
    try:
        return Pin(p, Pin.IN, mode).value()
    except Exception as e:
        return "E:%s" % e

print("=== A. 浮空电平（无内部上拉/下拉）===")
for p in CANDS:
    print("  IO%-2d = %s" % (p, lvl(p, None)))
    time.sleep_ms(15)

print("=== B. 内部上拉后（读 0 = 被外部拉低到 GND）===")
for p in CANDS:
    print("  IO%-2d = %s" % (p, lvl(p, Pin.PULL_UP)))
    time.sleep_ms(15)

print("=== C. 内部下拉后（读 1 = 外部强上拉，I2C 总线的特征）===")
for p in CANDS:
    print("  IO%-2d = %s" % (p, lvl(p, Pin.PULL_DOWN)))
    time.sleep_ms(15)

print("=== D. 复位引脚状态（避免残留 I2C 配置干扰）===")
for p in CANDS:
    try:
        Pin(p, Pin.IN)
    except Exception:
        pass

print("=== E. 两两组合软 I2C 扫描（只看干净命中：0x68/0x69 且总线地址数 <5）===")
hits = []
pins = CANDS
for scl in pins:
    for sda in pins:
        if scl == sda:
            continue
        try:
            i2c = SoftI2C(scl=Pin(scl), sda=Pin(sda), freq=100000)
            d = i2c.scan()
            if (0x68 in d or 0x69 in d) and len(d) < 5:
                hits.append((scl, sda, [hex(x) for x in d]))
            i2c.deinit()
        except Exception:
            pass
print("  CLEAN HITS:", hits if hits else "NONE")

print("=== F. 47/48 详细（含 WHO_AM_I 读取）===")
try:
    i2c = SoftI2C(scl=Pin(48), sda=Pin(47), freq=100000)
    d = i2c.scan()
    print("  scan(%d 个地址):" % len(d), [hex(x) for x in d][:20])
    if 0x68 in d:
        try:
            print("  WHO_AM_I =", hex(i2c.readfrom_mem(0x68, 0x75, 1)[0]))
        except Exception as e:
            print("  WHO read ERR:", e)
    i2c.deinit()
except Exception as e:
    print("  ERR:", e)

print("DIAG DONE")
