# -*- coding: utf-8 -*-
"""
probe_mpu_alive.py —— MPU-6050"能不能干活"四关验证
项目：《04 摄像头触发拍照 / 色盅自动拍照》

跑法：
    python -m mpremote connect COM8 run probe_mpu_alive.py

接线（已确认）：SDA=IO47  SCL=IO48  VCC=3V3  GND=GND
判据沿用 v7 设计：不看 WHO_AM_I 身份标签，看数据合不合理。
"""

from machine import Pin, SoftI2C
import time
import math

SDA, SCL = 47, 48
ADDRS = (0x68, 0x69)

i2c = SoftI2C(scl=Pin(SCL), sda=Pin(SDA), freq=400000)

devs = i2c.scan()
print("I2C 扫描:", [hex(d) for d in devs] or "无设备")

addr = None
for a in ADDRS:
    if a in devs:
        addr = a
        break

if addr is None:
    print("没找到 MPU。查: VCC 是否 3V3 / GND 共地 / 线是否插牢")
    raise SystemExit

print("设备应答 @ 0x%02X" % addr)

who = i2c.readfrom_mem(addr, 0x75, 1)[0]
print("WHO_AM_I = 0x%02X（仅参考，不当门槛）" % who)

# 唤醒：PWR_MGMT_1 (0x6B) <- 0x00
i2c.writeto_mem(addr, 0x6B, b"\x00")
time.sleep_ms(100)

def s16(v):
    return v - 65536 if v >= 32768 else v

def read_accel():
    d = i2c.readfrom_mem(addr, 0x3B, 6)
    x = (d[0] << 8) | d[1]
    y = (d[2] << 8) | d[3]
    z = (d[4] << 8) | d[5]
    return s16(x), s16(y), s16(z)

ok = True
x1, y1, z1 = read_accel()
m1 = math.sqrt(x1*x1 + y1*y1 + z1*z1)
print("第 1 次读数: x=%d y=%d z=%d |a|=%.0f" % (x1, y1, z1, m1))

time.sleep_ms(300)
x2, y2, z2 = read_accel()
m2 = math.sqrt(x2*x2 + y2*y2 + z2*z2)
print("第 2 次读数: x=%d y=%d z=%d |a|=%.0f" % (x2, y2, z2, m2))

# 四关
if x1 == 0 and y1 == 0 and z1 == 0:
    print("✗ 关1失败: 全 0 —— 线没接通（真芯片不会返回全 0）"); ok = False
elif x1 == 0xFF and y1 == 0xFF and z1 == 0xFF:
    print("✗ 关1失败: 全 0xFF —— 读数异常"); ok = False
elif not (500 <= m1 <= 40000):
    print("✗ 关2失败: 合矢量超出 500~40000（静止应≈16384）—— 查 VCC 供电"); ok = False
elif abs(m1 - m2) > 0.5 * max(m1, m2):
    print("✗ 关3失败: 两次读数差 >50%% —— 疑似幻影数据"); ok = False
else:
    print("✓ 全部通过：静止合矢量 %.0f（理论≈16384），两次读数稳定" % m1)

# 静置 z 轴朝上检查
az = z1
if ok:
    if az > 12000:
        print("姿态: 板面朝上平放（z≈+%d）" % az)
    elif az < -12000:
        print("姿态: 板面朝下扣放（z≈%d）" % az)
    else:
        print("姿态: 侧放或斜放（z≈%d）" % az)

print("")
print("结论:", "MPU-6050 可用 ✓" if ok else "MPU-6050 不可用 ✗")
