# -*- coding: utf-8 -*-
"""_flash_v18.py —— 用普通 REPL + base64 分块把 esp32cam_v18.py 写进板载 main.py。

为什么不用 mpremote：它的 raw REPL 时序在这块板子上不稳（之前吃过亏）。
这套走普通 REPL，每块写完等 '>>>' 提示符，稳。

前置：ESP32-CAM 焊在自制板上，CH340 飞线到 COM17。
（改 main.py 不需要 IO0，不需要按任何键。）
"""
import base64
import sys
import time

import serial

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

PORT = 'COM17'
BAUD = 115200
SRC = r'F:\WorkBuddy\项目\04_摄像头触发拍照\esp32cam_v18.py'
DST = 'main.py'
BACKUP = 'main_bk_v18.py'
CHUNK = 400          # 必须是 4 的倍数
PROMPT = b'>>>'
BR = b'\x04'         # Ctrl-D 软复位


def open_port():
    s = serial.Serial()
    s.port = PORT
    s.baudrate = BAUD
    s.timeout = 0.2
    s.dtr = False          # 关键：不拉低，否则芯片被摁在复位态
    s.rts = False
    s.open()
    time.sleep(4.0)   # 开串口瞬间会把板子带复位，等它启完再打断
    return s


def read_until(s, marker, timeout=8.0):
    buf = b''
    t0 = time.time()
    while time.time() - t0 < timeout:
        d = s.read(4096)
        if d:
            buf += d
            if marker in buf:
                return buf
    return buf


def to_repl(s):
    """打断正在运行的程序，进 REPL。"""
    for _ in range(4):
        s.write(b'\x03')
        time.sleep(0.25)
    s.write(b'\r\n')
    time.sleep(0.4)
    return read_until(s, PROMPT, 4.0)


def run(s, code, timeout=8.0, echo=False):
    """发一行代码，等到 '>>>'，返回整段回显。"""
    s.write(code.encode('utf-8') + b'\r\n')
    out = read_until(s, PROMPT, timeout)
    if echo:
        print('    >', code[:90])
        txt = out.decode('utf-8', 'replace')
        for line in txt.splitlines():
            if line.strip() and line.strip() != code[:len(line.strip())]:
                print('      ', line.strip()[:160])
    return out


def main():
    src = open(SRC, encoding='utf-8').read()
    raw = src.encode('utf-8')
    b64 = base64.b64encode(raw).decode('ascii')
    chunks = [b64[i:i + CHUNK] for i in range(0, len(b64), CHUNK)]

    print('=' * 70)
    print('源文件 : %s' % SRC)
    print('体积   : %d 字节 -> base64 %d 字符 / %d 块' % (len(raw), len(b64), len(chunks)))
    print('=' * 70)

    s = open_port()
    print('[0] 打断程序进 REPL ...')
    out = to_repl(s)
    if PROMPT not in out:
        print('!! 进不去 REPL。回显：')
        print(out.decode('utf-8', 'replace')[:600])
        s.close()
        sys.exit(1)
    print('    [OK] REPL 到手')

    print('[1] 备份板载 main.py -> %s ...' % BACKUP)
    run(s, "import os")
    probe = run(s, "print('HASBK', 'yes' if '%s' in os.listdir() else 'no')" % BACKUP)
    has_bk = b'HASBK yes' in probe
    if has_bk:
        print('    已有备份，跳过')
    else:
        r = run(s, "os.rename('%s','%s') if '%s' in os.listdir() else print('NO_MAIN')"
                % (DST, BACKUP, DST))
        print('    ' + ('重命名完成' if b'NO_MAIN' not in r else '板载没有 main.py（全新写入）'))

    print('[2] 打开 main.py 准备写入 ...')
    run(s, "import binascii,gc")
    run(s, "f=open('%s','wb')" % DST)

    print('[3] 分块写入 %d 块 ...' % len(chunks))
    t0 = time.time()
    fail_at = None
    for i, c in enumerate(chunks):
        s.write(("f.write(binascii.a2b_base64('%s'))" % c).encode('ascii') + b'\r\n')
        out = read_until(s, PROMPT, 6.0)
        if b'Traceback' in out or b'Error' in out:
            fail_at = i
            print('    !! 第 %d 块出错：' % i)
            print(out.decode('utf-8', 'replace')[:400])
            break
        if (i + 1) % 20 == 0 or i + 1 == len(chunks):
            print('    ... %d/%d' % (i + 1, len(chunks)))
    if fail_at is not None:
        run(s, "f.close()")
        s.close()
        sys.exit(2)

    run(s, "f.close()")
    print('    写入完成，用时 %.1fs' % (time.time() - t0))

    print('[4] 核对板载文件 ...')
    r = run(s, "print('SZ', os.stat('%s')[6])" % DST)
    txt = r.decode('utf-8', 'replace')
    ok_size = False
    for line in txt.splitlines():
        if line.strip().startswith('SZ'):
            try:
                got = int(line.split()[1])
                print('    板载 main.py = %d 字节，本地 = %d 字节  %s'
                      % (got, len(raw), 'OK' if got == len(raw) else '不一致!'))
                ok_size = (got == len(raw))
            except Exception:
                pass

    print('[5] 编译检查 ...')
    r = run(s, "compile(open('%s').read(),'%s','exec')" % (DST, DST))
    txt = r.decode('utf-8', 'replace')
    if 'Traceback' in txt or 'SyntaxError' in txt:
        print('    !! 语法错误：')
        print(txt[:600])
    else:
        print('    [OK] 语法通过')

    print('[6] 软复位，跑新程序 ...')
    s.write(BR)
    time.sleep(2.0)
    buf = b''
    t0 = time.time()
    while time.time() - t0 < 9:
        d = s.read(4096)
        if d:
            buf += d
    print('-' * 70)
    print(buf.decode('utf-8', 'replace')[:3500])
    print('-' * 70)
    s.close()

    print('结论：size %s / 编译 %s'
          % ('匹配' if ok_size else '看上面', '见上'))


if __name__ == '__main__':
    main()
