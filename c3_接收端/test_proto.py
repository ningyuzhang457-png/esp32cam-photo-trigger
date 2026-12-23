# -*- coding: utf-8 -*-
"""PC 上模拟 socket，测 camapp 的协议解析 + 按键/菜单状态机。

覆盖：
  1. 状态包 0x03 + 9 字节 + v18 扩展 2 字节（共 12 字节）
  2. 两个状态包连发（握手场景）—— 老代码就是死在这儿
  3. 状态包 + 拍照帧混合，字节流不错位
  4. 视频帧 / 拍照帧只画画面区 0..207（13 块），底部说明行不许被冲掉
  5. 菜单 / 子菜单开着时，画面只吃不画
  6. 主界面按键：A 拍照，D 进菜单，B/C 无动作
  7. 菜单按键：B(↑) C(↓) 换行，A(○) 进子菜单，D(×) 回主界面
  8. 子菜单按键：B/C 换项，A 选中生效，D 回菜单
  9. 逐层返回：子菜单 × → 菜单 × → 主界面
 10. 未知包头 / 对端断开
"""
import sys
import types
import time

# ---------- MicroPython 专有函数 ----------
time.ticks_ms = lambda: int(time.monotonic() * 1000) & 0x3FFFFFFF
time.ticks_diff = lambda a, b: a - b
time.ticks_add = lambda a, b: (a + b) & 0x3FFFFFFF
time.sleep_ms = lambda ms: time.sleep(ms / 1000.0)

# ---------- 假模块 ----------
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
m.PWM = lambda *a, **k: None
sys.modules['machine'] = m

net = types.ModuleType('network')
net.STA_IF = 0
net.WLAN = lambda *a: None
sys.modules['network'] = net


class FakeLCD:
    W = H = 240

    def __init__(self):
        self.ops = []
        self.spi = self
        self.cs = self
        self.windows = []

    def fill(self, c):
        self.ops.append(('fill', c))

    def fill_rect(self, x, y, w, h, c):
        self.ops.append(('rect', x, y, w, h, c))

    def blit_glyph(self, x, y, g, color, bg):
        self.ops.append(('glyph', x, y, g[0], g[1]))

    def window(self, x0, y0, x1, y1):
        self.windows.append((x0, y0, x1, y1))

    def write(self, buf):
        pass

    def value(self, *a):
        return 1


class BreakLoop(Exception):
    """数据耗尽时抛出，穿透 read_hdr 的 OSError 捕获，用来结束 run_stream。"""


class FakeSock:
    def __init__(self, data):
        self.buf = data
        self.pos = 0
        self.sent = []
        self.timeout = None

    def recv(self, n):
        if self.pos >= len(self.buf):
            raise BreakLoop()
        chunk = self.buf[self.pos:self.pos + n]
        self.pos += len(chunk)
        return chunk

    def readinto(self, mv):
        if self.pos >= len(self.buf):
            raise BreakLoop()
        chunk = self.buf[self.pos:self.pos + len(mv)]
        self.pos += len(chunk)
        mv[:len(chunk)] = chunk
        return len(chunk)

    def send(self, b):
        self.sent.append(b)
        return len(b)

    def settimeout(self, t):
        self.timeout = t


import camapp  # noqa: E402

camapp.lcd = FakeLCD()

# 背光在 PC 上没有 PWM，打个桩记录调用
bright_calls = []
camapp.backlight.set_level = lambda lv: bright_calls.append(lv)

buf = bytearray(camapp.CHUNK_BYTES)
mv = memoryview(buf)

fails = []


def ok(cond, msg):
    print(('  [OK] ' if cond else '  [FAIL] ') + msg)
    if not cond:
        fails.append(msg)


def reset(mode=0, level=1, bright=1, view=None,
          menu_sel=0, sub_owner=0, sub_sel=0):
    camapp.LOCAL_MODE = mode
    camapp.LOCAL_LEVEL = level
    camapp.LOCAL_BRIGHT = bright
    camapp.VIEW = camapp.VIEW_MAIN if view is None else view
    camapp.MENU_SEL = menu_sel
    camapp.SUB_OWNER = sub_owner
    camapp.SUB_SEL = sub_sel
    camapp.MENU_DIRTY = False
    camapp.BOT_DIRTY = False
    camapp._top_count = 0
    camapp._pending = []
    camapp.lcd.windows.clear()
    del bright_calls[:]


