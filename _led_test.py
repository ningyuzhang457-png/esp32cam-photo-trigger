# -*- coding: utf-8 -*-
"""测试新板 GPIO4 补光灯：打断 main 后在 REPL 里全亮/PWM 交替闪，肉眼确认硬件。"""
import sys
import time

import serial

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

s = serial.Serial(port='COM17', baudrate=115200, timeout=0.2)
s.dtr = False
s.rts = False
time.sleep(0.3)
for _ in range(4):
    s.write(b'\x03')
    time.sleep(0.2)
s.write(b'\r\n')
time.sleep(0.4)
s.reset_input_buffer()


def run(line, wait=1.2):
    s.write(line.encode() + b'\r\n')
    time.sleep(wait)
    d = s.read(8192)
    return d.decode('utf-8', 'replace')


print(run("import machine,time; p=machine.PWM(machine.Pin(4),20000)"))
print('--- A: PWM 全亮 1s x3 ---')
print(run("for i in range(3):\n p.duty(1023); time.sleep(1); p.duty(0); time.sleep(0.5)\n", wait=6.0))
print('--- B: 纯 GPIO 高电平 1s x3 ---')
print(run("g=machine.Pin(4,machine.Pin.OUT)\nfor i in range(3):\n g.value(1); time.sleep(1); g.value(0); time.sleep(0.5)\n", wait=6.0))
print('--- done ---')
s.close()
