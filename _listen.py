# 被动监听串口，不拉 DTR/RTS，不发任何字符 —— 不会复位板子
import sys, time, serial

port = sys.argv[1] if len(sys.argv) > 1 else 'COM19'
secs = float(sys.argv[2]) if len(sys.argv) > 2 else 25

p = serial.Serial()
p.port = port
p.baudrate = 115200
p.timeout = 0.2
p.dtr = False
p.rts = False
try:
    p.open()
except Exception as e:
    print('OPEN FAIL:', e)
    sys.exit(1)

print('[listening %s for %.0fs]' % (port, secs))
t0 = time.time()
buf = b''
while time.time() - t0 < secs:
    d = p.read(4096)
    if d:
        buf += d
        sys.stdout.write(d.decode('utf-8', 'replace'))
        sys.stdout.flush()
p.close()
print('\n[bytes=%d]' % len(buf))
