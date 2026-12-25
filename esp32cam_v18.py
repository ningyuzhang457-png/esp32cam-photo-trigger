# ============================================================
#  ESP32-CAM (AI-Thinker) 色盅拍照 v18 —— 双模式 · 接收端选模式 + 调亮度
#
#  2026-11-18  v15(自动) + lvl3(按键) 合并成一版，控制权全部搬到 C6 屏
#
#  ── 两条模式，由 C6 屏上点选（运行时可切，不用重烧）──
#     「按键」K ：C6 按一下 → 灯亮 → 拍一张 → 回传。想拍就拍。
#     「自动」A ：扣下色盅（光敏变暗）→ 摇晃停止 → 连续静默 2 秒
#                 → 连拍 3 张（张间再验 1 秒静止，一震即中止）
#                 → 回传 → 锁定；揭盅见光自动回待机。
#
#  ── 亮度三档，由 C6 屏上点选（运行时改，立即生效）──
#     弱 12.5% / 中 43% / 强 86%
#     ★ 用 LEDC 硬件 PWM @ 20kHz —— 不是软件 bit-bang。
#       理由：一个周期 50µs，摄像头一帧曝光好几毫秒，里面能装进
#       几百个 PWM 周期，曝光窗口看到的是「平均亮度」，不频闪。
#       软件 PWM 会占用 CPU 且时序被 WiFi 打断，导致忽明忽暗。
#
#  ── 硬件（AI-Thinker + MB 底板，8 针引出）──
#     5V   GND   IO13   IO14   IO15   IO12   IO16   IO0
#     供电 共地   光敏DO  SDA    SCL    ✗strapping ✗PSRAM ✗BOOT
#     补光灯 : 板载白灯 GPIO4（内部已连，不占排针）
#     ⚠ MPU6050 / 光敏模块的 VCC 必须接 3V3，接 5V 会把 ESP32 的 IO 烧掉
#       （模块上拉到 VCC 的 SDA/SCL 上拉电阻会变 5V，ESP32 的脚只耐 3.3V）
#
#  ── 相对 v15 改了什么 ──
#    ✓ 加 MODE 变量（AUTO / KEY），可被 'M' 指令在线切换
#    ✓ 加 LED PWM 三档（LED_LEVELS），可被 'B' 指令在线切换
#    ✓ 状态包从 9 字节扩到 12 字节：尾部加 mode + level + 保留
#      —— 前 9 字节格式一字未改，C6 老版仍认得（多读 3 字节忽略）
#    ✓ 补光灯自检改成「三档依次亮一遍」，顺便当亮度确认
#    ✓ 'F' 手动拍照改用当前档位（不是全亮）
#
#  ── 指令表（C6 → 相机，都是单字节或短包）──
#    'F'          按键模式手动拍照（点灯 + 拍）
#    'P'          直接拍（不点灯，调试用）
#    'K'          存活报活（C6 每 1s 发，防 TCP 半开死连接）
#    'M' + 'A'/'K'  切模式
#    'B' + 0/1/2    切亮度档
# ============================================================

import network, socket, time, select, math, errno
from machine import Pin, SoftI2C, PWM, reset

try:
    from camera import Camera, PixelFormat, FrameSize
except ImportError:
    print("FATAL: 没有 camera 模块，请烧 mpy_cam 固件")
    raise

# ------------------ 配置区 ------------------
AP_SSID  = "BaconESP32-CAM"
AP_PASS  = "12345678"
TCP_PORT = 8888

# ============ 补光灯：板载白灯 @ GPIO4，LEDC 硬件 PWM ============
FLASH_PIN   = 4
PWM_FREQ    = 20000        # ★ 20kHz，理由见文件头
PWM_MAXDUTY = 1023         # ESP32 LEDC 默认 10bit 分辨率
LED_LEVELS  = (128, 441, 882)      # 弱 / 中 / 强（对应 32/110/220 的 255 制）
LED_NAMES   = ("弱", "中", "强")
LED_START   = 1            # 开机默认停「中」——保底档，忘了调也能拍
FLASH_LEAD_MS = 500        # 点灯后等 AE 收敛再拍（给摄像头，不是给灯）

# 亮度是否记忆到 flash：False = 断电回中档（张大师 11-04 定：
# 每场光线摆放不同，现选比记着上次靠谱）
LED_REMEMBER = False

# ============ 相机取图 ============
# 不推流时相机缓冲没人取，capture() 会拿到上一次的陈图（「慢一拍」）。
# 拍之前先丢掉 DISCARD_FRAMES 张把队列排空。
DISCARD_FRAMES = 2
DISCARD_GAP_MS = 40

