# -*- coding: utf-8 -*-
"""盯 CAM 串口 25 秒，期间复位 C3，用来抓连接过程。

用法：python _watch_cam.py
"""
import sys
import time

import serial

port = sys.argv[1] if len(sys.argv) > 1 else 'COM17'
dur = float(sys.argv[2]) if len(sys.argv) > 2 else 25.0

s = serial.Serial(port, 115200, timeout=0.5)
end = time.time() + dur
buf = b''
while time.time() < end:
    d = s.read(4096)
    if d:
        buf += d
s.close()
txt = buf.decode('utf-8', 'replace')
print('=== 收到 %d 字节 ===' % len(buf))
print(txt if txt.strip() else '(无输出)')