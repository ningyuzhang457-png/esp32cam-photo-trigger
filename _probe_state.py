# -*- coding: utf-8 -*-
"""看板子当前停在 REPL 还是跑着 main；在 REPL 就做一次可见的绿灯测试。"""
import sys
import time

import serial

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

s = serial.Serial(port='COM17', baudrate=115200, timeout=0.2)
s.dtr = False
s.rts = False
time.sleep(0.3)
s.reset_input_buffer()
s.write(b'\r\n')
time.sleep(0.5)
out = s.read(4096).decode('utf-8', 'replace')
print('=== 当前回显 ===')
print(repr(out[:300]))

if '>>>' in out:
    # 已经在 REPL：直接测灯（PWM 全亮 2s x2）
    s.write(b"import machine,time\r\n")
    time.sleep(0.4)
    s.write(b"pwm=machine.PWM(machine.Pin(4),20000)\r\n")
    time.sleep(0.4)
    s.write(b"pwm.duty(1023); time.sleep(2); pwm.duty(0); time.sleep(0.5); pwm.duty(1023); time.sleep(2); pwm.duty(0)\r\n")
    time.sleep(5.5)
    print('=== 测灯回显 ===')
    print(s.read(4096).decode('utf-8', 'replace')[:400])
else:
    print('(板子还在跑 main 或没到 REPL)')
s.close()