# ============ MPU6050 ============
MPU_SDA, MPU_SCL = 14, 15
MPU_TRY_ADDR = (0x68, 0x69, 0x6A, 0x6B)
MPU_RESCAN_MS = 3000
VIB_THR       = 4000       # ±2g 挡 ≈ 0.25g
MPU_BURSTN    = 15
MPU_BURSTGAP  = 3

# ============ 光敏（4 脚模块，只用 DO，AO 悬空）============
# ★ 张大师 2026-11-18 确认：光敏是 4 脚，但 AO 没接线。
#   所以阈值靠模块上那颗蓝电位器拧，软件改不了。
#   DO 极性：实测 亮=0 / 暗=1（v15 已验证，见 LDR_ACTIVE_LOW 注释）
LDR_PIN        = 13
# ★ 2026-12-04 张大师实测纠正：扣盅变暗时 DO=1（高电平），程序却判成「亮」。
#   这里原来写 True（低电平=暗），跟上面第 86 行注释「亮=0 / 暗=1」自相矛盾 ——
#   注释是对的，常量写错了。改成 False 后：高电平 = 暗。别再改回去。
LDR_ACTIVE_LOW = False     # False = 高电平代表暗（扣盅）
DARK_DEBOUNCE  = 200       # 暗确认时间 ms（滤掉光线抖动）
LDR_ECHO_MS    = 5000

# ============ 状态机参数 ============
SETTLE_MS = 2000           # 暗 + 摇晃停止 同时成立后，再等这么久才拍
STILL_MS  = 1000           # 连拍时张与张之间验静止的时长
SHOTS     = 3
SELFTEST  = True           # 开机三档依次亮一遍

# ============ TCP ============
# ★ 2026-12-23 最小修复：全链路非阻塞 + poll 驱动发送，不再有 sendall。
#   打点实测旧版 emit_status/send_photo 的 sendall 会把主循环钉死 5~20s。
STAT_HB_MS      = 500
PEER_TIMEOUT_MS = 8000
FAST_LOOP_MS    = 20
PHOTO_CHUNK     = 4096      # 单次非阻塞发送块上限（控制内存与 GC）
PHOTO_GAP_MS    = 150       # 连拍张间间隔，用时间戳等，不 sleep
PHOTO_Q_MAX     = 4         # 待发照片队列上限（连拍最多 3 张）
HB_DIAG         = True      # 验收打点：[T] 每 500ms 一行 + 期间最大单轮间隔；验收后关
EAGAIN_CODES    = (errno.EAGAIN, getattr(errno, "EWOULDBLOCK", errno.EAGAIN))

HDR_VIDEO = b"\x01"
HDR_PHOTO = b"\x02"
HDR_STAT  = b"\x03"

W, H = 240, 240

# ============ 运行时状态（由 C6 指令改写）============
CUR = {"conn": None, "mpu": None, "ldr": None,
       "mode": "AUTO", "level": LED_START,
       # 非阻塞发送状态：状态包只留最新一份；照片按块推进、发完即释放
       "tx_stat": None, "photo_tx": None, "photo_queue": [],
       "photo_gap_until": 0}

MODE_AUTO = "AUTO"
MODE_KEY  = "KEY"


# ============================================================
#  状态机常量（放在最前面——serve() 里要用，别挪到文件尾）
# ============================================================
IDLE, DARK, ARMED, BURST, SEND, LOCKED = range(6)
STATE_NAME = {IDLE: "IDLE", DARK: "SETTLE", ARMED: "ARMED",
              BURST: "BURST", SEND: "SEND", LOCKED: "LOCKED"}


# ============================================================
#  补光灯：LEDC 硬件 PWM
# ============================================================
_led = None
_LED_MODE = "none"      # "pwm10" / "pwm16" / "gpio" / "none"


