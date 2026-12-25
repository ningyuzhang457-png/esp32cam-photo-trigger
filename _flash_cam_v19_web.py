# -*- coding: utf-8 -*-
"""一键烧录拍照端网页版 v19（esp32cam_v19_web.py）到相机板 main.py。

前提：CH9102（COM13）已插到电脑，相机已上电；不碰显示端 COM19。

用法（普通场景）：
  F:\\WorkBuddy\\venvs\\mp\\Scripts\\python.exe _flash_cam_v19_web.py COM13
可加 --force：跳过“板载 main.py 必须是已验证 v18（40945B / CRC e35d4cc7）”校验。

流程：
  1) 进 raw REPL，把板载 main.py 完整读回，备份到 相机板备份_20261225/ 并校验 CRC
  2) 关 AP → 256B/块 + 每块回显 K序号 写入新 main.py → 读回长度 + CRC32 校验（最多 3 轮）
  3) compile() 语法检查
  4) 任一步失败自动用本地备份还原；成功则 machine.reset() 并抓启动日志确认
     “TCP listening on 8888” 与 “[WEB] ... listening on 80”
"""
import sys, time, os, zlib, base64, re

import serial

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "esp32cam_v19_web.py")
BACKUP_DIR = os.path.join(HERE, "相机板备份_20261225")
TMP_DIR = os.path.join(os.environ.get("TEMP", "."), "opencode")
BOOT_LOG = os.path.join(TMP_DIR, "flash_v19_web_boot.log")

PORT = "COM13"
FORCE = False
for _a in sys.argv[1:]:
    if _a == "--force":
        FORCE = True
    elif not _a.startswith("--"):
        PORT = _a

EXPECT_OLD_LEN = 40945
EXPECT_OLD_CRC = 0xE35D4CC7
CHUNK = 256
GAP_S = 0.06
ROUNDS = 3


class Dev:
    def __init__(self, s):
        self.s = s
        self.buf = b""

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
                raise TimeoutError("wait %r, got tail %r" % (marker, self.buf[-160:]))
            self.buf += self.s.read(512)

    def clear(self):
        self.buf = b""
        try:
            self.s.reset_input_buffer()
        except Exception:
            pass

    def raw_exec(self, code, timeout=4.0):
        # 丢弃 raw REPL 残留提示符
        self.buf = self.buf.lstrip(b">")
        self.s.write(code.encode("utf-8") + b"\x04")
        out = self.read_until(b"\x04", timeout)[:-1].replace(b">", b"")
        err = self.read_until(b"\x04", timeout)[:-1].replace(b">", b"")
        return out, err


def enter_raw(d):
    """打断主程序并进入 raw REPL（沿用 _flash_cam_ttl2.py 验证过的时序）。"""
    d.s.write(b"\x02")
    time.sleep(0.15)
    for _ in range(8):
        d.s.write(b"\x03")
        time.sleep(0.10)
    try:
        d.read_until(b">>>", 6.0)
    except TimeoutError:
        pass
    d.clear()
    d.s.write(b"\r\x01")
    try:
        d.read_until(b"raw REPL; CTRL-B to exit\r\n>", 5.0)
    except TimeoutError:
        # 个别固件只回 LF：再等一点，后面 raw_exec 会校验结果
        time.sleep(0.3)
        try:
            d.buf += d.s.read(2048)
        except Exception:
            pass
        if b"raw REPL" not in d.buf:
            raise RuntimeError("进入 raw REPL 失败，回显: %r" % d.buf[-300:])
    d.clear()


def read_board_main(d):
    """通过 raw REPL 读回板载 main.py（base64 分块）；返回 (bytes, crc)。"""
    out, err = d.raw_exec(
        "import binascii\n"
        "data=open('main.py','rb').read()\n"
        "print('@@LEN',len(data))\n"
        "print('@@CRC',hex(binascii.crc32(data) & 0xffffffff))",
        timeout=6.0)
    if err.strip():
        raise RuntimeError("读板载 main.py 报错: %r" % err[-200:])
    m = re.search(rb"@@LEN (\d+)", out)
    m2 = re.search(rb"@@CRC (0x[0-9a-fA-F]+)", out)
    if not m or not m2:
        raise RuntimeError("解析板载 main.py 信息失败: %r" % out[-300:])
    n = int(m.group(1))
    crc = int(m2.group(1), 16)
    buf = bytearray()
    for off in range(0, n, 768):
        end = min(off + 768, n)
        out, err = d.raw_exec(
            "print('@@B64' + binascii.b2a_base64(data[%d:%d]).decode().strip())" % (off, end),
            timeout=4.0)
        if err.strip():
            raise RuntimeError("读第 %d 字节处报错: %r" % (off, err[-200:]))
        i = out.find(b"@@B64")
        if i < 0:
            raise RuntimeError("读第 %d 字节处缺标记: %r" % (off, out[-200:]))
        line = out[i + 5:].split(b"\n", 1)[0].strip()
        try:
            buf += base64.b64decode(line, validate=True)
        except Exception as e:
            raise RuntimeError("读第 %d 字节处 base64 解码失败: %s" % (off, e))
        if len(buf) != end:
            raise RuntimeError("读回长度不对: %d != %d" % (len(buf), end))
    got = zlib.crc32(bytes(buf)) & 0xFFFFFFFF
    if len(buf) != n or got != crc:
        raise RuntimeError("板载读回校验失败: len=%d/%d crc=%08x/%08x" % (len(buf), n, got, crc))
    try:
        d.raw_exec("del data\nimport gc\ngc.collect()\nprint('CLEAN')", timeout=4.0)
    except Exception:
        pass
    return bytes(buf), crc


