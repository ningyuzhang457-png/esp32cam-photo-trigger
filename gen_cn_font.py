# -*- coding: utf-8 -*-
"""gen_cn_font.py —— 生成屏显中文字模（12x12 点阵，逐字节行序、双字节掩码）。

用法：F:/WorkBuddy/venvs/mp/Scripts/python.exe gen_cn_font.py
输出：_cn_font_12.h 数据直接打进 C6 固件（Python bytes 常量）。

字形取自 simhei.ttf，目标框 12x12。每字 12行 x 12位 → 每行 2 字节（16位掩码，
低 12 位有效）→ 共 24 字节。屏上画法：逐行逐位，1=白点。
"""
import sys
from PIL import Image, ImageDraw, ImageFont

CHARS = list("连接成功中待命开机断线重拍秒有照片张内累计检查端失败"
             "自动按键弱强模式亮度档位无级切"        # ★ v10 新增（双模式界面）
             "0123456789#:/. ")
ASCII_EXTRA = list("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")

FONT_PATH = "C:/Windows/Fonts/simhei.ttf"
GLYPH = 12
SCALE = 10   # 先画大再缩小，边缘干净

def render(ch):
    font = ImageFont.truetype(FONT_PATH, GLYPH * SCALE)
    img = Image.new("L", (GLYPH * SCALE, GLYPH * SCALE), 0)
    d = ImageDraw.Draw(img)
    d.text((0, 0), ch, fill=255, font=font)
    # 居中裁到 12x12
    bbox = img.getbbox()
    if bbox:
        img = img.crop(bbox)
    # 缩到 12x12 以内（保持比例，贴中）
    w, h = img.size
    sc = min(GLYPH / w, GLYPH / h, 1.0)
    nw, nh = max(1, int(w * sc)), max(1, int(h * sc))
    img = img.resize((nw, nh), Image.LANCZOS)
    out = Image.new("L", (GLYPH, GLYPH), 0)
    out.paste(img, ((GLYPH - nw) // 2, (GLYPH - nh) // 2))
    # 二值化，阈值 128
    px = out.load()
    rows = []
    for y in range(GLYPH):
        row = 0
        for x in range(GLYPH):
            if px[x, y] >= 128:
                row |= (1 << (15 - x))   # 高位对齐到 16 位掩码
        rows.append(row)
    return rows

def main():
    seen = {}
    for ch in CHARS:
        if ch not in seen:
            seen[ch] = render(ch)
    # ASCII 字母：12x12 字模从 6x12 网格放大，节省不了体积但保持字形统一。
    # 为控制体积，ASCII 只生成大写 + 数字 + 常用符号，小写也补上（SSID/IP 显示用）。
    for ch in ASCII_EXTRA:
        if ch not in seen:
            seen[ch] = render(ch)
    # 输出 Python bytes 常量（嵌进 C6 固件）
    lines = []
    lines.append("# 自动生成 gen_cn_font.py —— 12x12 中文字模，每字 24 字节（每行 2 字节大端）")
    lines.append("FONT_CN = {")
    for ch, rows in sorted(seen.items()):
        data = []
        for r in rows:
            data += [(r >> 8) & 0xFF, r & 0xFF]
        hexs = ",".join("0x%02X" % b for b in data)
        lines.append("  %r: bytes([%s])," % (ch, hexs))
    lines.append("}")
    open("_cn_font_12.py", "w", encoding="utf-8").write("\n".join(lines))
    print("字数:", len(seen), "-> _cn_font_12.py")

    # 同时画一张预览图给张大师看
    img = Image.new("L", (len(seen) * 16, 20), 0)
    dr = ImageDraw.Draw(img)
    for i, ch in enumerate(sorted(seen)):
        rows = seen[ch]
        for y in range(GLYPH):
            for x in range(GLYPH):
                if rows[y] & (1 << (15 - x)):
                    dr.point((i * 16 + x + 2, y + 4), fill=255)
    img = img.resize((len(seen) * 32, 40), Image.NEAREST)
    img.save("_cn_font_12_preview.png")
    print("预览: _cn_font_12_preview.png")

if __name__ == "__main__":
    main()
