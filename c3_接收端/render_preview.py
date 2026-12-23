# -*- coding: utf-8 -*-
"""把 camapp 的界面在 PC 上渲染成 PNG，用来对照实物屏幕。

不是实拍，是"按同一套字模、同一套坐标应该长这样"。

★ 这里不复制任何布局代码 —— 直接 import camapp，把它的 lcd 换成
  一张 PIL 画布，然后调它自己的 draw_bottom() / draw_menu() / set_top()。
  这样只要 camapp.py 改了布局，重跑一次这里就是新的，
  不存在"预览图和固件对不上"的问题（上一版手抄坐标，迟早走偏）。
"""
import os
import sys
import types

from PIL import Image, ImageDraw

# ---------- 造 machine / network 假模块（PC 上没有） ----------
m = types.ModuleType('machine')


class _Pin:
    IN = 1
    OUT = 3
    PULL_UP = 7

    def __init__(self, *a, **k):
        self._v = 1

    def value(self, *a):
        if a:
            self._v = a[0]
        return self._v


m.Pin = _Pin
m.freq = lambda *a: None
sys.modules['machine'] = m

net = types.ModuleType('network')
net.STA_IF = 0
net.WLAN = lambda *a: None
sys.modules['network'] = net

import fontpack  # noqa: E402

W = H = 240
SCALE = 2


def rgb565(c):
    """RGB565 → RGB888（只取高位，实物就是这个效果）。"""
    return ((c >> 11) << 3, ((c >> 5) & 0x3F) << 2, (c & 0x1F) << 3)


BLACK = rgb565(0x0000)
WHITE = rgb565(0xFFFF)
C_ON = rgb565(0x07E0)
C_WARN = rgb565(0xFD20)
C_RED = rgb565(0xF800)
C_OFF = rgb565(0x4208)
C_DIM = rgb565(0x9AA6B8)
C_LINE = rgb565(0x3186)


def make_scene():
    """假一张相机画面：桌面 + 一个盅。用来占掉画面区，
    顺便看看裁掉底部 48 行之后盅还完不完整。"""
    im = Image.new('RGB', (W, H), (0, 0, 0))
    d = ImageDraw.Draw(im)
    for y in range(H):
        v = 46 + int(18 * y / H)
        d.line([(0, y), (W, y)], fill=(v, v, v + 2))
    cx, cy = 120, 112
    d.ellipse([cx - 80, cy - 80, cx + 80, cy + 80], fill=(58, 58, 62))
    d.ellipse([cx - 74, cy - 74, cx + 74, cy + 74], fill=(226, 226, 232))
    d.ellipse([cx - 60, cy - 60, cx + 60, cy + 60], fill=(150, 150, 156))
    d.ellipse([cx - 50, cy - 50, cx + 50, cx + 50], fill=(38, 38, 42))
    d.ellipse([cx - 30, cy - 30, cx + 30, cy + 30], fill=(248, 248, 250))
    return im


SCENE = make_scene()
SCENE_PX = SCENE.load()


def _c(v):
    """camapp 传来的是 RGB565 整数，PIL 的 RGB 模式会把整数按字节拆开，
    0x07E0(绿) 会被画成 (224,7,0) 红色 —— 必须先转成 (r,g,b) 元组。
    老版预览图颜色全是错的就是这个原因（只影响预览，实物不受影响）。"""
    if isinstance(v, tuple):
        return v
    return rgb565(v & 0xFFFF)


