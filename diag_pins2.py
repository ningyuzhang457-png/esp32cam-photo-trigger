# diag_pins2.py — 第二轮：驱动能力测试 + 快速 I2C 探针
from machine import Pin, SoftI2C
import time

CANDS = [1, 14, 41, 42, 47, 48]

print("=== A. 驱动测试（OUT=0 读回 / OUT=1 读回）===")
print("    输出1却读0 = 被硬拉到GND；输出0却读1 = 被硬拉到VCC")
for p in CANDS:
    r0 = r1 = "?"
    for val in (0, 1):
        try:
            Pin(p, Pin.OUT, value=val)
            time.sleep_ms(5)
            v = Pin(p, Pin.IN).value()
        except Exception as e:
            v = "E"
        if val == 0:
            r0 = v
        else:
            r1 = v
    try:
        Pin(p, Pin.IN)
    except Exception:
        pass
    print("  IO%-2d  输出0→读%s   输出1→读%s" % (p, r0, r1))

print("=== B. 快速 I2C 探针（只试 0x68/0x69 + 读 WHO_AM_I）===")
pairs = [(47, 48), (48, 47), (41, 42), (42, 41), (14, 47), (47, 14),
         (14, 48), (48, 14), (41, 48), (48, 41), (42, 47), (47, 42), (1, 41), (41, 1)]
hit = False
for scl, sda in pairs:
    try:
        i2c = SoftI2C(scl=Pin(scl), sda=Pin(sda), freq=100000)
        for a in (0x68, 0x69):
            try:
                who = i2c.readfrom_mem(a, 0x75, 1)[0]
                print("  ★命中 scl=%d sda=%d addr=%s WHO_AM_I=0x%02X" % (scl, sda, hex(a), who))
                hit = True
            except Exception:
                pass
        i2c.deinit()
    except Exception:
        pass
if not hit:
    print("  无命中（没有 MPU 应答）")
print("PROBE DONE")
