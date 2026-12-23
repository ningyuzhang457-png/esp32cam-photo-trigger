# -*- coding: utf-8 -*-
"""Compare the camapp.py actually running on the board against the one on disk.

The KeyboardInterrupt traceback showed connect_wifi at line 859, but the local
copy has it at 802 - so the board is NOT running the file we keep editing.
This script asks the board directly.
"""
import time

import serial

p = serial.Serial('COM19', 115200, timeout=0.3)
time.sleep(0.4)
p.reset_input_buffer()
for _ in range(2):
    p.write(b'\x03')
    time.sleep(0.3)
p.write(b'\r\n')
time.sleep(0.4)
p.reset_input_buffer()


def run(code, wait=1.2):
    p.write(code.encode() + b'\r\n')
    time.sleep(wait)
    n = p.in_waiting
    return p.read(n if n else 1).decode('utf-8', 'replace')


print(run("import sys; s=open('camapp.py').read(); print('bytes',len(s),'lines',s.count(chr(10)))", 1.5))
print(run("s=open('camapp.py').read(); print('QUIET',s.count('AP_QUIET_MS'),'PREV',s.count('LINK_PREV'),'PATIENCE',s.count('CONNECT_PATIENCE_MS'),'FLUSH',s.count('flush_net'))", 1.5))
print('--- board lines 845..875 ---')
print(run("import sys; sys.stdout.write(chr(10).join(open('camapp.py').read().split(chr(10))[845:875]))", 2.0))
p.close()
