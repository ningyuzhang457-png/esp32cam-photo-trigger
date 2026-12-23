# -*- coding: utf-8 -*-
"""从电脑直接连相机热点，发 F 拍照，收一张图存盘。
绕开显示端，单独验证拍照端本身。需要电脑先连上 BaconESP32-CAM。
"""
import socket
import time

HOST = "192.168.4.1"
PORT = 8888
W, H = 240, 240
FRAME = W * H * 2

s = socket.socket()
s.settimeout(5)
print("connecting...")
try:
    s.connect((HOST, PORT))
    print("tcp ok")
except Exception as e:
    print("tcp FAIL", repr(e))
    raise SystemExit

# 发拍照
s.sendall(b"F")
print("sent F")

# 收：可能先来几个状态包(0x03+11)，直到收到照片 0x02
s.settimeout(15)
t0 = time.time()
while True:
    h = s.recv(1)
    if not h:
        print("closed")
        break
    if h[0] == 0x02:
        print("PHOTO header, reading", FRAME, "bytes...")
        buf = b""
        while len(buf) < FRAME:
            r = s.recv(FRAME - len(buf))
            if not r:
                break
            buf += r
        print("got", len(buf), "bytes in %.2fs" % (time.time() - t0))
        with open("capture_test.raw", "wb") as f:
            f.write(buf)
        print("saved capture_test.raw")
        break
    elif h[0] == 0x03:
        p = s.recv(11)
        print("stat", list(p[:5]))
    else:
        print("unknown", hex(h[0]))
s.close()