class Canvas:
    """够用就好的假屏：fill / fill_rect / blit_glyph / window+write。"""

    def __init__(self):
        self.im = Image.new('RGB', (W, H), BLACK)
        self.px = self.im.load()
        self.win = None
        self.spi = self
        self.cs = self

    # --- 假屏接口 ---
    def value(self, *a):
        return 1

    def fill(self, c):
        self.fill_rect(0, 0, W, H, _c(c))

    def fill_rect(self, x, y, w, h, c):
        c = _c(c)
        for yy in range(max(0, y), min(H, y + h)):
            for xx in range(max(0, x), min(W, x + w)):
                self.px[xx, yy] = c

    def blit_glyph(self, x, y, g, color, bg):
        w, h, mask = g[0], g[1], g[2]
        stride = (w + 7) // 8
        color = _c(color)
        bg = _c(bg)
        for yy in range(h):
            base = yy * stride
            for xx in range(w):
                on = mask[base + (xx >> 3)] & (0x80 >> (xx & 7))
                if 0 <= x + xx < W and 0 <= y + yy < H:
                    self.px[x + xx, y + yy] = color if on else bg

    def window(self, x0, y0, x1, y1):
        self.win = (x0, y0, x1, y1)

    def write(self, buf):
        """照片帧：把假场景对应区域贴进当前窗口。"""
        if self.win is None:
            return
        x0, y0, x1, y1 = self.win
        for yy in range(max(0, y0), min(H, y1 + 1)):
            for xx in range(max(0, x0), min(W, x1 + 1)):
                self.px[xx, yy] = SCENE_PX[xx, yy]

    def save(self, path):
        self.im.resize((W * SCALE, H * SCALE), Image.NEAREST).save(path)


# ---------- 关键：import 真代码 ----------
import camapp  # noqa: E402


def new_canvas(mode=0, level=1, bright=1, online=True):
    camapp.lcd = Canvas()
    camapp.LOCAL_MODE = mode
    camapp.LOCAL_LEVEL = level
    camapp.LOCAL_BRIGHT = bright
    camapp.ONLINE = online
    camapp.VIEW = camapp.VIEW_MAIN
    camapp.MENU_SEL = 0
    camapp.SUB_OWNER = 0
    camapp.SUB_SEL = 0
    camapp._top_count = 0
    # 界面有「内容没变就不重画」的缓存，换场景必须清掉，否则沿用上一张的图
    camapp._last_hint = None
    camapp._last_top = None
    camapp._menu_full = True
    camapp._menu_sig = None
    camapp._sub_sig = None
    return camapp.lcd


def push_video(cv, rows=13):
    """模拟相机推照片帧：13 块 × 16 行 = 画面区 0..207。"""
    for i in range(rows):
        r = i * camapp.ROWS_PER_CHUNK
        if r >= camapp.BOT_Y:
            break
        cv.window(0, r, W - 1, r + camapp.ROWS_PER_CHUNK - 1)
        cv.write(b'')


