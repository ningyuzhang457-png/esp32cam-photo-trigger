# -*- coding: utf-8 -*-
"""背光 PWM —— 全工程唯一入口。

【为什么单独一个模块】
2026-11-13 实测过两次的坑：
  · PWM 对象建在 main() 的局部变量里 → 主程序被 Ctrl-C 打断时对象被回收，
    引脚停止输出，屏立刻变黑。表现就是"拿 mpremote 连一下串口屏就黑了"，
    排查时被这个假黑屏骗了很多次。
  · 同一个引脚建两个 PWM 对象会互相顶掉，背光忽明忽暗。

所以 PWM 只在本模块创建一次，挂在模块级；只要 backlight 还在 sys.modules 里，
背光就不会灭。app.py 和 main.py 都只许 import，不许自己 machine.PWM。

【为什么 init() 要延迟调用】
必须等 ST7789() 把 SPI 配好之后再建 PWM。GPIO10 在 ESP32-C3 上是 FSPICS0，
硬复位刚起来时它还带着 SPI 的默认功能，这时候建 PWM 可能建不起来（表现为
duty 写进去读回 0、屏全黑）。顺序对了就稳。

【兜底】
万一 PWM 真的建不起来，自动退化成"GPIO 常亮"：不能调光，但绝不会黑屏，
而且会记一个 mode() == 'gpio' 供排查。
"""
import machine

import pins

# 1..5 档，对应占空比百分比。最低档 12% 在暗场仍可见，不会彻底黑屏。
DUTY_PERCENT = (12, 27, 48, 73, 100)

_pwm = None
_pin = None
_mode = 'off'          # off / pwm / gpio
_level = 5


def init(level=5):
    """点亮背光。必须在 ST7789() 之后调用，并且只调一次。"""
    global _pwm, _pin, _mode
    if _mode != 'off':
        set_level(level)
        return _mode
    try:
        # 先显式配成输出：硬复位后引脚可能还停在别的功能上（C3 的 GPIO10 是 FSPICS0），
        # 直接拿它建 PWM 会得到一个"能写但不出波形"的哑通道。
        _pin = machine.Pin(pins.TFT_BL, machine.Pin.OUT, value=0)
        _pwm = machine.PWM(_pin, freq=1000)
        # 【2026-11-19 修正】这里原来拿 duty_u16() 的读回值当判据，读到 0 就认为
        # 通道是死的、转走 GPIO 常亮。实测：ESP32-C3 的 PWM 读回恒为 0 ——
        # 写 32768 读 0、写 1000 读 0、写 0 也读 0。于是这个判断每次都成立，
        # 背光被无条件降级成"常亮、亮度不可调"，菜单里的 1~5 档全是摆设。
        # 读回值在这个端口上不可信，所以判据只保留"构造有没有抛异常"。
        _pwm.duty_u16(32768)
        _mode = 'pwm'
    except Exception:
        # 关键：失败的 PWM 要先 deinit 掉。它如果还占着引脚，
        # 后面把引脚设成常高是压不过它的，屏会一直全黑。
        try:
            if _pwm is not None:
                _pwm.deinit()
        except Exception:
            pass
        _pwm = None
        _mode = 'gpio'
        try:
            _pin = machine.Pin(pins.TFT_BL, machine.Pin.OUT, value=1)
        except Exception:
            _pin = None
    set_level(level)
    return _mode


def set_level(level):
    """按 1..5 档设置，返回实际生效的档位。"""
    global _level, _mode, _pwm, _pin
    if level < 1:
        level = 1
    elif level > 5:
        level = 5
    _level = level
    if _mode == 'pwm':
        try:
            _pwm.duty_u16((65535 * DUTY_PERCENT[level - 1]) // 100)
            return level
        except Exception:
            # 通道中途失效（极少数），就地降级成常亮，别让背光卡在全黑。
            try:
                _pwm.deinit()
            except Exception:
                pass
            _pwm = None
            _mode = 'gpio'
            try:
                _pin = machine.Pin(pins.TFT_BL, machine.Pin.OUT, value=1)
            except Exception:
                _pin = None
            return level
    if _mode == 'gpio' and _pin is not None:
        _pin.value(1)
    return level


def on():
    """全亮。崩溃兜底用，不改变已保存的档位。"""
    if _mode == 'pwm':
        _pwm.duty_u16(65535)
    elif _pin is not None:
        try:
            _pin.value(1)
        except Exception:
            pass


def mode():
    return _mode


def level():
    return _level
