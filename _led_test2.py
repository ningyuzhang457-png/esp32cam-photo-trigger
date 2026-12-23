# -*- coding: utf-8 -*-
"""干净地打断 main 进 REPL，然后把 GPIO4 灯全亮 1.5s、灭 0.8s 重复 3 次。"""
import sys
import time

import serial

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

s = serial.Serial(port='COM17', baudrate=115200, timeout=0.15)
s.dtr = False
s.rts = False
time.sleep(0.3)
s.reset_input_buffer()

# 打断 main，反复发 Ctrl-C 直到看到 >>>
ok = False
for _ in range(10):
    s.write(b'\x03')
    time.sleep(0.3)
    r = s.read(4096)
    if b'>>>' in r:
        ok = True
        s.reset_input_buffer()
        break
if not ok:
    s.write(b'\r\n')
    time.sleep(0.3)
    r = s.read(4096)
    ok = b'>>>' in r
print('REPL:', ok)

if ok:
    s.write(b"import machine\r\n")
    time.sleep(0.4)
    s.read(2048)
    s.write(b"led=machine.Pin(4, machine.Pin.OUT)\r\n")
    time.sleep(0.4)
    print(s.read(2048).decode('utf-8', 'replace')[:200])
    for i in range(3):
        s.write(b"led.value(1)\r\n")
        time.sleep(1.5)
        s.write(b"led.value(0)\r\n")
        time.sleep(0.8)
    time.sleep(0.3)
    print('测灯结束（应亮 1.5s x3）')
s.close()
