# -*- coding: utf-8 -*-
# ESP32-CAM (AI-Thinker) 摄像头+闪光灯测试脚本
# 用法: 作为 main.py 上传后复位，或 mpremote run
import camera, time
from machine import Pin

print("=== ESP32-CAM 体检 ===")

# 1) 闪光灯 GPIO4
fl = Pin(4, Pin.OUT)
print("1) 闪光灯闪 3 下（盯灯）")
for i in range(3):
    fl.value(1); time.sleep(0.25)
    fl.value(0); time.sleep(0.25)

# 2) 摄像头初始化
print("2) camera.init ...")
try:
    ok = camera.init(0, format=camera.RGB565,
                     framesize=camera.FRAME_240X240,
                     fb_location=camera.PSRAM)
    print("   init 返回:", ok)
except Exception as e:
    print("   !! init 异常:", type(e).__name__, e)
    raise SystemExit

# 3) 拍照
print("3) 亮灯拍照 ...")
fl.value(1)
time.sleep(0.6)
try:
    img = cam.capture() if False else None
except Exception:
    pass
# cnadler86 固件的 API: Camera 对象式或 camera.capture() 函数式都有可能
try:
    img = camera.capture()
except Exception as e:
    print("   camera.capture() 失败:", e)
    try:
        cam = camera.Camera(0, format=camera.RGB565,
                            framesize=camera.FRAME_240X240)
        img = cam.capture()
    except Exception as e2:
        print("   对象式也失败:", e2)
        img = None
fl.value(0)
if img:
    print("   拍到了:", len(img), "bytes")
else:
    print("   !! 没拍到")
print("=== 体检完 ===")