def write_once_raw(d, data, name="main.py"):
    """假设已在 raw REPL：关 AP，分块写 main.py，读回长度+CRC32 校验。"""
    want = zlib.crc32(data) & 0xFFFFFFFF
    out, err = d.raw_exec(
        "import network\nnetwork.WLAN(network.AP_IF).active(False)\nprint('AP_OFF')",
        timeout=4.0)
    if err.strip():
        raise RuntimeError("关 AP 报错: %r" % err[-160:])
    out, err = d.raw_exec("import gc\ngc.collect()\nf=open('%s','wb')\nw=f.write\nprint('OPEN')" % name,
                          timeout=4.0)
    if b"OPEN" not in out or err.strip():
        raise RuntimeError("打开 main.py 失败: %r / %r" % (out[-120:], err[-120:]))
    n = len(data)
    t0 = time.time()
    for i in range(0, n, CHUNK):
        chunk = data[i:i + CHUNK]
        idx = i // CHUNK
        out, err = d.raw_exec("w(%r)\nprint('K%d')" % (chunk, idx), timeout=3.0)
        if ("K%d" % idx).encode() not in out or err.strip():
            raise RuntimeError("第 %d 块写失败 out=%r err=%r"
                               % (idx, out[-100:], err[-100:]))
        if idx % 24 == 0:
            print("   %5d / %d  (%.1fs)" % (min(i + CHUNK, n), n, time.time() - t0))
        time.sleep(GAP_S)
    out, err = d.raw_exec("f.close()\nprint('CLOSED')", timeout=4.0)
    if b"CLOSED" not in out or err.strip():
        raise RuntimeError("关闭 main.py 失败: %r / %r" % (out[-120:], err[-120:]))
    out, err = d.raw_exec(
        "import binascii\nd=open('%s','rb').read()\nprint('@@VER',len(d),hex(binascii.crc32(d) & 0xffffffff))" % name,
        timeout=6.0)
    m = re.search(rb"@@VER (\d+) (0x[0-9a-fA-F]+)", out)
    if not m:
        raise RuntimeError("读回校验无输出: %r err=%r" % (out[-200:], err[-160:]))
    got_len = int(m.group(1))
    got_crc = int(m.group(2), 16)
    return got_len == len(data) and got_crc == want, (got_len, got_crc)


def try_write(d, data, label):
    want_len = len(data)
    want_crc = zlib.crc32(data) & 0xFFFFFFFF
    for rnd in range(1, ROUNDS + 1):
        try:
            enter_raw(d)
            print("  [%s] 第 %d/%d 轮写入 %d B ..." % (label, rnd, ROUNDS, want_len))
            ok, got = write_once_raw(d, data)
            print("    校验: got len=%d crc=%08x, want len=%d crc=%08x -> %s"
                  % (got[0], got[1], want_len, want_crc, "OK" if ok else "MISMATCH"))
            if ok:
                return True
        except Exception as e:
            print("    第 %d 轮失败: %s" % (rnd, e))
        time.sleep(0.5)
    return False


def compile_check(d):
    out, err = d.raw_exec(
        "compile(open('main.py').read(),'main.py','exec')\nprint('COMPILE_OK')",
        timeout=8.0)
    if err.strip() or b"COMPILE_OK" not in out:
        raise RuntimeError("compile 检查失败: %r / %r" % (out[-200:], err[-300:]))


