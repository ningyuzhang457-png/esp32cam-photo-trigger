# -*- coding: utf-8 -*-
"""_flash_v16.py —— 一把烧完「C3 BOOT 键 → 遥控 ESP32-CAM 拍照」的两端固件。

用法（在 F:\\WorkBuddy\\项目\\04_摄像头触发拍照 下跑）：

    # 1) 先看两块板在哪个口
    python _flash_v16.py probe

    # 2) 烧 ESP32-CAM（MB 底板插 USB，CH340 一般是 COM5）
    python _flash_v16.py cam COM5

    # 3) 烧 C3 SuperMini（原生 USB，一般是 COM7 或别的口）
    python _flash_v16.py c3 COM7

★ 烧 C3 会覆盖它板载的 main.py（原来跑的是动作位置显示的 c3_node）。
  脚本会先把旧 main.py 备份成 main_bak_<时间>.py，要回退就把备份改回 main.py。
"""
import subprocess
import sys
import time
import os

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

MP = r'C:\Users\周紫炫\.workbuddy\binaries\python\envs\default\Scripts\mpremote.exe'
BASE = r'F:\WorkBuddy\项目\04_摄像头触发拍照'

CAM_SRC = os.path.join(BASE, 'esp32cam_v16.py')
C3_MAIN = os.path.join(BASE, 'c3_main.py')
C3_LIB = os.path.join(BASE, 'c3_boot_remote.py')


def mp(port, *args, timeout=60):
    cmd = [MP, 'connect', port] + list(args)
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return -1, '(超时：串口没回应 —— 板子没上电？口选错了？还有程序占着串口？)'
    return p.returncode, (p.stdout + p.stderr).decode('utf-8', 'replace')


def ports():
    try:
        import serial.tools.list_ports as lp
        return [(p.device, p.description) for p in lp.comports()]
    except Exception as e:
        print('枚举串口失败:', e)
        return []


def wake_repl(port):
    """硬复位 + 连续 Ctrl-C，抢在 main.py 阻塞之前抓住 REPL。

    ★ 这一步是必须的：旧固件的 srv.accept() 是阻塞的 C 调用，
      Ctrl-C 打断不了它 —— 板子一旦跑进主循环，mpremote 永远进不去。
      只有上电/复位那几秒里 main.py 还在执行 Python 字节码时，
      Ctrl-C 才能把它中断回 REPL。
    """
    try:
        import serial
        ser = serial.Serial(port, 115200, timeout=0.2)
    except Exception as e:
        print('    打开串口失败:', e)
        return False
    try:
        ser.dtr = False
        ser.rts = False
        time.sleep(0.2)
        ser.reset_input_buffer()
        ser.rts = True              # EN 拉低 = 复位
        time.sleep(0.15)
        ser.rts = False
        time.sleep(0.12)
        ser.reset_input_buffer()
        got = b''
        t0 = time.time()
        while time.time() - t0 < 6:
            ser.write(b'\x03')
            time.sleep(0.08)
            d = ser.read(4096)
            if d:
                got += d
                if b'>>>' in got:
                    break
        tail = got.decode('utf-8', 'replace').strip().splitlines()
        print('    中断结果: %s' % ('REPL ✓' if b'>>>' in got else '没抓到 REPL ✗'))
        if tail:
            for line in tail[-3:]:
                print('      |', line[:100])
        return b'>>>' in got
    finally:
        ser.close()


def probe():
    print('=' * 72)
    print('当前串口：')
    for dev, desc in ports():
        print('  %-6s %s' % (dev, desc))
    print('-' * 72)
    for dev, desc in ports():
        rc, out = mp(dev, 'fs', 'ls', timeout=20)
        ok = (rc == 0 and 'main.py' in out)
        print('  %-6s %s  ->  %s' % (dev, desc, 'MicroPython ✓' if ok else '没响应/不是 mpy'))
        if ok:
            for line in out.strip().splitlines()[:12]:
                print('        ', line.strip())
    print('=' * 72)


