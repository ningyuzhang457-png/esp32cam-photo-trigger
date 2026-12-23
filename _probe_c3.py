# -*- coding: utf-8 -*-
"""开 debug.on 抓 C3 的真实启动日志，看完立刻关掉。

为什么这么绕：camapp 默认一声不吭（原生 USB 拔线会卡死，这是铁律）。
要看它到底卡在哪，只能临时打开 debug.on。

安全收尾：读完马上删 debug.on 并复位，不留隐患。
"""
import subprocess
import sys
import time

import serial

MP = r"F:\WorkBuddy\venvs\mp\Scripts\mpremote.exe"
PORT = sys.argv[1] if len(sys.argv) > 1 else "COM15"
SECONDS = float(sys.argv[2]) if len(sys.argv) > 2 else 25.0


def mprun(*args):
    p = subprocess.run([MP, "connect", PORT] + list(args),
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()


print("=== 1. 打开 debug.on ===")
rc, out = mprun("fs", "touch", "debug.on")
print("   rc=%d %s" % (rc, out[:200]))

print("=== 2. 复位（程序开始跑，开始往 USB 打日志）===")
rc, out = mprun("reset")
print("   rc=%d %s" % (rc, out[:200]))

print("=== 3. 等端口重新枚举 ===")
time.sleep(3)

try:
    s = serial.Serial(PORT, 115200, timeout=0.5)
except Exception as e:
    print("   打不开串口: %r" % e)
    sys.exit(1)

print("=== 4. 抓 %.0f 秒日志 ===" % SECONDS)
end = time.time() + SECONDS
buf = b""
while time.time() < end:
    d = s.read(4096)
    if d:
        buf += d
s.close()

txt = buf.decode("utf-8", "replace")
print()
print("----- 收到 %d 字节 -----" % len(buf))
print(txt if txt.strip() else "(一个字都没有)")

print()
print("=== 5. 收尾：删 debug.on + 复位 ===")
mprun("rm", "debug.on")
mprun("reset")
print("   已恢复静默模式")