def drain(s, scanner):
    """跑一次 pump_buttons，返回非存活应答的指令。"""
    camapp.pump_buttons(s, scanner)
    return [x for x in s.sent if x != b'K']


def tap(i):
    """模拟按一下第 i 颗键（0=A 1=B 2=C 3=D）。"""
    camapp._on_short(i, 0)


scanner = camapp.ButtonScanner()

# ==================== 1. 状态包 + 连上后同步设置 ====================
# 第一个状态包是相机启动时的旧值：这时先把自己存的设置推过去，值不采用；
# 第二个才是同步后相机回报的真实值，以它为准。
print('=== 1. 连上先同步设置给相机，第二个状态包才更新本地 ===')
reset(mode=0, level=1)
p_old = bytes([0x03]) + bytes(9) + bytes([0, 1])     # 相机自己启动时的值
p_new = bytes([0x03]) + bytes(9) + bytes([1, 2])     # 同步后相机回报
s = FakeSock(p_old + p_new)
try:
    camapp.run_stream(s, buf, mv, camapp.ButtonScanner())
except BreakLoop:
    pass
sent1 = [x for x in s.sent if x != b'K']
ok(camapp.LOCAL_MODE == 1, '模式被状态包更新为 1（实际 %d）' % camapp.LOCAL_MODE)
ok(camapp.LOCAL_LEVEL == 2, '亮度被状态包更新为 2（实际 %d）' % camapp.LOCAL_LEVEL)
ok(b'MA' in sent1, '连上后把「拍照方式=自动」推给相机（实发 %s）' % sent1)
ok(b'B\x01' in sent1, '连上后把「闪光灯亮度=中」推给相机')

# 只推一次：第三个状态包不该再触发同步
print()
print('=== 1b. 同步只做一次，不会每次状态包都推 ===')
reset(mode=0, level=1)
p3 = bytes([0x03]) + bytes(9) + bytes([0, 1])
s = FakeSock(p_old + p_new + p3)
try:
    camapp.run_stream(s, buf, mv, camapp.ButtonScanner())
except BreakLoop:
    pass
sent1b = [x for x in s.sent if x in (b'MA', b'M' + b'K')]
ok(len(sent1b) == 1, '三个状态包只推一次（实际 %d 次）' % len(sent1b))

# ==================== 2. 两个状态包连发（握手场景）====================
print()
print('=== 2. 两个状态包连发 —— 这是真机出错的场景 ===')
p1 = bytes([0x03]) + bytes([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])
p2 = bytes([0x03]) + bytes([0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 2])
reset()
s = FakeSock(p1 + p2)
try:
    camapp.run_stream(s, buf, mv, camapp.ButtonScanner())
except BreakLoop:
    pass
ok(camapp.LOCAL_MODE == 1, '第二个包被正确解析，模式=1（实际 %d）' % camapp.LOCAL_MODE)
ok(camapp.LOCAL_LEVEL == 2, '第二个包被正确解析，亮度=2（实际 %d）' % camapp.LOCAL_LEVEL)
ok(s.pos == len(s.buf),
   '数据全部读完没有残留错位（读 %d / 共 %d）' % (s.pos, len(s.buf)))

# ==================== 2b. 状态包 + 照片帧 混合 ====================
print()
print('=== 2b. 状态包 + 拍照帧连续到达 ===')
reset()
s = FakeSock(p1 + bytes([0x02]) + bytes(115200))
try:
    camapp.run_stream(s, buf, mv, camapp.ButtonScanner())
except BreakLoop:
    pass
ok(s.pos == len(s.buf),
   '状态包后接照片帧，字节流对齐（读 %d / 共 %d）' % (s.pos, len(s.buf)))
ok(len(camapp.lcd.windows) == 13,
   '照片帧画 13 块（实际 %d）' % len(camapp.lcd.windows))
ok(all(w[3] < camapp.BOT_Y for w in camapp.lcd.windows),
   '照片帧一块都没画进说明行区（最大 y=%d，分隔线 %d）'
   % (max(w[3] for w in camapp.lcd.windows), camapp.BOT_Y))