def led_init():
    """起 LEDC 通道。

    ★ 不同 MicroPython 固件的 PWM API 不一样，不能想当然：
        · 有的支持 duty(0~1023)      → "pwm10"
        · 有的只支持 duty_u16(0~65535) → "pwm16"
        · 有的 PWM 模块根本没编进去    → 退回 GPIO（灯只能全亮）
    这里**主动探测**，不是靠 except 撞运气——因为 duty() 存在但参数
    范围不同时可能静默失败（不报错也不生效），那就永远调不动。
    """
    global _led, _LED_MODE

    try:
        p = PWM(Pin(FLASH_PIN), freq=PWM_FREQ)
    except Exception as e:
        print("!! PWM 起不来 (%s) → 退回 GPIO" % e)
        return _led_gpio_fallback()

    _led = p

    # 探测 1：duty() 是否存在且接受 10bit 值
    ok10 = False
    try:
        if hasattr(p, "duty"):
            p.duty(0)
            p.duty(512)
            p.duty(0)
            ok10 = True
    except Exception:
        ok10 = False

    # 探测 2：duty_u16() 是否可用
    ok16 = False
    try:
        if hasattr(p, "duty_u16"):
            p.duty_u16(0)
            p.duty_u16(32768)
            p.duty_u16(0)
            ok16 = True
    except Exception:
        ok16 = False

    if ok10:
        _LED_MODE = "pwm10"
        print("补光灯 PWM 就绪：GPIO%d @ %dHz · 10bit duty(0~1023)"
              % (FLASH_PIN, PWM_FREQ))
        return True
    elif ok16:
        _LED_MODE = "pwm16"
        print("补光灯 PWM 就绪：GPIO%d @ %dHz · 16bit duty_u16(0~65535)"
              % (FLASH_PIN, PWM_FREQ))
        return True
    else:
        print("!! PWM 两个 API 都用不了 → 退回 GPIO（灯只能全亮，不能调档）")
        try:
            p.deinit()
        except Exception:
            pass
        return _led_gpio_fallback()


def _led_gpio_fallback():
    global _led, _LED_MODE
    try:
        _led = Pin(FLASH_PIN, Pin.OUT, value=0)
        _LED_MODE = "gpio"
        print("   已退回 GPIO 模式：GPIO%d 直接开关" % FLASH_PIN)
        return False
    except Exception as e:
        print("!! 连 GPIO 都起不来:", e)
        _led = None
        _LED_MODE = "none"
        return False


def led_level_duty(idx):
    """档位序号 → 10bit duty 值"""
    idx = max(0, min(len(LED_LEVELS) - 1, idx))
    return LED_LEVELS[idx]


def led_set_level(idx):
    """把灯亮度设成第 idx 档（常亮，用于自检/预览）"""
    duty = led_level_duty(idx)
    if _led is None:
        return
    try:
        if _LED_MODE == "pwm10":
            _led.duty(duty)
        elif _LED_MODE == "pwm16":
            _led.duty_u16(int(duty * 65535 / PWM_MAXDUTY))
        else:
            # GPIO 模式：没法调档，超过阈值就全亮
            _led.value(1 if duty > 200 else 0)
    except Exception as e:
        print("!! 设亮度失败 (%s) idx=%d" % (e, idx))


def led_off():
    if _led is None:
        return
    try:
        if _LED_MODE == "pwm10":
            _led.duty(0)
        elif _LED_MODE == "pwm16":
            _led.duty_u16(0)
        else:
            _led.value(0)
    except Exception as e:
        print("!! 熄灯失败:", e)


def led_on():
    """全亮（调试/兜底用）"""
    if _led is None:
        return
    try:
        if _LED_MODE == "pwm10":
            _led.duty(PWM_MAXDUTY)
        elif _LED_MODE == "pwm16":
            _led.duty_u16(65535)
        else:
            _led.value(1)
    except Exception:
        pass


def led_selftest():
    """三档依次亮一遍 —— 灯坏了一眼看出，顺便确认亮度差别。

    ★ 如果 _LED_MODE == "gpio"，这里会明确警告"档位不可用"，
      免得张大师以为调了档、其实灯一直是全亮。
    """
    if _LED_MODE == "gpio":
        print("⚠ 当前是 GPIO 模式 → 三档不可调，灯只有「亮/灭」两种状态。")
        print("  想要三档，需要换支持 machine.PWM 的固件。")
        led_on()
        time.sleep_ms(500)
        led_off()
        return
    if not SELFTEST:
        led_off()
        return
    # 先全亮闪两下（150ms 亮 / 120ms 灭）——开机一眼看出来「程序活着、灯是好的」
    for _ in range(2):
        led_on()
        time.sleep_ms(150)
        led_off()
        time.sleep_ms(120)
    print("--- 补光灯自检（弱 → 中 → 强，GPIO%d @ %s）---"
          % (FLASH_PIN, _LED_MODE))
    for i in range(len(LED_LEVELS)):
        led_set_level(i)
        print("   %s档 duty=%d/%d" % (LED_NAMES[i], LED_LEVELS[i], PWM_MAXDUTY))
        time.sleep_ms(400)
    led_off()
    print("   自检结束 → 默认停在「%s」档" % LED_NAMES[CUR["level"]])
    led_set_level(CUR["level"])
    time.sleep_ms(200)
    led_off()


