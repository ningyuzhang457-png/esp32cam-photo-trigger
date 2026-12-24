import network, socket, time

AP_PWD = "34" + "188365"

w = network.WLAN(network.STA_IF)
w.active(True)
try:
    w.disconnect()
except Exception:
    pass
time.sleep_ms(300)
t = time.ticks_ms()
w.connect("BaconESP32-CAM", AP_PWD)
for _ in range(100):
    if w.isconnected():
        break
    time.sleep_ms(100)
print("WIFI", w.status(), w.ifconfig(), "ms=", time.ticks_diff(time.ticks_ms(), t))

s = socket.socket()
s.settimeout(5)
t = time.ticks_ms()
try:
    s.connect(("192.168.4.1", 8888))
    print("TCP OK ms=", time.ticks_diff(time.ticks_ms(), t))
    s.close()
except Exception as e:
    print("TCP FAIL ms=", time.ticks_diff(time.ticks_ms(), t), repr(e))
    try:
        s.close()
    except Exception:
        pass
