# -*- coding: utf-8 -*-
"""
gen_easyeda_dice_cam.py —— 生成「色盅自动拍照全套」嘉立创EDA(标准版)原理图 JSON + SVG 预览
输出：
  F:/WorkBuddy/项目/04_摄像头触发拍照/色盅拍照全套_原理图.json
  F:/WorkBuddy/项目/04_摄像头触发拍照/色盅拍照全套_原理图.svg
  F:/WorkBuddy/项目/04_摄像头触发拍照/色盅拍照全套_说明.html

只用 R/T/W/J 四类图元（矩形/文本/导线/结点），不手写 LIB/P。
坐标原点左上角，y 向下。
"""

import json, os

# ================= 布局规划 =================
# 画布 1600 x 1000
# 左半：发射端（S3-CAM 16针小板 居中，左挂 MPU6050/光敏，右标 WS2812 板载灯）
# 右半：接收端（C6-LCD）
# 顶部两条干线：5V/3V3 电源干线（红），GND 地干线（深灰）
# 中间：WiFi 无线链路（虚线，S3 AP ←→ C6 STA），TCP 8888

CW, CH = 1600, 1000

# 干线 y
PWR_Y = 90      # 3V3 干线（红）
GND_Y = 130     # GND 干线（深灰）

# 模块矩形 (x, y, w, h)
M = {
    "title":    (40, 18, 700, 40),

    "mpu":      (60, 260, 240, 260),     # MPU-6050 GY-521 8针
    "ldr":      (60, 600, 240, 160),     # 光敏 LDR（预留）
    "s3":       (420, 220, 340, 480),    # ESP32-S3-CAM 16针
    "wifi":     (820, 420, 200, 120),    # WiFi 链路示意
    "c6":       (1100, 220, 380, 400),   # ESP32-C6-LCD-1.3
    "note":     (820, 660, 660, 260),    # 备注/操作要点
}

XC = {
    "mpu":  M["mpu"][0] + M["mpu"][2] / 2,
    "ldr":  M["ldr"][0] + M["ldr"][2] / 2,
    "s3":   M["s3"][0] + M["s3"][2] / 2,
    "wifi": M["wifi"][0] + M["wifi"][2] / 2,
    "c6":   M["c6"][0] + M["c6"][2] / 2,
}

shapes = []
gid = [0]
def nextg():
    gid[0] += 1
    return "gge%d" % gid[0]

C_PWR   = "#CC2200"   # 3V3 红
C_GND   = "#444444"   # 地
C_SIG   = "#1188AA"   # I2C/信号 蓝
C_TRIG  = "#228822"   # 触发/按键 绿
C_WIFI  = "#8844BB"   # 无线 紫
C_BOX   = "#333333"

def rect(x, y, w, h, stroke=C_BOX, sw=2, fill="none", etype=""):
    shapes.append("R~%d~%d~~~%d~%d~%s~%s~0~%s~%s~0~%s" % (
        x, y, w, h, stroke, sw, fill, nextg(), etype))

def text(x, y, s, color="#111111", size="12pt", weight="normal", anchor="middle"):
    txt = s.replace("~", " ").replace("^", " ")
    # 格式: T~L~x~y~rot~color~fontFamily~fontSize~fontWeight~fontStyle~dominantBaseline~comment~文本~1~anchor~gId~0~~
    # 索引: 0  1  2  3  4   5        6            7        8         9          10              11       12   13  14    15  16 17
    shapes.append("T~L~%d~%d~0~%s~Times New Roman~%s~%s~none~middle~~%s~1~%s~%s~0~~" % (
        x, y, color, size, weight, txt, anchor, nextg()))

def wire(pts, color=C_SIG, sw=1.6, style=0):
    d = " ".join("%d %d" % (px, py) for px, py in pts)
    shapes.append("W~%s~%s~%s~%d~%s~%s~0" % (d, color, sw, style, "none", nextg()))

def node(x, y):
    shapes.append("J~%d~%d~3~%s~%s~0" % (x, y, C_SIG, nextg()))

# ================= 标题 =================
tx, ty, tw, th = M["title"]
rect(*M["title"], fill="#F5F5F5")
text(tx + 14, ty + 26, "色盅自动拍照 · 系统接线原理图（S3-CAM 发射 + C6-LCD 接收）",
     size="16pt", weight="bold", anchor="start")
text(tx + tw - 8, ty + 26, "2026-10-10  v1", size="11pt", color="#777777", anchor="end")

