import network, socket, time
w = network.WLAN(network.STA_IF)
print('WIFI0', w.status(), w.ifconfig())
try:
    w.disconnect()
except Exception:
    pass
time.sleep_ms(300)
w.connect('BaconESP32-CAM', '12345678')
t = time.ticks_ms()
while w.status() != 1010 and time.ticks_diff(time.ticks_ms(), t) < 15000:
    time.sleep_ms(200)
print('WIFI1', w.status(), w.ifconfig(), 'ms', time.ticks_diff(time.ticks_ms(), t))
for i in range(3):
    s = socket.socket()
    s.settimeout(5)
    t = time.ticks_ms()
    try:
        s.connect(('192.168.4.1', 8888))
        print('CONN OK', i, time.ticks_diff(time.ticks_ms(), t))
        s.close()
        break
    except Exception as e:
        print('CONN ERR', i, repr(e), time.ticks_diff(time.ticks_ms(), t))
        s.close()
