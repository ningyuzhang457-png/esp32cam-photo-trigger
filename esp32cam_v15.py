# ============================================================
#  ESP32-CAM (AI-Thinker) 色盅自动拍照 v13 —— 变暗 + 摇晃停止 双条件合并触发
#
#  2026-10-14  v12 -> v13：把触发逻辑改成张大师要的「两个条件同时成立」
#
#  v12 的旧逻辑有个坑：必须「先变暗 → 再检测到一次震动 → 才等静止」，
#  扣盅扣得稳一点（ARMED 阶段没测到震动）就永远不触发；而且静止只等 1 秒。
#
#  v13 改成：环境变暗 且 摇晃停止 两个条件同时成立，并保持 SETTLE_MS 后拍照。
#    变暗是前提（且必须是「从亮到暗」的变化，防开机就在暗处误拍），
#    之后只要还有震动就把计时清零，震停之后连续暗满 SETTLE_MS(默认 2000ms) → 连拍。
#
#  ── 硬件映射（全部集中在这里，改板只改这一段）──
#    摄像头      : AI-Thinker 标准（固件内置映射，不传 data_pins）
#    补光灯      : 板载白色闪光灯  GPIO4   （直驱，比 S3 的 WS2812 亮）
#    MPU-6050    : SDA=GPIO14   SCL=GPIO15 （软 I2C 100kHz）
#    光敏(3针模块): DO = GPIO13            （数字输入，暗=0 亮=1）
#    ── 上面 3 个脚都在 ESP32-CAM 背面那排 8 针里，不用另找 ──
#
#  ★ 8 针接口速查（ESP32-CAM 背面 / MB 底板引出的同一排）：
#      5V    GND   IO12   IO13   IO14   IO15   IO16   IO0
#      │      │           │      │      │      ⚠      ⚠
#      供电   共地        光敏    SDA    SCL   别接   别接
#      IO12 是 strapping 脚（上电拉高会改 flash 电压）→ 也别接
#      IO16 被 PSRAM 占用（带 8MB 版本的板子）      → 别接
#      IO0  是 BOOT 键                              → 别接
#
#  ★ 触发流程（TEST_MODE="NONE"）：
#      环境亮 DO=1 → 扣下色盅（内部变暗 DO=0）
#      → 暗确认 200ms → 进入「安定计时」
#      → 期间每测到一次震动就把计时清零（还在摇 → 不算数）
#      → 暗 且 摇晃停止 连续满 SETTLE_MS(默认 2000ms)
#      → 闪光灯闪 3 下连拍 SHOTS 张 → 推给 C6
#      → LOCKED 锁定 → 揭盅见光 → 回 IDLE 等下一轮
#
#  ★ TEST_MODE="NO_LDR"：跳过光敏，MPU 一就绪就武装。
#      光敏没接好 / 想单验 MPU 链路时用这个（状态包 thr 置 0，
#      C6 屏第一行会带 TEST: 前缀，别和正式逻辑搞混）。
#
#  ── 从 v10/v11 继承的全部修复（一个没丢）──
#    ✓ take_photo() 排空缓冲，修「照片慢一拍」
#    ✓ SEND_TIMEOUT_S 放宽，修「照片发一半断掉」
#    ✓ MPU 判活（只看能不能干活，不拿 WHO_AM_I 卡人）+ 3s 热插拔重扫
#    ✓ 6 态状态机 IDLE/DARK(=安定计时)/ARMED/BURST/SEND/LOCKED
#    ✓ LOCKED 出口（震动 / 见光 都能回 IDLE，防死锁）
#    ✓ TCP 保活 + 对端静默超时 + 握手自检
#    ✓ WiFi 热点 BaconESP32-CAM / TCP 8888 / 状态包格式与 C6 完全兼容
# ============================================================

import network, socket, time, select, math
from machine import Pin, SoftI2C

try:
    from camera import Camera, PixelFormat, FrameSize
except ImportError:
    print("FATAL: 没有 camera 模块，请烧 mpy_cam 固件")
    raise

# ------------------ 配置区 ------------------
AP_SSID  = "BaconESP32-CAM"
AP_PASS  = "12345678"
TCP_PORT = 8888

