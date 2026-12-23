# ============================================================
#  c3_boot_remote.py —— C3 SuperMini：按 BOOT 键，遥控 ESP32-CAM 拍一张
# ------------------------------------------------------------
#  链路：C3 BOOT(GPIO9) → WiFi 连 CAM 的热点 → UDP 8889 发 "F"
#        → CAM 闪灯 + 拍照 → 推给连着 TCP 8888 的 C6 屏
#
#  ★ 硬件（C3 SuperMini）
#      BOOT 键 = GPIO9（板上自带，按下为低）
#      蓝  LED = GPIO8（低电平点亮，用来做"发出去了"的反馈）
#      一根线都不用接，只要两块板都通电
#
#  ★ 指示灯含义
#      开机闪 2 下           = 程序起来了
#      连上 AP 亮 150ms      = WiFi 就绪，按键有效
#      AP 连不上 快闪 3 下    = 没连上 CAM（检查 CAM 上电/热点）
#      按键后亮 60ms         = 命令已发出
#
#  ★ 注意：按住 BOOT 再上电，C3 会进下载模式（不跑程序）。正常使用先上电再按。
# ============================================================

import network, socket, time
from machine import Pin

# ---------------- 配置 ----------------
AP_SSID  = "BaconESP32-CAM"
AP_PASS  = "12345678"
CAM_IP   = "192.168.4.1"     # CAM 开热点时的固定网关地址
UDP_PORT = 8889

BOOT_PIN    = 9
LED_PIN     = 8
LED_ACTIVE_LOW = True        # C3 SuperMini 板载蓝灯：低电平亮
DEBOUNCE_MS = 40
CMD         = b"F"           # "F"=开闪光灯拍（暗处）  "P"=不闪直拍（亮处）
CONN_RETRY_MS = 3000


def main():
    led = Pin(LED_PIN, Pin.OUT, value=1 if LED_ACTIVE_LOW else 0)   # 先灭
    boot = Pin(BOOT_PIN, Pin.IN, Pin.PULL_UP)

    def led_on():
        led.value(0 if LED_ACTIVE_LOW else 1)

    def led_off():
        led.value(1 if LED_ACTIVE_LOW else 0)

    # 开机：闪 2 下
    for _ in range(2):
        led_on();  time.sleep_ms(80)
        led_off(); time.sleep_ms(120)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    print("[C3] 连接 AP:", AP_SSID)
    try:
        wlan.connect(AP_SSID, AP_PASS)
    except Exception as e:
        print("[C3] connect 异常:", e)

    linked = False
    last_try = time.ticks_ms()
    n_sent = 0

    btn_raw = boot.value()
    btn_stable = btn_raw
    btn_t = time.ticks_ms()
    btn_fired = False

    print("[C3] 就绪。按 BOOT 键 = 拍一张")
    print("[C3] CMD=%r  →  %s:%d" % (CMD, CAM_IP, UDP_PORT))

    while True:
        t = time.ticks_ms()

        # ---------- 1) WiFi 维持（非阻塞，断了自己重连） ----------
        if wlan.isconnected():
            if not linked:
                linked = True
                print("[C3] 已连上 AP:", wlan.ifconfig())
                led_on(); time.sleep_ms(150); led_off()
        else:
            if linked:
                linked = False
                print("[C3] AP 掉线 → 重新连")
            if time.ticks_diff(t, last_try) > CONN_RETRY_MS:
                last_try = t
                try:
                    wlan.disconnect()
                except Exception:
                    pass
                try:
                    wlan.connect(AP_SSID, AP_PASS)
                    print("[C3] 重试连接 ...")
                except Exception as e:
                    print("[C3] 重连异常:", e)

        # ---------- 2) BOOT 键（消抖 + 单次触发） ----------
        v = boot.value()
        if v != btn_raw:
            btn_raw = v
            btn_t = t
        if v != btn_stable and time.ticks_diff(t, btn_t) >= DEBOUNCE_MS:
            btn_stable = v
            if v == 0:                      # 按下（低电平）
                if not btn_fired:
                    btn_fired = True
                    if linked:
                        try:
                            sock.sendto(CMD, (CAM_IP, UDP_PORT))
                            n_sent += 1
                            led_on(); time.sleep_ms(60); led_off()
                            print("[C3] SNAP #%d 已发出" % n_sent)
                        except Exception as e:
                            print("[C3] 发送失败:", e)
                            for _ in range(3):
                                led_on();  time.sleep_ms(60)
                                led_off(); time.sleep_ms(60)
                    else:
                        print("[C3] 还没连上 AP —— 命令没发出去（等灯常亮/闪一下再按）")
                        for _ in range(3):
                            led_on();  time.sleep_ms(60)
                            led_off(); time.sleep_ms(60)
            else:                            # 松开
                btn_fired = False

        time.sleep_ms(10)


main()
