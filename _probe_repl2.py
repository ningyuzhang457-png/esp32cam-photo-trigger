# -*- coding: utf-8 -*-
"""探 COM17：用 DTR/RTS 组合强制复位一次，看启动日志，再 Ctrl-C 进 REPL。"""
import sys
import time

import serial

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

PORT = 'COM17'
BAUD = 115200

s = serial.Serial()
s.port = PORT
s.baudrate = BAUD
s.timeout = 0.5
s.dtr = False
s.rts = False
s.open()
time.sleep(0.1)


def read_for(sec):
    buf = b''
    t0 = time.time()
    while time.time() - t0 < sec:
        d = s.read(4096)
        if d:
            buf += d
    return buf


def show(tag, b):
    txt = b.decode('utf-8', 'replace')
    print('--- %s (%d B) ---' % (tag, len(b)))
    print(txt[-1200:])


# 1) 打开后的安静输出
show('打开后 1s', read_for(1.0))

# 2) EN 复位：rts True->False 常见于 RTS=EN
s.rts = True
time.sleep(0.1)
s.rts = False
time.sleep(0.1)

show('复位后 3s', read_for(3.0))

# 3) Ctrl-C 进 REPL
for _ in range(6):
    s.write(b'\x03')
    time.sleep(0.3)
s.write(b'\r\n')
time.sleep(0.5)
b = read_for(2.0)
show('Ctrl-C 后', b)
print('>>> 出现?', b'>>>' in b)

s.close()
