# find_flash.py — 找出板载白光灯由哪根脚控制
# 用法：板子 USB 连电脑，mpremote run 本脚本；盯住板上白灯，哪次亮就记那个 IO 号

from machine import Pin
import time

print("=== 步骤1：先试官方 camera.flashlamp() API ===")
try:
    import camera
    if hasattr(camera, "flashlamp"):
        camera.flashlamp(True)
        time.sleep_ms(1500)
        camera.flashlamp(False)
        print("  camera.flashlamp(True) 已调用1500ms -> 白灯亮了吗？")
    else:
        print("  本固件的 camera 模块没有 flashlamp（大概率没有）")
except Exception as e:
    print("  camera 模块不可用:", e)

print()
print(">>> 10 秒后开始逐脚点灯，请现在盯住板上那颗白灯 <<<")
for i in range(10, 0, -1):
    print("  ... %d" % i)
    time.sleep(1)

print("=== 步骤2：逐脚拉高 1.5 秒（盯住白灯！）===")
# 排除：26-32(Flash) 33-37(PSRAM) 19/20(USB) 43/44(UART) 0/46(Strapping)
CANDS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 21, 45, 47, 48]
for p in CANDS:
    try:
        pin = Pin(p, Pin.OUT, value=0)
        time.sleep_ms(40)
        pin.value(1)
        print(">> 现在 IO%-2d 拉高（1.5s）" % p)
        time.sleep_ms(1500)
        pin.value(0)
        Pin(p, Pin.IN)
        time.sleep_ms(400)
    except Exception as e:
        print("   IO%-2d 跳过 (%s)" % (p, e))

print()
print("=== 结束。告诉博士：哪一次白灯亮了 ===")
