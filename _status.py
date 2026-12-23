# -*- coding: utf-8 -*-
"""Check whether the receiver is online right now, then read link.log.

Ctrl-C only (no soft reset) so the running program keeps its state; we restore
it afterwards with Ctrl-D.
"""
import time

import serial

p = serial.Serial('COM19', 115200, timeout=0.3)
time.sleep(0.3)
p.reset_input_buffer()

for _ in range(2):
    p.write(b'\x03')
    time.sleep(0.3)
p.write(b'\r\n')
time.sleep(0.5)
p.reset_input_buffer()


def run(code, wait=1.2):
    p.write(code.encode() + b'\r\n')
    time.sleep(wait)
    n = p.in_waiting
    return p.read(n if n else 1).decode('utf-8', 'replace')


print(run("import camapp; print('ONLINE', camapp.ONLINE, 'netbuf', len(camapp._netbuf), 'retry', camapp._retry_ms)", 1.2))
print(run("import network; w=network.WLAN(network.STA_IF); print('st', w.status(), 'ip', w.ifconfig()[0])", 1.2))

print('==== link.log ====')
print(run("import sys; sys.stdout.write(open('link.log').read())", 2.0))

# restore: soft reset so main.py runs again
print('--- resuming ---')
p.write(b'\x02')
time.sleep(0.3)
p.close()
