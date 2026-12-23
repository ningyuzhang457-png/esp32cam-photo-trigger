import network, socket, time
w = network.WLAN(network.STA_IF)
print('S0', w.status(), w.ifconfig(), 'pm=', w.config('pm'))
try:
    w.disconnect()
except Exception:
    pass
time.sleep_ms(400)
w.connect('BaconESP32-CAM', '12345678')
t = time.ticks_ms()
while w.status() != 1010 and time.ticks_diff(time.ticks_ms(), t) < 15000:
    time.sleep_ms(100)
print('S1', w.status(), w.ifconfig(), 'ms', time.ticks_diff(time.ticks_ms(), t))
s = socket.socket(); s.settimeout(3); t = time.ticks_ms()
try:
    s.connect(('192.168.4.1', 8888)); print('TCP1 OK', time.ticks_diff(time.ticks_ms(), t)); s.close()
except Exception as e:
    print('TCP1 ERR', repr(e), time.ticks_diff(time.ticks_ms(), t)); s.close()
try:
    w.config(pm=0)
    print('pm set ->', w.config('pm'))
except Exception as e:
    print('pm err', repr(e))
for i in range(3):
    s = socket.socket(); s.settimeout(3); t = time.ticks_ms()
    try:
        s.connect(('192.168.4.1', 8888)); print('TCP2 OK', time.ticks_diff(time.ticks_ms(), t)); s.close()
    except Exception as e:
        print('TCP2 ERR', repr(e), time.ticks_diff(time.ticks_ms(), t)); s.close()