# ================= 电源干线 =================
wire([(300, PWR_Y), (1450, PWR_Y)], C_PWR, 2.5)
text(300, PWR_Y - 12, "3V3 干线（红）", C_PWR, "11pt", "bold", "start")
wire([(300, GND_Y), (1450, GND_Y)], C_GND, 2.5)
text(300, GND_Y - 12, "GND 干线（黑/深灰）", C_GND, "11pt", "bold", "start")

# ================= 模块：MPU-6050 =================
mx, my, mw, mh = M["mpu"]
rect(*M["mpu"], fill="#FFFDF5")
text(XC["mpu"], my + 24, "MPU-6050 (GY-521)", size="13pt", weight="bold")
text(XC["mpu"], my + 44, "I2C 地址 0x68 · AD0 悬空", size="10pt", color="#666666")
mpu_pins = [
    ("VCC",  my + 80), ("GND", my + 110),
    ("SCL",  my + 140), ("SDA", my + 170),
    ("XDA",  my + 200), ("XCL", my + 230),
    ("AD0",  my + 250), ("INT", my + 250),
]
# 左列 4 针，右列 4 针
for i, (name, py) in enumerate(mpu_pins[:4]):
    text(mx + 18, py, name, size="11pt", weight="bold", anchor="start")
    node(mx, py)
for i, (name, py) in enumerate(mpu_pins[4:]):
    text(mx + mw - 18, my + 80 + i * 30, name, size="11pt", weight="bold", anchor="end")
    node(mx + mw, my + 80 + i * 30)
text(XC["mpu"], my + mh - 10, "XDA/XCL/AD0/INT 悬空不接", size="9pt", color="#999999")

# ================= 模块：光敏 LDR =================
lx, ly, lw, lh = M["ldr"]
rect(*M["ldr"], fill="#FFFDF5", stroke="#AAAAAA", sw=1.6)
text(XC["ldr"], ly + 24, "光敏 LDR（预留·第二版）", size="12pt", weight="bold", color="#888888")
text(XC["ldr"], ly + 46, "接 GPIO1 (ADC1)", size="10pt", color="#888888")
text(XC["ldr"], ly + 76, "脚1 → 3V3", size="11pt", anchor="start", color="#888888")
text(XC["ldr"], ly + 100, "脚2 → GPIO1", size="11pt", anchor="start", color="#888888")
text(XC["ldr"], ly + 124, "GPIO1 内部下拉 ~45k", size="9pt", color="#999999")
text(XC["ldr"], ly + 142, "当前固件未启用 (NO_LDR)", size="9pt", color="#BB5555")
node(lx, ly + 90)
node(lx + lw, ly + 90)

# ================= 模块：S3-CAM =================
sx, sy, sw_, sh_ = M["s3"]
rect(*M["s3"], fill="#F0F7FF", stroke="#2266CC", sw=2.4)
text(XC["s3"], sy + 26, "ESP32-S3-CAM（16 针小板）", size="14pt", weight="bold", color="#2255AA")
text(XC["s3"], sy + 48, "Micro-USB = UART/CH343 · COM8", size="10pt", color="#666666")
text(XC["s3"], sy + 66, "OV2640 摄像头（FPC 排线，板上集成）", size="10pt", color="#666666")
text(XC["s3"], sy + 84, "板载 WS2812 补光灯 = GPIO48", size="10pt", color="#BB6600")

# 左排针（顶→底）：GPIO0 GPIO14 GPIO47 GPIO48 GPIO1 GND 5V
left_pins = [
    ("GPIO0",  sy + 130, "#999999"),
    ("GPIO14", sy + 160, "#999999"),
    ("GPIO47", sy + 190, "#1188AA"),
    ("GPIO48", sy + 220, "#1188AA"),
    ("GPIO1",  sy + 250, "#888888"),
    ("GND",    sy + 280, "#444444"),
    ("5V",     sy + 310, "#CC2200"),
    ("3V3",    sy + 340, "#CC2200"),
]
for name, py, c in left_pins:
    text(sx + 16, py, name, size="11pt", weight="bold", color=c, anchor="start")
    node(sx, py)

