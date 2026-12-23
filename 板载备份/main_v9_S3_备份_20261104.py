# ============================================================
#  ESP32-S3-CAM 色盅拍照 v9 —— 纯手动第一版（砍掉 MPU + 光敏）
#
#  第一版目标，就一条链，越简单越好：
#      C6 按 BOOT → S3 点亮板载补光灯 → 拍一张 → 发回 C6 屏
#
#  相对 v8 砍掉的（都是为了先把这条链跑通）：
#    ✂ MPU6050 整个类、I2C 探测、3 秒热插拔重扫、震动判定
#    ✂ 光敏 LDR 初始化与读数
#    ✂ 6 态状态机（IDLE/DARK/ARMED/BURST/SEND/LOCKED）→ 只留待机
#    ✂ 预览推流（v8 本就关了，这里连代码一起删掉）
#
#  保留的：
#    ✓ 手动快门 'F'（点亮补光灯 + 拍照）/ 'P'（不点灯直接拍）
#    ✓ 修「慢一拍」的 take_photo()（拍之前把相机缓冲里的陈图排空）
#    ✓ TCP 保活 + 对端静默超时（C6 重启不会再把 S3 卡死在半开连接上）
#
#  ★ 补光灯改用「板载 WS2812」，不再押 GPIO14
#
#    v8 之前一直猜补光灯在 GPIO14 —— 是错的。板上那颗可编程灯是
#    WS2812B 可寻址 RGB，焊在 GPIO48 上。证据：GOOUUU / Aideepen /
#    DIY NOW / Dream RC 这几家的 ESP32-S3-CAM（都是 ESP32-S3-WROOM-1
#    N16R8，与本板同源）引脚图一致标注 IO48 = 板载 WS2812 RGB LED。
#
#    WS2812 不是普通 LED：Pin(48).value(1) 点不亮它。它内部有解码
#    芯片，必须收到严格时序的数据才亮。这里按可用性自动挑驱动：
#        1) neopixel 模块（标准库，内部走 RMT，最稳）—— 优先
#        2) machine.bitstream（内核级位流）—— 固件没带 neopixel 时兜底
#        两个都没有 → 灯点不亮，上电日志会明确写出来（那就换外接 LED）
#
#  ⚠ 接线要求（很重要）
#    GPIO48 原来是 MPU 的 SCL，现在归补光灯了。
#    请把 47/48 上接的 MPU 线**全部拔掉** —— WS2812 走单线时序，
#    48 上还挂着 MPU 模块的 I2C 上拉电阻会把波形拽坏，
#    灯会闪花、变色错乱，或者干脆不认。
#
#  历史版本（光敏 / MPU / 推流 / 半开连接那些事）都在 s3cam_streamer_v8.py
# ============================================================

import network, socket, time, select
from machine import Pin

try:
    from camera import Camera, PixelFormat, FrameSize
except ImportError:
    print("FATAL: 没有 camera 模块，请烧 mpy_cam 固件")
    raise

# ------------------ 配置区 ------------------
AP_SSID  = "BaconESP32-CAM"
AP_PASS  = "12345678"
TCP_PORT = 8888

HDR_VIDEO = b"\x01"
HDR_PHOTO = b"\x02"
HDR_STAT  = b"\x03"

W, H = 240, 240

# ============ 补光灯：板载 WS2812 @ GPIO48 ============
LED_PIN       = 48
LED_N         = 1             # 板载就一颗；外接灯条时改这里
LED_LEVEL     = 96            # 白光强度 0-255。全白 255 很刺眼也费电，先用 96
LED_SELFTEST  = True          # 上电自检：红→绿→蓝→白 各 0.6 秒
FLASH_LEAD_MS = 500           # 点灯后等 500ms，让摄像头 AE 收敛，也让人眼看得见

# ============ 相机取图 ============
# 修「慢一拍」的关键：不推流时相机缓冲没人取，capture() 会拿到上一次的
# 陈图。拍之前先丢掉 DISCARD_FRAMES 张（要 >= 相机 fb_count）把队列排空，
# 最后那一张才必定是刚出炉的新帧。
DISCARD_FRAMES = 2
DISCARD_GAP_MS = 40

# ============ TCP 保活 ============
# C6 每 1 秒回一个 'K' 报活（见 esp32c6_viewer_v6.py）。S3 记 last_rx，
# 超过 PEER_TIMEOUT_MS 没收到任何字节就判死、关连接、回 accept ——
# 否则 C6 一重启，S3 会永远卡在那个半开的死 socket 上。
STAT_HB_MS      = 500
PEER_TIMEOUT_MS = 8000
FAST_LOOP_MS    = 20

