# ============================================================
#  ESP32-S3-CAM 色盅自动拍照 v7 —— 状态机版（MPU 排查专用）
#
#  v7 相对 v6 改四件事，全是为了让 MPU 这一段能被单独验证：
#
#  ① 【新增】TEST_MODE = "NO_LDR" —— 跳过光敏
#     光敏坏着（L 恒 0）时状态机永远在原地打转，根本走不到 MPU 那段，
#     MPU 就永远验不了。开这个开关后不看亮暗，MPU 一可用就直接武装，
#     晃动 → 停 1 秒 → 连拍 3 张，整条 MPU 链路一次性验完。
#     状态包 thr 置 0 作为标记，C6 屏第一行显示 "TEST:" 前缀。
#
#  ② 【重写】MPU 探测判据 —— 旧版在误杀真芯片
#     旧版拿 WHO_AM_I 白名单去卡（不在表里就判"幻影"扔掉）。但这一族
#     的 WHO_AM_I 五花八门：0x68/0x70/0x71/0x72/0x73/0x74/0x75/0x98/0x99
#     都可能是真片，而且有些国产片**压根没实现这个寄存器**（读到
#     0x00/0xFF），寄存器却完全兼容可用。白名单一卡就全被误杀。
#     新判据改成"能不能干活"：有 ACK → 先唤醒(0x6B←0x00) → 读 0x3B
#     看数据是否合理（非全0/非全0xFF/合矢量在合理区间/两次读数一致）
#     → 合理就收。WHO_AM_I 只打印出来供参考，不再当门槛。
#     另外不再用 i2c.scan() 盲扫 120 个地址（慢），只试 0x68/0x69/0x6A/0x6B。
#
#  ③ 【新增】MPU 自动重扫（MPU_RESCAN_MS=3000）
#     原本 MPU 只在开机那一瞬间扫一次，接好线必须断电重启才认。面包板
#     上每改一次线都要拔电重上。现在没找到就每 3 秒重扫，接好线等几秒
#     自动认，不用重启。
#
#  ④ 【修】两个一直没实现的漏洞
#     - LOCKED 出口：顶部注释一直承诺"等新震动 → 回 ARMED"，代码里却从来
#       没写。暗环境下 LOCKED 是死胡同（只能揭盅见亮才出来），测试模式
#       下更是绝对死锁。已补上。
#     - last_vib 从没被写过：状态包里的 vib 恒为 0，屏上永远看不到震动
#       强度。已在 shake() 里补上赋值。
#
#  v6 相对 v5 只改一件事：修「TCP 半开死连接」把 S3 卡死。
#    症状：C6 一重启/掉线，S3 就永远卡在旧连接上 —— 它往死 socket
#          发 10 字节状态包永远不会报错（小包塞得进缓冲区），于是
#          察觉不到对端已走，再也不 accept C6 的新连接。屏上从此
#          一片死寂，只能重启 S3 才救得回来。
#    修法：C6 每 1 秒回一个字节 'K' 报活（见 esp32c6_viewer_v3.py）；
#          S3 这边记 last_rx，超过 PEER_TIMEOUT_MS(8s) 没收到任何字节
#          就判死、关连接、回 accept。连拍推图那几秒自己不收不发，
#          结束时会豁免一次计时。
#
#  v5 相对 v4：预览推流不再全程开（现在是完全不开）。
#    "旧(v4)"：只要不在连拍/发送就一直在推 —— 连盅扣下、镜头全黑、
#             没事干的时候也在推黑图，白占摄像头、WiFi 和电。
#    "新(v5+)"：PREVIEW_MODE = "OFF" → 一帧视频都不推。只有「状态对了
#             才拍照」，状态不对就安静等时机。要看画面时改 "IDLE"。
#    另加状态心跳（STAT_HB_MS=500）：一帧视频都不发时，也保证每
#             500ms 有一个 10 字节状态包，C6 的按键循环不会卡死。
#
#  状态机（2026-09-16 定稿）：
#    IDLE   环境亮，不拍照、不推图，安静等光变暗。光敏盯「亮→暗」0.2s
#    DARK   暗确认中（防抖）
#    ARMED  已武装：MPU 盯震动；先要有一次震动（边沿触发），
#           然后连续 1 秒无震动 → 进入连拍
#    BURST  连拍 3 张：每张 = 点灯 120ms → 拍 → 立即灭；
#           两张之间再验 1 秒静止，中途一震即中止本次连拍
#    SEND   3 张依次推给 C6（0x02 拍照帧）—— 这是唯一主动发图的时候
#    LOCKED 锁死：等「新震动」→ 回 ARMED / 「光敏见亮」→ 回 IDLE
#    * 灯亮期间及 SEND 期间屏蔽光敏（防止自己的补光骗停系统）
#    * 从头到尾只有两个时刻会发图像：3 张照片 + 手动按键。
#      其余时间只发 10 字节状态包，不发任何像素。
#
#  保留 v2 全部手动指令（C6 → 本机）：
#    'P' 直接拍照（不点灯）  'F' 亮光+拍照
#    'L' 记亮基准  'D' 记暗基准（阈值 = 两基准中点）
#
#  硬件：16 针 ESP32-S3-CAM 小板
#    光敏 LDR → GPIO1（当前 DIGITAL：脚1→3V3；脚2→GPIO1，不接电阻）
#    MPU6050 → GPIO47(SDA)/GPIO48(SCL) 软 I2C，AD0→GND（0x68）
#    HW-269  → GPIO14（串 1kΩ；3W 灯必须先万用表验 S 脚）
# ============================================================

