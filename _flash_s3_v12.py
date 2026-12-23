# -*- coding: utf-8 -*-
"""_flash_s3_v12.py —— 把 s3cam_streamer_v12.py 用普通 REPL + base64 分块写进 S3 板载 main.py。

为什么不用 mpremote：这块板（CH343）raw REPL 时序不稳，以前吃过亏。
这套走普通 REPL，每块等 '>>>'，稳。

前置：S3 插 Type-C 到电脑，COM8 空闲。
（改 main.py 不用按 BOOT，不用拉 IO0。）
回滚：板上已把原 main.py 改名为 main_v10_backup.py，用
      os.rename('main_v10_backup.py','main.py') 即可退回 v10。
"""
import base64
import sys
import time

import serial

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

PORT = 'COM8'
BAUD = 115200
SRC = r'F:\WorkBuddy\项目\s3cam_streamer_v12.py'
DST = 'main.py'
BACKUP = 'main_v10_backup.py'
CHUNK = 400
PROMPT = b'>>>'
BR = b'\x04'


def open_port():
    s = serial.Serial()
    s.port = PORT
    s.baudrate = BAUD
    s.timeout = 0.2
    s.dtr = False
    s.rts = False
    s.open()
    time.sleep(0.4)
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
    for _ in range(4):
        s.write(b'\x03')
        time.sleep(0.25)
    s.write(b'\r\n')
    time.sleep(0.4)
    return read_until(s, PROMPT, 4.0)


def run(s, code, timeout=8.0):
    s.write(code.encode('utf-8') + b'\r\n')
    return read_until(s, PROMPT, timeout)


def main():
    src = open(SRC, encoding='utf-8').read()
    raw = src.encode('utf-8')
    b64 = base64.b64encode(raw).decode('ascii')
    chunks = [b64[i:i + CHUNK] for i in range(0, len(b64), CHUNK)]

    print('=' * 66)
    print('源文件 : %s' % SRC)
    print('体积   : %d 字节 -> base64 %d 字符 / %d 块' % (len(raw), len(b64), len(chunks)))
    print('=' * 66)

    s = open_port()
    print('[0] 打断程序进 REPL ...')
    out = to_repl(s)
    if PROMPT not in out:
        print('!! 进不去 REPL：')
        print(out.decode('utf-8', 'replace')[:600])
        s.close()
        sys.exit(1)
    print('    [OK]')

    print('[1] 备份板载 main.py -> %s ...' % BACKUP)
    run(s, "import os")
    probe = run(s, "print('HASBK', 'yes' if '%s' in os.listdir() else 'no')" % BACKUP)
    if b'HASBK yes' in probe:
        print('    已有备份，跳过')
    else:
        r = run(s, "os.rename('%s','%s') if '%s' in os.listdir() else print('NO_MAIN')"
                % (DST, BACKUP, DST))
        print('    ' + ('重命名完成' if b'NO_MAIN' not in r else '板上没有 main.py'))

    print('[2] 打开 main.py ...')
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

    print('[4] 核对体积 ...')
    r = run(s, "print('SZ', os.stat('%s')[6])" % DST)
    txt = r.decode('utf-8', 'replace')
    ok_size = False
    for line in txt.splitlines():
        if line.strip().startswith('SZ'):
            try:
                got = int(line.split()[1])
                ok_size = (got == len(raw))
                print('    板载 %d / 本地 %d  %s'
                      % (got, len(raw), 'OK' if ok_size else '不一致!'))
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

    print('[6] 软复位，跑 v11 ...')
    s.write(BR)
    time.sleep(2.0)
    buf = b''
    t0 = time.time()
    while time.time() - t0 < 10:
        d = s.read(4096)
        if d:
            buf += d
    print('-' * 66)
    print(buf.decode('utf-8', 'replace')[:4000])
    print('-' * 66)
    s.close()
    print('结论：体积 %s' % ('匹配' if ok_size else '看上面'))


if __name__ == '__main__':
    main()