def backup(port, tag):
    name = 'main_bak_%s.py' % tag
    rc, out = mp(port, 'fs', 'cp', ':main.py', ':%s' % name, timeout=40)
    print('    备份 -> :%s   rc=%d %s' % (name, rc, out.strip()[:120]))
    return name


def push(port, local, remote, timeout=120):
    print('    写入 %s -> :%s  (%d 字节)' % (os.path.basename(local), remote,
                                           os.path.getsize(local)))
    t0 = time.time()
    rc, out = mp(port, 'fs', 'cp', local, ':%s' % remote, timeout=timeout)
    print('    rc=%d  用时 %.1fs  %s' % (rc, time.time() - t0, out.strip()[:150]))
    return rc == 0


def reset_and_log(port, seconds=8):
    print('[4] 软复位 ...')
    rc, out = mp(port, 'reset', timeout=25)
    print('    rc=%d %s' % (rc, out.strip()[:120]))
    print('[5] 读 %d 秒启动日志 ...' % seconds)
    time.sleep(1.2)
    try:
        import serial
        s = serial.Serial(port, 115200, timeout=0.3)
        buf = b''
        t0 = time.time()
        while time.time() - t0 < seconds:
            d = s.read(4096)
            if d:
                buf += d
        s.close()
        txt = buf.decode('utf-8', 'replace')
        print(txt[:3000] if txt.strip() else '    (没读到输出)')
    except Exception as e:
        print('    读串口失败:', e)


def flash_cam(port):
    print('=' * 72)
    print('[CAM] 目标 %s' % port)
    print('[0] 硬复位抢 REPL（旧固件 accept 阻塞，不抢进不去）...')
    wake_repl(port)
    time.sleep(0.6)
    print('[1] 探测 REPL ...')
    rc, out = mp(port, 'fs', 'ls')
    print(out.strip()[:600])
    if rc != 0 or 'main.py' not in out:
        print('!! 没摸到模块。检查板子是否上电 / 口是否选错 / 有没有别的程序占着串口')
        return False
    print('[OK] 连上了。')

    print('[2] 备份板载 main.py ...')
    backup(port, 'camv15_' + time.strftime('%m%d_%H%M'))

    print('[3] 写入 v16 ...')
    if not push(port, CAM_SRC, 'main.py'):
        return False

    print('[3b] 核对板载文件 ...')
    rc, out = mp(port, 'fs', 'ls')
    print(out.strip()[:600])

    reset_and_log(port, 9)
    print('=' * 72)
    return True


def flash_c3(port):
    print('=' * 72)
    print('[C3] 目标 %s' % port)
    print('[0] 硬复位抢 REPL（旧固件在跑循环，不抢进不去）...')
    wake_repl(port)
    time.sleep(0.6)
    print('[1] 探测 REPL ...')
    rc, out = mp(port, 'fs', 'ls')
    print(out.strip()[:900])
    if rc != 0 or 'main.py' not in out:
        print('!! 没摸到模块。检查板子是否上电 / 口是否选错 / 有没有别的程序占着串口')
        return False
    print('[OK] 连上了。')

    print('[2] 备份板载 main.py（原来是动作位置显示的 c3_node）...')
    backup(port, 'c3node_' + time.strftime('%m%d_%H%M'))

    print('[3] 写库文件 c3_boot_remote.py ...')
    if not push(port, C3_LIB, 'c3_boot_remote.py'):
        return False

    print('[4] 写入口 main.py ...')
    if not push(port, C3_MAIN, 'main.py'):
        return False

    print('[5] 核对板载文件 ...')
    rc, out = mp(port, 'fs', 'ls')
    print(out.strip()[:900])

    reset_and_log(port, 8)
    print('=' * 72)
    return True


if __name__ == '__main__':
    if len(sys.argv) < 2:
        print(__doc__)
        probe()
        sys.exit(0)
    what = sys.argv[1].lower()
    if what == 'probe':
        probe()
        sys.exit(0)
    if len(sys.argv) < 3:
        print('要带端口号，例如: python _flash_v16.py cam COM5')
        sys.exit(1)
    port = sys.argv[2].upper()
    ok = flash_cam(port) if what == 'cam' else flash_c3(port)
    sys.exit(0 if ok else 1)
