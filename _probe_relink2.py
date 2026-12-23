import camapp, socket, time
camapp._SCANNER = camapp.ButtonScanner()
w = camapp._wlan_obj()
print('S0', w.status(), w.ifconfig())
ok = camapp._relink(w)
print('relink ->', ok, 'st', w.status(), w.ifconfig())
s = socket.socket(); s.settimeout(3); t = time.ticks_ms()
try:
    s.connect((camapp.SERVER_IP, camapp.SERVER_PORT)); print('TCP OK', time.ticks_diff(time.ticks_ms(), t)); s.close()
except Exception as e:
    print('TCP ERR', repr(e), time.ticks_diff(time.ticks_ms(), t))
