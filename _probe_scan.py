import network, time
w = network.WLAN(network.STA_IF)
for i in range(8):
    try:
        r = w.scan()
        print(i, 'status', w.status(), 'n', len(r), 'has', any((x[0].decode() if isinstance(x[0], bytes) else x[0]) == 'BaconESP32-CAM' for x in r))
    except Exception as e:
        print(i, 'scan err', repr(e))
    if i == 3:
        try: w.disconnect()
        except Exception as e: print('disc err', repr(e))
        time.sleep_ms(300)
        try: w.connect('BaconESP32-CAM', '12345678')
        except Exception as e: print('conn err', repr(e))
    time.sleep_ms(700)
print('final st', w.status(), w.ifconfig())
