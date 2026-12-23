# -*- coding: utf-8 -*-
"""监听启动日志：先空听 2s，再尝试 DTR/RTS 复位序列，看有无输出。"""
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


def collect(sec):
    buf = b''
    t0 = time.time()
    while time.time() - t0 < sec:
        d = s.read(4096)
        if d:
            buf += d
    return buf


print('A. 静听 2s :', collect(2)[:120])

# 尝试 1: DTR 复位（有些板子 DTR->EN）
s.dtr = True
s.rts = False
time.sleep(0.1)
s.dtr = False
time.sleep(0.05)
print('B. DTR 脉冲后 :', collect(3)[:200])

# 尝试 2: RTS 拉低（有些板子 RTS->IO0 或 EN）
s.rts = True
time.sleep(0.1)
s.rts = False
time.sleep(0.05)
print('C. RTS 脉冲后 :', collect(3)[:200])

# 尝试 3: 经典 esptool 序列 IO0 拉低进下载模式（DTR=True,RTS=False 等）
s.dtr = False
s.rts = True
time.sleep(0.1)
s.dtr = True
s.rts = False
time.sleep(0.1)
s.dtr = False
s.rts = False
time.sleep(0.1)
print('D. 下载序列后 :', collect(3)[:200])

s.close()
