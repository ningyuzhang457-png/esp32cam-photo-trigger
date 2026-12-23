"""_read_log.py —— 硬复位板子并读串口日志（只读，不改板载文件）"""
import serial, time, sys, io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

PORT = sys.argv[1] if len(sys.argv) > 1 else "COM5"
SECS = float(sys.argv[2]) if len(sys.argv) > 2 else 12.0

ser = serial.Serial(PORT, 115200, timeout=0.2)
ser.dtr = False
ser.rts = False
time.sleep(0.2)

NORS = "--noreset" in sys.argv

# 硬复位：RTS 接 EN，拉低 = 复位，释放 = 启动
if not NORS:
    ser.rts = True
    time.sleep(0.15)
    ser.rts = False

buf = b""
t0 = time.time()
while time.time() - t0 < SECS:
    d = ser.read(4096)
    if d:
        buf += d

ser.close()
print(buf.decode("utf-8", "replace"))
print("=== 读取结束（%d 字节）===" % len(buf))
