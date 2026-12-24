# -*- coding: utf-8 -*-
"""拍照端 TTL 慢速刷写 v2：256B/块 + 每块序号确认 + 失败整轮重来。

相比 v1 的改进：
  - 每块让板子回显 K<序号>，PC 严格核对，杜绝 \\x04 错位后继续写残；
  - raw_exec 清理提示符 '>'，读超时更宽；
  - 任一异常自动重进 raw REPL 从头重刷，最多 3 轮；
  - 写完读回长度 + CRC32 校验，通过才 reset。
"""
import sys, time, zlib
import serial

PORT = sys.argv[1] if len(sys.argv) > 1 else 'COM13'
SRC = 'esp32cam_v18.py'
CHUNK = 256
GAP_S = 0.06
ROUNDS = 3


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

    def raw_exec(self, code, timeout=4.0):
        # 丢弃 raw REPL 残留提示符
        self.buf = self.buf.lstrip(b'>')
        self.s.write(code.encode() + b'\x04')
        out = self.read_until(b'\x04', timeout)[:-1].replace(b'>', b'')
        err = self.read_until(b'\x04', timeout)[:-1].replace(b'>', b'')
        return out, err


def enter_raw(d):
    d.s.write(b'\x02')
    time.sleep(0.15)
    for _ in range(6):
        d.s.write(b'\x03')
        time.sleep(0.12)
    d.read_until(b'>>>', 6.0)
    d.clear()
    d.s.write(b'\r\x01')
    d.read_until(b'raw REPL; CTRL-B to exit\r\n>', 5.0)
    d.clear()


def write_round(d, data, want, rnd):
    print('--- round %d ---' % rnd)
    enter_raw(d)
    out, err = d.raw_exec("import network\nnetwork.WLAN(network.AP_IF).active(False)\nprint('AP_OFF')")
    print('  ap:', out.strip(), err.strip()[:80])
    out, err = d.raw_exec("f=open('main.py','wb')\nw=f.write\nprint('OPEN')")
    if b'OPEN' not in out:
        raise RuntimeError('open failed: %r %r' % (out[-80:], err[-80:]))
    n = 0
    t0 = time.time()
    for i in range(0, len(data), CHUNK):
        chunk = data[i:i + CHUNK]
        idx = i // CHUNK
        out, err = d.raw_exec("w(%r)\nprint('K%d')" % (chunk, idx), timeout=3.0)
        if ('K%d' % idx).encode() not in out or err.strip():
            raise RuntimeError('chunk %d mismatch out=%r err=%r'
                               % (idx, out[-100:], err[-100:]))
        n += len(chunk)
        if idx % 20 == 0:
            print('  %5d / %d  (%.1fs)' % (n, len(data), time.time() - t0))
        time.sleep(GAP_S)
    out, err = d.raw_exec('f.close()\nprint("CLOSED")')
    if b'CLOSED' not in out:
        raise RuntimeError('close failed')
    out, err = d.raw_exec(
        "import binascii\nd=open('main.py','rb').read()\nprint(len(d),hex(binascii.crc32(d)))",
        timeout=6.0)
    print('  verify:', out.strip(), err.strip()[:80])
    ok = (('%d' % len(data)).encode() in out
          and ('%x' % want).encode() in out.lower())
    return ok, out


def main():
    data = open(SRC, 'rb').read()
    want = zlib.crc32(data) & 0xffffffff
    print('SRC %d B  crc32=%08x' % (len(data), want))
    s = serial.Serial(PORT, 115200, timeout=0.05)
    d = Dev(s)
    try:
        for rnd in range(1, ROUNDS + 1):
            try:
                ok, out = write_round(d, data, want, rnd)
                if ok:
                    print('CRC OK -> reset')
                    try:
                        d.raw_exec('import machine\nmachine.reset()', timeout=1.5)
                    except Exception:
                        pass
                    print('DONE')
                    return 0
                print('!! CRC MISMATCH, retry')
            except Exception as e:
                print('!! round %d failed: %s' % (rnd, e))
            time.sleep(0.5)
        print('!! ALL ROUNDS FAILED')
        return 1
    finally:
        s.close()


if __name__ == '__main__':
    sys.exit(main())
