# -*- coding: utf-8 -*-
"""C3 相机接收端 —— 开机自启入口。

板上只允许存在这一个 main.py。

============================================================
【开机顺序：屏幕尽早亮，网络慢慢来】2026-12-02 重排
原来黑屏要等约 10 秒，实测原因是：
    WiFi 激活      1 ms
    scan           2493 ms   ← 全信道扫，改掉了
    connect 等 IP  2756 ms
    初始化屏幕      412 ms
    import camapp  4625 ms   ← 其中 3.9 秒是 font_index 那个 23KB 字典
现在改成：WiFi 激活 → 立刻点屏（约 0.7 秒见到光）→ 连相机 → 载界面。
屏幕一亮用户就知道机器活着，后面慢点也不慌。

============================================================
【禁止事项】
绝对不要写 `sys.stdout = xxx`。
MicroPython 给 sys.stdout 赋值时会先冲刷旧流（USB Serial/JTAG）。
主机不在时（拔线、mpremote 退出）底层 usb_serial_jtag_write_bytes
用 portMAX_DELAY 永久等待 —— 程序卡死在那一行，屏全黑、无日志。

这跟读牌版当年那桩"硬复位全黑、软重启却正常"的悬案是同一个根因。
所以这里默认不打印；要看日志在板上建个空文件 debug.on，
camapp.py 会打开打印开关。
============================================================

崩溃处理：
和读牌版不同 —— 接收端是长期在线的设备，崩了不该停在那儿等人工。
所以崩溃后把背光拉满（让"亮屏无画面"和"全黑"一眼分开）、
写 crash.log（只保留最后一次，硬复位后串口抓不到，落盘的不丢），
5 秒后自己重启。

启动探针 boot.log 每次开机重写，记录走到第几步。
排查"屏黑"先看它：能直接判断是没启动、卡住了，还是程序自己崩了。
"""
import time
import os
import gc

_BOOT_LOG = 'boot.log'
_CRASH_LOG = 'crash.log'

# 相机 AP。必须和 camapp.py 的 AP_SSID / AP_PASS 一致。
_AP_SSID = 'BaconESP32-CAM'
_AP_PASS = '12345678'

# 开机底色：深蓝灰。纯黑和"没通电"分不清，这个一眼能看出屏已经亮了。
_BOOT_BG = 0x0841
_BAR_OFF = 0x2945       # 未完成的进度格
_BAR_ON = 0x3D9F        # 已完成的进度格


def _mark(tag):
    """启动探针。写不进去也不能影响启动，所以全部吞掉。

    带毫秒时间戳：开机慢不慢、慢在哪一步，看 boot.log 的时间线一眼就知道，
    不用再靠串口抓（那条路一插电脑就软复位，看到的全是假的）。
    """
    try:
        with open(_BOOT_LOG, 'a') as f:
            f.write('%6d  %s\n' % (time.ticks_ms(), tag))
    except Exception:
        pass


def _debug_on():
    try:
        os.stat('debug.on')
        return True
    except OSError:
        return False


def _progress(lcd, step, total=3):
    """开机进度条。纯矩形，不依赖字库 —— 这会儿字库还没载入呢。

    开机总共四五秒，进度条本身没什么信息量，但能让人看出"在动、没死"。
    """
    try:
        bw = 38
        gap = 10
        span = total * bw + (total - 1) * gap
        x0 = (240 - span) // 2
        y = 128
        for i in range(total):
            c = _BAR_ON if i < step else _BAR_OFF
            lcd.fill_rect(x0 + i * (bw + gap), y, bw, 6, c)
    except Exception:
        pass


try:
    os.remove(_BOOT_LOG)
except OSError:
    pass

_mark('1 entry')
time.sleep_ms(100)
_mark('2 free=%d' % gc.mem_free())

# ── 第 1 步：WiFi 先激活 ──────────────────────────────────
# ★ 必须抢在 import camapp 之前 ★
#   它要一大块**连续**内存。camapp 一载入字库就把堆打碎，
#   之后再 active(True) 就是 OSError('WiFi Out of Memory')，
#   然后 5 秒重启转圈 —— 真机上表现就是"一直黑屏重启"。
#   这一步只要 1ms，不占开机时间。
_wlan0 = None
try:
    import network
    _wlan0 = network.WLAN(network.STA_IF)
    _wlan0.active(True)
    _mark('3 wifi active free=%d' % gc.mem_free())
