# ============================================================
#  实时监控 S3 状态机 —— 通过 C6 串口中转
#
#  为什么需要它：
#    S3-CAM 模块自己没 USB 口，插到面包板上接传感器时，电脑连不上它。
#    但 C6 连着 S3 的热点收图，S3 的状态包会经 C6 打印到 C6 串口。
#    所以只要 C6 插在电脑上，读 C6 的串口 = 远程看到 S3 在干嘛。
#
#  用法：
#    1) C6 用 USB 线插电脑（供电 + 串口）
#    2) C6 已连上 S3 热点 BaconESP32-CAM
#    3) 跑本脚本，看屏幕上滚出的状态行
#
#  输出示例：
#    status: IDLE | LDR=8049 THR=26000 | MPU=NO vib=0
#    status: ARMED | LDR=768 THR=26000 | MPU=OK vib=12
#    status: BURST 1/3 | ...
#    status: LOCKED | ...
#
#  端口：C6 通常是 COM4（按你实际的改）
# ============================================================

import time
import serial

PORT = "COM4"
BAUD = 115200

print("监听 %s @ %d ... (Ctrl-C 退出)" % (PORT, BAUD))

while True:
    try:
        s = serial.Serial(PORT, BAUD, timeout=1)
        # 不改 DTR/RTS 时序，避免误触发 C6 复位
        try:
            s.setDTR(False)
            s.setRTS(False)
        except Exception:
            pass
        s.reset_input_buffer()
        print("已连接，等待 S3 状态 ...")
        while True:
            line = s.readline()
            if line:
                t = line.decode("utf-8", "replace").rstrip()
                if t:
                    print(t)
    except KeyboardInterrupt:
        print("退出")
        break
    except Exception as e:
        print("串口断开/重连中:", e)
        time.sleep(2)
