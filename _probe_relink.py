import camapp, network, time, socket
camapp._SCANNER = camapp.ButtonScanner()
w = camapp._wlan_obj()
print('S0', w.status(), w.ifconfig())
try:
    w.disconnect()
except Exception:
    pass
camapp._nap(1200)
try:
    w.connect(camapp.AP_SSID, camapp.AP_PASS)
except Exception as e:
    print('conn exc', repr(e))
t = time.ticks_ms()
while w.status() != 1010 and time.ticks_diff(time.ticks_ms(), t) < 12000:
    camapp._nap(100)
print('S1', w.status(), w.ifconfig(), time.ticks_diff(time.ticks_ms(), t))
s = socket.socket(); s.settimeout(3); t = time.ticks_ms()
try:
    s.connect((camapp.SERVER_IP, camapp.SERVER_PORT)); print('TCP OK', time.ticks_diff(time.ticks_ms(), t)); s.close()
except Exception as e:
    print('TCP ERR', repr(e), time.ticks_diff(time.ticks_ms(), t))
