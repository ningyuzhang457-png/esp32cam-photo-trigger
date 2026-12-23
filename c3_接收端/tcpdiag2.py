# -*- coding: utf-8 -*-
"""第三轮：验证「scan() 之后紧接着 connect()」会不会把链路弄成半死。
正式 main.py 的开机早连就是「先扫再连」，中间没有间隔。
"""
import time
import gc
import os
import network
import socket

SSID = 'BaconESP32-CAM'
PW = '12345678'
LOG = 'td.log'
w = network.WLAN(network.STA_IF)


def log(s):
    try:
        with open(LOG, 'a') as f:
            f.write(s + '\n')
    except Exception:
        pass


def tcp(tag):
    s = socket.socket()
    s.settimeout(3)
    t = time.ticks_ms()
    try:
        s.connect(('192.168.4.1', 8888))
        log('%s TCP OK %dms' % (tag, time.ticks_diff(time.ticks_ms(), t)))
        s.close()
        return True
    except Exception as e:
        log('%s TCP FAIL %r %dms [st=%d]'
            % (tag, e, time.ticks_diff(time.ticks_ms(), t), w.status()))
        try:
            s.close()
        except Exception:
            pass
        return False


def assoc(tag):
    t = time.ticks_ms()
    while w.status() != 1010 and time.ticks_diff(time.ticks_ms(), t) < 8000:
        time.sleep_ms(50)
    log('%s assoc st=%d %dms' % (tag, w.status(), time.ticks_diff(time.ticks_ms(), t)))


try:
    os.remove(LOG)
except OSError:
    pass

log('diag3 start')
w.active(True)
time.sleep_ms(600)

# A: 扫一下，紧接着连（正式 main.py 的做法）
log('A scan->connect(0ms)')
try:
    n = len(w.scan())
except Exception as e:
    n = -1
log('  scan %d ap' % n)
w.connect(SSID, PW)
assoc('A')
tcp('A1')
tcp('A2')

# B: 断开、静置、直接连（不扫）
try:
    w.disconnect()
except Exception:
    pass
time.sleep(2)
log('B connect(no scan)')
w.connect(SSID, PW)
assoc('B')
tcp('B1')
tcp('B2')

# C: 扫一下，等 800ms 再连
try:
    w.disconnect()
except Exception:
    pass
time.sleep(2)
log('C scan->wait800->connect')
n = len(w.scan())
log('  scan %d ap' % n)
time.sleep_ms(800)
w.connect(SSID, PW)
assoc('C')
tcp('C1')
tcp('C2')

log('diag3 done')
