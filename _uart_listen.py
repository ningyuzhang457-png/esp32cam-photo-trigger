# -*- coding: utf-8 -*-
"""相机端串口日志监听（只读）。

用法（在项目目录下）：
    python _uart_listen.py COMx
    python _uart_listen.py COMx 115200

接线（只看日志，不刷机）：
    USB-TTL  GND  <->  相机板 GND
    USB-TTL  RXD  <->  相机板 U0T (TX, GPIO1)
    （可选）USB-TTL TXD -> 相机板 U0R (RX, GPIO3)
    不要接 VCC；不要拉 IO0；TTL 电平选 3.3V。

Ctrl-C 退出。每行带秒数时间戳，UTF-8 解码失败用替代符不中断。
"""
import sys
import time

try:
    import serial
except ImportError:
    print("没有 pyserial，请用 F:/WorkBuddy/venvs/mp/Scripts/python.exe 运行")
    raise SystemExit(1)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    port = sys.argv[1]
    baud = int(sys.argv[2]) if len(sys.argv) > 2 else 115200
    s = serial.serial_for_url(port, baudrate=baud, timeout=0.2)
    print("listening %s @ %d  (Ctrl-C 退出)" % (port, baud))
    t0 = time.time()
    buf = b""
    try:
        while True:
            d = s.read(256)
            if not d:
                continue
            buf += d
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                txt = line.decode("utf-8", "replace").rstrip("\r")
                print("%7.2fs  %s" % (time.time() - t0, txt))
                sys.stdout.flush()
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        try:
            s.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
