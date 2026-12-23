# -*- coding: utf-8 -*-
"""_raw_upload.py —— 不依赖 mpremote 的 MicroPython 文件上传（纯串口 raw REPL）

为什么要有这个：ESP32-CAM 的旧固件阻塞在 srv.accept()，Ctrl-C 打断不了；
而 mpremote 重新打开串口时会动 DTR/RTS，把板子又拉回复位 → 又跑进 main.py → 永远进不去。
这里全程只用 pyserial：复位 → 连打 Ctrl-C 抢 REPL → Ctrl-A 进 raw REPL → base64 分块写文件。

用法：
    python _raw_upload.py COM5 esp32cam_v16.py main.py
    python _raw_upload.py COM5 esp32cam_v16.py main.py --noreset
"""
import base64
import os
import sys
import time

sys.stdout.reconfigure(encoding='utf-8', errors='replace')


def open_port(port, baud=115200):
    import serial
    # write_timeout 必须给：原生 USB CDC 的板子（ESP32-C6/C3）在板子不读的时候
    # 主机侧发送缓冲会满，write() 会永久阻塞 —— 表现就是"卡住不动、连超时都不走"。
    ser = serial.Serial(port, baud, timeout=0.15, write_timeout=0.4)
    ser.dtr = False
    ser.rts = False
    return ser


def hard_reset(ser, hold=0.15):
    ser.rts = True
    time.sleep(hold)
    ser.rts = False


def drain(ser, secs=0.6, limit=400000):
    """把串口缓冲读空。

    ★ 为什么必须有：ESP32-C6/C3 是原生 USB CDC。板子不停 print，
      主机没人读 → 驱动缓冲满 → 板子端 print 阻塞 → 不再接收主机数据
      → 主机 write() 超时。先读空缓冲，板子才能重新收东西。
    """
    buf = b''
    t0 = time.time()
    while time.time() - t0 < secs and len(buf) < limit:
        d = ser.read(8192)
        if not d:
            break
        buf += d
    return buf


def grab_repl(ser, secs=7.0, reset=True):
    """复位 + 连续 Ctrl-C，抢在 main.py 阻塞之前抓住 REPL。"""
    if reset:
        try:
            ser.reset_input_buffer()
        except Exception:
            pass
        hard_reset(ser)
        time.sleep(0.12)
    got = b''
    t0 = time.time()
    while time.time() - t0 < secs:
        # 每一轮先读干净（CDC 板卡在 print 上时，不读它就没法接收）
        try:
            while True:
                d = ser.read(8192)
                if not d:
                    break
                got += d
        except Exception:
            pass
        if b'>>>' in got:
            return True, got
        try:
            ser.write(b'\x03')
        except Exception:
            # 写不进去 = 主机缓冲满 = 板子还在卡，读一会儿再来
            time.sleep(0.1)
            continue
        time.sleep(0.08)
        d = ser.read(4096)
        if d:
            got += d
            if b'>>>' in got:
                return True, got
    return False, got


def enter_raw(ser):
    drain(ser, 0.35)
    try:
        ser.write(b'\x01')
    except Exception as e:
        print('    !! 发 Ctrl-A 失败:', e)
        return False
    got = b''
    t0 = time.time()
    while time.time() - t0 < 3:
        d = ser.read(512)
        if d:
            got += d
            if b'raw REPL' in got:
                return True
        else:
            time.sleep(0.05)
    print('    !! 进 raw REPL 失败:', got[-200:])
    return False


def exec_raw(ser, code, timeout=10.0):
    payload = code.encode() + b'\x04'
    for _attempt in range(3):
        try:
            ser.reset_input_buffer()
        except Exception:
            pass
        try:
            ser.write(payload)
            break
        except Exception:
            # 主机缓冲满（板子卡在 print）→ 读空再来
            drain(ser, 0.3)
            time.sleep(0.08)
    else:
        return b'', b'write timeout'
    buf = b''
    t0 = time.time()
    while time.time() - t0 < timeout:
        d = ser.read(4096)
        if d:
            buf += d
            if buf.count(b'\x04') >= 2:
                break
    parts = buf.split(b'\x04')
    out = parts[0] if parts else b''
    err = parts[1] if len(parts) > 1 else b''
    return out, err


def put_file(ser, local, remote, chunk=768):
    data = open(local, 'rb').read()
    b64 = base64.b64encode(data).decode()
    chunks = [b64[i:i + chunk] for i in range(0, len(b64), chunk)]
    print('    写入 :%s  %d 字节 → %d 块' % (remote, len(data), len(chunks)))

    out, err = exec_raw(ser, "f=open('%s','wb')" % remote)
    if err.strip():
        print('    !! 打开失败:', err[:200].decode('utf-8', 'replace'))
        return False

    t0 = time.time()
    for i, c in enumerate(chunks):
        code = "f.write(__import__('binascii').a2b_base64('%s'))" % c
        out, err = exec_raw(ser, code, timeout=12.0)
        if err.strip():
            print('    !! 第 %d/%d 块失败: %s'
                  % (i + 1, len(chunks), err[:200].decode('utf-8', 'replace')))
            return False
        if (i + 1) % 20 == 0:
            print('      ... %d/%d  %.1fs' % (i + 1, len(chunks), time.time() - t0))

    out, err = exec_raw(ser, "f.close();import os;print(os.stat('%s')[6])" % remote)
    size = out.decode('utf-8', 'replace').replace('OK', '').strip()
    print('    完成 用时 %.1fs  板载大小=%s (本地 %d)' % (time.time() - t0, size, len(data)))
    return size == str(len(data))


def ls(ser):
    out, err = exec_raw(ser, "import os;[print(f[0], f[3]) for f in os.ilistdir()]")
    txt = out.decode('utf-8', 'replace').replace('OK', '').strip()
    print('    板载文件：')
    for line in txt.splitlines():
        if line.strip():
            print('      ', line.strip())


def soft_reset(ser):
    try:
        exec_raw(ser, "import machine;machine.soft_reset()", timeout=3.0)
    except Exception:
        pass


def read_log(port, seconds=8, baud=115200):
    import serial
    time.sleep(0.6)
    try:
        s = serial.Serial(port, baud, timeout=0.3)
        s.dtr = False
        s.rts = False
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


def main():
    if len(sys.argv) < 4:
        print(__doc__)
        return 1
    port, local, remote = sys.argv[1].upper(), sys.argv[2], sys.argv[3]
    do_reset = '--noreset' not in sys.argv

    if not os.path.exists(local):
        print('本地文件不存在:', local)
        return 1

    print('=' * 72)
    print('[1] %s 打开串口，抢 REPL ...' % port)
    ser = open_port(port)
    try:
        ok, got = grab_repl(ser, reset=do_reset)
        print('    REPL: %s' % ('✓' if ok else '✗'))
        if not ok:
            for line in got.decode('utf-8', 'replace').strip().splitlines()[-4:]:
                print('      |', line[:110])
            return 1

        print('[2] 进 raw REPL ...')
        if not enter_raw(ser):
            return 1

        print('[3] 上传 ...')
        if not put_file(ser, local, remote):
            return 1

        print('[4] 核对 ...')
        ls(ser)

        print('[5] 软复位，跑新程序 ...')
        soft_reset(ser)
    finally:
        try:
            ser.close()
        except Exception:
            pass

    print('[6] 读 %d 秒启动日志 ...' % 9)
    read_log(port, 9)
    print('=' * 72)
    return 0


if __name__ == '__main__':
    sys.exit(main())
