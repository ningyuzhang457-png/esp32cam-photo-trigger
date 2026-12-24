# -*- coding: utf-8 -*-
"""只读查询显示端 WiFi 省电状态。单次串口会话，避免 C3 原生 USB 反复复位。"""
import serial, time

s = serial.Serial('COM19', 115200, timeout=0.2)
s.reset_input_buffer()
# 先让它冷启动跑主程序 18 秒，进入已连接状态
t = time.time()
buf = b''
while time.time() - t < 18:
    d = s.read(4096)
    if d:
        buf += d
print('--- BOOT LOG ---')
print(buf.decode('utf-8', 'replace')[-2500:])

# 打断进 REPL 查 pm
s.write(b'\x03\r\n')
time.sleep(0.6)
s.reset_input_buffer()
cmds = [
    'import network',
    'w=network.WLAN(network.STA_IF)',
    'print("PM", w.config("pm"))',
    'print("ST", w.status(), w.isconnected(), w.ifconfig())',
    'try:\r\n w.config(pm=0); print("SET_PM0_OK", w.config("pm"))\r\nexcept Exception as e:\r\n print("SET_PM0_ERR", e)\r\n',
]
for c in cmds:
    s.write((c + '\r\n').encode())
    t = time.time(); b = b''
    while time.time() - t < 2.0:
        d = s.read(4096)
        if d: b += d
        if b'>>>' in b: break
    print(b.decode('utf-8', 'replace').strip())

# 恢复运行
s.write(b'import machine; machine.reset()\r\n')
time.sleep(0.3)
s.close()