# ============================================================
#  光敏（数字 DO）
# ============================================================
class Ldr:
    def __init__(self, pin_no, active_low=True, verbose=True):
        self.pin = Pin(pin_no, Pin.IN, Pin.PULL_UP)
        self.active_low = active_low
        self.last = self.pin.value()
        self.last_log = 0
        # ★ 按开机电平初始化，否则「开机一直是暗(DO=1)」时 poll() 永远等不到
        #   电平变化，seen_dark 一直是 False，warn_if_stuck 会误报「一直读到亮(DO=1)」
        self.seen_dark = self.is_dark(self.last)
        self.seen_bright = not self.seen_dark
        if verbose:
            vals = []
            for _ in range(5):
                vals.append(self.pin.value())
                time.sleep_ms(20)
            st = "暗" if self.is_dark(vals[-1]) else "亮"
            print("光敏 GPIO%d 自检 x5: %s → %s" % (pin_no, vals, st))
            if st == "暗":
                print("   ⚠ 现在是暗。若环境其实很亮 → 模块电位器阈值调偏，或线接错")

    def raw(self):
        return self.pin.value()

    def is_dark(self, v=None):
        if v is None:
            v = self.pin.value()
        return (v == 0) if self.active_low else (v == 1)

    def dark(self):
        return self.is_dark()

    def poll(self):
        v = self.pin.value()
        if v != self.last:
            self.last = v
            if self.is_dark(v):
                self.seen_dark = True
            else:
                self.seen_bright = True
            return self.is_dark(v), v
        return None

    def warn_if_stuck(self, t_loop):
        if self.seen_dark:
            return
        if self.last_log == 0:
            self.last_log = t_loop
            return
        if time.ticks_diff(t_loop, self.last_log) >= LDR_ECHO_MS:
            self.last_log = t_loop
            print("[LDR] 提示：一直读到「亮」(DO=%d)，还没见过暗。"
                  "扣下色盅看是否变 1；若不变，拧模块上的蓝电位器" % self.raw())


# ============================================================
#  MPU6050
# ============================================================
class DummyMPU:
    ok = False
    last_vib = 0
    def shake(self):
        return 0