import network, socket, time, select, math
from machine import Pin, ADC, SoftI2C

try:
    from camera import Camera, PixelFormat, FrameSize
except ImportError:
    print("FATAL: 没有 camera 模块，请烧 mpy_cam 固件")
    raise

# ------------------ 配置区 ------------------
AP_SSID  = "BaconESP32-CAM"
AP_PASS  = "12345678"
TCP_PORT = 8888
FPS      = 4                   # 预览推流帧率

# ============ ★ 测试模式开关（改这里） ============
#  "NONE"    正常运行：光敏 + MPU 都参与状态机
#  "NO_LDR"  跳过光敏：不看亮暗，MPU 一可用就直接武装（晃动→静止 1 秒
#            → 连拍 3 张）。用途：光敏坏着的时候单独验 MPU 那条路。
#            此时状态包的 thr 字段会置 0，C6 屏第一行显示 "TEST: xxx"，
#            一眼能看出现在跑的不是正式逻辑。
TEST_MODE = "NO_LDR"

# MPU 找不到时，每隔多少 ms 自动重扫一次。0 = 关掉。
# 为什么加：MPU 原本只在开机那一瞬间扫一次，接好线必须断电重启才认。
# 面包板上每改一次线都得拔电重上，太折腾。开了这个，接好线等几秒自动认。
MPU_RESCAN_MS = 3000

# 探测时要试的 I2C 地址：
#   0x68 = AD0 接 GND（最常见）    0x69 = AD0 接 VCC
#   0x6A/0x6B = 留给"引脚兼容但其实是别的芯片"（如国产 QMI8658），
#   顺手试一下不费事，日志会写明究竟哪个地址有应答。
MPU_TRY_ADDR = (0x68, 0x69, 0x6A, 0x6B)

# ============ 预览推流开关（改这里） ============
#  "OFF"    （当前设定）一帧视频都不推。状态对了才拍照，状态不对就
#           安静等着，一个字节图像都不发。屏上只剩底部状态文字。
#  "IDLE"   只在亮着（IDLE）时推预览，盅一扣下就停。要对机位时用这个。
#  "ALWAYS" 全程推（= v4 行为）。除了对机位不要用。
#
#  为什么默认 OFF：一帧 240x240 RGB565 = 115200 字节，4 帧/秒 ≈ 460 KB/s。
#  持续发射让 WiFi 射频一直处在 active 状态（官方 340mA 峰值 / 88mA 收），
#  是整机最费电的一块。状态包只有 10 字节 —— 差 11520 倍。
PREVIEW_MODE = "OFF"

