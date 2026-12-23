# -*- coding: utf-8 -*-
"""_build_lvl3_photo.py —— 在 v9 拍照固件上，插入「开机选档」流程。

不改动 v9 原有逻辑，只做三处：
  1. 配置区加三档参数
  2. led_selftest 之后加 pick_brightness()
  3. main() 里：先灯 → 自检 → 选档 → 再开热点 / 开摄像头
"""
import io
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

SRC = "板载备份/main_v9_S3_备份_20261104.py"
DST = "s3cam_lvl3.py"

src = open(SRC, encoding="utf-8").read()

# ---------- 1. 配置区 ----------
old1 = "LED_LEVEL     = 96            # 白光强度 0-255。全白 255 很刺眼也费电，先用 96"
new1 = '''LED_LEVEL     = 96            # 启动默认值；开机选档后会被覆盖

# ★ 三档可调（2026-11-04 张大师定：三档，档次差别要明显）
#   为什么不是均分 85/170/255：人眼对亮度近似对数，均分看着像"前两档差不多、
#   最后一档突然爆亮"。按感知均匀分，落点就在 32 / 110 / 220。
LED_LEVELS    = [32, 110, 220]
LEVEL_NAMES   = ["弱", "中", "强"]
LEVEL_START   = 1             # 开机默认停在中档（约等于原来用的 96）
LEVEL_HOLD_MS = 1200          # 切档后亮多久让人看清
LEVEL_LOCK_MS = 1500          # 按住多久算"确认锁定"'''
assert old1 in src, "配置行没找到"
src = src.replace(old1, new1, 1)

# ---------- 1b. 关掉红绿蓝白自检，改用"弱中强"当自检 ----------
old1b = "LED_SELFTEST  = True          # 上电自检：红→绿→蓝→白 各 0.6 秒"
new1b = '''LED_SELFTEST  = False         # ★ 2026-11-04 张大师定：红绿蓝白自检删掉
                              #   直接用下面的"弱→中→强"预览当自检：
                              #   灯不亮 = 坏；亮了三档全看到，还顺便看清工作亮度，
                              #   比闪四色有用，也少 2.4 秒开机时间'''
assert old1b in src, "LED_SELFTEST 行没找到"
src = src.replace(old1b, new1b, 1)

# ---------- 2. 插入选档函数 ----------
FUNC = '''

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
    print("")

    while True:
        # 到点自动熄灯，但循环不停，按键随时有效
        if lit_until is not None and \
                time.ticks_diff(time.ticks_ms(), lit_until) >= 0:
            led.off()
            lit_until = None

        if btn.value() == 0:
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
'''

anchor = "def start_ap():"
assert anchor in src, "start_ap 锚点没找到"
body = "\n" + FUNC.strip("\n") + "\n\n\n"
src = src.replace(anchor, body + anchor, 1)

# ---------- 3. 改 main() ----------
old3 = '''def main():
    start_ap()
    cam = init_camera()

    led = Ws2812(LED_PIN, LED_N)
    if not led.ok:
        print("!! 板载 WS2812 点不亮（固件既没 neopixel 也没 bitstream）")
        print("   备选方案：外接一颗普通白光 LED 到空闲脚，改用 Pin 直驱")
    led_selftest(led)'''

new3 = '''def main():
    # ★ 顺序：先灯 → 自检 → 选档 → 再开热点、开摄像头
    #   为什么不先开热点：选档最长可能几十秒，热点先开会让手上的屏
    #   早早显示"待命"却始终拍不了，反而让人以为坏了。
    led = Ws2812(LED_PIN, LED_N)
    if not led.ok:
        print("!! 板载 WS2812 点不亮（固件既没 neopixel 也没 bitstream）")
        print("   备选方案：外接一颗普通白光 LED 到空闲脚，改用 Pin 直驱")
    led_selftest(led)

    pick_brightness(led)          # ★ 开机选档，长按锁定

    start_ap()
    cam = init_camera()'''

assert old3 in src, "main() 段没找到"
src = src.replace(old3, new3, 1)

# ---------- 4. 就绪提示加档位 ----------
old4 = '''    print("warmup done | 纯手动模式就绪")'''
new4 = '''    print("warmup done | 纯手动模式就绪")
    print("  本次补光档位：%d/255" % LED_LEVEL)'''
assert old4 in src
src = src.replace(old4, new4, 1)

open(DST, "w", encoding="utf-8").write(src)
print("已生成 %s（%d 字节）" % (DST, len(src.encode("utf-8"))))