# 右排针：RST GPIO44 GPIO43 GPIO42 GPIO41 GPIO46 GND 3V3
right_pins = [
    ("RST",    sy + 130), ("GPIO44(U0RXD)", sy + 160),
    ("GPIO43(U0TXD)", sy + 190), ("GPIO42", sy + 220),
    ("GPIO41", sy + 250), ("GPIO46", sy + 280),
    ("GND",    sy + 310), ("3V3", sy + 340),
]
for i, (name, py) in enumerate(right_pins):
    c = "#444444" if "GND" in name else ("#CC2200" if name == "3V3" else "#999999")
    text(sx + sw_ - 16, py, name, size="10.5pt", weight="bold", color=c, anchor="end")
    node(sx + sw_, py)

text(XC["s3"], sy + 104, "禁碰: GPIO0/46 GPIO43/44 35~37",
     size="9pt", color="#BB3333")

# ================= 模块：WiFi 链路 =================
wx, wy, ww, wh = M["wifi"]
rect(*M["wifi"], fill="#FAF5FF", stroke=C_WIFI, sw=1.6)
text(XC["wifi"], wy + 30, "WiFi 热点（无线）", size="12pt", weight="bold", color=C_WIFI)
text(XC["wifi"], wy + 54, "SSID: BaconESP32-CAM", size="10pt")
text(XC["wifi"], wy + 74, "PASS: 12345678", size="10pt")
text(XC["wifi"], wy + 94, "TCP 8888 推帧/状态包", size="10pt")

# ================= 模块：C6-LCD =================
cx, cy, cw_, ch_ = M["c6"]
rect(*M["c6"], fill="#F7FFF0", stroke="#337711", sw=2.4)
text(XC["c6"], cy + 26, "ESP32-C6-LCD-1.3（接收端）", size="14pt", weight="bold", color="#336611")
text(XC["c6"], cy + 48, "ST7789 240x240 · SCLK=7 MOSI=6", size="10pt", color="#666666")
text(XC["c6"], cy + 66, "CS=14 DC=15 RST=21 BL=22", size="10pt", color="#666666")

c6_pins = [
    ("BOOT键 GPIO9 → 发 F(亮光拍照)", cy + 110, C_TRIG),
    ("GPIO0/1/2 → 外接键 P/L/D(预留)", cy + 138, "#888888"),
    ("USB-C → 供电+串口(COM4)", cy + 166, "#666666"),
]
for name, py, c in c6_pins:
    text(XC["c6"], py, name, size="11pt", color=c)

text(XC["c6"], cy + 210, "固件: esp32c6_viewer_v7.py", size="11pt", weight="bold")
text(XC["c6"], cy + 232, "显示: S3状态 / PHOTO 角标 / 冻结5s", size="10pt", color="#666666")
text(XC["c6"], cy + 250, "每 1s 回 'K' 保活", size="10pt", color="#666666")

# C6 电源针
text(cx + 30, cy + 300, "3V3", size="11pt", weight="bold", color="#CC2200", anchor="start")
node(cx, cy + 300)
text(cx + 30, cy + 330, "GND", size="11pt", weight="bold", color="#444444", anchor="start")
node(cx, cy + 330)
text(cx + 30, cy + 360, "5V", size="11pt", weight="bold", color="#CC2200", anchor="start")
node(cx, cy + 360)

# ================= 模块：备注 =================
nx, ny, nw, nh = M["note"]
rect(*M["note"], fill="#FFFFF8", stroke="#999999", sw=1.4)
text(nx + 16, ny + 26, "操作要点 / 已验证事项", size="13pt", weight="bold", anchor="start")
notes = [
    "1. MPU-6050 与板载 WS2812 共用 GPIO48 —— 已实测共存可行（2026-10-08）",
    "2. S3 写入底板芯片 = CH343，插电脑是 COM8（不是旧记的 COM5）",
    "3. 上电流程：S3 开 AP → C6 自动连 → 屏出 TEST: ARMED 即武装",
    "4. 触发：弹一下 MPU → 静止 1s → 灯闪连拍 3 张 → 传 C6 → LOCKED",
    "5. LOCKED 后再弹 MPU 重新武装；BOOT 键随时手动拍照",
    "6. 面包板供电勿从 C6 5V 借电（WiFi 峰值 ~500mA），用 MB102 或 USB 充电头",
    "7. 光敏第二版再接：3V3—LDR—GPIO1，上电时 C6 屏须见 L=1（环境够亮）",
]
for i, s in enumerate(notes):
    text(nx + 16, ny + 56 + i * 26, s, size="10.5pt", anchor="start")

# ================= 导线：MPU ↔ S3 =================
# MPU VCC -> 3V3 干线
def vjoin(x1, y1, x2, y2, color, style=0):
    """L 型两段线"""
    wire([(x1, y1), (x1, y2), (x2, y2)], color, style=style)

