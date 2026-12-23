# -*- coding: utf-8 -*-
"""手动探 COM17：开机日志、等启动完、Ctrl-C 进 REPL。"""
import sys
import time

import serial

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

PORT = 'COM17'
BAUD = 115200

s = serial.Serial()
s.port = PORT
s.baudrate = BAUD
s.timeout = 0.3
s.dtr = False
s.rts = False
s.open()
time.sleep(0.2)

print('--- 打开后前 4 秒输出 ---')
t0 = time.time()
buf = b''
while time.time() - t0 < 4.0:
    d = s.read(4096)
    if d:
        buf += d
print(buf.decode('utf-8', 'replace')[-2500:])

print('--- 发 Ctrl-C x5 ---')
for _ in range(5):
    s.write(b'\x03')
    time.sleep(0.3)
s.write(b'\r\n')
time.sleep(0.6)

buf2 = b''
t0 = time.time()
while time.time() - t0 < 2.5:
    d = s.read(4096)
    if d:
        buf2 += d
txt = buf2.decode('utf-8', 'replace')
print(txt[-1500:])
print('>>> 出现 REPL 提示符?', '>>>' in txt)
s.close()
