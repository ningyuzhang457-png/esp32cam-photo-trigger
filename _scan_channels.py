# -*- coding: utf-8 -*-
"""只读扫一次周边 2.4G 热点信道分布，扫完复位回主程序。"""
import serial, time, collections

s = serial.Serial('COM19', 115200, timeout=0.2)
s.reset_input_buffer()
time.sleep(1.2)                 # 等开机复位
s.write(b'\x03\r\n')            # 进 REPL
time.sleep(0.5)
s.reset_input_buffer()

def send(cmd, wait=4.0):
    s.write((cmd + '\r\n').encode())
    t = time.time(); buf = b''
    while time.time() - t < wait:
        d = s.read(4096)
        if d: buf += d
        if b'>>>' in buf: break
    return buf.decode('utf-8', 'replace')

print(send('import network; w=network.WLAN(network.STA_IF); w.active(True)', 3))
out = send('r=w.scan(); print("N", len(r)); print("ROWS", [(x[3], x[2], x[0]) for x in r])', 8)
print(out)
s.write(b'import machine; machine.reset()\r\n')
time.sleep(0.3)
s.close()
