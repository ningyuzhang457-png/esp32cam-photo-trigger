# -*- coding: utf-8 -*-
"""开机时序诊断 v3 —— 查「连不上」到底是信号问题还是驱动卡死。

v1：裸连/开屏/载字库都 OK，加了按键+缓冲之后失败。
v2：把「按键+缓冲」拆开逐项试，四次全失败，status=202（密码错/握手失败）。
现场扫到的相机 AP 只有 -87 dBm —— 弱到握手都可能失败，所以要看 RSSI。

本版：
  1. 每次连接都记 RSSI，看弱信号和失败是不是一一对应。
  2. 连败两次后做一次「关 WiFi 再开」的硬复位，看能不能救回来。
"""
import time
import gc
import os
import network

SSID = 'BaconESP32-CAM'
PW = '12345678'
LOG = 'bd.log'

w = network.WLAN(network.STA_IF)


def log(s):
    try:
        with open(LOG, 'a') as f:
            f.write(s + '\n')
    except Exception:
        pass


def rssi():
    try:
        for n in w.scan():
            s = n[0]
            try:
                s = s.decode()
            except Exception:
                pass
            if s == SSID:
                return n[3]
    except Exception:
        pass
    return None


def try_conn(tag, wait_ms=8000):
    r0 = rssi()
    try:
        w.disconnect()
    except Exception:
        pass
    time.sleep_ms(1500)
    t = time.ticks_ms()
    try:
        w.connect(SSID, PW)
    except Exception as e:
        log('  %s connect raise %r' % (tag, e))
    while time.ticks_diff(time.ticks_ms(), t) < wait_ms:
        if w.status() == 1010:
            log('%s OK %dms rssi_before=%s free=%d'
                % (tag, time.ticks_diff(time.ticks_ms(), t), r0, gc.mem_free()))
            return True
        time.sleep_ms(100)
    log('%s FAIL %dms status=%d rssi_before=%s free=%d'
        % (tag, wait_ms, w.status(), r0, gc.mem_free()))
    return False


def radio_restart():
    log('radio restart...')
    try:
        w.disconnect()
    except Exception:
        pass
    try:
        w.active(False)
        gc.collect()
        time.sleep_ms(700)
        w.active(True)
        time.sleep_ms(1200)
        log('radio restart done free=%d' % gc.mem_free())
    except Exception as e:
        log('radio restart FAIL %r' % (e,))


try:
    os.remove(LOG)
except OSError:
    pass

log('bootdiag3 start')
w.active(True)
time.sleep(2)

import backlight
from st7789 import ST7789
import machine
import pins
import camapp

lcd = ST7789()
lcd.fill(0x0000)
backlight.init(3)
for p in (pins.KEY_CONFIRM, pins.KEY_UP, pins.KEY_DOWN, pins.KEY_OFF):
    machine.Pin(p, machine.Pin.IN, machine.Pin.PULL_UP)
buf = bytearray(camapp.CHUNK_BYTES)
mv = memoryview(buf)
log('env ok free=%d' % gc.mem_free())

ok = 0
fail = 0
for i in range(6):
    if try_conn('try%d' % i):
        ok += 1
        fail = 0
    else:
        fail += 1
    if fail >= 2:
        radio_restart()
        fail = 0

log('summary ok=%d' % ok)
log('done')