# 状态包心跳：即使一帧视频都不发，也每 STAT_HB_MS 推一次状态。
# 必须存在 —— C6 端是阻塞读包头驱动的，没有字节到达它的按键循环就不转，
# 屏幕也永远定格。状态包只有 10 字节，视频帧是 115200 字节，差 11520 倍。
STAT_HB_MS   = 500

# 对端静默超时：多久没收到 C6 发来的任何字节，就判定这条连接已死、丢弃重等。
# 为什么需要：TCP 半开连接陷阱 —— C6 重启/掉线时不一定发 FIN，S3 往这个
# 死 socket 发 10 字节小包永远不会报错（缓冲区装得下），于是 S3 永远卡在
# 死连接上、再也不 accept C6 的新连接，屏上从此一片死寂，只能靠重启 S3 救。
# C6 每 ACK_MS(1s) 回一个 'K' 报活，所以这里给到 8 秒非常宽松。
PEER_TIMEOUT_MS = 8000

# 不推预览时的主循环周期。跑快一点，MPU 采样更密
# （静止判定 1000ms，4Hz 采样最多有 250ms 误差；20ms 周期几乎没误差）
FAST_LOOP_MS = 20

W, H = 240, 240

HDR_VIDEO = b"\x01"
HDR_PHOTO = b"\x02"
HDR_STAT  = b"\x03"

LED_PIN        = 14            # 补光灯
LDR_PIN        = 1             # 光敏脚（DIGITAL=内部下拉数字输入 / ANALOG=ADC1）
MPU_SDA, MPU_SCL = 47, 48      # MPU 软 I2C

# ============ 光敏接法二选一（改这里就行） ============
#  "DIGITAL"(当前) 无电阻方案 —— 3V3 — LDR — GPIO1，GPIO1 开内部下拉
#                  亮=1 / 暗=0；翻转点由芯片内部 ~45k 下拉定死（调不了）
#  "ANALOG"        正式方案 —— 3V3 — LDR — GPIO1 — 10kΩ — GND（需外部电阻）
#                  亮=读数大 / 暗=读数小；阈值可用 C6 的 L/D 键现场标定
LDR_MODE       = "DIGITAL"
FLASH_LEAD_MS  = 120           # 点灯→拍照（给摄像头 AE 收敛）
DARK_DEBOUNCE  = 200           # 暗确认时间 ms
STILL_MS       = 1000          # 静止判定时长 ms
SHOTS          = 3             # 连拍张数
SHIELD_TAIL_MS = 300           # 拍完后光敏屏蔽余晖

# 光敏阈值：未标定时用默认。
#   ANALOG  亮=读数大、暗=读数小（LDR 在上，10k 在下）
#   DIGITAL 亮=1、暗=0 → thr=1，判暗条件 "v < 1" 正好只对 0 成立
DEFAULT_THR = 1 if LDR_MODE == "DIGITAL" else 26000

# MPU 震动阈值（±2g 挡，16384 LSB/g；0.25g ≈ 4000）
VIB_THR    = 4000
MPU_BURSTN = 15                # 每轮连读次数
MPU_BURSTGAP = 3               # 每次读间隔 ms
# --------------------------------------------

# 状态机状态
IDLE, DARK, ARMED, BURST, SEND, LOCKED = range(6)
STATE_NAME = {IDLE:"IDLE", DARK:"DARK", ARMED:"ARMED",
              BURST:"BURST", SEND:"SEND", LOCKED:"LOCKED"}

REF = {"bright": None, "dark": None, "thr": None}

# 当前连接上下文 —— 供状态上报使用（不推流时也能把状态推给 C6）
CUR = {"conn": None, "ldr": None, "mpu": None}