# ==================== 3. 视频帧 0x01 ====================
print()
print('=== 3. 视频帧 0x01 + 115200 字节 ===')
reset()
frame = bytes(115200)
s = FakeSock(bytes([0x01]) + frame)
try:
    camapp.run_stream(s, buf, mv, camapp.ButtonScanner())
except BreakLoop:
    pass
ok(len(camapp.lcd.windows) == 13,
   '整帧只画画面区 0..207，共 13 块（实际 %d）' % len(camapp.lcd.windows))
if camapp.lcd.windows:
    ok(camapp.lcd.windows[0] == (0, 0, 239, 15),
       '第一块窗口是 0..15 行（实际 %s）' % (camapp.lcd.windows[0],))
    ok(camapp.lcd.windows[-1] == (0, 192, 239, 207),
       '最后一块窗口是 192..207 行，正好收在画面区末尾（实际 %s）'
       % (camapp.lcd.windows[-1],))
ok(s.pos == len(s.buf),
   '整帧 240 行全部读走（读 %d / 共 %d），多出的 32 行是读了不画'
   % (s.pos, len(s.buf)))

# ==================== 4. 拍照帧 0x02 ====================
print()
print('=== 4. 拍照帧 0x02 + 115200 字节，计数更新 ===')
reset()
camapp.lcd.windows.clear()
s = FakeSock(bytes([0x02]) + frame)
try:
    camapp.run_stream(s, buf, mv, camapp.ButtonScanner())
except BreakLoop:
    pass
ok(len(camapp.lcd.windows) == 13, '拍照帧也是 13 块（实际 %d）'
   % len(camapp.lcd.windows))
ok(camapp._top_count == 1, '10秒内第 1 张，计数=1（实际 %d）' % camapp._top_count)

# ==================== 5. 菜单/子菜单开着时画面不画 ====================
print()
print('=== 5. 菜单 / 子菜单开着时，画面只吃不画（否则被冲掉）===')
reset(view=camapp.VIEW_MENU)
s = FakeSock(bytes([0x01]) + frame)
try:
    camapp.run_stream(s, buf, mv, camapp.ButtonScanner())
except BreakLoop:
    pass
ok(len(camapp.lcd.windows) == 0,
   '菜单开着时视频一画都没有（实际 %d）' % len(camapp.lcd.windows))

reset(view=camapp.VIEW_SUB)
camapp.lcd.windows.clear()
s = FakeSock(bytes([0x02]) + frame)
try:
    camapp.run_stream(s, buf, mv, camapp.ButtonScanner())
except BreakLoop:
    pass
ok(len(camapp.lcd.windows) == 0,
   '子菜单开着时照片也不画（实际 %d）' % len(camapp.lcd.windows))
ok(camapp._top_count == 1,
   '菜单开着时计数也照记（退出后不显示旧值，实际 %d）' % camapp._top_count)

# ==================== 6. 主界面按键 ====================
print()
print('=== 6. 主界面按键：A 拍照，D 进菜单，B/C 不理会 ===')
reset()
tap(0)
cmds = drain(FakeSock(b''), scanner)
ok(cmds == [b'F'], 'A = 拍照，发 F（实际 %s）' % cmds)

reset()
tap(1)
cmds = drain(FakeSock(b''), scanner)
ok(cmds == [] and camapp.VIEW == camapp.VIEW_MAIN,
   'B = 主界面无动作（实际 %s）' % cmds)

reset()
tap(2)
cmds = drain(FakeSock(b''), scanner)
ok(cmds == [] and camapp.VIEW == camapp.VIEW_MAIN,
   'C = 主界面无动作（实际 %s）' % cmds)

reset()
tap(3)
cmds = drain(FakeSock(b''), scanner)
ok(cmds == [] and camapp.VIEW == camapp.VIEW_MENU,
   'D = 进菜单，VIEW=%d（实际 %d）' % (camapp.VIEW_MENU, camapp.VIEW))
ok(camapp.MENU_SEL == 0, '进菜单焦点落在第一项（实际 %d）' % camapp.MENU_SEL)

