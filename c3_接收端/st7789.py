# -*- coding: utf-8 -*-
"""ST7789V3 驱动（MicroPython / ESP32-C3）。

初始化序列不是抄标准 ST7789，而是从原厂固件反汇编逐条挖出来的定制序列：
    0xB0 RAMCTRL = 00 E0   ← V3 必需，缺了就不显示
    0xB6 = 82              ← 原厂独有
    0xBB VCOMS = 28        ← 标准是 19
    0xC4 VDVS = 20
    其余按原厂值
绘图只做界面需要的：填色、矩形、窗口。
"""
import time

import machine

import pins


class ST7789:
    def __init__(self, madctl=None):
        self.spi = machine.SPI(
            1,
            baudrate=pins.TFT_SPI_HZ,
            polarity=0,
            phase=0,
            sck=machine.Pin(pins.TFT_SCK),
            mosi=machine.Pin(pins.TFT_MOSI),
        )
        self.dc = machine.Pin(pins.TFT_DC, machine.Pin.OUT, value=0)
        self.cs = machine.Pin(pins.TFT_CS, machine.Pin.OUT, value=1)
        self.rst = machine.Pin(pins.TFT_RST, machine.Pin.OUT, value=1)
        self.w = pins.TFT_W
        self.h = pins.TFT_H
        self._madctl = pins.TFT_MADCTL if madctl is None else madctl
        self._deg = 0
        self._xoff = 0
        self._yoff = 0
        self._reset()
        self._init()

    # ---------- 底层 ----------
    def _cmd(self, c, data=None):
        self.cs.value(0)
        self.dc.value(0)
        self.spi.write(bytes([c]))
        if data:
            self.dc.value(1)
            self.spi.write(bytes(data))
        self.cs.value(1)

    def _reset(self):
        self.rst.value(0)
        time.sleep_ms(20)
        self.rst.value(1)
        time.sleep_ms(150)

    def _init(self):
        self._cmd(0x11)                     # SLPOUT
        time.sleep_ms(120)
        # ===== 原厂定制序列（反汇编提取）=====
        self._cmd(0x36, [self._madctl])     # MADCTL
        self._cmd(0xB6, [0x82])             # 原厂独有
        self._cmd(0xB0, [0x00, 0xE0])       # RAMCTRL —— V3 关键
        self._cmd(0x3A, [0x55])             # COLMOD 16bit
        self._cmd(0xB2, [0x0C, 0x0C, 0x00, 0x33, 0x33])   # PORCTRL
        self._cmd(0xB7, [0x35])             # GCTRL
        self._cmd(0xBB, [0x28])             # VCOMS（原厂 28）
        self._cmd(0xC0, [0x2C])             # LCMCTRL
        self._cmd(0xC2, [0x01, 0xFF])       # VDVVRHEN
        self._cmd(0xC3, [0x12])             # VRHS
        self._cmd(0xC4, [0x20])             # VDVS（原厂值）
        self._cmd(0xC6, [0x0F])             # FRCTRL2
        self._cmd(0xD0, [0xA4, 0xA1])       # PWCTRL1（原厂值）
        self._cmd(0xE0, [0xD0, 0x00, 0x0A, 0x10, 0x17, 0x28, 0x32, 0x44,
                         0x42, 0x18, 0x0D, 0x0B, 0x1F, 0x23])       # gamma+
        self._cmd(0xE1, [0xD0, 0x00, 0x0C, 0x10, 0x17, 0x28, 0x31, 0x54,
                         0x47, 0x2F, 0x1F, 0x1F, 0x20, 0x23])       # gamma-
        self._cmd(0x21)                     # INVON（原厂有）
        time.sleep_ms(10)
        self._cmd(0x29)                     # DISPON
        time.sleep_ms(100)

    def set_rotation(self, deg):
        """Rotation by MADCTL; panel physical axes must be checked on device."""
        # 0x00 tested for normal color order on this particular module.
        bits = {0: 0x00, 90: 0x60, 180: 0xC0, 270: 0xA0}
        self._madctl = (pins.TFT_MADCTL & 0x08) | bits[deg]
        self._cmd(0x36, [self._madctl])
        self._deg = deg
        # 【GRAM 偏移补偿 · 2026-11-17 实机标尺测出来的】
        # 这块 240x240 面板装在 240x320 的控制器上，可见区是物理行 0..239。
        # 90°/270° 一交换，逻辑 x 跑到物理行上：
        #   270° 的 MADCTL 带 MY（行反转），窗口地址 80..319 会被翻成 0..239，
        #        所以必须 +80，画面才落回可见区；不补就整幅被推出屏幕（侧栏看不见、右边被切）。
        #   90°  不带 MY，地址就是原样，补 80 反而推出去（实测 8 条标尺只剩 6 条）。
        # 实机验证：右手位 8/8 条竖线齐全，左手位按 0 处理。
        self._xoff = 80 if deg == 270 else 0
        self._yoff = 0

    def blit_glyph(self, x, y, glyph, color, bg, inner_mask=None):
        """RGB565 bitmap; glyph=(w,h,bitmap). inner_mask for black suit/card
        renders white outline first then black interior. No frame buffer.
        """
        w, h, mask = glyph
        if x < 0 or y < 0 or x+w > self.w or y+h > self.h:
            # UI guarantees fully visible glyph bounds.
            return
        stride = (w+7)//8
        self.window(x,y,x+w-1,y+h-1)
        c_hi,c_lo = (color >> 8)&255, color&255
        b_hi,b_lo = (bg >> 8)&255, bg&255
        # send in small rows to keep RAM low, but keep CS asserted
        rowbuf = bytearray(w*2)
        for yy in range(h):
            o=yy*stride
            for xx in range(w):
                bit = 0x80 >> (xx&7)
                on = mask[o+(xx>>3)] & bit
                if on:
                    if inner_mask is not None and inner_mask[o+(xx>>3)] & bit:
                        hi,lo=b_hi,b_lo
                    else:
                        hi,lo=c_hi,c_lo
                else:
                    hi,lo=b_hi,b_lo
                k=xx*2
                rowbuf[k]=hi;rowbuf[k+1]=lo
            self.spi.write(rowbuf)
        self.cs.value(1)

    # ---------- 绘图 ----------
    def window(self, x0, y0, x1, y1):
        # 逻辑坐标 → 物理 GRAM 坐标。所有绘制都走这里，偏移只在这一处加。
        if self._xoff:
            x0 += self._xoff
            x1 += self._xoff
        if self._yoff:
            y0 += self._yoff
            y1 += self._yoff
        self.cs.value(0)
        self.dc.value(0)
        self.spi.write(b"\x2a")
        self.dc.value(1)
        self.spi.write(bytes([x0 >> 8, x0 & 0xFF, x1 >> 8, x1 & 0xFF]))
        self.dc.value(0)
        self.spi.write(b"\x2b")
        self.dc.value(1)
        self.spi.write(bytes([y0 >> 8, y0 & 0xFF, y1 >> 8, y1 & 0xFF]))
        self.dc.value(0)
        self.spi.write(b"\x2c")
        self.dc.value(1)

    def fill_rect(self, x, y, w, h, color):
        if w <= 0 or h <= 0:
            return
        if x < 0:
            w += x; x = 0
        if y < 0:
            h += y; y = 0
        if w <= 0 or h <= 0 or x >= self.w or y >= self.h:
            return
        x1, y1 = x + w - 1, y + h - 1
        if x1 >= self.w:
            x1 = self.w - 1
            w = x1 - x + 1
        if y1 >= self.h:
            y1 = self.h - 1
            h = y1 - y + 1
        self.window(x, y, x1, y1)
        hi, lo = color >> 8, color & 0xFF
        rows = 8
        chunk = bytes([hi, lo]) * (w * rows)
        sent = 0
        while sent < h:
            n = rows if h - sent >= rows else h - sent
            self.spi.write(chunk[: w * n * 2])
            sent += n
        self.cs.value(1)

    def fill(self, color):
        self.fill_rect(0, 0, self.w, self.h, color)


# ---- 颜色（RGB565） ----
BLACK = 0x0000
WHITE = 0xFFFF
RED = 0xF800
GREEN = 0x07E0
BLUE = 0x001F
YELLOW = 0xFFE0
CYAN = 0x07FF
ORANGE = 0xFD20
GRAY = 0x8410
DARK = 0x18E3
