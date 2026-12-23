import camapp, time
w = camapp._wlan_obj()
print('st', w.status(), w.ifconfig(), 'pm', w.config('pm'))
for i in range(2):
    s = camapp._tcp_open(3)
    print('tcp_open ->', s)
    if s:
        s.close()
    time.sleep_ms(300)