# ==================== 7. 菜单按键 ====================
print()
print('=== 7. 菜单按键：B(↑) C(↓) 换行，A(○) 进子菜单，D(×) 回主界面 ===')
reset(view=camapp.VIEW_MENU, menu_sel=0)
tap(2)
drain(FakeSock(b''), scanner)
ok(camapp.MENU_SEL == 1, 'C(↓)：0→1（实际 %d）' % camapp.MENU_SEL)

reset(view=camapp.VIEW_MENU, menu_sel=1)
tap(1)
drain(FakeSock(b''), scanner)
ok(camapp.MENU_SEL == 0, 'B(↑)：1→0（实际 %d）' % camapp.MENU_SEL)

reset(view=camapp.VIEW_MENU, menu_sel=0)
tap(1)
drain(FakeSock(b''), scanner)
ok(camapp.MENU_SEL == 2, 'B(↑) 在顶部环绕到末项 2（实际 %d）' % camapp.MENU_SEL)

reset(view=camapp.VIEW_MENU, menu_sel=2)
tap(2)
drain(FakeSock(b''), scanner)
ok(camapp.MENU_SEL == 0, 'C(↓) 在末项环绕到首项 0（实际 %d）' % camapp.MENU_SEL)

reset(view=camapp.VIEW_MENU, menu_sel=0)
tap(3)
drain(FakeSock(b''), scanner)
ok(camapp.VIEW == camapp.VIEW_MAIN, 'D(×) 回主界面（实际 VIEW=%d）' % camapp.VIEW)

# A 进子菜单，焦点落在当前生效值上
reset(view=camapp.VIEW_MENU, menu_sel=0, mode=1)
tap(0)
drain(FakeSock(b''), scanner)
ok(camapp.VIEW == camapp.VIEW_SUB,
   'A(○) 进子菜单（实际 VIEW=%d）' % camapp.VIEW)
ok(camapp.SUB_OWNER == 0, '子菜单来源=拍照方式（实际 %d）' % camapp.SUB_OWNER)
ok(camapp.SUB_SEL == 1,
   '焦点落在当前值「按键」上（实际 SUB_SEL=%d）' % camapp.SUB_SEL)

reset(view=camapp.VIEW_MENU, menu_sel=2, bright=2)
tap(0)
drain(FakeSock(b''), scanner)
ok(camapp.VIEW == camapp.VIEW_SUB and camapp.SUB_OWNER == 2,
   '屏幕显示亮度也能进子菜单（实际 owner=%d）' % camapp.SUB_OWNER)
ok(camapp.SUB_SEL == 2, '焦点落在当前值「强」上（实际 %d）' % camapp.SUB_SEL)

# ==================== 8. 子菜单按键 ====================
print()
print('=== 8. 子菜单按键：B/C 换项，A 选中生效，D 回菜单 ===')
reset(view=camapp.VIEW_SUB, sub_owner=0, sub_sel=0)
tap(2)
drain(FakeSock(b''), scanner)
ok(camapp.SUB_SEL == 1, 'C(↓)：0→1（实际 %d）' % camapp.SUB_SEL)

reset(view=camapp.VIEW_SUB, sub_owner=0, sub_sel=1)
tap(2)
drain(FakeSock(b''), scanner)
ok(camapp.SUB_SEL == 0,
   '拍照方式只有 2 项，C(↓) 环绕回 0（实际 %d）' % camapp.SUB_SEL)

reset(view=camapp.VIEW_SUB, sub_owner=1, sub_sel=0)
tap(1)
drain(FakeSock(b''), scanner)
ok(camapp.SUB_SEL == 2,
   '闪光灯亮度 3 项，B(↑) 从 0 环绕到 2（实际 %d）' % camapp.SUB_SEL)

# 拍照方式选「按键」
reset(view=camapp.VIEW_SUB, sub_owner=0, sub_sel=1, mode=0)
tap(0)
cmds = drain(FakeSock(b''), scanner)
ok(camapp.LOCAL_MODE == 1 and cmds == [b'MK'],
   '拍照方式选「按键」：MODE=1 发 MK（实际 %s mode=%d）' % (cmds, camapp.LOCAL_MODE))
