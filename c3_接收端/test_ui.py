# -*- coding: utf-8 -*-
"""PC 上模拟运行 camapp 的界面层，提前抓布局和字模问题。

不测 WiFi（PC 上没有 network 模块），只测：
  1. 所有界面文字都有字模 —— 少一个屏上就是空白
  2. 所有绘制调用都在 240x240 范围内，没有越界被静默丢弃
  3. 主界面 / 菜单 / 子菜单三层的布局不互相压线

用法： python test_ui.py
"""
import sys
import types

# ---------- 造 machine / network 假模块 ----------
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

    def init(self, *a, **k):
        pass


m.Pin = _Pin
m.freq = lambda *a: None
m.PWM = lambda *a, **k: None
sys.modules['machine'] = m

net = types.ModuleType('network')
net.STA_IF = 0
net.WLAN = lambda *a: None
sys.modules['network'] = net


# ---------- 假屏：记录每一次绘制 ----------
class FakeLCD:
    W = H = 240

    def __init__(self):
        self.ops = []
        self.spi = self
        self.cs = self

    def fill(self, c):
        self.ops.append(('fill', 0, 0, 240, 240, c))

    def fill_rect(self, x, y, w, h, c):
        self.ops.append(('rect', x, y, w, h, c))

    def blit_glyph(self, x, y, g, color, bg):
        w, h = g[0], g[1]
        self.ops.append(('glyph', x, y, w, h, color))

    def window(self, x0, y0, x1, y1):
        self.ops.append(('window', x0, y0, x1, y1))

    def write(self, buf):
        pass

    def value(self, *a):
        return 1


import camapp  # noqa: E402
import fontpack  # noqa: E402

lcd = FakeLCD()
camapp.lcd = lcd

fails = []


def check_ops(tag):
    bad = []
    for op in lcd.ops:
        if op[0] == 'rect':
            _, x, y, w, h, c = op
            if x < 0 or y < 0 or x + w > 240 or y + h > 240:
                bad.append(op)
        elif op[0] == 'glyph':
            _, x, y, w, h, c = op
            if x < 0 or y < 0 or x + w > 240 or y + h > 240:
                bad.append(op)
        elif op[0] == 'window':
            _, x0, y0, x1, y1 = op
            if x0 < 0 or y0 < 0 or x1 > 239 or y1 > 239 or x0 > x1 or y0 > y1:
                bad.append(op)
    if bad:
        fails.append((tag, bad[:6]))
        print('  [越界] %s: %d 处' % (tag, len(bad)))
        for b in bad[:6]:
            print('      ', b)
    else:
        print('  [OK] %s: %d 次绘制全部在界内' % (tag, len(lcd.ops)))


def check_glyphs(tag, s, table):
    """所有字符都得有字模，少一个屏上就是空白。"""
    miss = [c for c in s if fontpack.glyph(table, c) is None]
    if miss:
        fails.append((tag + ' 缺字', miss))
        print('  [缺字] %s %s: %s' % (tag, table, ''.join(miss)))
    else:
        print('  [OK] %s %s: %d 字全有' % (tag, table, len(s)))


print('=== 1. 文本宽度（240px 屏，超过 200 就该警惕）===')
for s in ['拍照', '菜单', '拍照方式', '闪光灯亮度', '屏幕显示亮度',
          '自动', '按键', '弱', '中', '强', '设置', '○', '↑', '↓', '×', '>']:
    w = camapp.text_w(s, 'F16')
    flag = '  <-- 偏宽' if w > 200 else ''
    print('  %-20s F16=%3d%s' % (s, w, flag))

print()
print('=== 2. 字模齐全（界面里出现的每一个字都要有）===')
check_glyphs('主界面说明', '拍照菜单', 'F16')
check_glyphs('菜单标题', '设置', 'F28C')
check_glyphs('菜单三项', '拍照方式闪光灯亮度屏幕显示亮度', 'F16')
check_glyphs('子菜单选项', '自动按键弱中强', 'F16')
check_glyphs('按键图标', '○↑↓×>', 'F16')
check_glyphs('退出提示', '按 A 拍照', 'F16')
check_glyphs('离线提示', '未连接无法拍照', 'F16')
check_glyphs('状态条', '开机相机接收端连接中已成功失败断线重连待命中检查拍摄'
                       '第3张10秒内累计BaconESP32-CAM 1/5', 'F12')

