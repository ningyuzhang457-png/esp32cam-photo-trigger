import serial, time

code_lines = [
    "import network, socket, time",
    "ap = network.WLAN(network.AP_IF)",
    "ap.active(True)",
    "time.sleep_ms(300)",
    "try:",
    "    ap.config(essid='BaconESP32-CAM', password='12345678', authmode=3, channel=1)",
    "except Exception as e:",
    "    print('CFG_RETRY', repr(e))",
    "    ap.config(essid='BaconESP32-CAM', password='12345678', authmode=3)",
    "time.sleep_ms(300)",
    "print('AP', ap.ifconfig(), ap.config('ssid'), ap.config('authmode'))",
    "s = socket.socket()",
    "s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)",
    "s.bind(('0.0.0.0', 8888))",
    "s.listen(2)",
    "print('listening 8888')",
    "while True:",
    "    c, addr = s.accept()",
    "    print('accept', addr)",
    "    c.send(b'OK\\n')",
    "    c.close()",
]

def send_wait(s, line, timeout=3):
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

s = serial.Serial('COM13', 115200, timeout=0.2)
s.reset_input_buffer()
s.write(b'\x03\r\n')
time.sleep(0.4)
s.reset_input_buffer()

out = send_wait(s, "f=open('_min_ap.py','w')")
for ln in code_lines:
    out += send_wait(s, "f.write(%r)" % (ln + '\n'))
out += send_wait(s, "f.close()")
out += b'--- RUN ---\r\n'
s.write(b"exec(open('_min_ap.py').read())\r\n")

t = time.time()
while time.time() - t < 55:
    d = s.read(4096)
    if d:
        out += d
s.close()
open('_min_ap_test.log', 'wb').write(out)
print('CAM BYTES', len(out))
print(out.decode('utf-8', 'replace')[-6000:])