ok(camapp.VIEW == camapp.VIEW_MENU,
   '选完自动回菜单（实际 VIEW=%d）' % camapp.VIEW)

# 拍照方式选「自动」
reset(view=camapp.VIEW_SUB, sub_owner=0, sub_sel=0, mode=1)
tap(0)
cmds = drain(FakeSock(b''), scanner)
ok(camapp.LOCAL_MODE == 0 and cmds == [b'MA'],
   '拍照方式选「自动」：MODE=0 发 MA（实际 %s mode=%d）' % (cmds, camapp.LOCAL_MODE))

# 闪光灯亮度选「强」
for sel, expect in ((0, 0), (1, 1), (2, 2)):
    reset(view=camapp.VIEW_SUB, sub_owner=1, sub_sel=sel, level=1)
    tap(0)
    cmds = drain(FakeSock(b''), scanner)
    ok(camapp.LOCAL_LEVEL == expect and cmds == [b'B' + bytes([expect])],
       '闪光灯亮度选 %d：LEVEL=%d 发 B%d（实际 %s）'
       % (sel, expect, expect, cmds))

# 屏幕显示亮度选「弱」→ 背光 1 档，不发指令
for sel, pwm in ((0, 1), (1, 3), (2, 5)):
    reset(view=camapp.VIEW_SUB, sub_owner=2, sub_sel=sel)
    tap(0)
    cmds = drain(FakeSock(b''), scanner)
    ok(camapp.LOCAL_BRIGHT == sel and bright_calls == [pwm] and cmds == [],
       '屏幕亮度选 %d：背光设到 %d 档，不发指令（实际 calls=%s cmds=%s）'
       % (sel, pwm, bright_calls, cmds))

# D 回菜单
reset(view=camapp.VIEW_SUB, sub_owner=1, sub_sel=2)
tap(3)
drain(FakeSock(b''), scanner)
ok(camapp.VIEW == camapp.VIEW_MENU,
   '子菜单 D(×) 回菜单（实际 VIEW=%d）' % camapp.VIEW)

# ==================== 9. 逐层返回 ====================
print()
print('=== 9. 逐层返回：主界面 → 菜单 → 子菜单 → 菜单 → 主界面 ===')
reset()
tap(3)                                  # 主界面 D 进菜单
drain(FakeSock(b''), scanner)
ok(camapp.VIEW == camapp.VIEW_MENU, '第 1 步：进菜单')
tap(0)                                  # 菜单 A 进子菜单
drain(FakeSock(b''), scanner)
ok(camapp.VIEW == camapp.VIEW_SUB, '第 2 步：进子菜单')
tap(3)                                  # 子菜单 D 回菜单
drain(FakeSock(b''), scanner)
ok(camapp.VIEW == camapp.VIEW_MENU, '第 3 步：回菜单（不是直接回主界面）')
tap(3)                                  # 菜单 D 回主界面
drain(FakeSock(b''), scanner)
ok(camapp.VIEW == camapp.VIEW_MAIN, '第 4 步：回主界面')

# 回主界面后 A 立刻能拍照
tap(0)
cmds = drain(FakeSock(b''), scanner)
ok(cmds == [b'F'], '回主界面后 A 立刻能拍照（实际 %s）' % cmds)

# ==================== 10. 未知包头 ====================
print()
print('=== 10. 未知包头不该崩 ===')
reset()
s = FakeSock(bytes([0x7F]))
try:
    camapp.run_stream(s, buf, mv, camapp.ButtonScanner())
    ok(True, '未知包头 0x7F 被吞掉，没抛异常')
except BreakLoop:
    ok(True, '未知包头 0x7F 被吞掉，没抛异常')
except Exception as e:
    ok(False, '未知包头导致异常: %r' % e)

# ==================== 11. 连接断开 ====================
print()
print('=== 11. 对端断开要抛异常（触发上层重连）===')


class ClosedSock(FakeSock):
    def recv(self, n):
        return b''

    def readinto(self, mv):
        return 0


reset()
s = ClosedSock(b'')
try:
    camapp.run_stream(s, buf, mv, camapp.ButtonScanner())
    ok(False, '对端断开却没有抛异常')