print()
print('=== 3. 主界面底部说明行（各种模式下都一样）===')
for mode in (0, 1):
    for bright in (0, 1, 2):
        lcd.ops.clear()
        camapp.LOCAL_MODE = mode
        camapp.LOCAL_BRIGHT = bright
        camapp.draw_bottom()
        check_ops('draw_bottom 模式%d 背光%d' % (mode, bright))

# 两段字要各自压在 A / D 键正上方：不越界、不重叠
edges = {}
for label, cx in (('拍照', camapp.HINT_KEY_A_X), ('菜单', camapp.HINT_KEY_D_X)):
    w = camapp.text_w(label, 'F16')
    x0 = cx - w // 2
    x1 = x0 + w - 1
    edges[label] = (x0, x1)
    if x0 < 0 or x1 > camapp.W - 1:
        fails.append((label + ' 越界', (x0, x1)))
        print('  [越界] %s 占 %d..%d，屏宽 %d' % (label, x0, x1, camapp.W))
    else:
        print('  [OK] %s 占 %d..%d，压住键中心 %d' % (label, x0, x1, cx))
gap = edges['菜单'][0] - edges['拍照'][1] - 1
if gap < 0:
    fails.append(('底部两段文字重叠', gap))
    print('  [重叠] 「拍照」右端 %d 压到「菜单」左端 %d'
          % (edges['拍照'][1], edges['菜单'][0]))
else:
    print('  [OK] 中间留白 %d px，两段分得开' % gap)

print()
print('=== 4. 菜单第一层（在线/离线 × 3 焦点 × 模式 × 两档亮度）===')
for online in (True, False):
    for sel in (0, 1, 2):
        for mode in (0, 1):
            for level in (0, 2):
                for bright in (0, 2):
                    lcd.ops.clear()
                    camapp.ONLINE = online
                    camapp.MENU_SEL = sel
                    camapp.LOCAL_MODE = mode
                    camapp.LOCAL_LEVEL = level
                    camapp.LOCAL_BRIGHT = bright
                    camapp.draw_menu()
                    check_ops('draw_menu %s 焦点%d 模式%d 灯%d 屏%d'
                              % ('在线' if online else '离线',
                                 sel, mode, level, bright))

print()
print('=== 5. 子菜单（3 个来源 × 每个选项）===')
for owner in (0, 1, 2):
    n = len(camapp.SUB_OPTIONS[owner])
    for sel in range(n):
        lcd.ops.clear()
        camapp.SUB_OWNER = owner
        camapp.SUB_SEL = sel
        camapp.draw_sub()
        check_ops('draw_sub %s 选中%d' % (camapp.MENU_ITEMS[owner], sel))

print()
print('=== 6. 退出菜单回主界面（在线 / 离线两种提示）===')
for online in (True, False):
    lcd.ops.clear()
    camapp.ONLINE = online
    camapp.draw_main_after_menu()
    check_ops('draw_main_after_menu %s' % ('在线' if online else '离线'))
    camapp.VIEW = camapp.VIEW_MAIN
    lcd.ops.clear()
    camapp.draw_main_hint()
    check_ops('draw_main_hint %s' % ('在线' if online else '离线'))

print()
print('=== 7. 顶部状态条 ===')
cases = [
    ('开机', '相机接收端', 0, 0),
    ('连接中 1/5', 'BaconESP32-CAM', 2, 0),
    ('已连接', '192.168.4.1', 1, 0),
    ('已连接 + 计数3', '192.168.4.1', 1, 3),
    ('已连接 + 计数12', '192.168.4.1', 1, 12),
    ('断线', '重连中', 3, 0),
]
for l1, l2, dot, cnt in cases:
    lcd.ops.clear()
    camapp.set_top(l1, l2, dot, force=True)
    camapp.set_photo_count(cnt)
    check_ops('set_top ' + l1 + ('+计数%d' % cnt if cnt else ''))

