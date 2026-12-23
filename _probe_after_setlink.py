import camapp, time, socket
w = camapp._wlan_obj()
print('S', w.status(), w.ifconfig())
camapp.set_link("正在连接", "建立数据通道", 2, top2=camapp.SERVER_IP)
time.sleep_ms(1200)
for i in range(2):
    s = socket.socket(); s.settimeout(3); t = time.ticks_ms()
    try:
        s.connect((camapp.SERVER_IP, camapp.SERVER_PORT)); print('TCP OK', time.ticks_diff(time.ticks_ms(), t)); s.close()
    except Exception as e:
        print('TCP ERR', repr(e), time.ticks_diff(time.ticks_ms(), t))
