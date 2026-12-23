# ============================================================
#  ESP32-CAM (AI-Thinker + MB 底板)  v17 —— 按键遥控拍照（稳定性加固版）
# ------------------------------------------------------------
#  v16 → v17 只补稳定性，功能一字未改（延时/闪光灯/推图全保持）
#  为什么补：这块板将来要焊死、无人维护，一次偶发异常就变砖没人能救。
#
#    ✓ 看门狗：20 秒没喂狗自动重启（摄像头死锁能自己爬起来）
#    ✓ 拍照保护：拍失败重试 1 次，两次都失败只跳过这一张，不崩程序
#    ✓ 主循环保护：任何一轮出异常都不退出，断开重连继续待命
#      （v16 里相机一抛异常整支 main.py 就结束，板子直接变砖）
# ============================================================

#  v15 → v16 改了什么：
#    ✗ 删掉：光敏(LDR, GPIO13 数字DO)、MPU6050、变暗 + 摇晃状态机
#    ✓ 新增：按键触发 —— C6 屏的 BOOT 键走 TCP 发 "F"/"P"（老通道，本来就有）
#    ✓ 新增：UDP 8889 备用无线通道（不想用 C6 时，任何设备发 "F" 都能触发）
#    ✓ 新增：GPIO13 有线触发（可选，接一根杜邦线也能用）
#    ✓ 新增：TRIGGER_DELAY_MS 触发延时 —— 按下 → 等 2 秒 → 才按快门
#    ✓ 修复：没有客户端连接时不再卡死
#            （v15 阻塞在 srv.accept()，C6 没接就彻底停摆）
#
#  一次触发 = 拍 SHOTS_PER_TRIGGER 张（默认 1 张）
#    "F" = 开闪光灯拍（暗处用，默认）
#    "P" = 不闪直拍（亮处用，拍完短闪一下作为反馈）
#
#  照片去向：谁连着 TCP 8888 就推给谁（C6 屏）。
#            没有客户端连接 → 只闪灯 + 串口日志，不影响下一次触发。
#
#  ★ 状态包格式与 v15 完全一致（C6 端一行代码都不用改）
# ============================================================

import network, socket, time, select
from machine import Pin

# ---- 看门狗（焊死后无人维护，这是最后的保险）----
try:
    from machine import WDT
    WDT_TIMEOUT_MS = 20000      # 比 SEND_TIMEOUT_S(10s)+延时(2s) 宽，不会误咬
    wdt = WDT(timeout=WDT_TIMEOUT_MS)
    WDT_OK = True
except Exception as _e:
    wdt = None
    WDT_OK = False
    print("看门狗不可用:", _e)

try:
    from camera import Camera, PixelFormat, FrameSize
except ImportError:
    print("FATAL: 没有 camera 模块，请烧 mpy_cam 固件")
    raise

# ------------------ 配置区 ------------------
AP_SSID  = "BaconESP32-CAM"
AP_PASS  = "12345678"
TCP_PORT = 8888          # 给 C6 推图
UDP_PORT = 8889          # 给 C3 收命令

# ============ 有线触发（可选） ============
#  接法：C3 的 GPIO8（信号）→ CAM 的 GPIO13，两板共地
#  不接线也不影响 —— GPIO13 内部上拉，悬空读到高电平，不会误触发
BTN_PIN        = 13
BTN_ACTIVE_LOW = True
BTN_DEBOUNCE_MS = 40

# ============ 补光灯：板载闪光灯 @ GPIO4 ============
FLASH_PIN     = 4
FLASH_LEAD_MS = 500      # 点灯后等 AE 收敛再拍
SELFTEST      = True     # 上电闪 3 下自检
ACK_MS        = 60       # "P" 模式拍完短闪一下 = 拍到了

# ============ 取图 ============
SHOTS_PER_TRIGGER = 1
DISCARD_FRAMES    = 1
DISCARD_GAP_MS    = 60

# ============ ★ 触发延时（张大师要的"按一下，隔两秒再拍"） ============
#  按下 → 等这么久 → 才真正按快门。
#  作用：留时间把手、色盅摆好再离开画面，避免人和手进画面。
#  0 = 按下立刻拍
TRIGGER_DELAY_MS = 2000

# ============ 协议 ============
FRAME_BYTES     = 115200     # 240*240*2，必须与 C6 端一致
PHOTO_W, PHOTO_H = 240, 240
HDR_VIDEO = b"\x01"
HDR_PHOTO = b"\x02"
HDR_STAT  = b"\x03"
DEFAULT_THR = 1              # 状态包里的 thr，只为兼容 C6，实际不用

STAT_HB_MS      = 500
PEER_TIMEOUT_MS = 8000
SEND_TIMEOUT_S  = 10.0
RECV_TIMEOUT_S  = 2.0
LOOP_MS         = 5

S = {"conn": None}


def pad_frame(img):
    """把帧补齐/裁到 FRAME_BYTES 字节，保证 C6 read_exact 能凑满。"""
    n = len(img)
    if n == FRAME_BYTES:
        return img
    if n > FRAME_BYTES:
        return img[:FRAME_BYTES]
    return img + b"\x00" * (FRAME_BYTES - n)


