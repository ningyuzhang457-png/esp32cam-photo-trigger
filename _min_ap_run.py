import serial, time

s = serial.Serial('COM13', 115200, timeout=0.1)
s.reset_input_buffer()
out = b''

# 先复位释放旧 socket
s.write(b'\x03\r\n')
time.sleep(0.3)
s.reset_input_buffer()
s.write(b'import machine; machine.reset()\r\n')
time.sleep(0.35)

# 趁 main() 还没走到 serve() 就打断
for _ in range(10):
    s.write(b'\x03\r\n')
    time.sleep(0.08)
    d = s.read(4096)
    if d:
        out += d
    if b'>>>' in out:
        break

s.reset_input_buffer()
out += b'--- RUN MIN AP ---\r\n'
s.write(b"exec(open('_min_ap.py').read())\r\n")

t = time.time()
while time.time() - t < 50:
    d = s.read(4096)
    if d:
        out += d
s.close()
open('_min_ap_run.log', 'wb').write(out)
print('CAM BYTES', len(out))
print(out.decode('utf-8', 'replace')[-6000:])