# ============ 发大图的 socket 超时（2026-09-16 21:45 加） ============
# 症状：C6 屏上照片"从上往下刷到一半/四分之一就停住"，状态条还停在旧的
#   "S3: MANUAL"（因为 C6 卡在 read_exact 里，主循环进不去，状态条不更新）。
#
# 根因：RECV_TIMEOUT_S=2.0 是 v6 时代为了"死连接能快速失败"设的，但它对
#   一张 115200 字节的照片太紧 —— AP 模式下 S3 整体吞吐不高，sendall 一旦
#   被拖过 2 秒就抛 ETIMEDOUT、连接被打断，照片只发出去一半。
#   "有时候"发作 + "断在随机位置" 都符合这个特征。
#
# 修法：发图前把超时放宽到 SEND_TIMEOUT_S，发完立刻恢复 2 秒，
#   这样既不牺牲"死连接快速失败"，又不会把大图掐断。
SEND_TIMEOUT_S  = 10.0
RECV_TIMEOUT_S  = 2.0

# 状态包第 3 个字段（thr）在手动版里没有阈值含义，固定发 1。
# C6 v6 用 thr==0 判定「S3 处于旧测试模式」，发 1 让它走正常显示分支。
STAT_THR_PLACEHOLDER = 1

CUR = {"conn": None}


# ============================================================
#  补光灯驱动
# ============================================================
class Ws2812:
    """WS2812 / WS2812B 驱动，自动挑可用通道。

    neopixel   —— 优先。MicroPython 标准库，内部走 RMT，时序最准。
    bitstream  —— 兜底。machine.bitstream 直接吐位流（ESP32 上走 RMT）。
    都没有     —— ok=False，set() 变成空操作，灯点不亮。
    """

    def __init__(self, pin_no, n=1):
        self.ok = False
        self.mode = "none"
        self.n = n
        self.pin = Pin(pin_no, Pin.OUT, value=0)

        try:
            import neopixel
            self.np = neopixel.NeoPixel(self.pin, n)
            self.mode = "neopixel"
            self.ok = True
            return
        except Exception as e:
            print("  neopixel 不可用: %s" % e)

        try:
            from machine import bitstream
            self.bs = bitstream
            self.mode = "bitstream"
            self.ok = True
            return
        except Exception as e:
            print("  machine.bitstream 也不可用: %s" % e)

    def set(self, r, g, b):
        if not self.ok:
            return
        r = int(r) & 0xFF
        g = int(g) & 0xFF
        b = int(b) & 0xFF

        if self.mode == "neopixel":
            for i in range(self.n):
                self.np[i] = (r, g, b)
            self.np.write()
            return

        # bitstream：手工拼 WS2812 位流。字节顺序 GRB，每字节 MSB 先出。
        bit = bytearray()
        for c in (g, r, b):
            for i in range(7, -1, -1):
                bit.append(1 if (c >> i) & 1 else 0)
        buf = bytes(bit) * self.n
        try:
            # encoding=0 → 每个 bit 用一对 (高, 低) 时长，单位 ns。
            # WS2812B：bit0 = 400/850，bit1 = 800/450（周期都是 1250ns）
            self.bs(self.pin, 0, (400, 850, 800, 450), buf)
        except TypeError:
            # 老版本签名：encoding 用字符串预设
            self.bs(self.pin, "800khz", buf)
        except Exception as e:
            print("WS2812 位流发送失败:", e)

    def off(self):
        self.set(0, 0, 0)

    def on_white(self, level):
        self.set(level, level, level)


def led_selftest(led):
    """上电自检：红 → 绿 → 蓝 → 白。

    一眼能看出三件事：
      1) 灯到底能不能亮（能亮 = WS2812 认这个驱动通道）
      2) 颜色对不对（红绿蓝顺序乱了 = 拼位流的字节序反了）
      3) 到底有没有这颗灯（全黑 = 这板子没焊，或驱动不可用）
    """
    if not LED_SELFTEST:
        return
    print("--- 补光灯自检 GPIO%d（WS2812，约 2.4 秒，盯着模组旁边那颗小方块）---" % LED_PIN)
    if not led.ok:
        print("  !! 灯驱动不可用（neopixel / bitstream 都没有）→ 板载灯点不亮")
        print("     备选：外接一颗普通 LED 到空闲脚（如 GPIO14），改用 Pin 直驱")
        return
    for name, rgb in (("红", (255, 0, 0)), ("绿", (0, 255, 0)),
                      ("蓝", (0, 0, 255)), ("白", (255, 255, 255))):
        led.set(*rgb)
        time.sleep_ms(600)
    led.off()
    print("  自检结束（驱动通道 = %s）。看到 红→绿→蓝→白 闪过 = 板载灯 OK。" % led.mode)
    print("  全程全黑 = 这板子没焊可控灯，或波形被 48 上残留的 MPU 线拽坏了。")


# ============================================================
#  网络 / 相机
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


def take_photo(cam):
    """先排空缓冲（丢掉陈图），再取一张必定是新帧的图像。"""
    for _ in range(DISCARD_FRAMES):
        d = cam.capture()
        del d
        time.sleep_ms(DISCARD_GAP_MS)
    return cam.capture()


def grab_shot(cam, led):
    """点亮补光灯 → 等 AE 收敛 → 取新帧 → 立刻灭灯。返回图像。"""
    led.on_white(LED_LEVEL)
    time.sleep_ms(FLASH_LEAD_MS)
    img = take_photo(cam)
    led.off()
    return img


