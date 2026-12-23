import network, socket, time
w = network.WLAN(network.STA_IF)
try:
    w.disconnect()
except Exception:
    pass
time.sleep_ms(400)
w.connect('BaconESP32-CAM', '12345678')
print('after connect status', w.status())
time.sleep_ms(300)
try:
    w.config(pm=0)
    print('pm set during assoc, status', w.status())
except Exception as e:
    print('pm err', repr(e))
t = time.ticks_ms()
while w.status() != 1010 and time.ticks_diff(time.ticks_ms(), t) < 12000:
    time.sleep_ms(100)
print('S1', w.status(), w.ifconfig(), time.ticks_diff(time.ticks_ms(), t))
for i in range(2):
    s = socket.socket(); s.settimeout(3); t = time.ticks_ms()
    try:
        s.connect(('192.168.4.1', 8888)); print('TCP OK', time.ticks_diff(time.ticks_ms(), t)); s.close()
    except Exception as e:
        print('TCP ERR', repr(e), time.ticks_diff(time.ticks_ms(), t)); s.close()
