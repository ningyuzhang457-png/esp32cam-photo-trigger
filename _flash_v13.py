# -*- coding: utf-8 -*-
"""_flash_v13.py —— 把 esp32cam_v13.py 写入 ESP32-CAM 板载 main.py，并读回启动日志。

前置条件：ESP32-CAM 的 U0T(黄) + U0R(蓝) 两根线接回 MB，模块上电，COM3 没被占用。
（改 main.py 不需要 IO0，也不需要按任何按键。）
"""
import subprocess
import sys
import time
import os

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

MP = r'C:\Users\周紫炫\.workbuddy\binaries\python\envs\default\Scripts\mpremote.exe'
PORT = 'COM3'
SRC = r'F:\WorkBuddy\项目\04_摄像头触发拍照\esp32cam_v13.py'


def mp(*args, timeout=45):
    cmd = [MP, 'connect', PORT] + list(args)
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return -1, '(超时：串口没回应 —— U0T/U0R 没接好，或模块没跑起来)'
    return p.returncode, (p.stdout + p.stderr).decode('utf-8', 'replace')


print('=' * 72)
print('[0] 探测 REPL ...')
rc, out = mp('fs', 'ls')
print(out.strip()[:900])
if rc != 0 or 'main.py' not in out:
    print('!! 没摸到模块。检查：① U0T(黄)/U0R(蓝) 是否接好  ② 模块是否上电  ③ 有没有别的程序占着 COM3')
    sys.exit(1)
print('[OK] 连上了。')

print('[1] 备份板载 main.py -> main_v12_backup.py ...')
rc, out = mp('fs', 'cp', ':main.py', ':main_v12_backup.py')
print('    rc=%d  %s' % (rc, out.strip()[:200]))

print('[2] 写入 v13（%d 字节）-> :main.py ...' % os.path.getsize(SRC))
t0 = time.time()
rc, out = mp('fs', 'cp', SRC, ':main.py', timeout=120)
print('    rc=%d  用时 %.1fs  %s' % (rc, time.time() - t0, out.strip()[:200]))

print('[3] 核对板载文件 ...')
rc, out = mp('fs', 'ls')
print(out.strip()[:900])

print('[4] 软复位，让新程序生效 ...')
rc, out = mp('reset', timeout=20)
print('    rc=%d  %s' % (rc, out.strip()[:200]))

print('[5] 读 6 秒启动日志 ...')
time.sleep(1.5)
try:
    import serial
    s = serial.Serial(PORT, 115200, timeout=0.3)
    buf = b''
    t0 = time.time()
    while time.time() - t0 < 6:
        d = s.read(4096)
        if d:
            buf += d
    s.close()
    print(buf.decode('utf-8', 'replace')[:2500])
except Exception as e:
    print('    读串口失败:', e)
print('=' * 72)
