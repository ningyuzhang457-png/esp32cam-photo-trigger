# -*- coding: utf-8 -*-
"""清掉旧备份 main_bk_v18.py，硬复位，确认新固件正常运行。"""
import sys
import time

import serial

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

s = serial.Serial(port='COM17', baudrate=115200, timeout=0.2)
s.dtr = False
s.rts = False
time.sleep(0.3)
time.sleep(4.0)
s.reset_input_buffer()
for _ in range(8):
    s.write(b'\x03')
    time.sleep(0.25)
    if b'>>>' in s.read(2048):
        break
s.write(b"import os\r\n")
time.sleep(0.4)
s.write(b"os.remove('main_bk_v18.py') if 'main_bk_v18.py' in os.listdir() else None\r\n")
time.sleep(0.4)
s.write(b"print('DIR', os.listdir())\r\n")
time.sleep(0.5)
print(s.read(4096).decode('utf-8', 'replace')[-300:])

# 硬复位
s.rts = True
time.sleep(0.1)
s.rts = False
buf = b''
t0 = time.time()
while time.time() - t0 < 6:
    d = s.read(4096)
    if d:
        buf += d
s.close()
print('=== boot ===')
print(buf.decode('utf-8', 'replace')[:1500])
