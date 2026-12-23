# -*- coding: utf-8 -*-
"""_flash_batch.py —— 批量烧录：一次插 N 块板，全自动挨个烧。

用法：
    python _flash_batch.py probe                 只探测身份，不烧
    python _flash_batch.py cam                   给所有 MicroPython 口烧 CAM 固件
    python _flash_batch.py cam --ports COM5,COM7 只烧指定口
    python _flash_batch.py cam --backup          烧前把板载 main.py 备份一份

★ 批量烧录三个前置条件（不满足就会莫名其妙失败）：
   ① **有源 USB Hub（带独立电源）**。ESP32-CAM 拍照瞬间 300mA+，
      无源 Hub 一带多就掉压重启，表现为"烧到一半失联"。
   ② 每块板一条**能传数据**的线（很多短线只有电源两芯）。
   ③ 烧完先断电，别一堆板同时上电 —— 它们开着同名 AP
      "BaconESP32-CAM"，会互相抢、互相干扰。

★ 为什么走 raw REPL 而不是 mpremote：
  旧的阻塞型固件（卡在 srv.accept()）Ctrl-C 打断不了，
  而 mpremote 重开串口会动 DTR/RTS 把板子拉回复位 → 又跑回 main.py
  → 永远进不去。详见 _raw_upload.py 里的说明。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _raw_upload as R

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

BASE = os.path.dirname(os.path.abspath(__file__))
TARGETS = {
    'cam': (os.path.join(BASE, 'esp32cam_v16.py'), 'CAM'),
    'c3':  (os.path.join(BASE, 'c3_boot_remote.py'), 'C3'),
}


def com_ports():
    try:
        import serial.tools.list_ports as lp
        out = [(p.device, p.description, p.hwid or '') for p in lp.comports()]
        return sorted(out, key=lambda x: int(''.join(c for c in x[0] if c.isdigit()) or 0))
    except Exception as e:
        print('枚举串口失败:', e)
        return []


def is_ch340(hwid):
    """CAM 的 MB 底板走 CH340。这是唯一能安全无损烧录的口。

    ★ 反过来：VID 303A 是 ESP32 原生 USB（C6/C3/S3）。
      对这类口，一打开串口 DTR/RTS 抖动就会被 ROM 当成复位信号
      （日志里表现为 rst:0x15 USB_UART_HPSYS），而且复位瞬间 USB 断开重枚举、
      串口句柄失效 —— 后续发的 Ctrl-C 全进虚空，REPL 永远进不去。
      所以默认**不碰**它们，要碰必须显式 --all。
    """
    return '1A86:7523' in hwid.upper() or 'CH340' in hwid.upper()


def identify(port):
    """抢 REPL，读 os.uname() 判断是块什么板。返回 (身份串, serial句柄 或 None)"""
    ser = R.open_port(port)
    ok, got = R.grab_repl(ser)
    if not ok:
        try:
            ser.close()
        except Exception:
            pass
        return None, None
    if not R.enter_raw(ser):
        try:
            ser.close()
        except Exception:
            pass
        return None, None
    out, err = R.exec_raw(ser, "import os;print('~'.join(os.uname()))")
    txt = out.decode('utf-8', 'replace').replace('OK', '').strip()
    return (txt or '?'), ser


def guess_ver(uname):
    """从 uname 里的 machine 字段认出板型。"""
    u = uname.lower()
    if 'esp32c6' in u or 'esp32-c6' in u:
        return 'C6'
    if 'esp32c3' in u or 'esp32-c3' in u:
        return 'C3'
    if 'esp32s3' in u or 'esp32-s3' in u:
        return 'S3CAM'
    return 'ESP32'


def probe(force_all=False):
    ports = com_ports()
    print('=' * 74)
    print('共 %d 个串口' % len(ports))
    good, skipped = [], []
    for dev, desc, hwid in ports:
        if not (is_ch340(hwid) or force_all):
            print('  %-6s %-30s  原生USB板 → 跳过（碰它会复位）' % (dev, desc[:30]))
            skipped.append(dev)
            continue
        t0 = time.time()
        uname, ser = identify(dev)
        if ser is not None:
            R.ls(ser)
            try:
                ser.close()
            except Exception:
                pass
        kind = guess_ver(uname) if uname else '无响应'
        print('  %-6s %-30s  %-6s  %.1fs' % (dev, desc[:30], kind, time.time() - t0))
        if uname:
            print('         %s' % uname.replace('~', ' | '))
            good.append((dev, kind))
    print('=' * 74)
    print('可烧录：%s' % (', '.join('%s(%s)' % (d, k) for d, k in good) or '无'))
    if skipped:
        print('已跳过（原生 USB，会复位）：%s' % ', '.join(skipped))
    return good


def flash_one(port, kind_hint, src, label, do_backup=False):
    print('-' * 74)
    print('[%s] %s' % (port, kind_hint))
    t0 = time.time()
    ser = R.open_port(port)
    try:
        ok, _got = R.grab_repl(ser)
        if not ok:
            print('  ✗ 抢不到 REPL（不是 MicroPython / 线不对 / 口被占）')
            return False
        if not R.enter_raw(ser):
            print('  ✗ 进不了 raw REPL')
            return False

        out, err = R.exec_raw(ser, "import os;print('~'.join(os.uname()))")
        uname = out.decode('utf-8', 'replace').replace('OK', '').strip()
        kind = guess_ver(uname)
        print('  板型: %s' % kind)
        if label == 'CAM' and kind in ('C6', 'C3'):
            print('  ✗ 这块不是 CAM（是 %s），跳过，别烧错板' % kind)
            return False

        if do_backup:
            code = ("d=open('main.py','rb').read()\n"
                    "f=open('main_bak_%s.py','wb')\n"
                    "f.write(d)\nf.close()\ndel d\n"
                    "import os\nprint(os.stat('main_bak_%s.py')[6])" % (time.strftime('%m%d_%H%M'), time.strftime('%m%d_%H%M')))
            out, _ = R.exec_raw(ser, code)
            print('  备份: %s 字节' % out.decode('utf-8', 'replace').replace('OK', '').strip())

        if not R.put_file(ser, src, 'main.py'):
            print('  ✗ 上传失败')
            return False

        out, err = R.exec_raw(ser, "import os;print(os.stat('main.py')[6])")
        size = out.decode('utf-8', 'replace').replace('OK', '').strip()
        want = str(os.path.getsize(src))
        if size != want:
            print('  ✗ 大小不符 板载=%s 本地=%s' % (size, want))
            return False
        print('  ✓ 写入完成 %s 字节  %.1fs' % (size, time.time() - t0))
        R.soft_reset(ser)
        return True
    finally:
        try:
            ser.close()
        except Exception:
            pass


def main():
    args = [a for a in sys.argv[1:]]
    if not args or args[0] in ('-h', '--help'):
        print(__doc__)
        return 0
    what = args[0].lower()
    if what == 'probe':
        probe('--all' in args)
        return 0
    if what not in TARGETS:
        print('未知目标: %s（只有 cam / c3 / probe）' % what)
        return 1

    src, label = TARGETS[what]
    if not os.path.exists(src):
        print('固件不存在:', src)
        return 1

    do_backup = '--backup' in args
    force_all = '--all' in args
    only = None
    if '--ports' in args:
        i = args.index('--ports')
        if i + 1 < len(args):
            only = [p.strip().upper() for p in args[i + 1].split(',') if p.strip()]

    ports = com_ports()
    targets = []
    for dev, desc, hwid in ports:
        if only and dev not in only:
            continue
        if is_ch340(hwid) or force_all:
            targets.append((dev, desc))
        else:
            print('  跳过 %s（原生 USB 板，加 --all 才处理 —— 碰它会复位）' % dev)

    print('=' * 74)
    print('批量烧录 %s ← %s' % (label, os.path.basename(src)))
    print('待处理口：%s' % (', '.join(d for d, _ in targets) or '无'))
    if len(targets) > 1:
        print('⚠ 多块同时插着：请确认用的是有源 USB Hub，否则可能掉电重启')
    print('=' * 74)

    done, fail = [], []
    for dev, desc in targets:
        if flash_one(dev, desc[:28], src, label, do_backup):
            done.append(dev)
        else:
            fail.append(dev)

    print('=' * 74)
    print('成功 %d 块：%s' % (len(done), ', '.join(done) or '无'))
    print('失败 %d 块：%s' % (len(fail), ', '.join(fail) or '无'))
    if fail:
        print('失败排查顺序：① 换能传数据的线 ② 换口 ③ 单独插这一块再试')
    print('烧完记得断电，别让一堆板同时上电抢同名 AP。')
    print('=' * 74)
    return 0 if not fail else 1


if __name__ == '__main__':
    sys.exit(main())