# VCC: MPU左上 -> 上行到 3V3 干线
vjoin(mx, my + 80, mx + 40, PWR_Y, C_PWR)
# GND: MPU 左 GND
vjoin(mx, my + 110, mx + 70, GND_Y, C_GND)
# SCL: MPU SCL(左列第3) -> 向下走模块底部通道 -> S3 GPIO48(左列第4)
wire([(mx, my + 140), (mx - 20, my + 140), (mx - 20, 780), (sx - 20, 780), (sx - 20, sy + 220), (sx, sy + 220)], C_SIG)
node(mx, my + 140); node(sx, sy + 220)
# SDA: MPU SDA -> 更下方通道 -> S3 GPIO47
wire([(mx, my + 170), (mx - 40, my + 170), (mx - 40, 810), (sx - 40, 810), (sx - 40, sy + 190), (sx, sy + 190)], C_SIG)
node(mx, my + 170); node(sx, sy + 190)

# 标签（放走线通道右侧、不压线不越界）
text(mx - 20, 764, "SCL", C_SIG, "9.5pt")
text(mx - 40, 822, "SDA", C_SIG, "9.5pt")
text(sx - 60, 770, "SCL→GPIO48", C_SIG, "9.5pt", "bold", "end")
text(sx - 60, 818, "SDA→GPIO47", C_SIG, "9.5pt", "bold", "end")

# ================= 导线：LDR ↔ S3 =================
# LDR 脚2 -> S3 GPIO1（虚线，走 LDR 右侧通道）
wire([(lx + lw, ly + 90), (lx + lw + 30, ly + 90), (lx + lw + 30, sy + 250), (sx, sy + 250)], "#AAAAAA", 1.4, 1)
node(lx + lw, ly + 90); node(sx, sy + 250)
text(lx + lw + 38, sy + 240, "脚2→GPIO1（预留）", "#999999", "9.5pt", "bold", "start")

# ================= 导线：S3 电源挂干线 =================
# 3V3 右排 -> 3V3 干线
vjoin(sx + sw_, sy + 340, sx + sw_ + 40, PWR_Y, C_PWR)
# GND 左排 -> GND 干线
vjoin(sx, sy + 280, sx - 30, GND_Y, C_GND)
# 5V 左排 —— 标注"面包板供电入口"
text(sx + 16, sy + 310 + 22, "5V: MB102 / USB 充电头供电入口", "#CC2200", "9.5pt", "bold", "start")

# ================= 导线：S3 ↔ WiFi ↔ C6 =================
# S3 右侧 GPIO41 -> WiFi 框（虚线=无线链路示意）
wire([(sx + sw_, sy + 250), (sx + sw_ + 25, sy + 250), (sx + sw_ + 25, wy + 40), (M["wifi"][0], wy + 40)], C_WIFI, 1.6, 1)
node(sx + sw_, sy + 250)
text(sx + sw_ + 32, wy + 20, "AP 热点", C_WIFI, "9.5pt", "bold", "start")
# WiFi 框 -> C6（虚线）
wire([(M["wifi"][0] + ww, wy + 40), (M["wifi"][0] + ww + 25, wy + 40), (M["wifi"][0] + ww + 25, cy + 90), (cx, cy + 90)], C_WIFI, 1.6, 1)
node(cx, cy + 90)
text(M["wifi"][0] + ww + 32, cy + 80, "STA 接入", C_WIFI, "9.5pt", "bold", "start")

# ================= C6 电源挂干线 =================
vjoin(cx, cy + 300, cx - 40, PWR_Y, C_PWR)
vjoin(cx, cy + 330, cx - 70, GND_Y, C_GND)

# ================= 自检 =================
def rect_overlap(a, b):
    ax, ay, aw, ah = a; bx, by, bw, bh = b
    return not (ax + aw <= bx or bx + bw <= ax or ay + ah <= by or by + bh <= ay)

names = [k for k in M if k != "title"]
overlaps = [(a, b) for i, a in enumerate(names) for b in names[i+1:] if rect_overlap(M[a], M[b])]
assert not overlaps, "矩形重叠: %s" % overlaps

def in_any_rect(x, y, exclude):
    for k in names:
        if k in exclude:
            continue
        rx, ry, rw, rh = M[k]
        if rx < x < rx + rw and ry < y < ry + rh:
            return k
    return None