class MPU6050:
    def __init__(self, sda_pin, scl_pin, verbose=True):
        self.ok = False
        self.i2c = None
        self.addr = 0
        self.who = -1
        self.baseline = 0
        self.last_vib = 0
        self.err_n = 0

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
        except Exception:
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
            return False
        if abs(r1[0]) >= 0x7FFF and abs(r1[1]) >= 0x7FFF and abs(r1[2]) >= 0x7FFF:
            return False
        if m1 < 500 or m1 > 40000:
            return False
        if max(m1, m2) and abs(m1 - m2) > (max(m1, m2) // 2):
            return False
        self.who = who
        if verbose:
            print("       → 数据合理，判定可用")
        return True

    def _mag(self):
        r = self._read6(self.addr)
        if r is None:
            self.err_n += 1
            if self.err_n >= 8:
                self.ok = False
                self.err_n = 0
                print("[MPU] 连续读失败 → 标记失效，等重扫")
            return self.baseline + 60000   # 大数 → 视为"在动"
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
#  网络 / 相机 / 拍照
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


class DummyCam:
    """摄像头不可用时的占位。

    2026-11-18 张大师板子上摄像头 SCCB 无响应（ENODEV），
    没有它整个 main() 会在 init_camera() 抛异常 → 什么都验不了。
    用黑帧顶上：协议、补光灯、光敏、MPU 全部照常可测，
    只是发出去的画面是全黑。摄像头修好后这段自动走不到。"""

    __slots__ = ("_buf",)

    def __init__(self):
        self._buf = bytearray(W * H * 2)

    def capture(self):
        return memoryview(self._buf)

    def free_buffer(self):
        pass


def pad_frame(img):
    """★ 关键修复：固件实拍帧是 111360 字节，不是 115200。
    差的 3840 字节 C6 永远等不到 → 双方卡死 → 连接被丢 → 状态机停摆。
    统一补齐到 FRAME_BYTES 再发。"""
    target = W * H * 2
    n = len(img)
    if n >= target:
        return img
    return img + bytes(target - n)


def take_photo(cam):
    """排空缓冲再拍，保证拿到新帧。"""
    for _ in range(DISCARD_FRAMES):
        _t = time.ticks_ms()
        d = cam.capture()
        print("[CAP] discard %dms" % time.ticks_diff(time.ticks_ms(), _t))
        del d
        time.sleep_ms(DISCARD_GAP_MS)
    _t = time.ticks_ms()
    img = cam.capture()
    print("[CAP] final %dms len=%d" % (time.ticks_diff(time.ticks_ms(), _t), len(img)))
    return img


def grab_shot(cam):
    """点灯到当前档位 → 等 AE → 排空+拍 → 立即灭。"""
    led_set_level(CUR["level"])
    time.sleep_ms(FLASH_LEAD_MS)
    img = take_photo(cam)
    led_off()
    return img


# ============================================================
#  状态包（前 9 字节与 v10~v17 完全一致，尾部 3 字节是 v18 新增）
# ============================================================
def emit_status(state, prog=0):
    """格式：
       [0] HDR_STAT
       [1..2]  adc     (光敏原始值，4095/0)
       [3..4]  thr     (阈值，数字模式固定 1)
       [5]     state   (IDLE=0/DARK=1/ARMED=2/BURST=3/SEND=4/LOCKED=5)
       [6]     mpu_ok
       [7..8]  vib
       [9]     prog
       --- v18 新增 ---
       [10]    mode    (0=AUTO 1=KEY)
       [11]    level   (0弱 1中 2强)

       ★ 含包头共 12 字节 = 包头 + 11 字节载荷。接收端按「精确读满
         11 字节」消费，两头对齐，不许再加字段（要加必须两端一起改）。
    """
    conn = CUR["conn"]
    if conn is None:
        return False
    mpu = CUR["mpu"]
    ldr = CUR["ldr"]

    adc = 4095 if (ldr is not None and ldr.raw()) else 0
    thr = 1
    mpu_ok = 1 if (mpu is not None and getattr(mpu, "ok", False)) else 0
    vib = getattr(mpu, "last_vib", 0)
    vib = 0 if vib < 0 else (65535 if vib > 65535 else vib)
    mode_code = 0 if CUR["mode"] == MODE_AUTO else 1
    # ★ 非阻塞：只把最新一份状态包放进单槽，由 _pump_tx 在 POLLOUT 时发。
    #   队列满直接覆盖旧包（状态包 500ms 一发，旧的没有价值），绝不 send。
    CUR["tx_stat"] = HDR_STAT + bytes([
        (adc >> 8) & 0xFF, adc & 0xFF,
        (thr >> 8) & 0xFF, thr & 0xFF,
        state, mpu_ok,
        (vib >> 8) & 0xFF, vib & 0xFF,
        prog & 0xFF,
        mode_code,
        CUR["level"] & 0xFF,
    ])
    return True


def run_burst(cam):
    """连拍 SHOTS 张，张间验 1s 静止。中途震动返回 None。"""
    shots = []
    mpu = CUR["mpu"]
    for i in range(SHOTS):
        shots.append(grab_shot(cam))
        print("SHOT #%d captured (亮度=%s)" % (i + 1, LED_NAMES[CUR["level"]]))
        emit_status(BURST, i + 1)
        if i == SHOTS - 1:
            break
        t0 = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t0) < STILL_MS:
            if mpu is not None and mpu.shake() > VIB_THR:
                print("!! 连拍中验到震动 → 中止（第 %d 张后）" % (i + 1))
                return None
        print("still ok between #%d and #%d" % (i + 1, i + 2))
    return shots


def _nb_send(conn, data):
    """非阻塞发一段：返回实际发出字节数（可能是部分写）；EAGAIN 当 0，其余抛出。"""
    try:
        return conn.send(data)
    except OSError as e:
        if e.args and e.args[0] in EAGAIN_CODES:
            return 0
        raise


def enqueue_photo(img, tag="manual"):
    """照片入队，不阻塞主循环。队列满丢最旧整张（绝不发半张）。"""
    q = CUR["photo_queue"]
    if len(q) >= PHOTO_Q_MAX:
        old = q.pop(0)
        del old
        print("!! 照片队列满，丢弃最旧一张")
    q.append((img, tag))
    return len(img)


def _pump_tx(conn, t_loop):
    """每轮调用：按 offset 推进照片与状态包，全程无 sendall。
    返回 True 表示仍处于照片发送态（期间暂停状态包、放宽对端存活判据）。"""
    pt = CUR["photo_tx"]
    q = CUR["photo_queue"]

    # 连拍张间间隔用时间戳等，不 sleep、不钉住主循环
    if pt is None and q and time.ticks_diff(t_loop, CUR["photo_gap_until"]) >= 0:
        img, tag = q.pop(0)
        pt = {"img": img, "off": 0, "hdr": False, "tag": tag}
        CUR["photo_tx"] = pt
        print(">> 开始发图（%s）…" % tag)

    busy = pt is not None
    if busy:
        if not pt["hdr"]:
            if _nb_send(conn, HDR_PHOTO) > 0:
                pt["hdr"] = True
        if pt["hdr"]:
            img = pt["img"]
            off = pt["off"]
            total = len(img)
            if off < total:
                n = _nb_send(conn, img[off:off + PHOTO_CHUNK])
                if n > 0:
                    pt["off"] = off + n
            if pt["off"] >= total:
                print(">> 照片已发完 len=%d (%s)" % (total, pt["tag"]))
                CUR["photo_tx"] = None
                del pt["img"]
                del pt
                CUR["photo_gap_until"] = time.ticks_add(t_loop, PHOTO_GAP_MS)
                busy = len(q) > 0

    # 照片发送期间暂停状态包；空闲时把最新一份状态包发出去（部分写也按 offset 推进）
    if not busy and CUR["tx_stat"] is not None:
        pkt = CUR["tx_stat"]
        n = _nb_send(conn, pkt)
        if n >= len(pkt):
            CUR["tx_stat"] = None
        elif n > 0:
            CUR["tx_stat"] = pkt[n:]
    return busy


