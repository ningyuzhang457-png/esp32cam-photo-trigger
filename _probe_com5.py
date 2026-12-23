"""_probe_com5.py —— 连上 COM5，打断当前程序，看板子现状（只读，不改任何文件）"""
import serial, time

PORT = "COM5"
BAUD = 115200

ser = serial.Serial(PORT, BAUD, timeout=0.3)
time.sleep(0.4)
ser.reset_input_buffer()


def talk(s, wait=1.2):
    ser.write((s + "\r\n").encode())
    time.sleep(0.35)
    out = b""
    t0 = time.time()
    while time.time() - t0 < wait:
        n = ser.in_waiting
        if n:
            out += ser.read(n)
            t0 = time.time()
        else:
            time.sleep(0.04)
    return out.decode("utf-8", "replace")


# Ctrl-C 两次打断正在跑的 main.py，再回车拿提示符
ser.write(b"\r\n\x03\x03")
time.sleep(0.7)
ser.reset_input_buffer()

CHECK = [
    "import sys;print('IMPL=',sys.implementation)",
    "import os;print('FILES=',os.listdir())",
    "print('SIZE_main=',os.stat('main.py')[6] if 'main.py' in os.listdir() else -1)",
    "import machine;print('FREQ=',machine.freq())",
    "import gc;print('MEM=',gc.mem_free())",
    "print('PWM_OK=', hasattr(machine,'PWM'))",
]

for c in CHECK:
    print(">>> " + c)
    r = talk(c)
    print(r.strip()[:600])
    print("-" * 50)

ser.close()
print("done")