# ============================================================
#  硬件
# ============================================================
def _wait_wdt(msg):
    """初始化彻底失败时的归宿：不退出程序，坐着等看门狗重启。

    焊死的板子最怕 main.py 跑完退出——退出就停在 REPL 再也不动。
    这里故意空转不喂狗，20 秒后看门狗自动复位，重启后又走一遍初始化。
    """
    print("!! %s → 交给看门狗重启（不要断电，等 20 秒）" % msg)
    while True:
        time.sleep_ms(500)


def start_ap():
    for attempt in range(3):
        try:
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
            return
        except Exception as e:
            print("!! AP 起不来(%d/3): %s: %s" % (attempt + 1, type(e).__name__, e))
            time.sleep_ms(1000)
    _wait_wdt("AP 三次都没起来")


def init_camera():
    for attempt in range(3):
        try:
            cam = Camera(pixel_format=PixelFormat.RGB565,
                         frame_size=FrameSize.R240X240,
                         fb_count=1)
            print("camera ready: 240x240 RGB565")
            return cam
        except Exception as e:
            print("!! 摄像头初始化失败(%d/3): %s: %s" % (attempt + 1, type(e).__name__, e))
            time.sleep_ms(1000)
    _wait_wdt("摄像头三次都没起来")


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
#  连接管理
# ============================================================
def drop_conn(why=""):
    conn = S["conn"]
    S["conn"] = None
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    if why:
        print("断开：%s（回等待，随时可重连）" % why)


def emit_status(state=0, prog=0):
    """状态包 9 字节，格式与 v15 一致：adc(2) thr(2) state mpu_ok vib(2) prog"""
    conn = S["conn"]
    if conn is None:
        return False
    try:
        conn.sendall(HDR_STAT + bytes([
            0, 0,                                       # adc 高/低（v16 无光敏，恒 0）
            0, DEFAULT_THR,                             # thr
            state,                                      # 0 = IDLE
            0,                                          # mpu_ok（v16 无 MPU，恒 0）
            0, 0,                                       # vib
            prog & 0xFF,
        ]))
        return True
    except Exception:
        return False


# ============================================================
#  拍一张 / 拍一组
# ============================================================
def do_shot(cam, fl, mode):
    # ★ 先等 TRIGGER_DELAY_MS —— 这段时间补光灯是灭的，画面里不该有人影
    if TRIGGER_DELAY_MS > 0:
        print("   → 延时 %dms 后按快门 ..." % TRIGGER_DELAY_MS)
        time.sleep_ms(TRIGGER_DELAY_MS)

    t0 = time.ticks_ms()

    # ★ v17：拍照失败重试一次。相机偶发取帧失败是常见现象，
    #   v16 里这一抛就把整支程序带走，焊死的板子就再也起不来了。
    img = None
    for attempt in range(2):
        try:
            if mode == "F":
                img = grab_shot(cam, fl)
            else:
                img = take_photo(cam)
                # P 模式不点补光灯，拍完短闪一下告诉操作者"这一张已经有了"
                fl.value(1); time.sleep_ms(ACK_MS); fl.value(0)
            if img and len(img) > 0:
                break
            img = None
        except Exception as e:
            img = None
            print("!! 拍照失败(%d/2): %s: %s" % (attempt + 1, type(e).__name__, e))
            try:
                fl.value(0)          # 别让补光灯卡在常亮
            except Exception:
                pass
            time.sleep_ms(250)

    if img is None:
        print("!! 连拍两次都没取到图 → 跳过本次，继续待命")
        return False

    n = len(img)
    conn = S["conn"]
    sent = False
    if conn is not None:
        try:
            conn.settimeout(SEND_TIMEOUT_S)
            conn.sendall(HDR_PHOTO)
            conn.sendall(pad_frame(img))
            conn.settimeout(RECV_TIMEOUT_S)
            sent = True
        except Exception as e:
            print("!! 推图失败 (%s): %s" % (type(e).__name__, e))
            drop_conn("推图异常")
    del img
    dt = time.ticks_diff(time.ticks_ms(), t0)
    print(">> 拍照 %s  len=%d  推图=%s  耗时=%dms"
          % (mode, n, "是" if sent else "否(无客户端)", dt))
    return sent


# ============================================================
#  主循环（非阻塞：TCP 客户端 / UDP 命令 / 有线按键 三路同时听）
# ============================================================
def _parse_cmd(data, q):
    for b in data:
        c = chr(b)
        if c in "Ff":
            q.append("F")
        elif c in "Pp":
            q.append("P")