def emit_status(state, prog=0):
    """立即把一个 9 字节状态包推给 C6。返回 True=发送成功。"""
    conn = CUR["conn"]
    if conn is None:
        return False
    mpu = CUR["mpu"]
    adc = read_ldr(CUR["ldr"])
    if TEST_MODE == "NO_LDR":
        thr = 0        # 0 = 测试模式标记（C6 屏会显示 TEST: 前缀），不是真阈值
    else:
        thr = REF["thr"] or DEFAULT_THR
    mpu_ok = 1 if (mpu is not None and getattr(mpu, "ok", False)) else 0
    vib = getattr(mpu, "last_vib", 0)
    if vib < 0:
        vib = 0
    elif vib > 65535:
        vib = 65535
    try:
        conn.sendall(HDR_STAT + bytes([adc >> 8, adc & 0xFF,
                                       thr >> 8, thr & 0xFF,
                                       state, mpu_ok,
                                       vib >> 8, vib & 0xFF,
                                       prog & 0xFF]))
        return True
    except Exception:
        return False


class DummyPin:
    def __init__(self, *a, **kw): pass
    def value(self, v=None): pass


class DummyMPU:
    ok = False
    last_vib = 0
    def shake(self):
        return 0


class MPU6050:
    """最小驱动：唤醒 + 读加速度合矢量，输出震动强度

    ★ 关于芯片型号（2026-09-16 重写，旧版在误杀真芯片）

    MPU6050 这一族的 WHO_AM_I 五花八门，实测/社区汇总：
      0x68 = MPU-6050 原厂      0x70 = MPU-6500
      0x71 = MPU-9250           0x72 = 克隆片（网上最常见的不标准值）
      0x73 = MPU-9255           0x74 = MPU-9515
      0x98 / 0x99 = MPU-9250 变种
    它们的**寄存器映射是同一套**，所以读法完全一样。

    更麻烦的是：**有些国产片根本没实现 WHO_AM_I**（寄存器 0x75 读到
    0x00 / 0xFF / 乱值），但加速度寄存器是好的、数据完全可用。

    所以**不能用 WHO_AM_I 白名单去否决** —— 旧版正是"值不在表里就判
    幻影直接扔掉"，会把真芯片误杀。现在的判据是"能不能干活"：
      有 ACK → 先唤醒(0x6B←0x00) → 读 0x3B 看数据是否合理且两次一致
      → 合理就收下。WHO_AM_I 只打印出来供参考，不作为门槛。
    """

    WHO_FAMILY = (0x68, 0x70, 0x71, 0x72, 0x73, 0x74, 0x75, 0x98, 0x99)

    def __init__(self, sda_pin, scl_pin, verbose=True):
        self.ok = False
        self.i2c = None
        self.addr = 0
        self.who = -1
        self.baseline = 0
        self.last_vib = 0          # 最近一次震动强度（供状态上报）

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
                print("MPU6050 没找到（地址 %s 全试过，SDA/SCL 两种接法也试过）"
                      % [hex(a) for a in MPU_TRY_ADDR])
                print("  查这五条：① VCC 接 3V3（不是5V） ② GND 共地"
                      " ③ SDA→GPIO47 / SCL→GPIO48 ④ AD0 接 GND"
                      " ⑤ 面包板跨中缝、别插进同一连通行")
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
        """读 0x3B 起 6 字节 → 三个有符号 16 位轴值"""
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
        """问一个地址：有 ACK 吗？唤醒后能读出讲道理的数据吗？"""
        # 1) 有没有 ACK —— readfrom_mem 抛异常就是没 ACK
        try:
            who = self.i2c.readfrom_mem(addr, 0x75, 1)[0]
        except Exception:
            return False
        # 2) 先唤醒，不管 WHO 对不对（有些片压根没实现那个寄存器）
        try:
            self.i2c.writeto_mem(addr, 0x6B, b"\x00")
            time.sleep_ms(50)
        except Exception as e:
            if verbose:
                print("    0x%02X 有 ACK 但唤醒失败: %s" % (addr, e))
            return False
        # 3) 读加速度，看数据讲不讲道理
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
            print("    0x%02X ACK  WHO_AM_I=0x%02X%s  accel=(%d,%d,%d)"
                  % (addr, who,
                     "（已知家族）" if who in self.WHO_FAMILY
                     else "（非标准值，但可能兼容，继续验）",
                     r1[0], r1[1], r1[2]))
            print("       合矢量 |a| = %d / %d   （静止应≈16384@±2g）" % (m1, m2))
        # 4) 合理性四关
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
            return self.baseline
        return self._mag_of(r)

    def shake(self):
        """连续采样一轮，返回相对基线的最大偏移（震动强度）"""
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
        self.last_vib = mx    # 供状态包上报（旧版漏了这行，屏上 vib 恒为 0）
        return mx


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
    kw = dict(
        data_pins=[11, 9, 8, 10, 12, 18, 17, 16],
        vsync_pin=6, href_pin=7, pclk_pin=13,
        sda_pin=4, scl_pin=5, xclk_pin=15,
        powerdown_pin=-1, reset_pin=-1,
        pixel_format=PixelFormat.RGB565,
        frame_size=FrameSize.R240X240,
        xclk_freq=20_000_000, fb_count=2,
    )
    cam = Camera(**kw)
    print("camera ready: 240x240 RGB565")
    return cam