# ============ ★ 运行模式开关 ============
#  "NONE"    正式运行：光敏 + MPU 都参与（默认，v12 的新能力）
#  "NO_LDR"  跳过光敏：MPU 就绪即武装（光敏故障时的退路）
TEST_MODE = "NONE"

# ============ 相机取图 ============
DISCARD_FRAMES = 1      # fb_count=1 时排空 1 张即可
DISCARD_GAP_MS = 60

# ============ 补光灯：板载闪光灯 @ GPIO4（直驱） ============
FLASH_PIN     = 4
FLASH_LEAD_MS = 500     # 点灯后等 AE 收敛再拍
SELFTEST      = True    # 上电闪 3 下自检

# ============ MPU ============
MPU_SDA, MPU_SCL = 14, 15
MPU_TRY_ADDR = (0x68, 0x69, 0x6A, 0x6B)
MPU_RESCAN_MS = 3000
VIB_THR    = 4000       # ±2g 挡 ≈0.25g
MPU_BURSTN = 15
MPU_BURSTGAP = 3

# ============ 光敏（3 针模块，数字 DO） ============
LDR_PIN        = 13
LDR_ACTIVE_LOW = False  # ★ v15：实测该模块 亮=0 / 暗=1（与 v14 相反）
                        #   判定依据：室内明亮时 DO 读 0、模块 DO 指示灯亮；
                        #   扣盅遮光后 DO 变 1。v14 的 True 会让"揭盅见亮"被当成变暗 → 反着拍。
DEFAULT_THR    = 1      # 数字模式阈值，仅用于状态包上报

# ============ 状态机 ============
SETTLE_MS      = 2000   # ★ 核心参数：环境变暗 + 摇晃停止 同时成立后，再等这么久才拍照
STILL_MS       = 1000   # 连拍时「张与张之间」验静止的时长（跟 SETTLE_MS 是两回事）
SHOTS          = 3      # 连拍张数
DARK_DEBOUNCE  = 200    # 暗确认时间 ms（滤掉光线抖动，避免一闪就进计时）
LDR_ECHO_MS    = 5000   # 光敏状态变化时打日志的最小间隔

# ============ TCP ============
STAT_HB_MS      = 500
PEER_TIMEOUT_MS = 8000
FAST_LOOP_MS    = 20
SEND_TIMEOUT_S  = 10.0
RECV_TIMEOUT_S  = 2.0

HDR_VIDEO = b"\x01"
HDR_PHOTO = b"\x02"

# ★ v14 关键修复：C6 端 read_exact 死等 FRAME_BYTES=115200 字节，
#   而驱动实拍帧是 111360 字节（启动日志 cam_hal: FB-SIZE: 111360 != 115200）。
#   差的 3840 字节 C6 永远等不到 → 双方卡死 → 连接被丢 → 状态机停摆。
#   表现正是「第一次能拍、之后再拍没反应」。这里统一补齐到 FRAME_BYTES 再发。
FRAME_BYTES    = 115200          # 240*240*2，必须与 C6 端 FRAME_BYTES 一致
PHOTO_W        = 240
PHOTO_H        = 240


def pad_frame(img):
    """把帧补齐/裁到 FRAME_BYTES 字节，保证 C6 read_exact 能凑满。"""
    n = len(img)
    if n == FRAME_BYTES:
        return img
    if n > FRAME_BYTES:
        return img[:FRAME_BYTES]
    return img + b"\x00" * (FRAME_BYTES - n)
HDR_STAT  = b"\x03"

W, H = 240, 240

IDLE, DARK, ARMED, BURST, SEND, LOCKED = range(6)
STATE_NAME = {IDLE: "IDLE", DARK: "SETTLE", ARMED: "ARMED",
              BURST: "BURST", SEND: "SEND", LOCKED: "LOCKED"}

REF = {"bright": None, "dark": None, "thr": DEFAULT_THR}
CUR = {"conn": None, "mpu": None, "ldr": None}


