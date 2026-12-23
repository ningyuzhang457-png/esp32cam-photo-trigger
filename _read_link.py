# -*- coding: utf-8 -*-
"""Read link.log / link.prev.log from the C3 receiver without soft-resetting it.

Why not mpremote: mpremote connect triggers a soft reset; main.py immediately
rewrites link.log to "boot", destroying the evidence we came for. Here we only
send Ctrl-C to break the running program and read the files in place.

Note: keep the injected REPL code ASCII-only and single-line (friendly REPL
turns multi-line input into "..." continuation and swallows non-ASCII).
"""
import sys
import time

import serial

port = sys.argv[1] if len(sys.argv) > 1 else 'COM19'
p = serial.Serial(port, 115200, timeout=0.3)
time.sleep(0.4)
p.reset_input_buffer()


def run(code, wait=1.0):
    p.write(code.encode('utf-8') + b'\r\n')
    time.sleep(wait)
    n = p.in_waiting
    return p.read(n if n else 1).decode('utf-8', 'replace')


for _ in range(2):
    p.write(b'\x03')
    time.sleep(0.3)
p.write(b'\r\n')
time.sleep(0.4)
p.reset_input_buffer()

print('--- files ---')
print(run("import os; print(os.listdir())", 1.0))

for name in ('link.log', 'link.prev.log'):
    print('\n==== INFO ' + name + ' ====')
    print(run("import sys; sys.stdout.write(open('%s').read())" % name, 1.5))

print('\n--- free mem / status ---')
print(run("import gc; print('free', gc.mem_free())", 0.8))

p.close()
