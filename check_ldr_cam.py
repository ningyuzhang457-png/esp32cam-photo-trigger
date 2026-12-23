# -*- coding: utf-8 -*-
"""
check_ldr_cam.py —— 相机 + 光敏装上后的一键体检
项目：《04 摄像头触发拍照 / 色盅自动拍照》

跑法：
    python -m mpremote connect COM8 run check_ldr_cam.py

查三件事：
  1) 摄像头能否出图（拍 3 张看尺寸是否 115200B = 240x240 RGB565）
  2) 光敏 GPIO1 数字读数（DIGITAL 模式：亮=1 暗=0）连读 10 次
  3) MPU 顺带确认还在（防止插光敏时碰掉 I2C 线）
"""

from machine import Pin, SoftI2C
import time, math

print("=== 1) 摄像头出图测试 ===")
try:
    from camera import Camera, PixelFormat, FrameSize
    cam = Camera(
        data_pins=[11, 9, 8, 10, 12, 18, 17, 16],
        vsync_pin=6, href_pin=7, pclk_pin=13,
        sda_pin=4, scl_pin=5, xclk_pin=15,
        powerdown_pin=-1, reset_pin=-1,
        pixel_format=PixelFormat.RGB565,
        frame_size=FrameSize.R240X240,
        xclk_freq=20_000_000, fb_count=2,
    )
    ok = 0
    for i in range(3):
        img = cam.capture()
        n = len(img)
        print("  第 %d 张: %d bytes %s" % (i + 1, n, "OK" if n == 115200 else "!! 尺寸异常"))
        if n == 115200:
            ok += 1
        del img
        time.sleep_ms(200)
    print("  摄像头: %d/3 张正常 %s" % (ok, "✓" if ok == 3 else "✗"))
    del cam
except Exception as e:
    print("  !! 摄像头初始化失败: %s" % e)

print("=== 2) 光敏 GPIO1 (数字模式) ===")
try:
    ldr = Pin(1, Pin.IN, Pin.PULL_DOWN)
    vals = []
    for i in range(10):
        vals.append(ldr.value())
        time.sleep_ms(100)
    print("  10 次读数:", vals)
    avg = sum(vals) / len(vals)
    if avg > 0.9:
        print("  判定: 环境亮 ✓（上电应见 L=1，扣盅前后分得开）")
    elif avg < 0.1:
        print("  判定: 恒暗 !（环境太暗或脚2接错 —— 先加盏灯，或查 LDR 是否接 3V3）")
    else:
        print("  判定: 读数跳 !（受 50Hz 灯光干扰或接触不良）")
except Exception as e:
    print("  !! 光敏读不了: %s" % e)

print("=== 3) MPU 顺带确认 ===")
try:
    i2c = SoftI2C(scl=Pin(48), sda=Pin(47), freq=100000)
    devs = i2c.scan()
    if 0x68 in devs:
        i2c.writeto_mem(0x68, 0x6B, b"\x00")
        time.sleep_ms(50)
        d = i2c.readfrom_mem(0x68, 0x3B, 6)
        m = int(math.sqrt((d[0]<<8|d[1])**2 + (d[2]<<8|d[3])**2 + (d[4]<<8|d[5])**2))
        print("  0x68 在线，|a|=%d %s（500~40000 为正常）" % (m, "✓" if 500 <= m <= 40000 else "✗"))
    else:
        print("  !! 0x68 不在总线上 —— 插光敏时可能碰掉了 MPU 的线，查 SDA47/SCL48/VCC/GND")
except Exception as e:
    print("  !! I2C 挂了: %s" % e)

print("=== 体检结束 ===")