def serve(cam, fl):
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", TCP_PORT))
    srv.listen(1)
    try:
        srv.setblocking(False)
    except Exception:
        pass
    print("TCP  listen", TCP_PORT, "(等 C6)")

    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    except Exception:
        pass
    udp.bind(("0.0.0.0", UDP_PORT))
    try:
        udp.setblocking(False)
    except Exception:
        pass
    print("UDP  listen", UDP_PORT, "(备用无线触发，不接也行)")

    btn = None
    if BTN_PIN is not None:
        btn = Pin(BTN_PIN, Pin.IN, Pin.PULL_UP)
        print("有线触发 GPIO%d（%s 有效；不接线=悬空=不触发）"
              % (BTN_PIN, "低电平" if BTN_ACTIVE_LOW else "高电平"))

    pending = []
    last_hb = 0
    last_rx = time.ticks_ms()
    btn_raw = btn.value() if btn else 1
    btn_stable = btn_raw
    btn_t = time.ticks_ms()
    btn_fired = False

    print("--- 待命：按 C6 的 BOOT 键 → 等 %dms 后拍一张 ---" % TRIGGER_DELAY_MS)

    while True:
        if WDT_OK:
            wdt.feed()
        t_loop = time.ticks_ms()

        # ---------- 1) 收事件 ----------
        poll = select.poll()
        poll.register(srv, select.POLLIN)
        poll.register(udp, select.POLLIN)
        conn = S["conn"]
        if conn is not None:
            try:
                poll.register(conn, select.POLLIN)
            except Exception:
                pass

        for obj, _ev in poll.poll(0):
            if obj is udp:
                try:
                    data, addr = udp.recvfrom(64)
                except OSError:
                    data = b""
                if data:
                    print("[UDP] %s -> %r" % (addr, data))
                    _parse_cmd(data, pending)

            elif obj is srv:
                try:
                    c2, addr = srv.accept()
                except OSError:
                    c2 = None
                if c2 is not None:
                    try:
                        c2.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    except Exception:
                        pass
                    try:
                        c2.settimeout(RECV_TIMEOUT_S)
                    except Exception:
                        pass
                    S["conn"] = c2
                    last_rx = t_loop
                    if emit_status(0):
                        print("客户端连上:", addr)
                    else:
                        print("握手失败（疑似死连接），丢弃")
                        drop_conn()

            elif conn is not None and obj is conn:
                try:
                    data = conn.recv(64)
                except Exception:
                    data = b""
                if not data:
                    drop_conn("对端关闭")
                else:
                    last_rx = t_loop
                    _parse_cmd(data, pending)

        # ---------- 2) 有线按键（消抖 + 单次触发） ----------
        if btn is not None:
            v = btn.value()
            if v != btn_raw:
                btn_raw = v
                btn_t = t_loop
            if v != btn_stable and time.ticks_diff(t_loop, btn_t) >= BTN_DEBOUNCE_MS:
                btn_stable = v
                pressed = (v == 0) if BTN_ACTIVE_LOW else (v == 1)
                if pressed:
                    if not btn_fired:
                        btn_fired = True
                        pending.append("F")
                        print("[BTN] 有线按键触发")
                else:
                    btn_fired = False

        # ---------- 3) 执行拍照 ----------
        if pending:
            mode = pending.pop(0)
            pending = []
            for i in range(SHOTS_PER_TRIGGER):
                do_shot(cam, fl, mode)
                if i + 1 < SHOTS_PER_TRIGGER:
                    time.sleep_ms(120)
            last_hb = time.ticks_ms()

        # ---------- 4) 状态心跳（给 C6 的，没连就不发） ----------
        if time.ticks_diff(t_loop, last_hb) >= STAT_HB_MS:
            last_hb = t_loop
            if S["conn"] is not None and not emit_status(0):
                drop_conn("状态包发失败")

        # ---------- 5) 对端静默超时 ----------
        if S["conn"] is not None and time.ticks_diff(t_loop, last_rx) > PEER_TIMEOUT_MS:
            drop_conn("对端静默 > %dms" % PEER_TIMEOUT_MS)

        # ---------- 6) 节奏 ----------
        gap = LOOP_MS - time.ticks_diff(time.ticks_ms(), t_loop)
        if gap > 0:
            time.sleep_ms(gap)


def main():
    start_ap()

    fl = Pin(FLASH_PIN, Pin.OUT, value=0)
    flash_selftest(fl)

    cam = init_camera()

    try:
        for _ in range(3):
            img = cam.capture()
            del img
    except Exception as e:
        print("!! warmup 取帧失败（不影响后面，继续）:", type(e).__name__, e)

    print("warmup done | v17 就绪 (ESP32-CAM + MB)")
    print("  闪光灯 GPIO%d 亮 %dms | 触发延时 %dms | UDP %d | TCP %d | 有线 GPIO%s"
          % (FLASH_PIN, FLASH_LEAD_MS, TRIGGER_DELAY_MS, UDP_PORT, TCP_PORT, BTN_PIN))
    print("  看门狗: %s" % ("%dms 已启用" % WDT_TIMEOUT_MS if WDT_OK else "不可用"))

    # ★ v17：serve() 整个包一层，任何漏出来的异常都只重建服务，不让程序结束。
    #   焊死的板子一旦 main.py 退出就变砖了，这里必须兜住。
    while True:
        try:
            serve(cam, fl)
        except Exception as e:
            print("!! serve 退出 (%s: %s) → 2 秒后重建服务" % (type(e).__name__, e))
            try:
                fl.value(0)
            except Exception:
                pass
            drop_conn()
            time.sleep_ms(2000)


main()
