# -*- coding: utf-8 -*-
"""TCP 诊断 v2 —— v1 结论：裸环境 + 屏幕 + 字库 + camapp 全导进来，TCP 都秒连。
所以问题不在环境，在「时间顺序」或「正式 main() 里的某一步」。
本版照正式 main() 的顺序走，并且在几个可疑点上停一下再测。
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
        log('%s TCP OK %dms  [status=%d]'
            % (tag, time.ticks_diff(time.ticks_ms(), t), w.status()))
        s.close()
        return True
    except Exception as e:
        log('%s TCP FAIL %r %dms  [wlan status=%d ip=%s]'
            % (tag, e, time.ticks_diff(time.ticks_ms(), t),
               w.status(), w.ifconfig()[0]))
        try:
            s.close()
        except Exception:
            pass
        return False


try:
    os.remove(LOG)
except OSError:
    pass

log('tcpdiag2 start')

# ---- 完全照 main.py：先激活，再关联，再进 camapp ----
w.active(True)
time.sleep_ms(600)
w.connect(SSID, PW)
t = time.ticks_ms()
while w.status() != 1010 and time.ticks_diff(time.ticks_ms(), t) < 8000:
    time.sleep_ms(50)
log('1 wifi status=%d ip=%s' % (w.status(), w.ifconfig()[0]))
tcp('1 after-wifi')

# ---- 照 camapp.main()：freq / 读配置 / 屏幕 / 背光 / 按键 / 缓冲 ----
import machine
machine.freq(160000000)
import backlight
from st7789 import ST7789
import camapp

camapp.lcd = ST7789()
camapp.lcd.fill(0x0000)
backlight.init(3)
camapp.set_top('开机', '相机接收端', 0, force=True)
log('2 lcd+titles ok free=%d' % gc.mem_free())
tcp('2 after-lcd-titles')

scanner = camapp.ButtonScanner()
buf = bytearray(camapp.CHUNK_BYTES)
mv = memoryview(buf)
log('3 scanner+buf ok free=%d' % gc.mem_free())
tcp('3 after-scanner-buf')

# ---- 4 正式版这里还画了底部说明行 / 跑了一次 wait_until_main ----
try:
    camapp.draw_bottom()
    log('4a draw_bottom ok')
except Exception as e:
    log('4a draw_bottom FAIL %r' % (e,))
tcp('4a after-draw_bottom')

try:
    camapp.load_cfg()
    log('4b load_cfg ok')
except Exception as e:
    log('4b load_cfg FAIL %r' % (e,))
tcp('4b after-load_cfg')

try:
    camapp.wait_until_main(scanner)
    log('4c wait_until_main ok')
except Exception as e:
    log('4c wait_until_main FAIL %r' % (e,))
tcp('4c after-wait_until_main')

# ---- 关键：隔一会儿（正式版是开机 2 秒连上、10 秒才建 TCP）----
time.sleep(5)
tcp('4 after-5s-wait')
tcp('4b again')

# ---- 直接调正式版那套 ----
try:
    r = camapp.connect_wifi()
    log('5 connect_wifi -> %s' % ('w' if r is not None else 'None'))
except Exception as e:
    log('5 connect_wifi EXC %r' % (e,))
tcp('5 after-connect_wifi')

# ---- 再照正式版：设 pm=0 ----
try:
    w.config(pm=0)
    log('6 pm=0 ok')
except Exception as e:
    log('6 pm=0 FAIL %r' % (e,))
tcp('6 after-pm0')

# ---- 7 模拟正式版：连上之后先干 8 秒别的活（不设 pm=0），再建 TCP ----
log('7 静置 8 秒再测（模拟正式版那 8 秒空档）')
time.sleep(8)
tcp('7 after-8s-idle-1')
tcp('7b after-8s-idle-2')

# ---- 8 正式版的动作：画一行字之后**立刻**建 TCP ----
for i in range(4):
    camapp.set_top('连接中', '192.168.4.1', 2, force=True)
    tcp('8 draw-then-tcp #%d' % i)
    time.sleep_ms(1500)

log('tcpdiag2 done')