def main():
    out = os.path.dirname(os.path.abspath(__file__))
    files = []

    # 1. 开机（还没连上）
    cv = new_canvas(0, 1, online=False)
    camapp.set_top('开机', '相机接收端', 0, force=True)
    camapp.draw_main_hint(force=True)
    camapp.draw_bottom()
    p = os.path.join(out, 'preview_1_boot.png')
    cv.save(p)
    files.append(p)

    # 2. 连接中（橙色圆点）
    cv = new_canvas(0, 1, online=False)
    camapp.set_link('正在连接', '寻找相机热点', 2, top2='BaconESP32-CAM')
    camapp.draw_bottom()
    p = os.path.join(out, 'preview_2_connecting.png')
    cv.save(p)
    files.append(p)

    # 3. 已连接、待命（绿色圆点）
    cv = new_canvas(0, 1)
    camapp.set_top('已连接', '192.168.4.1', 1, force=True)
    push_video(cv)
    camapp.draw_bottom()
    p = os.path.join(out, 'preview_3_connected.png')
    cv.save(p)
    files.append(p)

    # 4. 拍到照片：右侧「第3张」计数，模式改「按键」亮度「强」
    cv = new_canvas(1, 2)
    camapp.set_top('已连接', '192.168.4.1', 1, force=True)
    push_video(cv)
    camapp._top_count = 3
    camapp.draw_top(force=True)
    camapp.draw_bottom()
    p = os.path.join(out, 'preview_4_photo.png')
    cv.save(p)
    files.append(p)

    # 5. 菜单（焦点在「拍照方式」）
    cv = new_canvas(0, 1, 1)
    camapp.MENU_SEL = 0
    camapp.draw_menu()
    p = os.path.join(out, 'preview_5_menu_top.png')
    cv.save(p)
    files.append(p)

    # 6. 菜单（焦点在「屏幕显示亮度」末项，看焦点框会不会贴边）
    cv = new_canvas(1, 2, 2)
    camapp.MENU_SEL = 2
    camapp.draw_menu()
    p = os.path.join(out, 'preview_6_menu_last.png')
    cv.save(p)
    files.append(p)

    # 7. 子菜单：拍照方式（当前=按键，焦点也在按键上）
    cv = new_canvas(1, 1, 1)
    camapp.VIEW = camapp.VIEW_SUB
    camapp.SUB_OWNER = 0
    camapp.SUB_SEL = 1
    camapp.draw_sub()
    p = os.path.join(out, 'preview_7_sub_mode.png')
    cv.save(p)
    files.append(p)

    # 8. 子菜单：闪光灯亮度（3 项，焦点在中）
    cv = new_canvas(0, 1, 1)
    camapp.VIEW = camapp.VIEW_SUB
    camapp.SUB_OWNER = 1
    camapp.SUB_SEL = 1
    camapp.draw_sub()
    p = os.path.join(out, 'preview_8_sub_level.png')
    cv.save(p)
    files.append(p)

    # 9. 子菜单：屏幕显示亮度（3 项，焦点在强）
    cv = new_canvas(0, 1, 2)
    camapp.VIEW = camapp.VIEW_SUB
    camapp.SUB_OWNER = 2
    camapp.SUB_SEL = 2
    camapp.draw_sub()
    p = os.path.join(out, 'preview_9_sub_bright.png')
    cv.save(p)
    files.append(p)

    # 10. 退出菜单回主界面（中间是提示，不是黑屏）
    cv = new_canvas(0, 1, 1)
    camapp.draw_main_after_menu()
    p = os.path.join(out, 'preview_10_back_main.png')
    cv.save(p)
    files.append(p)

    # 11. 断线（红色圆点 + 画面区说清楚断在哪一步）
    cv = new_canvas(0, 1, 1, online=False)
    camapp.set_link('断线', '正在重连', 3, color=camapp.C_WARN)
    camapp.draw_bottom()
    p = os.path.join(out, 'preview_11_lost.png')
    cv.save(p)
    files.append(p)

    # 12. 离线进菜单：标题右侧标「未连接」，设置照样能改
    cv = new_canvas(0, 1, 1, online=False)
    camapp.VIEW = camapp.VIEW_MENU
    camapp.MENU_SEL = 0
    camapp.draw_menu()
    p = os.path.join(out, 'preview_12_offline_menu.png')
    cv.save(p)
    files.append(p)

    # 13. 彻底连不上：说清楚查哪（比只写「未连接」有用）
    cv = new_canvas(0, 1, 1, online=False)
    camapp.set_link('未连接', '检查拍照端电源', 3, color=camapp.C_WARN)
    camapp.draw_bottom()
    p = os.path.join(out, 'preview_13_failed.png')
    cv.save(p)
    files.append(p)

    # 14. 通道已通、还没有照片
    cv = new_canvas(0, 1, 1)
    camapp.set_link('已连接', '通道已建立', 1, top2='192.168.4.1')
    camapp.draw_bottom()
    p = os.path.join(out, 'preview_14_idle.png')
    cv.save(p)
    files.append(p)

    print('已生成 %d 张预览：' % len(files))
    for p in files:
        print('  %-26s %d B' % (os.path.basename(p), os.path.getsize(p)))


if __name__ == '__main__':
    main()
