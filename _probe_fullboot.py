# -*- coding: utf-8 -*-
"""RTS 脉冲复位，抓完整启动日志（判断板子里现在跑的是什么固件）。"""
import sys
import time

import serial

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

s = serial.Serial()
s.port = 'COM17'
s.baudrate = 115200
s.timeout = 0.2
s.dtr = False
s.rts = False
s.open()

# RTS 脉冲 -> 复位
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

txt = buf.decode('utf-8', 'replace')
print('总字节', len(buf))
print(txt[:1500])
