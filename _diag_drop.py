# -*- coding: utf-8 -*-
"""只读抓两端带毫秒时间戳的日志，定位「连上后为什么断」。不改程序、不碰 WiFi。"""
import serial, time, threading

DUR = 90
t0 = None
out = {}

def cap(key, port):
    global t0
    s = serial.Serial(port, 115200, timeout=0.1)
    s.reset_input_buffer()
    if t0 is None:
        t0 = time.time()
    lines = []
    buf = b''
    end = t0 + DUR
    while time.time() < end:
        d = s.read(4096)
        if d:
            buf += d
            while b'\n' in buf:
                ln, buf = buf.split(b'\n', 1)
                lines.append('%7.3fs %s' % (time.time() - t0, ln.decode('utf-8', 'replace').strip()))
    if buf:
        lines.append('%7.3fs %s' % (time.time() - t0, buf.decode('utf-8', 'replace').strip()))
    s.close()
    out[key] = lines

# 先开拍照端（不会复位），再开显示端（原生 USB 会软复位，正好从头抓）
t1 = threading.Thread(target=cap, args=('CAM', 'COM13'))
t1.start()
time.sleep(0.2)
t2 = threading.Thread(target=cap, args=('LCD', 'COM19'))
t2.start()
t1.join(); t2.join()

open('_diag_drop_cam.log', 'w', encoding='utf-8').write('\n'.join(out['CAM']))
open('_diag_drop_lcd.log', 'w', encoding='utf-8').write('\n'.join(out['LCD']))
print('CAM', len(out['CAM']), 'LCD', len(out['LCD']))
