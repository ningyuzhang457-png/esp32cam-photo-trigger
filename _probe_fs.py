# -*- coding: utf-8 -*-
"""列板载文件 + 确认 main.py 大小（给新样品留档）。"""
import sys
import time

import serial

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

s = serial.Serial(port='COM17', baudrate=115200, timeout=0.2)
s.dtr = False
s.rts = False
time.sleep(0.3)
s.reset_input_buffer()

# 等它启动完
time.sleep(4.5)
s.reset_input_buffer()

ok = False
for _ in range(8):
    s.write(b'\x03')
    time.sleep(0.3)
    r = s.read(4096)
    if b'>>>' in r:
        ok = True
        break
if not ok:
    s.write(b'\r\n')
    time.sleep(0.5)
    r = s.read(4096)
    ok = b'>>>' in r
print('REPL:', ok)


def run(cmd, wait=1.2):
    s.write(cmd.encode() + b'\r\n')
    time.sleep(wait)
    return s.read(8192).decode('utf-8', 'replace')


if ok:
    print(run("import os"))
    print(run("print('DIR', os.listdir())"))
    print(run("print('SZ', os.stat('main.py')[6])"))
s.close()