# ============================================================
#  状态包
# ============================================================
def emit_status(conn, shots):
    """9 字节状态包：包头 + adc(2) + thr(2) + state + mpu_ok + vib(2) + prog

    手动版里这些字段大多没意义，全填 0，只有 prog 用来报「已拍张数」。
    格式刻意保持和 v8 一致 —— C6 端不用改代码也能正确读到。
    """
    if conn is None:
        return False
    try:
        conn.sendall(HDR_STAT + bytes([
            0, 0,                                  # adc  （无光敏）
            STAT_THR_PLACEHOLDER >> 8,
            STAT_THR_PLACEHOLDER & 0xFF,           # thr  （占位，非 0）
            0,                                     # state（手动版恒 IDLE=0）
            0,                                     # mpu_ok（无 MPU）
            0, 0,                                  # vib  （无 MPU）
            shots & 0xFF,                          # prog = 已拍张数
        ]))
        return True
    except Exception:
        return False


# ============================================================
#  主服务循环
# ============================================================
def serve(cam, led):
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", TCP_PORT))
    srv.listen(2)
    print("TCP listening on", TCP_PORT)

    shots_taken = 0

    while True:
        conn, addr = srv.accept()
        print("client connected:", addr)
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass
        # sendall 最多阻塞 RECV_TIMEOUT_S 就抛错，立刻回 accept，不让新客户端永远排队
        try:
            conn.settimeout(RECV_TIMEOUT_S)
        except Exception:
            pass

        poll = select.poll()
        poll.register(conn, select.POLLIN)
        last_rx = time.ticks_ms()
        last_hb = 0
        CUR["conn"] = conn

        # 握手自检：连上立刻发一个状态包；失败 = 死连接，丢弃重等
        if not emit_status(conn, shots_taken):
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

                # ---------- 1) 收相机指令（非阻塞） ----------
                photo_req = None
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
                        if ch == "F":
                            photo_req = "F"   # 点灯 + 拍照
                        elif ch == "P":
                            photo_req = "P"   # 直接拍（不点灯）
                        # 'K'（C6 存活应答）以及其它字节：忽略

                # ---------- 2) 拍照并回传 ----------
                if photo_req:
                    mode = photo_req
                    if mode == "F":
                        img = grab_shot(cam, led)
                    else:
                        img = take_photo(cam)
                    n = len(img)
                    t0 = time.ticks_ms()
                    try:
                        # 放宽超时再发大图（见文件头 SEND_TIMEOUT_S 的说明）
                        conn.settimeout(SEND_TIMEOUT_S)
                        conn.sendall(HDR_PHOTO)
                        conn.sendall(img)
                    except Exception as e:
                        # 万一还是断，把长度和异常类型打出来，方便下次定位
                        print("!! 发图失败 (%s) len=%d: %s" % (type(e).__name__, n, e))
                        raise
                    finally:
                        conn.settimeout(RECV_TIMEOUT_S)   # 发完立刻恢复紧凑超时
                    dt = time.ticks_diff(time.ticks_ms(), t0)
                    del img
                    shots_taken += 1
                    last_rx = time.ticks_ms()   # 发图这几秒豁免静默计时
                    print(">> 拍照已发 (%s)，累计 %d 张 | len=%d 耗时=%dms"
                          % (mode, shots_taken, n, dt))

                # ---------- 3) 状态心跳 ----------
                # C6 的接收循环是「读到字节才转一圈」，一字节都不发它就
                # 卡在 recv 上，连按键都不响应。所以状态包必须按节拍独立发。
                if time.ticks_diff(t_loop, last_hb) >= STAT_HB_MS:
                    last_hb = t_loop
                    emit_status(conn, shots_taken)

                # ---------- 4) 对端存活检查 ----------
                if time.ticks_diff(t_loop, last_rx) > PEER_TIMEOUT_MS:
                    raise OSError("peer silent > %dms" % PEER_TIMEOUT_MS)

                # ---------- 5) 节奏 ----------
                gap = FAST_LOOP_MS - time.ticks_diff(time.ticks_ms(), t_loop)
                if gap > 0:
                    time.sleep_ms(gap)

        except Exception as e:
            print("client lost:", type(e).__name__, e)
            led.off()                     # 万一拍照中途断连，别把灯留在亮着
            try:
                conn.close()
            except Exception:
                pass
            time.sleep_ms(300)


def main():
    start_ap()
    cam = init_camera()

    led = Ws2812(LED_PIN, LED_N)
    if not led.ok:
        print("!! 板载 WS2812 点不亮（固件既没 neopixel 也没 bitstream）")
        print("   备选方案：外接一颗普通白光 LED 到空闲脚，改用 Pin 直驱")
    led_selftest(led)

    # 预热：先空拍几张让传感器稳定
    for _ in range(3):
        img = cam.capture()
        del img

    print("warmup done | 纯手动模式就绪")
    print("  等 C6 按 BOOT → 点亮板载补光灯 → 拍一张 → 发回 C6")
    print("  已砍：MPU / 光敏 / 状态机 / 推流。接线只需 供电 + 板载灯。")
    serve(cam, led)


main()