# ============================================================
#  主服务循环
# ============================================================
def _open_srv():
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", TCP_PORT))
    srv.listen(2)
    print("TCP listening on", TCP_PORT)
    return srv


def serve(cam):
    srv = None
    while True:
        # ★ accept 必须兜住 —— 一次 OSError(ENOTCONN) 没接住就会把程序带崩到 REPL
        #   （热点还在广播，但 8888 没人监听了，显示端再也连不上，只能断电）
        #   出错就关掉重建监听，继续等下一个客户端。
        try:
            if srv is None:
                srv = _open_srv()
            conn, addr = srv.accept()
        except Exception as e:
            print("!! accept err:", type(e).__name__, e)
            try:
                if srv is not None:
                    srv.close()
            except Exception:
                pass
            srv = None
            time.sleep_ms(300)
            continue
        print("client connected:", addr)
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            conn.setblocking(False)
        except Exception:
            pass

        # 每个连接重置发送状态，杜绝半张照片或旧状态包跨连接残留
        CUR["tx_stat"] = None
        CUR["photo_tx"] = None
        CUR["photo_queue"] = []
        CUR["photo_gap_until"] = 0

        poll = select.poll()
        poll.register(conn, select.POLLIN)

        mpu = CUR["mpu"]
        ldr = CUR["ldr"]
        state = IDLE
        last_state = -1
        last_hb = 0
        last_rx = time.ticks_ms()
        dark_t0 = 0
        still_t0 = 0
        settle_t0 = 0
        seen_bright = False
        last_rescan = 0
        pending_shots = None
        photo_req = None
        pending_cmd = []        # 一帧里收到的多字节指令先排队

        CUR["conn"] = conn
        CUR["mpu"] = mpu
        CUR["ldr"] = ldr

        emit_status(state)     # 入队握手状态包，由主循环 POLLOUT 非阻塞发出

        prev_t = time.ticks_ms()
        last_tick_log = prev_t
        max_dt = 0

        try:
            while True:
                t_loop = time.ticks_ms()

                # ---------- 0) MPU 热插拔重扫 ----------
                if MPU_RESCAN_MS and not getattr(mpu, "ok", False):
                    if time.ticks_diff(t_loop, last_rescan) >= MPU_RESCAN_MS:
                        last_rescan = t_loop
                        m = MPU6050(MPU_SDA, MPU_SCL, verbose=False)
                        if m.ok:
                            mpu = m
                            CUR["mpu"] = m
                            print("[MPU] ★ 重扫成功 @0x%02X" % m.addr)

                # ---------- 0b) 光敏变化日志 ----------
                if ldr is not None:
                    ch = ldr.poll()
                    if ch:
                        d, v = ch
                        print("[LDR] DO=%d → %s" % (v, "暗（盅扣下）" if d else "亮"))
                    ldr.warn_if_stuck(t_loop)

                # ---------- 1) 收指令 ----------
                # 非阻塞读，照片发送期间也照常读走对端小包，防接收窗口堵死
                if poll.poll(0):
                    try:
                        data = conn.recv(32)
                    except OSError as e:
                        if e.args and e.args[0] in EAGAIN_CODES:
                            data = None
                        else:
                            raise
                    if data == b"":
                        raise OSError("peer closed")
                    if data:
                        last_rx = t_loop
                        pending_cmd.extend(data)

                # 解析指令（可能一次来多条）
                while pending_cmd:
                    b = pending_cmd.pop(0)
                    c = chr(b)
                    if c == "F":
                        photo_req = "F"
                    elif c == "P":
                        photo_req = "P"
                    elif c == "M":
                        # 下一字节是 A 或 K
                        if pending_cmd:
                            m2 = chr(pending_cmd.pop(0))
                            if m2 == "A":
                                CUR["mode"] = MODE_AUTO
                            elif m2 == "K":
                                CUR["mode"] = MODE_KEY
                            else:
                                pending_cmd.insert(0, ord(m2))
                            print("[CMD] 模式 → %s" % CUR["mode"])
                            # 切模式时复位状态机，避免带着旧状态跑
                            state = IDLE
                            dark_t0 = 0
                            settle_t0 = 0
                            seen_bright = False
                            last_state = -1
                            emit_status(state)
                    elif c == "B":
                        # ★ 档位用「原始字节值」，不做 chr 转换。
                        #   C6 发的是 bytes([0/1/2])，chr(0) 不是 '0'，
                        #   用 int(chr(raw)) 会抛异常 → 误判非法。
                        if pending_cmd:
                            lv = pending_cmd.pop(0)
                            if 0 <= lv < len(LED_LEVELS):
                                CUR["level"] = lv
                                print("[CMD] 亮度 → %s档 (duty=%d)"
                                      % (LED_NAMES[lv], LED_LEVELS[lv]))
                                emit_status(state)
                            else:
                                print("[CMD] 亮度值越界: %d（忽略）" % lv)
                        else:
                            print("[CMD] B 指令缺参数（忽略）")
                    elif c == "K":
                        pass          # 报活，last_rx 已刷新
                    else:
                        print("[CMD] 未知指令: %r" % c)

                # ---------- 2) 手动拍照（采集后入队，绝不阻塞发图）----------
                if photo_req:
                    mode = photo_req
                    photo_req = None
                    if mode == "F":
                        print(">> 收到 F 开始拍（%s档）" % LED_NAMES[CUR["level"]])
                        _t0 = time.ticks_ms()
                        img = grab_shot(cam)
                        _t1 = time.ticks_ms()
                        print(">> 拍完 cap=%dms len=%d，已入队"
                              % (time.ticks_diff(_t1, _t0), len(img)))
                        enqueue_photo(img, "manual")
                        del img

                # ---------- 3) 状态机（仅 AUTO 模式跑）----------
                if CUR["mode"] == MODE_AUTO and ldr is not None:
                    if state == IDLE:
                        if ldr.dark():
                            if not seen_bright:
                                pass          # 开机就是暗的 → 不认
                            elif dark_t0 == 0:
                                dark_t0 = t_loop
                                print("[SM] 环境变暗 → 开始等摇晃停止")
                            elif time.ticks_diff(t_loop, dark_t0) >= DARK_DEBOUNCE:
                                state = DARK
                                settle_t0 = t_loop
                                print("[SM] 暗已确认 → 安定计时（%dms 内不许震动）" % SETTLE_MS)
                        else:
                            dark_t0 = 0
                            seen_bright = True

                    elif state == DARK:
                        if not ldr.dark():
                            state = IDLE
                            dark_t0 = 0
                            print("[SM] 又亮了 → 撤销本轮")
                        elif not getattr(mpu, "ok", False):
                            # 降级：MPU 没焊/坏了也照样能拍——暗 + 安定满 SETTLE_MS 就拍
                            if time.ticks_diff(t_loop, settle_t0) >= SETTLE_MS:
                                print("[SM] 无 MPU → 降级：暗 + 安定满 %dms → 连拍 %d 张"
                                      % (SETTLE_MS, SHOTS))
                                state = BURST
                        elif mpu is not None:
                            s = mpu.shake()
                            if s > VIB_THR:
                                settle_t0 = t_loop      # 还在摇 → 清零
                            elif time.ticks_diff(t_loop, settle_t0) >= SETTLE_MS:
                                print("[SM] ★ 暗 + 摇晃停止 连续满 %dms → 连拍 %d 张"
                                      % (SETTLE_MS, SHOTS))
                                state = BURST

                    elif state == LOCKED:
                        if not ldr.dark():
                            seen_bright = True
                            state = IDLE
                            print("[SM] LOCKED -> IDLE（揭盅见光）")

                if state == BURST:
                    shots = run_burst(cam)
                    if shots is None:
                        state = DARK
                        settle_t0 = time.ticks_ms()
                        print("[SM] 连拍被震动打断 → 回安定计时重来")
                    else:
                        state = SEND
                        pending_shots = shots
                        print("[SM] %d 张拍完 → SEND" % len(shots))

                if state == SEND and pending_shots is not None:
                    for img in pending_shots:
                        enqueue_photo(img, "burst")
                    print("[SM] %d 张入队 → SEND" % len(pending_shots))
                    pending_shots = None

                # 队列排空才算发完，切 LOCKED（全程非阻塞）
                if state == SEND and CUR["photo_tx"] is None and not CUR["photo_queue"]:
                    last_rx = time.ticks_ms()
                    state = LOCKED
                    print("[SM] -> LOCKED")

                # ---------- 4) 非阻塞发送推进 + 状态心跳（照片期间暂停状态包）----------
                photo_busy = _pump_tx(conn, t_loop)
                if state != last_state or time.ticks_diff(t_loop, last_hb) >= STAT_HB_MS:
                    last_hb = t_loop
                    if state != last_state:
                        last_state = state
                        print("[ST] -> %s  模式=%s 亮度=%s"
                              % (STATE_NAME[state], CUR["mode"], LED_NAMES[CUR["level"]]))
                    if not photo_busy:
                        emit_status(state)

                # ---------- 5) 对端存活检查（照片发送期间放宽，避免误断）----------
                if not photo_busy and time.ticks_diff(t_loop, last_rx) > PEER_TIMEOUT_MS:
                    raise OSError("peer silent > %dms" % PEER_TIMEOUT_MS)

                # ---------- 6) 节奏 + 主循环停摆打点 ----------
                dt = time.ticks_diff(t_loop, prev_t)
                prev_t = t_loop
                if dt > max_dt:
                    max_dt = dt
                if HB_DIAG and time.ticks_diff(t_loop, last_tick_log) >= 500:
                    print("[T] t=%d maxdt=%dms P=%d Q=%d"
                          % (t_loop, max_dt, 1 if photo_busy else 0, len(CUR["photo_queue"])))
                    last_tick_log = t_loop
                    max_dt = 0
                gap = FAST_LOOP_MS - time.ticks_diff(time.ticks_ms(), t_loop)
                if gap > 0:
                    time.sleep_ms(gap)

        except Exception as e:
            print("client lost:", type(e).__name__, e)
            led_off()
            CUR["conn"] = None
            CUR["tx_stat"] = None
            CUR["photo_tx"] = None
            CUR["photo_queue"] = []
            CUR["photo_gap_until"] = 0
            try:
                conn.close()
            except Exception:
                pass
            time.sleep_ms(300)


