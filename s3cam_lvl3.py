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
LED_LEVEL     = 96            # 启动默认值；开机选档后会被覆盖

# ★ 三档可调（2026-11-04 张大师定：三档，档次差别要明显）
#   为什么不是均分 85/170/255：人眼对亮度近似对数，均分看着像"前两档差不多、
#   最后一档突然爆亮"。按感知均匀分，落点就在 32 / 110 / 220。
LED_LEVELS    = [32, 110, 220]
LEVEL_NAMES   = ["弱", "中", "强"]
LEVEL_START   = 1             # 开机默认停在中档（约等于原来用的 96）
LEVEL_HOLD_MS = 1200          # 切档后亮多久让人看清
LEVEL_LOCK_MS = 1500          # 按住多久算"确认锁定"
# ★ 2026-12-03 加：无人操作兜底。原来只有"长按锁定"一个出口，
#   没人按键就永远卡在选档循环里，start_ap() 走不到 —— 表现就是
#   板子看着像死了、手机搜不到热点。真机复现：烧完不按键，串口停在
#   "当前：第2档 中 110/255"，AP 一直没起来。
LEVEL_AUTO_MS = 6000          # 6 秒没人操作 → 自动用当前档继续
LED_SELFTEST  = False         # ★ 2026-11-04 张大师定：红绿蓝白自检删掉
                              #   直接用下面的"弱→中→强"预览当自检：
                              #   灯不亮 = 坏；亮了三档全看到，还顺便看清工作亮度，
                              #   比闪四色有用，也少 2.4 秒开机时间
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

# ============================================================
#  ★ 开机选档（2026-11-04）
# ------------------------------------------------------------
#  交互：短按 = 切下一档；按住 1.5 秒 = 确认锁定。
#  为什么用"长按"而不是"停手若干秒自动锁定"：
#    停多久算锁定说不清 —— 想多对比一下就被锁了；长按是主动、明确、
#    不会误判的动作，而且只有一颗键也能做到。
#  锁定后灯快闪 3 下作为回执，然后进入拍照待命。
#  想改？断电重开，重新选一遍（本次开机内不提供二次修改，避免误触）。
# ============================================================
def level_desc(i):
    return "第%d档 %s %3d/255" % (i + 1, LEVEL_NAMES[i], LED_LEVELS[i])


def pick_brightness(led):
    """开机选档。结果写进全局 LED_LEVEL，后面的 grab_shot() 直接用它。"""
    global LED_LEVEL

    print("")
    print("========== 开机 ==========")
    print("  自检：弱→中→强 各亮 %.1f 秒（不亮 = 灯坏）" % 0.8)
    print("  短按 = 换一档（亮 %.1f 秒）" % (LEVEL_HOLD_MS / 1000.0))
    print("  按住 %.1f 秒 = 锁定，灯快闪 3 下" % (LEVEL_LOCK_MS / 1000.0))

    if not led.ok:
        print("  !! 灯不可用，跳过选档，沿用默认 %d/255" % LED_LEVEL)
        return

    btn = Pin(0, Pin.IN, Pin.PULL_UP)

    # --- 自动预览：三档依次亮，先建立整体印象 ---
    for i in range(len(LED_LEVELS)):
        led.on_white(LED_LEVELS[i])
        print("    预览 %s" % level_desc(i))
        time.sleep_ms(800)
        led.off()
        time.sleep_ms(150)

    # ★ 亮灯一律"定时熄"，不用 sleep 硬等 ——
    #   2026-11-04 实测发现：原来切档后 sleep 1.2 秒，这期间按的键全被吞掉，
    #   连按两下只会生效一下，看着就像"顺序乱了"。改成定时熄灯，随时能响应。
    idx = LEVEL_START
    n_press = 0
    lit_until = time.ticks_add(time.ticks_ms(), LEVEL_HOLD_MS)
    led.on_white(LED_LEVELS[idx])
    print("  当前：%s   ← 按一下切档 / 按住 %.1f 秒锁定"
          % (level_desc(idx), LEVEL_LOCK_MS / 1000.0))
    print("  （%.0f 秒不操作 = 自动用当前档）" % (LEVEL_AUTO_MS / 1000.0))
    print("")
    idle_t0 = time.ticks_ms()

    while True:
        # ★ 没人操作就自动锁定，绝不把开机卡在这里
        if time.ticks_diff(time.ticks_ms(), idle_t0) >= LEVEL_AUTO_MS:
            led.off()
            LED_LEVEL = LED_LEVELS[idx]
            print("  ⏱ %.0f 秒无操作 → 自动用当前档：%s"
                  % (LEVEL_AUTO_MS / 1000.0, level_desc(idx)))
            print("")
            return

        # 到点自动熄灯，但循环不停，按键随时有效
        if lit_until is not None and                 time.ticks_diff(time.ticks_ms(), lit_until) >= 0:
            led.off()
            lit_until = None

        if btn.value() == 0:
            idle_t0 = time.ticks_ms()         # 有人动手，重新计时
            time.sleep_ms(30)                 # 去抖
            if btn.value() != 0:
                continue

            t0 = time.ticks_ms()
            locked = False
            while btn.value() == 0:           # 按住期间不停判时长
                if time.ticks_diff(time.ticks_ms(), t0) >= LEVEL_LOCK_MS:
                    locked = True
                    break
                time.sleep_ms(10)

            if locked:
                # 回执：快闪 3 下 = 已锁定
                lit_until = None
                for _ in range(3):
                    led.on_white(LED_LEVELS[idx])
                    time.sleep_ms(150)
                    led.off()
                    time.sleep_ms(150)
                LED_LEVEL = LED_LEVELS[idx]
                print("  ✔ 已锁定：%s" % level_desc(idx))
                print("  → 开热点，进入拍照待命")
                print("")
                while btn.value() == 0:       # 等松手，免得松手又算一次按键
                    time.sleep_ms(10)
                return
            else:
                # 短按（松手才切，等于屏幕键盘的"抬手触发"）→ 切下一档
                n_press += 1
                idx = (idx + 1) % len(LED_LEVELS)
                lit_until = time.ticks_add(time.ticks_ms(), LEVEL_HOLD_MS)
                led.on_white(LED_LEVELS[idx])
                print("  第%d次按键 → %s" % (n_press, level_desc(idx)))

        time.sleep_ms(5)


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


