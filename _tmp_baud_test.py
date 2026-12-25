import serial, time, re

def test(baud):
    s = serial.Serial('COM19', baud, timeout=0.05)
    time.sleep(0.2)
    s.write(b'\x03'); time.sleep(0.2)
    s.reset_input_buffer()
    line = "import time;s='A'*2560;t=time.ticks_ms();[print(s) for _ in range(15)];print('DT',time.ticks_diff(time.ticks_ms(),t))\r\n"
    s.write(line.encode())
    t0 = time.time(); buf = b''
    while time.time() - t0 < 20:
        d = s.read(65536)
        if d:
            buf += d
            if b'DT ' in buf and buf.rstrip().endswith(b'>>>'):
                break
    dt = time.time() - t0
    m = re.search(rb'DT (\d+)', buf)
    print('baud', baud, 'elapsed %.2fs' % dt, 'board_DT', m.group(1).decode() if m else None, 'bytes', len(buf))
    s.close()
    time.sleep(0.5)

for b in (115200, 921600, 2000000):
    try:
        test(b)
    except Exception as e:
        print('ERR', b, repr(e))