def init_led():
    try:
        return Pin(LED_PIN, Pin.OUT, value=0)
    except Exception as e:
        print("补光灯 GPIO%d 初始化失败: %s" % (LED_PIN, e))
        return DummyPin()


def init_ldr():
    if LDR_MODE == "DIGITAL":
        try:
            p = Pin(LDR_PIN, Pin.IN, Pin.PULL_DOWN)
            print("光敏就绪(数字/内部下拉): GPIO%d  亮=1 暗=0  不需要外部电阻" % LDR_PIN)
            print("  [!] 翻转点由芯片内部 ~45k 下拉定死：上电时 C6 屏必须看到 L=1（环境够亮）")
            print("      若上电就是 L=0，说明房间太暗 —— 扣盅前后分不开，先加盏灯照。")
            return p
        except Exception as e:
            print("光敏初始化失败（自动武装不可用）: %s" % e)
            return None
    try:
        a = ADC(Pin(LDR_PIN))
        for meth, arg in (("atten", getattr(ADC, "ATTN_11DB", None)),
                          ("width", getattr(ADC, "WIDTH_12BIT", None))):
            if arg is not None:
                try:
                    getattr(a, meth)(arg)
                except Exception:
                    pass
        print("光敏就绪(模拟/ADC): GPIO%d  亮=读数大 暗=读数小  阈值可用 C6 的 L/D 键标定" % LDR_PIN)
        return a
    except Exception as e:
        print("光敏初始化失败（自动武装不可用）: %s" % e)
        return None


def read_ldr(ldr):
    if ldr is None:
        return 0
    try:
        if LDR_MODE == "DIGITAL":
            return int(ldr.value())          # 亮=1 / 暗=0
        return ldr.read_u16()
    except Exception:
        return 0


def ldr_is_dark(ldr):
    v = read_ldr(ldr)
    thr = REF["thr"] or DEFAULT_THR
    return v < thr, v


def send_status(conn, ldr, state, mpu=None):
    adc = read_ldr(ldr)
    t = REF["thr"] or DEFAULT_THR
    mpu_ok = 1 if (mpu is not None and getattr(mpu, "ok", False)) else 0
    vib = getattr(mpu, "last_vib", 0)
    if vib < 0:
        vib = 0
    elif vib > 65535:
        vib = 65535
    conn.sendall(HDR_STAT + bytes([adc >> 8, adc & 0xFF,
                                   t >> 8, t & 0xFF,
                                   state, mpu_ok,
                                   vib >> 8, vib & 0xFF,
                                   0]))


def grab_shot(cam, led):
    """点灯 → 等 AE → 拍 → 立即灭。返回图像 bytes"""
    led.value(1)
    time.sleep_ms(FLASH_LEAD_MS)
    img = cam.capture()
    led.value(0)
    return img


