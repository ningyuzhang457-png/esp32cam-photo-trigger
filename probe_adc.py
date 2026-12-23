# -*- coding: utf-8 -*-
"""
probe_adc.py —— 光敏脚自检（找出排针上哪个脚能读模拟量）
项目：《04 摄像头触发拍照 / 色盅自动拍照》
目标板：ESP32-S3-CAM（16 针小板）

跑法（S3 是 COM5，按实际改）：
    python -m mpremote connect COM5 run probe_adc.py

现象：脚本会连续打印 20 秒。这 20 秒里用**手指遮住光敏、再放开**，
      看哪一列的数值跟着大幅变化 —— 那个 IO 就是你的光敏脚。

安全：只碰 ADC 脚，不碰 GPIO26~32（片内 Flash）、GPIO33~37（PSRAM）、
      GPIO19/20（USB）。所以跑这个脚本不会搞崩板子。
"""

from machine import Pin, ADC
import time

# 候选脚：S3 的 ADC1 = IO1~10，ADC2 = IO11~20。
# 这里只列"有可能是干净模拟脚"的，摄像头/USB/Flash/PSRAM 独占的已剔除。
CAND = [1, 2, 3, 4, 5, 11, 12, 13, 14, 15, 16, 17, 18]
ADC1 = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10)   # 联网也能用
RUN_SEC = 20

print("=" * 76)
print("光敏脚自检 · %d 秒" % RUN_SEC)
print(">>> 现在开始：用手遮住光敏 / 再放开，反复几次 <<<")
print("=" * 76)

adcs = []
for n in CAND:
    tag = "ADC1" if n in ADC1 else "ADC2"
    try:
        a = ADC(Pin(n))
        try:
            a.atten(ADC.ATTN_11DB)
        except Exception:
            pass
        adcs.append((n, tag, a))
    except Exception as e:
        print("IO%-2d (%s) 配置失败: %s" % (n, tag, e))

print("")
print("        " + "".join("%-9s" % ("IO%d" % n) for n, t, a in adcs))
print("        " + "".join("%-9s" % t for n, t, a in adcs))
print("-" * 76)

t0 = time.ticks_ms()
while time.ticks_diff(time.ticks_ms(), t0) < RUN_SEC * 1000:
    row = ""
    for n, t, a in adcs:
        try:
            v = a.read_u16()
        except Exception:
            v = -1
        row += "%-9d" % v
    print("%-6d %s" % (time.ticks_diff(time.ticks_ms(), t0) // 100, row))
    time.sleep_ms(400)

print("-" * 76)
print("看完了吗？规律是：")
print("  1) 遮光/放光时数值大幅跳变的那个 IO  ->  就是光敏脚（优先选 ADC1 的）")
print("  2) 一直贴着 0 或一直顶满 65535 不变     ->  该脚悬空或没接东西")
print("  3) 数值明显在变的脚若是 IO11~IO18（ADC2）")
print("     -> 能用，但**联网推流后会读不到**，色盅方案不能选它，得换 IO1/IO2/IO3")
print("  4) 所有脚都不动 -> 光敏分压没接上（重点查：LDR 是否跨中缝插、节点是否共点）")
print("=" * 76)