# 检查每条 W 线是否穿过无关模块
bad = 0
for s in shapes:
    if s.startswith("W~"):
        parts = s.split("~")
        coords = list(map(int, parts[1].split()))
        pts = list(zip(coords[0::2], coords[1::2]))
        for i in range(len(pts) - 1):
            (x1, y1), (x2, y2) = pts[i], pts[i+1]
            mxm, mym = (x1 + x2) // 2, (y1 + y2) // 2
            hit = in_any_rect(mxm, mym, exclude=())
            if hit and hit not in ("wifi",):
                bad += 1
                print("WARN 线穿模块 %s: (%d,%d)-(%d,%d)" % (hit, x1, y1, x2, y2))
# 字段数检查
for s in shapes:
    parts = s.split("~")
    t = parts[0]
    if t == "R" and len(parts) != 14: raise AssertionError("R字段数%d" % len(parts))
    if t == "T" and len(parts) != 19: raise AssertionError("T字段数%d: %s" % (len(parts), s[:80]))
    if t == "W" and len(parts) != 8:  raise AssertionError("W字段数%d" % len(parts))
    if t == "J" and len(parts) != 7:  raise AssertionError("J字段数%d" % len(parts))

print("自检完成：矩形 %d 个，图元 %d 个，穿框警告 %d" % (len(M)-1, len(shapes), bad))

# ================= 输出 JSON =================
doc = {
    "docType": "1",
    "editorVersion": "6.3.0",
    "title": "色盅自动拍照全套接线图",
    "head": {
        "docType": "1", "editorVersion": "6.3.0", "c_para": {},
        "x": "4000", "y": "3000", "hasIdFlag": True, "newgId": True,
        "importFlag": 0, "transformList": "", "c_spiceCmd": "",
        "isSheet": True, "importedFrom": ""
    },
    "canvas": "CA~1000~1000~#FFFFFF~yes~#CCCCCC~10~1600~1000~line~0.5~mm~1~45~~0.5~4000~3000~0~none",
    "shape": shapes,
}
out_json = "F:/WorkBuddy/项目/04_摄像头触发拍照/色盅拍照全套_原理图.json"
with open(out_json, "w", encoding="utf-8") as f:
    json.dump(doc, f, ensure_ascii=False, indent=1)
print("JSON ->", out_json)

# ================= 输出 SVG（同源坐标） =================
def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

svg = ['<?xml version="1.0" encoding="UTF-8"?>',
       '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
       'font-family="SimHei, Microsoft YaHei, sans-serif">' % (CW, CH, CW, CH),
       '<rect width="%d" height="%d" fill="white"/>' % (CW, CH)]

for s in shapes:
    p = s.split("~")
    if p[0] == "R":
        x, y, w, h = int(p[1]), int(p[2]), int(p[5]), int(p[6])
        fill = p[10] if p[10] != "none" else "none"
        svg.append('<rect x="%d" y="%d" width="%d" height="%d" stroke="%s" stroke-width="%s" fill="%s"/>'
                   % (x, y, w, h, p[7], p[8], fill))
    elif p[0] == "T":
        x, y = int(p[2]), int(p[3])
        color, size, weight = p[5], p[6], p[8]
        txt = esc(p[12])
        anchor = "start" if p[15] == "start" else ("end" if p[15] == "end" else "middle")
        px = float(p[7].replace("pt", "")) if p[7].endswith("pt") else 12
        dy = px * 0.36
        svg.append('<text x="%d" y="%d" fill="%s" font-size="%s" font-weight="%s" text-anchor="%s">%s</text>'
                   % (x, y + dy, color, size, weight if weight != "normal" else "normal", anchor, txt))
    elif p[0] == "W":
        coords = list(map(int, p[1].split()))
        pts = " ".join("%d,%d" % (coords[i], coords[i+1]) for i in range(0, len(coords), 2))
        dash = ' stroke-dasharray="6,4"' if p[4] == "1" else ""
        svg.append('<polyline points="%s" stroke="%s" stroke-width="%s" fill="none"%s/>'
                   % (pts, p[2], p[3], dash))
    elif p[0] == "J":
        x, y = int(p[1]), int(p[2])
        svg.append('<circle cx="%d" cy="%d" r="3.5" fill="%s"/>' % (x, y, p[4]))
svg.append('</svg>')
out_svg = "F:/WorkBuddy/项目/04_摄像头触发拍照/色盅拍照全套_原理图.svg"
with open(out_svg, "w", encoding="utf-8") as f:
    f.write("\n".join(svg))
print("SVG  ->", out_svg)