# ============================================================
#  启动
# ============================================================
def main():
    start_ap()

    led_init()
    led_selftest()

    try:
        cam = init_camera()
        _cam_ok = True
    except Exception as e:
        print("!! 摄像头初始化失败: %s" % e)
        print("!! 用黑帧占位 —— 链路 / 补光灯 / 光敏 / MPU 照常可测，拍照不可用")
        cam = DummyCam()
        _cam_ok = False

    print("--- 光敏自检（DO=GPIO%d）---" % LDR_PIN)
    ldr = Ldr(LDR_PIN, LDR_ACTIVE_LOW)
    CUR["ldr"] = ldr

    print("--- 探测 MPU6050（SDA=GPIO%d SCL=GPIO%d）---" % (MPU_SDA, MPU_SCL))
    mpu = MPU6050(MPU_SDA, MPU_SCL)
    if not mpu.ok:
        mpu = DummyMPU()
        if MPU_RESCAN_MS:
            print("  已开自动重扫（每 %d ms）" % MPU_RESCAN_MS)
    CUR["mpu"] = mpu

    for _ in range(3):
        img = cam.capture()
        del img

    print("=" * 56)
    print(" v18 就绪 · ESP32-CAM 双模式")
    print("   摄像头：%s" % ("OK 240x240 RGB565" if _cam_ok else "✗ 不可用（黑帧占位）"))
    print("   补光灯：%s（GPIO%d @ %dHz）"
          % (_LED_MODE, FLASH_PIN, PWM_FREQ))
    print("   当前模式：%s（C6 屏上可切）" % CUR["mode"])
    if _LED_MODE == "gpio":
        print("   当前亮度：⚠ 档位不可调（GPIO 模式）")
    else:
        print("   当前亮度：%s档 duty=%d/%d"
              % (LED_NAMES[CUR["level"]], LED_LEVELS[CUR["level"]], PWM_MAXDUTY))
    print("   光敏极性：%s" % ("低电平=暗（扣盅）" if LDR_ACTIVE_LOW else "高电平=暗"))
    print("   AUTO：扣盅变暗 + 静止 %dms → 连拍 %d 张" % (SETTLE_MS, SHOTS))
    print("   KEY ：C6 按键 → 拍一张")
    print("   指令：F拍照 M模式 B亮度 K报活")
    print("=" * 56)

    # 外层兜底：serve() 本该永远不返回；万一退出了，3 秒后重开监听
    while True:
        try:
            serve(cam)
        except Exception as e:
            print("!! serve 退出，3s 后重来:", type(e).__name__, e)
            time.sleep_ms(3000)


try:
    main()
except Exception as e:
    # 任何致命异常都不许掉回 REPL（掉 REPL 后热点还在但 8888 不监听）
    print("!! main 崩溃，2s 后整机复位:", type(e).__name__, e)
    time.sleep_ms(2000)
    reset()