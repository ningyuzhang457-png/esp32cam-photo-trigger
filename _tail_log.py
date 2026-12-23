# -*- coding: utf-8 -*-
"""持续抓串口日志到文件，用于复盘按键序列。

用法：
    python _tail_log.py COM5 120 out.log
复位板子后连续记录 120 秒，每行带时间戳写入 out.log。
"""
import sys
import time
import io

import serial

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

port = sys.argv[1] if len(sys.argv) > 1 else "COM5"
secs = int(sys.argv[2]) if len(sys.argv) > 2 else 120
out = sys.argv[3] if len(sys.argv) > 3 else "_log_%s.txt" % port

ser = serial.Serial(port, 115200, timeout=0.2)
ser.dtr = False
ser.rts = False
time.sleep(0.2)

# 硬复位（RTS 接 EN）
ser.rts = True
time.sleep(0.15)
ser.rts = False
time.sleep(0.25)

t_end = time.time() + secs
buf = b""
lines = []
while time.time() < t_end:
    data = ser.read(256)
    if not data:
        continue
    buf += data
    while b"\n" in buf:
        raw, buf = buf.split(b"\n", 1)
        txt = raw.decode("utf-8", "replace").strip()
        if not txt:
            continue
        ts = time.strftime("%H:%M:%S")
        lines.append("[%s] %s" % (ts, txt))
        print("[%s] %s" % (ts, txt), flush=True)

ser.close()
open(out, "w", encoding="utf-8").write("\n".join(lines) + "\n")
print("\n=== 已保存 %d 行 -> %s ===" % (len(lines), out))
