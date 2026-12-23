import camapp, st7789, backlight, time, socket, network
w = network.WLAN(network.STA_IF)
print('S', w.status(), w.ifconfig())
camapp.lcd = st7789.ST7789()
camapp.lcd.fill(0)
backlight.init(5)
camapp.set_top("开机", "相机接收端", 0, force=True)
camapp.draw_bottom()
camapp.draw_main_hint(force=True)
print('drew, now tcp')
for i in range(2):
    s = socket.socket(); s.settimeout(3); t = time.ticks_ms()
    try:
        s.connect((camapp.SERVER_IP, camapp.SERVER_PORT)); print('TCP OK', time.ticks_diff(time.ticks_ms(), t)); s.close()
    except Exception as e:
        print('TCP ERR', repr(e), time.ticks_diff(time.ticks_ms(), t))
    time.sleep_ms(400)
