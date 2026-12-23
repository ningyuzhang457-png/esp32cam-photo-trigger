# 同时抓 S3 与 C6 串口，验证 S3 是否 accept 了 C6 的新连接
import serial, time, threading


def dump(port, label, secs, out):
    try:
        s = serial.Serial(port, 115200, timeout=0.2)
    except Exception as e:
        out[label] = "OPEN ERR: %s" % e
        return
    s.reset_input_buffer()
    end = time.time() + secs
    buf = b""
    while time.time() < end:
        c = s.read(1024)
        if c:
            buf += c
    s.close()
    out[label] = buf.decode("utf-8", "replace")


# 复位 S3（CH340 走 DTR/RTS）
try:
    r = serial.Serial("COM5", 115200, timeout=0.5)
    r.setDTR(False)
    r.setRTS(True)
    time.sleep(0.1)
    r.setRTS(False)
    time.sleep(0.1)
    r.setDTR(True)
    r.close()
except Exception as e:
    print("reset err:", e)

out = {}
t1 = threading.Thread(target=dump, args=("COM5", "S3", 42, out))
t2 = threading.Thread(target=dump, args=("COM4", "C6", 42, out))
t1.start()
t2.start()
t1.join()
t2.join()

print("=" * 22, "S3", "=" * 22)
print(out.get("S3", "")[-2600:])
print("=" * 22, "C6", "=" * 22)
print(out.get("C6", "")[-2600:])
