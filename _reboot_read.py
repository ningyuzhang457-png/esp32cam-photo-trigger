# -*- coding: utf-8 -*-
"""软复位指定串口的 MicroPython 板并抓取其启动输出。"""
import sys, time, serial

port = sys.argv[1] if len(sys.argv) > 1 else "COM5"
secs = float(sys.argv[2]) if len(sys.argv) > 2 else 12.0

s = serial.Serial(port, 115200, timeout=0.2)
try:
    s.setDTR(False); s.setRTS(False)
except Exception:
    pass
time.sleep(0.3)
s.reset_input_buffer()

# Ctrl-C x2 打断当前程序 -> 软复位
s.write(b"\x03"); time.sleep(0.25)
s.write(b"\x03"); time.sleep(0.25)
s.reset_input_buffer()
s.write(b"\x04")  # Ctrl-D = soft reset
t0 = time.time()
buf = []
while time.time() - t0 < secs:
    data = s.read(4096)
    if data:
        buf.append(data)
s.close()
raw = b"".join(buf)
txt = raw.decode("utf-8", "replace")
# 去掉 ANSI 转义
import re
txt = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", txt)
print(txt)
