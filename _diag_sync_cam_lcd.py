# -*- coding: utf-8 -*-
"""同步抓取：相机 COM13 原始串口 + 显示端网页日志（不碰 COM19，不复位任何板子）"""
import json
import serial
import threading
import time
import urllib.request

DUR = 90
API = "http://127.0.0.1:8899/api/logs?after=%d"


def get_lcd(after):
    try:
        j = json.loads(urllib.request.urlopen(API % after, timeout=5).read().decode("utf-8"))
        return j.get("lines", []), j.get("next", after)
    except Exception as e:
        return [], after


start = time.time()
_, cursor = get_lcd(0)
cam_lines = []
lcd_lines = []
buf = b""
raw_bytes = 0

s = serial.Serial("COM13", 115200, timeout=0.1)
s.reset_input_buffer()


def cap_cam():
    global buf, raw_bytes
    while time.time() - start < DUR:
        d = s.read(4096)
        if d:
            raw_bytes += len(d)
            buf += d
            while b"\n" in buf:
                ln, buf = buf.split(b"\n", 1)
                cam_lines.append((time.time(), ln.decode("utf-8", "replace").rstrip("\r")))
    if buf:
        cam_lines.append((time.time(), buf.decode("utf-8", "replace").rstrip("\r")))
    s.close()


def cap_lcd():
    global cursor
    while time.time() - start < DUR:
        ls, cursor = get_lcd(cursor)
        for idx, ts, txt in ls:
            lcd_lines.append((ts, txt))
        time.sleep(0.4)


t1 = threading.Thread(target=cap_cam)
t2 = threading.Thread(target=cap_lcd)
t1.start()
t2.start()
t1.join()
t2.join()

# 统一转成相对时间排序输出
all_ev = [(t - start, "CAM", txt) for t, txt in cam_lines]
all_ev += [(t - start, "LCD", txt) for t, txt in lcd_lines]
all_ev.sort(key=lambda x: x[0])

with open("_diag_sync_cam_lcd.log", "w", encoding="utf-8") as f:
    f.write("=== MERGED (t=0 at %.2f) cam_bytes=%d cam_lines=%d lcd_lines=%d ===\n"
            % (start, raw_bytes, len(cam_lines), len(lcd_lines)))
    for dt, who, txt in all_ev:
        f.write("%7.2fs [%-3s] %s\n" % (dt, who, txt))

readable = sum(1 for _, _, x in cam_lines if sum(1 for c in x if 32 <= ord(c) < 127) / max(1, len(x)) > 0.8)
print("DONE cam_bytes=%d cam_lines=%d readable=%d lcd_lines=%d" %
      (raw_bytes, len(cam_lines), readable, len(lcd_lines)))
print("--- KEY EVENTS ---")
for dt, who, txt in all_ev:
    if any(k in txt for k in ("client lost", "client connected", ">>", "[CAP]", "[SM]", "[T]",
                              "stream error", "tcp ok", "tcp FAIL", "wifi ok", "LDR", "MPU", "!!", "Traceback")):
        print("%7.2fs [%-3s] %s" % (dt, who, txt[:150]))
