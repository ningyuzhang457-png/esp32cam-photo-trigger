# -*- coding: utf-8 -*-
"""临时诊断：REPL 里手动扫 I2C 两方向 + 读光敏，看传感器到底在不在线。"""
import serial
import sys
import time

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

CODE = """\
exec("import machine, time\\n"
     "for sda_p, scl_p in ((14,15),(15,14)):\\n"
     "    try:\\n"
     "        i = machine.SoftI2C(sda=machine.Pin(sda_p), scl=machine.Pin(scl_p), freq=100000)\\n"
     "        a = i.scan()\\n"
     "    except Exception as e:\\n"
     "        a = 'ERR ' + str(e)\\n"
     "    print('I2C sda=%d scl=%d ->' % (sda_p, scl_p), a)\\n"
     "    time.sleep_ms(50)\\n"
     "from machine import Pin\\n"
     "print('LDR raw:', [Pin(13, Pin.IN, Pin.PULL_UP).value() for _ in range(3)])\\n"
     "print('DIAG_DONE')\\n")
"""

s = serial.Serial()
s.port = 'COM3'
s.baudrate = 115200
s.timeout = 0.3
s.dtr = False
s.rts = False
s.open()
time.sleep(0.4)

# 打断程序进 REPL
s.write(b'\x03')
time.sleep(0.3)
s.write(b'\x03')
time.sleep(0.3)
s.write(b'\r\n')
time.sleep(0.6)
s.read(8192)

s.write(CODE.encode('utf-8') + b'\r\n')
time.sleep(0.5)

buf = b''
t0 = time.time()
while time.time() - t0 < 8:
    d = s.read(4096)
    if d:
        buf += d
        if b'DIAG_DONE' in buf:
            time.sleep(0.2)
            d = s.read(4096)
            if d:
                buf += d
            break
s.close()
print(buf.decode('utf-8', 'replace')[:2000])