# ============================================================
#  光敏（数字 DO）
# ============================================================
class Ldr:
    def __init__(self, pin_no, active_low=True, verbose=True):
        self.pin = Pin(pin_no, Pin.IN, Pin.PULL_UP)
        self.active_low = active_low
        self.last = self.pin.value()
        self.last_log = 0
        self.seen_dark = False
        self.seen_bright = False
        self._note(self.last)
        if verbose:
            vals = []
            for _ in range(5):
                vals.append(self.pin.value())
                time.sleep_ms(20)
            st = "暗" if self.is_dark(vals[-1]) else "亮"
            print("光敏 GPIO%d 自检 x5: %s  → %s" % (pin_no, vals, st))
            if st == "暗":
                print("   ⚠ 现在是暗。若环境其实很亮 → 模块电位器阈值调偏，或线接错")

    def _note(self, v):
        if self.is_dark(v):
            self.seen_dark = True
        else:
            self.seen_bright = True

    def raw(self):
        return self.pin.value()

    def is_dark(self, v=None):
        if v is None:
            v = self.pin.value()
        return (v == 0) if self.active_low else (v == 1)

    def dark(self):
        return self.is_dark()

    def poll(self):
        """读一次，变化时返回 (是否暗, 原始值)；没变返回 None。"""
        v = self.pin.value()
        if v != self.last:
            self.last = v
            self._note(v)
            return self.is_dark(v), v
        return None

    def warn_if_stuck(self, t_loop):
        """光敏模式跑了一阵却从没暗过 → 提醒一次（不打断流程）。"""
        if self.seen_dark:
            return
        if time.ticks_diff(t_loop, self.last_log) < 0:
            return
        if self.last_log == 0:
            self.last_log = t_loop
            return
        if time.ticks_diff(t_loop, self.last_log) >= LDR_ECHO_MS:
            self.last_log = t_loop
            print("[LDR] 提示：一直读到「亮」(DO=1)，还没见过暗。"
                  "扣下色盅看看是否变 0；若不会变，检查模块 VCC/GND/DO 三根线")


# ============================================================
#  MPU6050（v10/v11 原样）
# ============================================================
class DummyMPU:
    ok = False
    last_vib = 0
    def shake(self):
        return 0