def capture_boot(s, timeout=25.0):
    """machine.reset() 后抓串口启动日志，确认 8888 与网页 80 都起来。"""
    log = bytearray()
    t0 = time.time()
    seen_tcp = False
    seen_web = False
    done_at = None
    while time.time() - t0 < timeout:
        d = s.read(4096)
        if d:
            log += d
        if b"TCP listening on 8888" in log:
            seen_tcp = True
        if b"listening on 80" in log and b"[WEB]" in log:
            seen_web = True
        if seen_tcp and seen_web:
            if done_at is None:
                done_at = time.time()
            elif time.time() - done_at > 1.0:
                break
        time.sleep(0.02)
    try:
        os.makedirs(TMP_DIR, exist_ok=True)
        with open(BOOT_LOG, "wb") as f:
            f.write(bytes(log))
    except Exception as e:
        print("  (保存启动日志失败: %s)" % e)
    return bytes(log), seen_tcp, seen_web


def main():
    print("=" * 78)
    print("拍照端网页版 v19 一键烧录")
    print("=" * 78)
    if not os.path.exists(SRC):
        print("!! 找不到源文件:", SRC)
        return 2
    new_data = open(SRC, "rb").read()
    new_crc = zlib.crc32(new_data) & 0xFFFFFFFF
    print("源文件 :", SRC)
    print("新固件 : %d 字节  CRC32=%08x" % (len(new_data), new_crc))
    print("目标端口:", PORT)

    try:
        s = serial.Serial()
        s.port = PORT
        s.baudrate = 115200
        s.timeout = 0.05
        s.dtr = False
        s.rts = False
        s.open()
    except Exception as e:
        print("!! 打不开 %s：%s" % (PORT, e))
        print("   请确认相机 CH9102 已插到电脑、端口号是否为 %s。" % PORT)
        return 3

    d = Dev(s)
    old_data = None
    try:
        print("\n[1] 打断主程序，进入 raw REPL ...")
        enter_raw(d)
        print("    raw REPL OK")

        print("[2] 备份板载 main.py ...")
        try:
            old_data, old_crc = read_board_main(d)
        except Exception as e:
            print("!! 备份失败，停止（未写入任何东西）:", e)
            return 4
        os.makedirs(BACKUP_DIR, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        bak_path = os.path.join(BACKUP_DIR, "main_before_web_%s.py" % stamp)
        with open(bak_path, "wb") as f:
            f.write(old_data)
        print("    板载 main.py = %d 字节  CRC32=%08x" % (len(old_data), old_crc))
        print("    本地备份     =", bak_path)
        same_as_v18 = (len(old_data) == EXPECT_OLD_LEN and old_crc == EXPECT_OLD_CRC)
        print("    与已验证 v18(%dB/%08x) 一致: %s"
              % (EXPECT_OLD_LEN, EXPECT_OLD_CRC, "是" if same_as_v18 else "否"))
        if not same_as_v18 and not FORCE:
            print("!! 板载固件不是预期的 v18；为安全起见不覆盖。")
            print("   如确认要覆盖，重跑并加 --force（备份已保存在上面路径）。")
            return 5

        print("\n[3] 写入新 main.py ...")
        if not try_write(d, new_data, "write"):
            print("!! 写入新固件失败，尝试还原旧 main.py ...")
            ok_restore = try_write(d, old_data, "restore")
            print("   还原结果:", "OK" if ok_restore else "!! 失败（备份在 %s）" % bak_path)
            return 6
        print("    写入 + CRC 校验 OK")

        print("\n[4] 板上 compile() 语法检查 ...")
        try:
            enter_raw(d)
            compile_check(d)
            print("    compile OK")
        except Exception as e:
            print("!! 新固件语法检查失败，还原旧 main.py:", e)
            ok_restore = try_write(d, old_data, "restore")
            print("   还原结果:", "OK" if ok_restore else "!! 失败（备份在 %s）" % bak_path)
            return 7

        print("\n[5] 复位，抓启动日志（等 8888 与 80 都起来，最多 25s）...")
        d.clear()
        d.s.write(b"import machine\nprint('@@RESET@@')\nmachine.reset()\x04")
        log, seen_tcp, seen_web = capture_boot(s, 25.0)
        text = log.decode("utf-8", "replace")
        print("-" * 78)
        for line in text.splitlines():
            line = line.strip()
            if line:
                print("   ", line[:180])
        print("-" * 78)
        print("启动日志已存:", BOOT_LOG)
        print("检查结果: TCP 8888 = %s, WEB 80 = %s" % (seen_tcp, seen_web))
        if not (seen_tcp and seen_web):
            print("!! 没看到全部启动标志，请把上面日志或完整日志发回来。")
            return 8
        print("\n✅ 烧录完成：新固件已写入并通过 CRC + compile + 启动标志检查。")
        print("下一步（手机看网页）：")
        print("  1) 手机连 WiFi 热点  BaconESP32-CAM  密码 12345678")
        print("  2) 浏览器打开  http://192.168.4.1/")
        print("  3) 按显示端 A（或扣盅拍照）后，网页会自动显示最新一张 240×240 全彩原图")
        return 0
    finally:
        try:
            s.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