def run_burst(cam, led, mpu):
    """连拍 SHOTS 张，张与张之间验 1s 静止。返回图像列表；中途震动返回 None"""
    shots = []
    for i in range(SHOTS):
        shots.append(grab_shot(cam, led))
        print("SHOT #%d captured" % (i + 1))
        emit_status(BURST, i + 1)
        if i == SHOTS - 1:
            break
        # 验 1s 静止
        t0 = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t0) < STILL_MS:
            if mpu.shake() > VIB_THR:
                print("!! 连拍中验到震动 → 中止本次连拍（第 %d 张后）" % (i + 1))
                return None
        print("still ok between #%d and #%d" % (i + 1, i + 2))
    return shots


def serve(cam, led, ldr, mpu):
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", TCP_PORT))
    srv.listen(2)
    print("TCP listening on", TCP_PORT)

    state = IDLE
    dark_t0 = 0
    vib_seen = False
    still_t0 = 0
    shield_until = 0
    frame_no = 0
    last_rescan = 0

    while True:
        conn, addr = srv.accept()
        print("client connected:", addr)
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass
        # 关键：给连接设超时。C6 断线/半死连接时，sendall 最多阻塞 2 秒就抛错，
        # 立刻回到 accept，不让新客户端永远排队（这是之前卡死的根因）。
        try:
            conn.settimeout(2.0)
        except Exception:
            pass

        poll = select.poll()
        poll.register(conn, select.POLLIN)
        state = IDLE
        last_state = -1
        last_hb = 0
        last_rx = time.ticks_ms()
        photo_req = None
        CUR["conn"] = conn
        CUR["ldr"] = ldr
        CUR["mpu"] = mpu
        # 握手自检：连上后立刻发一个状态包；失败 = 这是死连接，丢弃回 accept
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
                # MPU 原本只在开机扫一次，接好线必须断电重启才认。面包板上
                # 每改一次线都要拔电重上，太折腾。没找到时按 MPU_RESCAN_MS
                # 周期重扫 —— 接好线等几秒就自动认，不用重启。
                if MPU_RESCAN_MS and not getattr(mpu, "ok", False):
                    if time.ticks_diff(t_loop, last_rescan) >= MPU_RESCAN_MS:
                        last_rescan = t_loop
                        m = MPU6050(MPU_SDA, MPU_SCL, verbose=False)
                        if m.ok:
                            mpu = m
                            CUR["mpu"] = m
                            print("[MPU] ★ 重扫成功 @0x%02X（不用重启，立即可用）"
                                  % m.addr)
                        else:
                            print("[MPU] 重扫仍未找到，%d ms 后再试" % MPU_RESCAN_MS)

                # ---------- 1) 收按钮指令（非阻塞） ----------
                if poll.poll(0):
                    try:
                        data = conn.recv(32)
                    except Exception:
                        data = b""
                    if not data:
                        raise OSError("peer closed")
                    last_rx = t_loop          # 收到任何字节都算对端活着
                    for b in data:
                        ch = chr(b)
                        # 不认识的字节（含 C6 的存活应答 'K'）直接忽略
                        if ch == "P":
                            photo_req = "P"
                        elif ch == "F":
                            photo_req = "F"
                        elif ch == "L":
                            REF["bright"] = read_ldr(ldr)
                            if REF["bright"] and REF["dark"]:
                                REF["thr"] = (REF["bright"] + REF["dark"]) // 2
                            print("<< L: 亮=%s 阈值=%s" % (REF["bright"], REF["thr"]))
                        elif ch == "D":
                            REF["dark"] = read_ldr(ldr)
                            if REF["bright"] and REF["dark"]:
                                REF["thr"] = (REF["bright"] + REF["dark"]) // 2
                            print("<< D: 暗=%s 阈值=%s" % (REF["dark"], REF["thr"]))

                # ---------- 2) 手动拍照（任何时候可用） ----------
                if photo_req:
                    mode = photo_req
                    photo_req = None
                    img = grab_shot(cam, led) if mode == "F" else cam.capture()
                    conn.sendall(HDR_PHOTO)
                    conn.sendall(img)
                    del img
                    print(">> 手动拍照帧已发 (%s)" % mode)

                # ---------- 3) 光敏（屏蔽期内跳过） ----------
                if TEST_MODE == "NO_LDR":
                    # 测试模式：完全不看光敏。MPU 一可用就直接武装。
                    # 用途：光敏坏着的时候单独验 MPU 那条路。
                    if state == IDLE and mpu is not None and getattr(mpu, "ok", False):
                        state = ARMED
                        vib_seen = False
                        print("[SM] [TEST] 跳过光敏 → 直接 ARMED"
                              "（晃动它一下，然后停住 1 秒看是否连拍）")
                else:
                    shielded = time.ticks_diff(shield_until, t_loop) > 0
                    if ldr is not None and not shielded:
                        dark, adc = ldr_is_dark(ldr)
                        if state == IDLE:
                            if dark:
                                state = DARK
                                dark_t0 = t_loop
                                print("[SM] IDLE -> DARK (adc=%d)" % adc)
                        elif state == DARK:
                            if not dark:
                                state = IDLE
                                print("[SM] DARK -> IDLE（又亮了，防抖否决）")
                            elif time.ticks_diff(t_loop, dark_t0) >= DARK_DEBOUNCE:
                                if mpu is not None and getattr(mpu, "ok", False):
                                    state = ARMED
                                    vib_seen = False
                                    print("[SM] DARK -> ARMED（盅已扣下，MPU 开盯）")
                                else:
                                    state = IDLE
                                    print("[SM] 暗确认了但 MPU 不可用 → 不武装，回 IDLE"
                                          "（查 MPU 接线：VCC/GND/SDA→47/SCL→48）")
                        elif state in (ARMED, LOCKED):
                            if not dark:
                                print("[SM] %s -> IDLE（揭盅见亮）" % STATE_NAME[state])
                                state = IDLE

                # ---------- 4) MPU + 状态推进 ----------
                # LOCKED 的出口：顶部注释一直承诺"等新震动 → 回 ARMED"，但代码
                # 里从来没实现过 —— 暗环境下 LOCKED 是死胡同（只能揭盅见亮才出
                # 得来）。测试模式压根没有光敏，不修就是绝对死锁，拍完一轮就废。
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
                        if not vib_seen:
                            print("[SM] 检测到震动 (s=%d)" % s)
                        vib_seen = True
                        still_t0 = t_loop
                    elif vib_seen and time.ticks_diff(t_loop, still_t0) >= STILL_MS:
                        print("[SM] 静止满 %dms → 连拍 %d 张" % (STILL_MS, SHOTS))
                        state = BURST

                if state == BURST:
                    # 推流暂停，专心连拍
                    shots = run_burst(cam, led, mpu)
                    if shots is None:
                        state = ARMED
                        vib_seen = False
                        print("[SM] 回 ARMED 重新等静止")
                    else:
                        state = SEND
                        pending = shots
                        print("[SM] 3 张拍完 → SEND")

                if state == SEND:
                    ok_all = True
                    for i, img in enumerate(pending):
                        try:
                            conn.sendall(HDR_PHOTO)
                            conn.sendall(img)
                            print(">> 照片 %d/3 已推 C6" % (i + 1))
                        except Exception as e:
                            print("推流失败:", e)
                            ok_all = False
                            break
                        time.sleep_ms(150)
                    pending = None
                    # 刚才连拍+推图我自己忙了好几秒，C6 没机会报活，豁免这次
                    last_rx = time.ticks_ms()
                    shield_until = time.ticks_add(time.ticks_ms(), SHIELD_TAIL_MS)
                    state = LOCKED
                    print("[SM] -> LOCKED（锁定：等新震动或揭盅）")
                    if not ok_all:
                        raise OSError("send failed")

                # ---------- 5) 预览推流：按 PREVIEW_MODE 决定 ----------
                #   "OFF"    这里永远为假 → 一帧图像都不发，纯等状态。
                #   "IDLE"   只在亮着（IDLE）时推。盅一扣下镜头全黑，
                #            黑图零信息量，还跟 MPU 采样抢时序，所以停。
                #   "ALWAYS" 全程推（= v4），只在对机位时用。
                do_preview = (
                    (PREVIEW_MODE == "ALWAYS" and state not in (BURST, SEND))
                    or (PREVIEW_MODE == "IDLE" and state == IDLE)
                )

                if do_preview:
                    img = cam.capture()
                    conn.sendall(HDR_VIDEO)
                    conn.sendall(img)
                    del img
                    frame_no += 1
                    if frame_no <= 3:
                        print("[DBG] frame %d sent" % frame_no)

                # ---------- 6) 状态心跳（不依赖视频帧） ----------
                #   C6 的接收循环是"读到字节才转一圈"，一帧都不发它就卡在
                #   recv 上，连按键都不响应。所以状态包必须按固定节拍独立发。
                if state != last_state or time.ticks_diff(t_loop, last_hb) >= STAT_HB_MS:
                    last_hb = t_loop
                    if state != last_state:
                        last_state = state
                        print("[ST] ->", STATE_NAME[state])
                    emit_status(state)

                # ---------- 6.5) 对端存活检查 ----------
                #   TCP 半开的死连接不会报错，只能靠"对端多久没出声"来判死。
                #   判死就抛错，外层 except 会关掉连接、回到 accept 重等 C6。
                if time.ticks_diff(t_loop, last_rx) > PEER_TIMEOUT_MS:
                    raise OSError("peer silent > %dms" % PEER_TIMEOUT_MS)

                # ---------- 7) 节奏 ----------
                #   推预览按 FPS 限速；不推时跑快，让 MPU 采样更密
                loop_ms = (1000 // FPS) if do_preview else FAST_LOOP_MS
                gap = loop_ms - time.ticks_diff(time.ticks_ms(), t_loop)
                if gap > 0:
                    time.sleep_ms(gap)

        except Exception as e:
            print("client lost:", type(e).__name__, e)
            try:
                conn.close()
            except Exception:
                pass
            state = IDLE
            time.sleep_ms(300)


def main():
    start_ap()
    cam = init_camera()
    led = init_led()

    if TEST_MODE == "NO_LDR":
        ldr = None
        print("★ 测试模式 NO_LDR：跳过光敏，不看亮暗。")
        print("  MPU 一就绪就直接武装 → 晃动它 → 停住 1 秒 → 自动连拍 3 张。")
        print("  状态包 thr 置 0，C6 屏第一行会带 TEST: 前缀（别和正式逻辑搞混）。")
    else:
        ldr = init_ldr()

    print("--- 探测 MPU6050 ---")
    mpu = MPU6050(MPU_SDA, MPU_SCL)
    if not mpu.ok:
        mpu = DummyMPU()
        if MPU_RESCAN_MS:
            print("  已开自动重扫（每 %d ms）→ 现在去接线，不用断电重启，"
                  "接好等几秒它自己就认了。" % MPU_RESCAN_MS)

    if TEST_MODE != "NO_LDR":
        # 上电时默认环境为亮：记 bright 基线（盅没扣的情况）
        REF["bright"] = read_ldr(ldr)
        if LDR_MODE == "DIGITAL":
            print("上电光敏读数 = %s  (1=亮 0=暗，数字模式不用标定)" % REF["bright"])
            if REF["bright"] == 0:
                print("  [!] 上电就是 0(暗) → 环境光不够！扣盅前后分不开，先加灯。")
        else:
            print("上电亮基准 = %s（用 C6 的 L/D 键可现场重标定）" % REF["bright"])

    for _ in range(3):
        img = cam.capture()
        del img
    print("warmup done | 状态机就绪")
    print("预览推流 = %s（OFF=不推 / IDLE=只在亮时推 / ALWAYS=全程）" % PREVIEW_MODE)
    if PREVIEW_MODE == "OFF":
        print("  → 屏上不会再有实时画面，只有底部状态文字在刷。这是预期行为，")
        print("     不是死机。要对机位时把 PREVIEW_MODE 改成 \"IDLE\" 重烧。")
    serve(cam, led, ldr, mpu)


main()
