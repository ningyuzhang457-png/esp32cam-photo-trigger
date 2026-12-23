# -*- coding: utf-8 -*-
"""
probe_led.py —— 补光灯自检（先试板载，再逐个脚硬点）
项目：《04 摄像头触发拍照 / 色盅自动拍照》

跑法：
    python -m mpremote connect COM5 run probe_led.py

现象：屏幕（串口）会打印"现在拉高 IOxx"，同时**盯着板子看灯亮不亮**。
      亮的那一次，屏幕上对应的 IO 号就是补光灯脚。
"""

from machine import Pin
import time

# 1) 先试板载补光灯 API（emakefun 系固件自带；你的板若不是这系会抛异常，正常）
print("=" * 68)
print("第 1 步 / 试板载闪灯 API")
print("=" * 68)
ok = False
try:
    import camera
    if hasattr(camera, "flashlamp"):
        print(">>> 板载灯亮 3 秒，请看板子")
        camera.flashlamp(True)
        time.sleep(3)
        camera.flashlamp(False)
        print("用了 camera.flashlamp() —— 亮了就是它，不用占任何 GPIO。")
        ok = True
    else:
        print("固件没有 camera.flashlamp()，走第 2 步。")
except Exception as e:
    print("没有 camera 模块（%s），走第 2 步。" % e)

if not ok:
    time.sleep_ms(500)

# 2) 逐个 GPIO 拉高，看哪个灯亮
print("")
print("=" * 68)
print("第 2 步 / 逐个脚拉高 2 秒，盯着板子看灯")
print("=" * 68)
print("（不想测了就按 Ctrl-C）")
print("")

CAND = [3, 14, 41, 42, 46, 47, 48, 2, 1, 21]
for n in CAND:
    try:
        p = Pin(n, Pin.OUT, value=0)
    except Exception as e:
        print("IO%-3d 用不了: %s" % (n, e))
        continue
    print(">>> 现在拉高 IO%-3d  （灯亮了吗？）" % n)
    p.value(1)
    time.sleep(2)
    p.value(0)
    time.sleep_ms(300)

print("")
print("=" * 68)
print("哪个 IO 号亮灯，就把它填进 LED_PIN。全都只闪一下就灭 = 板载灯不归任一 GPIO 管。")
print("=" * 68)