lcd.ops.clear()
camapp.set_top('已连接', '192.168.4.1', 1, force=True)
camapp.set_photo_count(0)
n1 = len(lcd.ops)
camapp.set_top('已连接', '192.168.4.1', 1)
n2 = len(lcd.ops)
if n2 == n1:
    print('  [OK] 内容不变时 set_top 不重画（%d 次 → %d 次）' % (n1, n2))
else:
    fails.append(('set_top 内容不变却重画', (n1, n2)))
    print('  [错] 内容不变却重画了：%d → %d' % (n1, n2))

print()
print('=== 8. 布局自检 ===')
h16 = camapp.glyph_h('F16', '拍照')
print('  F16 中文实际字高 =', h16, 'px（不是字号数）')

if camapp.HINT_TEXT_Y + h16 > 240:
    fails.append(('说明行超出屏幕', camapp.HINT_TEXT_Y + h16))
    print('  [越界] 说明行 y%d 高 %d，超过 240' % (camapp.HINT_TEXT_Y, h16))
else:
    print('  [OK] 说明行 y%d..%d，在 %d..239 内'
          % (camapp.HINT_TEXT_Y, camapp.HINT_TEXT_Y + h16 - 1, camapp.BOT_Y))

h_icon = camapp.glyph_h('F16', '○↑↓×')
if 214 + h_icon > 240:
    fails.append(('图标行超出屏幕', 214 + h_icon))
    print('  [越界] 图标 y214 高 %d，超过 240' % h_icon)
else:
    print('  [OK] 图标行 y214..%d，在屏内' % (214 + h_icon - 1))

# 菜单三行不能互相压线
rows = (48, 98, 148)
for i in range(len(rows) - 1):
    if rows[i] + 44 > rows[i + 1]:
        fails.append(('菜单行重叠', i))
        print('  [压线] 第%d行底 %d 压到第%d行顶 %d'
              % (i, rows[i] + 44, i + 1, rows[i + 1]))
    else:
        print('  [OK] 菜单第%d行 %d..%d，下一行从 %d 开始'
              % (i, rows[i], rows[i] + 43, rows[i + 1]))
if rows[-1] + 44 > 210:
    fails.append(('菜单末行压到图标行', rows[-1] + 44))
    print('  [压线] 末行底 %d 超过图标线 210' % (rows[-1] + 44))
else:
    print('  [OK] 菜单末行底 %d，图标线 210' % (rows[-1] + 44))

# 子菜单：3 项时也要留出图标行
y0 = 48
sub3_bottom = y0 + (3 - 1) * 52 + 44     # 最后一块的底边
if sub3_bottom > 210:
    fails.append(('子菜单压到图标行', sub3_bottom))
    print('  [压线] 子菜单 3 项到底 %d 超过 210' % sub3_bottom)
else:
    print('  [OK] 子菜单 3 项最低底 %d，图标线 210' % sub3_bottom)

if camapp.BOT_Y % camapp.ROWS_PER_CHUNK:
    fails.append(('BOT_Y 不是块高整数倍', camapp.BOT_Y))
    print('  [错] BOT_Y=%d 不是 %d 的整数倍'
          % (camapp.BOT_Y, camapp.ROWS_PER_CHUNK))
else:
    print('  [OK] 画面区 0..%d = %d 个 %d 行块，余数 0'
          % (camapp.BOT_Y - 1, camapp.BOT_Y // camapp.ROWS_PER_CHUNK,
             camapp.ROWS_PER_CHUNK))

print()
if fails:
    print('!!! 有 %d 组问题，必须修：' % len(fails))
    for f in fails:
        print('    -', f[0])
    sys.exit(1)
print('全部通过：没有越界绘制，字模齐全，三层界面都不压线。')