import serial, time

def send_wait(s, line, timeout=18):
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

s = serial.Serial('COM19', 115200, timeout=0.2)
s.reset_input_buffer()
out = b''

# 打开串口触发软复位，等启动一小段后打断进 REPL
t = time.time()
while time.time() - t < 2.0:
    d = s.read(4096)
    if d:
        out += d
s.write(b'\x03\r\n')
t = time.time()
while time.time() - t < 1.0:
    d = s.read(4096)
    if d:
        out += d
    if b'>>>' in out:
        break

s.reset_input_buffer()
out += send_wait(s, 'import network, socket, time; w=network.WLAN(network.STA_IF); w.active(True); print("READY", w.status())', 15)
out += send_wait(s, 'w.connect("BaconESP32-CAM","12345678"); print("FIRED")', 15)
time.sleep(6)
out += send_wait(s, 'print("ST", w.status(), w.ifconfig())', 15)
out += send_wait(s, 's=socket.socket(); s.settimeout(3); t=time.ticks_ms(); s.connect(("192.168.4.1",8888)); print("DIRECT_TCP_OK", time.ticks_diff(time.ticks_ms(),t)); s.close()', 15)

s.close()
print(out.decode('utf-8', 'replace')[-7000:])
