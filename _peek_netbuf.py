# -*- coding: utf-8 -*-
"""Grab the in-RAM link event buffer (_netbuf) from the running camapp.

link.log on flash only contains "boot" - which means flush_net() never ran.
The events are still queued in RAM though, so we break the program with Ctrl-C
(no soft reset) and read the module variable directly.
"""
import time

import serial

p = serial.Serial('COM19', 115200, timeout=0.3)
p.dtr = False
p.rts = False
time.sleep(0.3)
p.reset_input_buffer()

print('letting it run 8s ...')
time.sleep(8)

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


print(run("import camapp; print('N', len(camapp._netbuf))", 1.2))
print(run("import camapp; print('retry', camapp._retry_ms, 't0', camapp._conn_t0, 'online', camapp.ONLINE)", 1.2))
print('--- events ---')
print(run("import camapp; print(chr(10).join(camapp._netbuf[-50:]))", 2.5))
p.close()