class MPU6050:
    WHO_FAMILY = (0x68, 0x70, 0x71, 0x72, 0x73, 0x74, 0x75, 0x98, 0x99)

    def __init__(self, sda_pin, scl_pin, verbose=True):
        self.ok = False
        self.i2c = None
        self.addr = 0
        self.who = -1
        self.baseline = 0
        self.last_vib = 0

        for sda, scl in ((sda_pin, scl_pin), (scl_pin, sda_pin)):
            try:
                self.i2c = SoftI2C(scl=Pin(scl), sda=Pin(sda), freq=100000)
            except Exception as e:
                if verbose:
                    print("  I2C 起不来 (SDA=GPIO%d SCL=GPIO%d): %s" % (sda, scl, e))
                continue
            if verbose:
                print("  试 I2C: SDA=GPIO%d SCL=GPIO%d ..." % (sda, scl))
            for a in MPU_TRY_ADDR:
                if self._probe(a, verbose):
                    self.addr = a
                    break
            if self.addr:
                break
            if verbose:
                print("    这侧没应答 → 把 SDA/SCL 对调再试")
        if not self.addr:
            if verbose:
                print("MPU6050 没找到（地址 %s 全试过）"
                      % [hex(a) for a in MPU_TRY_ADDR])
            return
        try:
            self.i2c.writeto_mem(self.addr, 0x6B, b"\x00")   # 退出 sleep
            time.sleep_ms(50)
            self.i2c.writeto_mem(self.addr, 0x1C, b"\x00")   # ±2g
            time.sleep_ms(20)
            self.baseline = self._mag()
            self.ok = True
            print("MPU6050 就绪 @0x%02X  WHO_AM_I=0x%02X  基线=%d"
                  % (self.addr, self.who, self.baseline))
        except Exception as e:
            print("MPU 初始化失败:", e)

    def _read6(self, addr):
        try:
            raw = self.i2c.readfrom_mem(addr, 0x3B, 6)
        except Exception:
            return None
        out = []
        for i in (0, 2, 4):
            v = (raw[i] << 8) | raw[i + 1]
            if v > 32767:
                v -= 65536
            out.append(v)
        return out

    @staticmethod
    def _mag_of(r):
        return int(math.sqrt(r[0] * r[0] + r[1] * r[1] + r[2] * r[2]))

    def _probe(self, addr, verbose=True):
        try:
            who = self.i2c.readfrom_mem(addr, 0x75, 1)[0]
        except Exception:
            return False
        try:
            self.i2c.writeto_mem(addr, 0x6B, b"\x00")
            time.sleep_ms(50)
        except Exception as e:
            if verbose:
                print("    0x%02X 有 ACK 但唤醒失败: %s" % (addr, e))
            return False
        r1 = self._read6(addr)
        if r1 is None:
            if verbose:
                print("    0x%02X 有 ACK 但读不出 0x3B" % addr)
            return False
        m1 = self._mag_of(r1)
        time.sleep_ms(20)
        r2 = self._read6(addr)
        m2 = self._mag_of(r2) if r2 else m1
        if verbose:
            print("    0x%02X ACK  WHO_AM_I=0x%02X  accel=(%d,%d,%d)"
                  % (addr, who, r1[0], r1[1], r1[2]))
            print("       合矢量 |a| = %d / %d   （静止应≈16384@±2g）" % (m1, m2))
        if r1[0] == 0 and r1[1] == 0 and r1[2] == 0:
            if verbose:
                print("       → 全 0，读不到数据，跳过")
            return False
        if abs(r1[0]) >= 0x7FFF and abs(r1[1]) >= 0x7FFF and abs(r1[2]) >= 0x7FFF:
            if verbose:
                print("       → 全 0xFF，读不到数据，跳过")
            return False
        if m1 < 500 or m1 > 40000:
            if verbose:
                print("       → 合矢量 %d 不在合理范围，跳过" % m1)
            return False
        if max(m1, m2) and abs(m1 - m2) > (max(m1, m2) // 2):
            if verbose:
                print("       → 两次读数差太多（%d vs %d），疑似幻影，跳过" % (m1, m2))
            return False
        self.who = who
        if verbose:
            print("       → 数据合理，判定可用")
        return True

    def _mag(self):
        r = self._read6(self.addr)
        if r is None:
            # ★ v14：I2C 读失败不再"装死返回 baseline"（那会被当成永远静止），
            #   而是返回一个大偏差值 → shake() 会报"在动"，状态机不会误拍；
            #   连续失败则在主循环被 0) 重扫逻辑接手换新实例。
            self.err_n = getattr(self, "err_n", 0) + 1
            if self.err_n >= 8:
                self.ok = False        # 打上失效标记 → 主循环 3s 重扫会重建
                self.err_n = 0
                print("[MPU] 连续读失败 → 标记失效，等重扫")
            return self.baseline + 60000   # 大数 → shake 偏差大 → 视为"在动"
        self.err_n = 0
        return self._mag_of(r)

    def shake(self):
        if not self.ok:
            return 0
        mx = 0
        total = 0
        for _ in range(MPU_BURSTN):
            m = self._mag()
            d = abs(m - self.baseline)
            if d > mx:
                mx = d
            total += m
            time.sleep_ms(MPU_BURSTGAP)
        self.baseline = int(0.9 * self.baseline + 0.1 * (total // MPU_BURSTN))
        self.last_vib = mx
        return mx


# ============================================================
#  网络 / 相机 / 补光灯
# ============================================================
def start_ap():
    ap = network.WLAN(network.AP_IF)
    ap.active(True)
    time.sleep_ms(300)
    try:
        ap.config(ssid=AP_SSID, password=AP_PASS, authmode=network.AUTH_WPA2_PSK)
    except Exception as e:
        print("authmode 不支持，退回默认:", e)
        ap.config(ssid=AP_SSID, password=AP_PASS)
    time.sleep_ms(500)
    print("AP ready:", AP_SSID, "->", ap.ifconfig())


def init_camera():
    cam = Camera(pixel_format=PixelFormat.RGB565,
                 frame_size=FrameSize.R240X240,
                 fb_count=1)
    print("camera ready: 240x240 RGB565")
    return cam


def take_photo(cam):
    """排空缓冲再拍，保证拿到新帧。"""
    for _ in range(DISCARD_FRAMES):
        d = cam.capture()
        del d
        time.sleep_ms(DISCARD_GAP_MS)
    return cam.capture()


def grab_shot(cam, fl):
    """点闪光灯 → 等 AE → 排空+拍 → 立即灭。"""
    fl.value(1)
    time.sleep_ms(FLASH_LEAD_MS)
    img = take_photo(cam)
    fl.value(0)
    return img


def flash_selftest(fl):
    if not SELFTEST:
        return
    print("--- 闪光灯自检 GPIO%d（闪 3 下）---" % FLASH_PIN)
    for _ in range(3):
        fl.value(1); time.sleep_ms(250)
        fl.value(0); time.sleep_ms(250)
    print("  自检结束。")


# ============================================================
#  状态包（格式与 v10/v11 完全一致，C6 无需改动）
# ============================================================
def emit_status(state, prog=0):
    conn = CUR["conn"]
    if conn is None:
        return False
    mpu = CUR["mpu"]
    ldr = CUR["ldr"]

    if TEST_MODE == "NO_LDR" or ldr is None:
        thr = 0
        adc = 0
    else:
        thr = REF["thr"] or DEFAULT_THR
        adc = 4095 if ldr.raw() else 0

    mpu_ok = 1 if (mpu is not None and getattr(mpu, "ok", False)) else 0
    vib = getattr(mpu, "last_vib", 0)
    if vib < 0:
        vib = 0
    elif vib > 65535:
        vib = 65535
    try:
        conn.sendall(HDR_STAT + bytes([
            (adc >> 8) & 0xFF, adc & 0xFF,
            (thr >> 8) & 0xFF, thr & 0xFF,
            state, mpu_ok,
            (vib >> 8) & 0xFF, vib & 0xFF,
            prog & 0xFF,
        ]))
        return True
    except Exception:
        return False


def run_burst(cam, fl, mpu):
    """连拍 SHOTS 张，张间验 1s 静止。中途震动返回 None。"""
    shots = []
    for i in range(SHOTS):
        shots.append(grab_shot(cam, fl))
        print("SHOT #%d captured" % (i + 1))
        emit_status(BURST, i + 1)
        if i == SHOTS - 1:
            break
        t0 = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t0) < STILL_MS:
            if mpu.shake() > VIB_THR:
                print("!! 连拍中验到震动 → 中止（第 %d 张后）" % (i + 1))
                return None
        print("still ok between #%d and #%d" % (i + 1, i + 2))
    return shots


# ============================================================
#  主服务循环
# ============================================================
def serve(cam, fl, mpu, ldr):
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", TCP_PORT))
    srv.listen(2)
    print("TCP listening on", TCP_PORT)

    while True:
        conn, addr = srv.accept()
        print("client connected:", addr)
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass
        try:
            conn.settimeout(RECV_TIMEOUT_S)
        except Exception:
            pass

        poll = select.poll()
        poll.register(conn, select.POLLIN)

        state = IDLE
        last_state = -1
        last_hb = 0
        last_rx = time.ticks_ms()
        dark_t0 = 0
        vib_seen = False
        still_t0 = 0
        settle_t0 = 0         # 安定计时起点（每测到一次震动就往后挪）
        seen_bright = False   # 必须先见过「亮」，才认后面的「暗」（防开机就在暗处误拍）
        last_rescan = 0
        photo_req = None
        pending = None
        CUR["conn"] = conn
        CUR["mpu"] = mpu
        CUR["ldr"] = ldr

        if not emit_status(state):
            print("握手失败（疑似死连接），丢弃并重新等待客户端")
            try:
                conn.close()
            except Exception:
                pass
            time.sleep_ms(200)
            continue

        try:
            while True:
                t_loop = time.ticks_ms()

                # ---------- 0) MPU 热插拔自动重扫 ----------
                if MPU_RESCAN_MS and not getattr(mpu, "ok", False):
                    if time.ticks_diff(t_loop, last_rescan) >= MPU_RESCAN_MS:
                        last_rescan = t_loop
                        m = MPU6050(MPU_SDA, MPU_SCL, verbose=False)
                        if m.ok:
                            mpu = m
                            CUR["mpu"] = m
                            print("[MPU] ★ 重扫成功 @0x%02X（立即可用）" % m.addr)

                # ---------- 0b) 光敏变化日志 ----------
                if ldr is not None and TEST_MODE != "NO_LDR":
                    ch = ldr.poll()
                    if ch:
                        dark, v = ch
                        print("[LDR] DO=%d → %s" % (v, "暗（盅扣下）" if dark else "亮"))
                    ldr.warn_if_stuck(t_loop)

                # ---------- 1) 收指令 ----------
                if poll.poll(0):
                    try:
                        data = conn.recv(32)
                    except Exception:
                        data = b""
                    if not data:
                        raise OSError("peer closed")
                    last_rx = t_loop
                    for b in data:
                        ch2 = chr(b)
                        if ch2 == "F":
                            photo_req = "F"
                        elif ch2 == "P":
                            photo_req = "P"

                # ---------- 2) 手动拍照 ----------
                if photo_req:
                    mode = photo_req
                    photo_req = None
                    if mode == "F":
                        img = grab_shot(cam, fl)
                    else:
                        img = take_photo(cam)
                    n = len(img)
                    img = pad_frame(img)
                    t0 = time.ticks_ms()
                    try:
                        conn.settimeout(SEND_TIMEOUT_S)
                        conn.sendall(HDR_PHOTO)
                        conn.sendall(img)
                    except Exception as e:
                        print("!! 发图失败 (%s) len=%d: %s" % (type(e).__name__, n, e))
                        raise
                    finally:
                        conn.settimeout(RECV_TIMEOUT_S)
                    dt = time.ticks_diff(time.ticks_ms(), t0)
                    del img
                    last_rx = time.ticks_ms()
                    print(">> 手动拍照已发 (%s) len=%d 耗时=%dms" % (mode, n, dt))

                # ---------- 3) 状态机 ----------
                if TEST_MODE == "NO_LDR" or ldr is None:
                    # 无光敏路线：MPU 就绪即武装
                    if state == IDLE and mpu is not None and getattr(mpu, "ok", False):
                        state = ARMED
                        vib_seen = False
                        print("[SM] [TEST] 跳过光敏 → 直接 ARMED")
                    if state == LOCKED and mpu is not None and getattr(mpu, "ok", False):
                        s = mpu.shake()
                        if s > VIB_THR:
                            state = ARMED
                            vib_seen = True
                            still_t0 = t_loop
                            print("[SM] LOCKED -> ARMED（新震动，重新武装）")
                    if state == ARMED and mpu is not None:
                        s = mpu.shake()
                        if s > VIB_THR:
                            vib_seen = True
                            still_t0 = t_loop
                        elif vib_seen and time.ticks_diff(t_loop, still_t0) >= STILL_MS:
                            state = BURST
                else:
                    # ★ 正式路线：环境变暗 + 摇晃停止，两个条件「同时成立」并保持 SETTLE_MS
                    if state == IDLE:
                        if ldr.dark():
                            if not seen_bright:
                                # 开机时环境本来就是暗的 → 不认，必须先见过一次「亮」
                                pass
                            elif dark_t0 == 0:
                                dark_t0 = t_loop
                                print("[SM] 环境变暗了 → 开始等摇晃停止")
                            elif time.ticks_diff(t_loop, dark_t0) >= DARK_DEBOUNCE:
                                state = DARK
                                settle_t0 = t_loop
                                vib_seen = False
                                print("[SM] 暗已确认 → 进入安定计时（%dms 内不许有震动）" % SETTLE_MS)
                        else:
                            dark_t0 = 0
                            seen_bright = True

                    elif state == DARK:
                        # 暗已成立，现在只等「摇晃停止」；两个条件同时满足才往下走
                        if not ldr.dark():
                            state = IDLE
                            dark_t0 = 0
                            vib_seen = False
                            print("[SM] 又亮了 → 撤销本轮（回 IDLE）")
                        elif mpu is not None and getattr(mpu, "ok", False):
                            s = mpu.shake()
                            if s > VIB_THR:
                                settle_t0 = t_loop      # 还在摇 → 计时清零，重新数
                                if not vib_seen:
                                    vib_seen = True
                                    print("[SM] 仍在摇晃 (s=%d) → 计时清零" % s)
                            elif time.ticks_diff(t_loop, settle_t0) >= SETTLE_MS:
                                print("[SM] ★ 暗 + 摇晃停止 连续满 %dms → 连拍 %d 张" % (SETTLE_MS, SHOTS))
                                state = BURST
                        # MPU 还没就绪：停在 DARK 等它（3s 热插拔重扫在跑）

                    elif state == LOCKED:
                        if not ldr.dark():
                            seen_bright = True
                            state = IDLE
                            print("[SM] LOCKED -> IDLE（揭盅见光，等下一轮）")

                if state == BURST:
                    shots = run_burst(cam, fl, mpu)
                    if shots is None:
                        vib_seen = False
                        if TEST_MODE == "NO_LDR" or ldr is None:
                            state = ARMED
                            print("[SM] 连拍被震动打断 → 回 ARMED 重新等静止")
                        else:
                            state = DARK
                            settle_t0 = time.ticks_ms()
                            print("[SM] 连拍被震动打断 → 回安定计时重来")
                    else:
                        state = SEND
                        pending = shots
                        print("[SM] %d 张拍完 → SEND" % len(shots))

                if state == SEND:
                    ok_all = True
                    for i, img in enumerate(pending):
                        img = pad_frame(img)
                        try:
                            conn.settimeout(SEND_TIMEOUT_S)
                            conn.sendall(HDR_PHOTO)
                            conn.sendall(img)
                            conn.settimeout(RECV_TIMEOUT_S)
                            print(">> 照片 %d/%d 已推 C6" % (i + 1, len(pending)))
                        except Exception as e:
                            print("推流失败:", e)
                            ok_all = False
                            break
                        time.sleep_ms(150)
                    pending = None
                    last_rx = time.ticks_ms()
                    state = LOCKED
                    print("[SM] -> LOCKED（揭盅见光自动回 IDLE；或再弹一下 MPU 重来）")
                    if not ok_all:
                        # ★ v14：不再 raise 整条连接丢掉停摆——
                        #   保留 LOCKED 状态，连接断了 C6 重连后照样能继续（揭盅解锁）
                        print("!! 推流有失败 → 留在 LOCKED，等 C6 重连/揭盅解锁")

                # ---------- 4) 状态心跳 ----------
                if state != last_state or time.ticks_diff(t_loop, last_hb) >= STAT_HB_MS:
                    last_hb = t_loop
                    if state != last_state:
                        last_state = state
                        print("[ST] ->", STATE_NAME[state])
                    emit_status(state)

                # ---------- 5) 对端存活检查 ----------
                if time.ticks_diff(t_loop, last_rx) > PEER_TIMEOUT_MS:
                    raise OSError("peer silent > %dms" % PEER_TIMEOUT_MS)

                # ---------- 6) 节奏 ----------
                gap = FAST_LOOP_MS - time.ticks_diff(time.ticks_ms(), t_loop)
                if gap > 0:
                    time.sleep_ms(gap)

        except Exception as e:
            print("client lost:", type(e).__name__, e)
            fl.value(0)
            try:
                conn.close()
            except Exception:
                pass
            time.sleep_ms(300)


def main():
    start_ap()

    fl = Pin(FLASH_PIN, Pin.OUT, value=0)
    flash_selftest(fl)

    cam = init_camera()

    ldr = None
    if TEST_MODE != "NO_LDR":
        print("--- 光敏自检（DO=GPIO%d）---" % LDR_PIN)
        ldr = Ldr(LDR_PIN, LDR_ACTIVE_LOW)
        REF["bright"] = ldr.raw()

    print("--- 探测 MPU6050（SDA=GPIO%d SCL=GPIO%d）---" % (MPU_SDA, MPU_SCL))
    mpu = MPU6050(MPU_SDA, MPU_SCL)
    if not mpu.ok:
        mpu = DummyMPU()
        if MPU_RESCAN_MS:
            print("  已开自动重扫（每 %d ms）→ 接好线等几秒自动认。" % MPU_RESCAN_MS)

    for _ in range(3):
        img = cam.capture()
        del img

    print("warmup done | v15 就绪 (ESP32-CAM)")
    if TEST_MODE == "NO_LDR":
        print("  [NO_LDR] 光敏不参与：MPU 就绪即武装")
        print("  流程：弹 MPU → 静 1 秒 → 闪 3 下连拍 → 传 C6 → 锁定")
    else:
        print("  [NONE] 变暗 + 摇晃停止 双条件触发：")
        print("  扣下色盅（变暗）→ 摇晃停止 → 连续满足 %dms → 闪 3 下连拍 → 传 C6 → 揭盅复位" % SETTLE_MS)
    print("  C6 BOOT 键手动拍照随时可用。")

    serve(cam, fl, mpu, ldr)


main()
