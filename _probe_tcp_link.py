import serial, time

lines = [
    "import socket, time",
    "s=socket.socket()",
    "s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)",
    "s.bind(('0.0.0.0',8888))",
    "s.listen(2)",
    "s.settimeout(1.0)",
    "print('PROBE_LISTEN')",
    "for i in range(10):",
    "    try:",
    "        c,a=s.accept()",
    "        print('PROBE_GOT',a)",
    "        c.close()",
    "        break",
    "    except Exception as e:",
    "        pass",
    "s.close()",
    "print('PROBE_END')",
    "",
]

s = serial.Serial('COM13', 115200, timeout=0.2)
s.reset_input_buffer()
for ln in lines:
    s.write((ln + '\r\n').encode())
    time.sleep(0.06)
t = time.time()
buf = b''
while time.time() - t < 16:
    d = s.read(4096)
    if d:
        buf += d
s.close()
print('BYTES', len(buf))
print(buf.decode('utf-8', 'replace')[-6000:])
