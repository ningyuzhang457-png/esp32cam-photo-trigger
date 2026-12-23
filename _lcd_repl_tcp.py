import serial, time

s = serial.Serial('COM19', 115200, timeout=0.2)
s.reset_input_buffer()
s.write(b'\x03\r\n')
time.sleep(0.4)
s.reset_input_buffer()

cmd1 = ("import network, socket, time; "
        "w=network.WLAN(network.STA_IF); w.active(True); "
        "w.disconnect(); time.sleep_ms(300); "
        "w.connect('BaconESP32-CAM','12345678'); "
        "print('FIRED', w.status())\r\n")
s.write(cmd1.encode())
time.sleep(4.0)

cmd2 = ("print('ST', w.status(), w.ifconfig()); "
        "s=socket.socket(); s.settimeout(3); "
        "t=time.ticks_ms(); "
        "s.connect(('192.168.4.1',8888)); "
        "print('DIRECT_TCP_OK', time.ticks_diff(time.ticks_ms(),t)); "
        "s.close()\r\n")
s.write(cmd2.encode())

t = time.time()
buf = b''
while time.time() - t < 10:
    d = s.read(4096)
    if d:
        buf += d
s.close()
print(buf.decode('utf-8', 'replace')[-5000:])
