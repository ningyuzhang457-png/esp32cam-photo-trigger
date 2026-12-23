# -*- coding: utf-8 -*-
"""_probe_c6.py —— 探接收端（C6 屏）能不能进 REPL。

为什么单独写：屏端程序阻塞在 socket 等待时，Ctrl+C 未必打得断。
这个脚本把"打不断"和"打得断"两种情况都摸清楚，输出判断依据。

用法：
    python _probe_c6.py COM4
"""
import sys
import time

import serial

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PORT = sys.argv[1] if len(sys.argv) > 1 else "COM4"
BAUD = 115200


def open_port():
    s = serial.Serial()
    s.port = PORT
    s.baudrate = BAUD
    s.timeout = 0.2
    s.dtr = False          # ★ 不碰 DTR/RTS，一碰就复位板子
    s.rts = False
    s.open()
    time.sleep(0.3)
    return s


def drain(s, secs):
    buf = b""
    t0 = time.time()
    while time.time() - t0 < secs:
        d = s.read(4096)
        if d:
            buf += d
    return buf


def read_until(s, marker, timeout):
    buf = b""
    t0 = time.time()
    while time.time() - t0 < timeout:
        d = s.read(4096)
        if d:
            buf += d
            if marker in buf:
                return buf
    return buf


def main():
    print("=" * 60)
    print("探测 %s" % PORT)
    print("=" * 60)
    s = open_port()

    print("\n[1] 先不动，看它自己在说什么（3 秒）...")
    quiet = drain(s, 3.0)
    txt = quiet.decode("utf-8", "replace")
    print("  收到 %d 字节" % len(quiet))
    if txt.strip():
        for line in txt.splitlines()[:12]:
            print("    | " + line.strip()[:90])
    else:
        print("    （完全没输出 —— 程序可能在阻塞等待，或者板子没跑起来）")

    print("\n[2] 连发 Ctrl+C（最多 6 次，每次间隔 300ms）...")
    got_prompt = False
    for i in range(6):
        s.write(b"\x03")
        time.sleep(0.3)
        r = s.read(4096)
        if r:
            t = r.decode("utf-8", "replace")
            if ">>>" in t:
                got_prompt = True
                break
            tail = t.strip().splitlines()[-1:] if t.strip() else []
            print("    第%d次回应: %s" % (i + 1, tail[0][:80] if tail else "(空)"))
    s.write(b"\r\n")
    time.sleep(0.3)
    r = read_until(s, b">>>", 2.0)
    if b">>>" in r:
        got_prompt = True

    if not got_prompt:
        print("\n  ✗ 进不去 REPL —— Ctrl+C 打不断")
        print("    说明程序卡在不响应中断的阻塞调用里（socket 等待/硬件阻塞）")
        print("    下一步只能硬来：esptool 整片擦除后重刷 MicroPython 固件")
        s.close()
        sys.exit(1)

    print("\n  ✓ 进了 REPL（>>>）")

    print("\n[3] 看板子上有什么 ...")
    s.write(b"import os,sys\r\n")
    time.sleep(0.4)
    s.write(b"print('VER', sys.implementation.version)\r\n")
    time.sleep(0.4)
    s.write(b"print('FILES', os.listdir())\r\n")
    time.sleep(0.6)
    r = read_until(s, b">>>", 4.0)
    print("    " + r.decode("utf-8", "replace").replace("\r\n", "\n    ")[:1200])

    print("\n[4] 看 main.py 多大 ...")
    s.write(b"print('SZ', os.stat('main.py')[6] if 'main.py' in os.listdir() else -1)\r\n")
    time.sleep(0.6)
    r = read_until(s, b">>>", 3.0)
    print("    " + r.decode("utf-8", "replace").replace("\r\n", "\n    ")[:400])

    s.close()
    print("\n" + "=" * 60)
    print("能进 REPL = 屏端程序可以改，不用擦 flash，可以走方案③。")


if __name__ == "__main__":
    main()
