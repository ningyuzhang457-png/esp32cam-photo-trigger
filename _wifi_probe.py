# -*- coding: utf-8 -*-
"""Probe WiFi from the REPL: can we actually see the camera AP, and what
error does connect() return?

Run with Ctrl-C only (no soft reset) so camapp stays loaded and we can read
its AP_SSID / AP_PASS constants.
"""
import time

import serial

p = serial.Serial('COM19', 115200, timeout=0.3)
p.dtr = False
p.rts = False
time.sleep(0.3)
p.reset_input_buffer()

for _ in range(2):
    p.write(b'\x03')
    time.sleep(0.3)
p.write(b'\r\n')
time.sleep(0.5)
p.reset_input_buffer()


def run(code, wait=1.5):
    p.write(code.encode() + b'\r\n')
    time.sleep(wait)
    n = p.in_waiting
    return p.read(n if n else 1).decode('utf-8', 'replace')


print('--- target ---')
print(run("import camapp; print('SSID=[%s] PASS=[%s] IP=[%s:%s]' % (camapp.AP_SSID, camapp.AP_PASS, camapp.SERVER_IP, camapp.SERVER_PORT))", 1.5))

print('--- disconnect first ---')
print(run("import network; w=network.WLAN(network.STA_IF); w.disconnect()", 1.5))
time.sleep(1.2)

print('--- scan ---')
print(run("import network; w=network.WLAN(network.STA_IF); r=w.scan(); print('ap_count', len(r))", 6.0))
time.sleep(1.5)
print(run("import network; w=network.WLAN(network.STA_IF); r=w.scan(); print([(x[0].decode() if isinstance(x[0],bytes) else str(x[0]), x[2], x[3]) for x in r])", 6.0))
p.close()
