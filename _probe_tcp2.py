import network, socket, time
w = network.WLAN(network.STA_IF)
print('S0', w.status(), w.ifconfig())
try:
    w.disconnect()
except Exception:
    pass
time.sleep_ms(1200)
try:
    w.connect('BaconESP32-CAM', '12345678')
except Exception as e:
    print('connect exc', repr(e))
t = time.ticks_ms()
while w.status() != 1010 and time.ticks_diff(time.ticks_ms(), t) < 15000:
    time.sleep_ms(100)
print('S1', w.status(), w.ifconfig(), 'ms', time.ticks_diff(time.ticks_ms(), t))
for i in range(2):
    s = socket.socket(); s.settimeout(3); t = time.ticks_ms()
    try:
        s.connect(('192.168.4.1', 8888))
        print('TCP OK', time.ticks_diff(time.ticks_ms(), t)); s.close()
    except Exception as e:
        print('TCP ERR', repr(e), time.ticks_diff(time.ticks_ms(), t)); s.close()