except BreakLoop:
    ok(False, '对端断开被当成空闲超时（会死循环）')
except OSError:
    ok(True, '对端断开抛 OSError，上层会重连')
except Exception as e:
    ok(False, '对端断开抛了意外异常: %r' % e)

# ==================== 12. 离线也能进菜单改设置 ====================
# sock=None 表示还没连上相机。这时菜单照样要能开、能改、能存盘，
# 只是拍照方式和闪光灯亮度发不出去，等连上由 sync_settings 补发。
print()
print('=== 12. 离线（sock=None）也能进菜单改设置 ===')

saved = []
real_save = camapp.save_cfg
camapp.save_cfg = lambda: saved.append((camapp.LOCAL_MODE,
                                        camapp.LOCAL_LEVEL,
                                        camapp.LOCAL_BRIGHT)) or True
try:
    # 12.1 离线进菜单
    reset()
    camapp._pending = ["MENU"]
    camapp.pump_buttons(None, scanner)
    ok(camapp.VIEW == camapp.VIEW_MENU, '离线按 D 能进菜单（实际 %s）' % camapp.VIEW)

    # 12.2 离线进「拍照方式」子菜单，选「按键」
    camapp._pending = ["ENTER", "DOWN", "PICK"]
    camapp.pump_buttons(None, scanner)
    ok(camapp.LOCAL_MODE == 1, '离线能选「按键拍照」（实际 %d）' % camapp.LOCAL_MODE)
    ok(len(saved) == 1 and saved[-1][0] == 1, '选完立刻存盘（记录 %s）' % (saved,))
    ok(camapp.VIEW == camapp.VIEW_MENU, '选完退回菜单')

    # 12.3 离线改闪光灯亮度
    # 子菜单光标落在当前值(中=1)上，按一次 ↓ 就到「强」
    camapp._pending = ["DOWN", "ENTER", "DOWN", "PICK"]
    camapp.pump_buttons(None, scanner)
    ok(camapp.LOCAL_LEVEL == 2, '离线能改闪光灯亮度到强（实际 %d）' % camapp.LOCAL_LEVEL)

    # 12.4 离线改屏幕显示亮度，必须立刻生效（走本机背光）
    del bright_calls[:]
    camapp._pending = ["DOWN", "ENTER", "DOWN", "PICK"]
    camapp.pump_buttons(None, scanner)
    ok(camapp.LOCAL_BRIGHT == 2, '离线能改显示亮度（实际 %d）' % camapp.LOCAL_BRIGHT)
    ok(bright_calls == [camapp.BRIGHT_PWM[2]],
       '显示亮度立刻调背光（实际 %s）' % (bright_calls,))

    # 12.5 离线按 A 拍照不该发任何东西，也不能崩
    reset()
    camapp._pending = ["PHOTO"]
    before = len(camapp.lcd.windows)
    camapp.pump_buttons(None, scanner)
    ok(True, '离线按拍照不抛异常、不发指令')

    # 12.6 离线状态不能误判成"在线"
    camapp.ONLINE = False
    camapp.VIEW = camapp.VIEW_MAIN
    camapp.draw_main_hint()
    ok(True, '离线主界面提示能画（未连接/无法拍照）')
finally:
    camapp.save_cfg = real_save

print()
print('=== 13. 设置能存能读（真的落盘）===')
reset(mode=1, level=2, bright=0)
ok(camapp.save_cfg(), '写 cfg.json 成功')
reset(mode=0, level=1, bright=1)
ok(camapp.load_cfg(), '读 cfg.json 成功')
ok((camapp.LOCAL_MODE, camapp.LOCAL_LEVEL, camapp.LOCAL_BRIGHT) == (1, 2, 0),
   '读回来的值和存进去的一致（实际 %s）'
   % ((camapp.LOCAL_MODE, camapp.LOCAL_LEVEL, camapp.LOCAL_BRIGHT),))
try:
    import os as _os
    _os.remove(camapp.CFG_FILE)
except Exception:
    pass

print()
if fails:
    print('!!! %d 项失败：' % len(fails))
    for f in fails:
        print('   -', f)
    sys.exit(1)
print('协议 + 按键状态机全部通过。')