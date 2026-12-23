# -*- coding: utf-8 -*-
"""复位后抓 5 秒日志，确认 MicroPython 已起来。"""
import sys
import time

import serial

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

s = serial.Serial(port='COM17', baudrate=115200, timeout=0.2)
s.dtr = False
s.rts = False
time.sleep(0.3)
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
print('bytes', len(buf))
print(buf.decode('utf-8', 'replace')[:1200])
