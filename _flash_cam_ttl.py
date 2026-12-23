# -*- coding: utf-8 -*-
"""通过 USB-TTL (UART0) 慢速分块把 esp32cam_v18.py 写入拍照板的 main.py。

为什么不直接用 mpremote fs cp：
  电池直灌 3V3 供电偏弱时，mpremote 256B/块无间隔 raw paste 会把电流拉高、
  触发 BOD 掉压复位，半截中断还会把 main.py 写残。
本脚本：先 Ctrl-B/Ctrl-C 回友好 REPL → 关 WiFi AP 省电 → 128B/块、每块间隔 40ms 写入
→ 写完读回校验 CRC32 → reset。

用法： python _flash_cam_ttl.py [COM13]
"""
import sys, time, zlib
import serial

PORT = sys.argv[1] if len(sys.argv) > 1 else 'COM13'
SRC = 'esp32cam_v18.py'
CHUNK = 128
GAP_S = 0.04


class Dev:
    def __init__(self, s):
        self.s = s
        self.buf = b''

    def read_until(self, marker, timeout):
        t0 = time.time()
        while True:
            i = self.buf.find(marker)
            if i >= 0:
                end = i + len(marker)
                part = self.buf[:end]
                self.buf = self.buf[end:]
                return part
            if time.time() - t0 > timeout:
                raise TimeoutError('wait %r, got tail %r' % (marker, self.buf[-120:]))
            self.buf += self.s.read(512)

    def clear(self):
        self.buf = b''
        try:
            self.s.reset_input_buffer()
        except Exception:
            pass

    def raw_exec(self, code, timeout=3.0):
        self.s.write(code.encode() + b'\x04')
        out = self.read_until(b'\x04', timeout)[:-1]
        err = self.read_until(b'\x04', timeout)[:-1]
        return out, err


def main():
    data = open(SRC, 'rb').read()
    want = zlib.crc32(data) & 0xffffffff
    print('SRC %d B  crc32=%08x' % (len(data), want))

    s = serial.Serial(PORT, 115200, timeout=0.05)
    d = Dev(s)

    # 0) 若卡在 raw REPL，先 Ctrl-B 退出来
    s.write(b'\x02'); time.sleep(0.2)

    # 1) 打断正在跑的程序，回友好 REPL
    for _ in range(6):
        s.write(b'\x03')
        time.sleep(0.15)
    d.read_until(b'>>>', 6.0)
    d.clear()
    print('at friendly REPL')

    # 2) 进 raw REPL
    s.write(b'\r\x01')
    d.read_until(b'raw REPL; CTRL-B to exit\r\n>', 4.0)
    d.clear()
    print('raw REPL')

    # 3) 关 WiFi（AP 省掉 ~100mA 峰值），确认
    out, err = d.raw_exec("import network\nnetwork.WLAN(network.AP_IF).active(False)\nprint('AP_OFF')")
    print('ap:', out.strip(), err.strip()[:120])

    # 4) 慢速分块写
    out, err = d.raw_exec("f=open('main.py','wb')\nw=f.write\nprint('OPEN')")
    print('open:', out.strip(), err.strip()[:120])
    n = 0
    t0 = time.time()
    try:
        for i in range(0, len(data), CHUNK):
            chunk = data[i:i + CHUNK]
            out, err = d.raw_exec("w(%r)" % chunk, timeout=2.0)
            if err.strip():
                raise RuntimeError('chunk %d err: %r' % (i // CHUNK, err[:200]))
            n += len(chunk)
            if (i // CHUNK) % 20 == 0:
                print('  %5d / %d  (%.1fs)' % (n, len(data), time.time() - t0))
            time.sleep(GAP_S)
    except Exception as e:
        print('!! WRITE FAILED at %d: %s' % (n, e))
        try:
            d.raw_exec('f.close()')
        except Exception:
            pass
        s.close()
        return 2

    out, err = d.raw_exec('f.close()\nprint("CLOSED")')
    print('close:', out.strip(), err.strip()[:120])

    # 5) 读回校验
    out, err = d.raw_exec("import binascii\nd=open('main.py','rb').read()\nprint(len(d),hex(binascii.crc32(d)))", timeout=4.0)
    print('verify:', out.strip(), err.strip()[:120])
    ok = ('%d' % len(data)).encode() in out and ('%x' % want).encode() in out.lower()

    if ok:
        print('CRC OK -> reset')
        try:
            d.raw_exec('import machine\nmachine.reset()', timeout=1.5)
        except Exception:
            pass
        s.close()
        print('DONE')
        return 0
    else:
        print('!! CRC MISMATCH')
        s.close()
        return 1


if __name__ == '__main__':
    sys.exit(main())