class DummyCam:
    """摄像头起不来时的占位。

    ★ 2026-12-03 加：原来 init_camera() 一抛异常，整个 main() 就退出，
      serve() 跑不到 —— 结果 WiFi 连得上、TCP 却永远没人监听，屏上一直
      连不上。现在改成：摄像头挂了也让链路活着，至少能连、能看状态、
      能判断"是排线松了还是别的问题"。
    """

    def __init__(self):
        self.frame = None
        try:
            self.frame = open('frame.raw', 'rb').read()   # 板上现成的黑帧
            print("  占位帧就绪：%d 字节" % len(self.frame))
        except Exception:
            print("  !! 没有 frame.raw，拍照请求会返回空")

    def capture(self):
        return self.frame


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
    # ★ 2026-12-03 改序：热点必须在选档之前起来。
    #   原来 start_ap() 排在 pick_brightness() 后面，而选档只有"长按 1.5 秒"
    #   一个出口，没人按就永远返回不了 —— AP 一直不广播，整机表现成"死了"：
    #   手机搜不到热点、屏上连不上，但 3V3 有电、灯也亮，极具迷惑性。
    #   现在：先开热点（链路立刻可用），再选档（有 6 秒超时兜底）。
    start_ap()

    led = Ws2812(LED_PIN, LED_N)
    if not led.ok:
        print("!! 板载 WS2812 点不亮（固件既没 neopixel 也没 bitstream）")
        print("   备选方案：外接一颗普通白光 LED 到空闲脚，改用 Pin 直驱")
    led_selftest(led)

    pick_brightness(led)          # ★ 开机选档；无人操作 6 秒自动用当前档

    try:
        cam = init_camera()
    except Exception as e:
        print("")
        print("!! 摄像头初始化失败：%s" % e)
        print("!! 最常见原因：FPC 排线松了 / 没插到底（必须断电再插）")
        print("!! 现在改用占位帧继续跑：WiFi 和 TCP 照常，但拍不出真图")
        print("")
        cam = DummyCam()

    # 预热：先空拍几张让传感器稳定
    for _ in range(3):
        img = cam.capture()
        del img

    print("warmup done | 纯手动模式就绪")
    print("  本次补光档位：%d/255" % LED_LEVEL)
    print("  等 C6 按 BOOT → 点亮板载补光灯 → 拍一张 → 发回 C6")
    print("  已砍：MPU / 光敏 / 状态机 / 推流。接线只需 供电 + 板载灯。")
    serve(cam, led)


main()
