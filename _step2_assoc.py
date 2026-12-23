import serial, time

def send_wait(s, line, timeout=10):
    s.write((line + '\r\n').encode())
    buf = b''
    t = time.time()
    while time.time() - t < timeout:
        d = s.read(4096)
        if d:
            buf += d
            if b'>>>' in buf:
                break
    return buf

s = serial.Serial('COM19', 115200, timeout=0.1)
s.reset_input_buffer()
out = b''

# 打开串口即软复位，尽早打断以拿到干净的 WiFi 驱动
a = time.time()
while time.time() - a < 0.15:
    d = s.read(4096)
    if d:
        out += d
for _ in range(10):
    s.write(b'\x03\r\n')
    time.sleep(0.08)
    d = s.read(4096)
    if d:
        out += d
    if b'>>>' in out:
        break

s.reset_input_buffer()
out += b'--- CLEAN WIFI ---\r\n'
out += send_wait(s, 'import network, time, socket; w=network.WLAN(network.STA_IF); w.active(False); time.sleep(1); w.active(True); time.sleep(1); print("READY", w.status())', 15)
out += send_wait(s, 'w.connect("BaconESP32-CAM", "12345678"); print("FIRED")', 15)
for i in range(15):
    time.sleep(0.5)
    out += send_wait(s, 'print(%d, w.status(), w.isconnected(), w.ifconfig()[0])' % i, 5)
    if b'192.168.4.2' in out.split(b'--- CLEAN WIFI ---')[-1]:
        break

if b'192.168.4.2' in out:
    out += send_wait(s, 's=socket.socket(); s.settimeout(3); t=time.ticks_ms(); s.connect(("192.168.4.1",8888)); print("DIRECT_TCP_OK", time.ticks_diff(time.ticks_ms(),t)); s.close()', 10)

s.close()
print(out.decode('utf-8', 'replace')[-7000:])