except Exception as e:
    _mark('3 wifi FAIL %r' % (e,))

# ── 第 2 步：立刻点屏 ────────────────────────────────────
# 到这儿累计约 0.7 秒。用户看到屏亮 + 一格进度，就知道机器在启动。
# 屏幕亮着，后面连网、载字库慢一点都无所谓了。
_lcd = None
try:
    import st7789
    import backlight
    _lcd = st7789.ST7789()
    _lcd.fill(_BOOT_BG)
    backlight.init(5)               # 先给中档亮度，camapp 会按存的设置覆盖
    _progress(_lcd, 1)
    _mark('4 screen on free=%d' % gc.mem_free())
except Exception as e:
    _mark('4 screen FAIL %r' % (e,))

# ── 第 3 步：发起连接（不等结果）────────────────────────────
# ★ 不扫描，直接 connect ★
#   实测 scan 要 2493ms、connect 要 2756ms，先扫再连白花 2.5 秒。
#   相机没开时 connect 也是 2~3 秒返回 201，和扫描代价相当，
#   所以"直接连"在任何情况下都不亏。
# ★ 发起后立刻往下走，不在这儿干等 ★
#   握手是 WiFi 任务在后台跑的，这 0.7 秒正好用来载字库 —— 白等太浪费。
#   等结果放到第 5 步，那时字库已经好了。
_t_conn0 = 0
if _wlan0 is not None:
    _t_conn0 = time.ticks_ms()
    try:
        _wlan0.connect(_AP_SSID, _AP_PASS)
        _mark('5a connect fired')
    except Exception as e:
        _mark('5a connect FAIL %r' % (e,))
    if _lcd is not None:
        _progress(_lcd, 2)

try:
    # ── 第 4 步：载入界面 ────────────────────────────────
    # 这是开机最重的一步。以前要 4.6 秒，其中 3.9 秒耗在 font_index 那个
    # 23KB 字典上（每次开机都要重新解析编译）。换成二进制索引后只要 0.7 秒。
    import camapp
    _mark('5b camapp imported free=%d' % gc.mem_free())
    if _lcd is not None:
        camapp.lcd = _lcd           # 复用已初始化的屏，省掉 412ms 重建
    else:
        camapp.lcd = None           # 让 camapp 自己建（兜底）

    # ── 第 5 步：不在这儿等连接 ──────────────────────────
    # 以前这里要干等 3.5 秒（相机没开时就是白等）。现在不等了 ——
    # 握手在后台继续跑，界面先交给用户。camapp 的主循环看到 status=1001
    # 会自己接着等，1 秒一轮，连上自动补上，全程不打断握手。
    if _t_conn0:
        _mark('5c conn=%d free=%d' % (1 if _wlan0.isconnected() else 0,
                                      gc.mem_free()))
        if _lcd is not None:
            _progress(_lcd, 3)

    camapp.main()
    _mark('7 camapp.main returned')
except BaseException as e:
    # 串口连一下就打断（mpremote 每次连接都会），这是人工操作不是崩溃。
    # 不动背光、不写 crash.log，免得把诊断记录污染成一堆假的"崩溃"。
    if isinstance(e, KeyboardInterrupt):
        raise

    _mark('ERR ' + repr(e))

    # 背光拉满：纯 GPIO，不经 PWM。这样"有光无画面"=程序崩了，
    # "全黑"=连启动都没走到，两种情况一眼分开。
    try:
        import machine
        import pins
        machine.Pin(pins.TFT_BL, machine.Pin.OUT, value=1)
    except Exception:
        pass

    try:
        import sys as _sys
        with open(_CRASH_LOG, 'w') as f:
            f.write('time=%s\n' % time.ticks_ms())
            _sys.print_exception(e, f)
    except Exception:
        pass

    # 接收端长期在线，崩了就自己爬起来，不在这儿等人工。
    _mark('8 reset in 5s')
    time.sleep(5)
    try:
        import machine
        machine.reset()
    except Exception:
        raise
