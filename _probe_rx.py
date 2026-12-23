# -*- coding: utf-8 -*-
"""测 RX 通不通：发 \r\n 看有没有回显；再发 Ctrl-C 看有没有回显/中断。"""
import sys
import time

import serial

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

s = serial.Serial()
s.port = 'COM17'
s.baudrate = 115200
s.timeout = 0.5
s.dtr = False
s.rts = False
s.open()
time.sleep(0.5)

# 清掉残留
_ = s.read(65536)


def rx(sec):
    buf = b''
    t0 = time.time()
    while time.time() - t0 < sec:
        d = s.read(4096)
        if d:
            buf += d
    return buf


s.write(b'\r\n')
time.sleep(0.5)
b = rx(1.0)
print('发 \\r\\n 后收到 %d B: %r' % (len(b), b[:200]))

s.write(b'\x03')
time.sleep(0.5)
b2 = rx(1.0)
print('发 Ctrl-C 后收到 %d B: %r' % (len(b2), b2[:300]))

s.write(b'print(12345)\r\n')
time.sleep(0.5)
b3 = rx(1.5)
print('发 print(12345) 后收到 %d B: %r' % (len(b3), b3[:300]))

s.close()
