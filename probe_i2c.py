# -*- coding: utf-8 -*-
"""
probe_i2c.py —— MPU-6050 的 I2C 脚自检（两步：先找上拉脚，再扫 0x68）
项目：《04 摄像头触发拍照 / 色盅自动拍照》

跑法：
    python -m mpremote connect COM5 run probe_i2c.py

这个脚本自己会找到 MPU 挂在哪两根脚上，不用管丝印写的是啥。

原理：
  第 1 步 —— MPU 模块的 SDA/SCL 上都焊了 4.7k 上拉电阻到 VCC。
             把候选脚设成"纯输入（不上下拉）"去读电平：读到高 = 那脚有外部上拉
             -> 它极可能就是 SDA 或 SCL。
  第 2 步 —— 对这几个"高电平脚"两两组合开软 I2C，扫 0x68。

重要：跑之前**先把光敏从板子上拔掉**，否则光敏分压会让某个脚也是高电平，干扰判断。
"""

from machine import Pin, SoftI2C
import time

# 安全候选脚：已剔除 GPIO26~32(Flash)、GPIO33~37(PSRAM)、GPIO19/20(USB)
CAND = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 14, 21, 41, 42, 47, 48]

print("=" * 72)
print("第 1 步 / 找有外部上拉的脚（MPU 的 SDA、SCL 就在里面）")
print("=" * 72)

hot = []
for n in CAND:
    try:
        p = Pin(n, Pin.IN)          # 纯输入，无内部上下拉
        time.sleep_ms(3)
        v = p.value()
    except Exception as e:
        print("IO%-3d 读不了: %s" % (n, e))
        continue
    if v:
        hot.append(n)
        print("IO%-3d  HIGH  <== 有外部上拉，候选 SDA/SCL" % n)
    else:
        print("IO%-3d  low" % n)

print("")
print("=" * 72)
print("第 2 步 / 两两组合扫 I2C，找 0x68")
print("=" * 72)

if len(hot) < 2:
    print("只找到 %d 个高电平脚，上拉没读到。" % len(hot))
    print("兜底：直接试常见组合。")
    pairs = [(47, 48), (48, 47), (41, 42), (42, 41), (1, 2), (2, 3),
             (14, 15), (15, 14), (4, 5), (5, 4), (8, 9), (9, 8)]
else:
    pairs = []
    for sda in hot:
        for scl in hot:
            if sda != scl:
                pairs.append((sda, scl))

found = []
for sda, scl in pairs:
    try:
        i2c = SoftI2C(scl=Pin(scl), sda=Pin(sda), freq=100000)
        devs = i2c.scan()
    except Exception:
        devs = []
    if devs:
        lst = ", ".join("0x%02X" % d for d in devs)
        print("SDA=IO%-3d SCL=IO%-3d  ->  %s" % (sda, scl, lst))
        if 0x68 in devs or 0x69 in devs:
            found.append((sda, scl))
    time.sleep_ms(5)

print("")
print("=" * 72)
if found:
    sda, scl = found[0]
    print("★ MPU-6050 找到了：SDA = IO%d , SCL = IO%d" % (sda, scl))
    print("  代码里就写：SoftI2C(scl=Pin(%d), sda=Pin(%d), freq=400000)" % (scl, sda))
else:
    print("没扫到 0x68。按顺序查：")
    print("  1) MPU 的 VCC 是不是接在 3V3（不是 5V）")
    print("  2) GND 是否共地")
    print("  3) AD0 是否接 GND（接 3V3 的话地址是 0x69，已经一起扫了）")
    print("  4) SDA/SCL 有没有插反（本脚本已包含反过来的组合，插反也能扫到）")
print("=" * 72)
