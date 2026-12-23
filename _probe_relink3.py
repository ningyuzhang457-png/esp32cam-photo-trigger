import camapp, time
camapp._SCANNER = camapp.ButtonScanner()
w = camapp._wlan_obj()
print('S0', w.status(), w.ifconfig())
t = time.ticks_ms()
ok = camapp._relink(w)
print('relink ->', ok, 'st', w.status(), w.ifconfig(), 'ms', time.ticks_diff(time.ticks_ms(), t))
