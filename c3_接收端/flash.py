# -*- coding: utf-8 -*-
"""C3 相机接收端 —— 一键烧录。

用法：
    python flash.py                # 默认 COM15
    python flash.py --port COM7

为什么不用 .ps1：PS 5.1 读 UTF-8 无 BOM 的脚本会把中文注释解析成
乱码然后报语法错。Python 3 默认 UTF-8 源码，没这个坑。
"""
import argparse
import os
import subprocess
import sys

MP = r"F:\WorkBuddy\venvs\mp\Scripts\mpremote.exe"

# 顺序有讲究：被依赖的先上，main.py 最后。
# main.py 一 reset 就 import camapp，必须等 camapp 和所有依赖都到位。
FILES = [
    "pins.py",
    "st7789.py",
    "fontpack.py",
    "font_idx.bin",     # 二进制索引（板上读这个，不再用 font_index.py）
    "fonts.bin",
    "backlight.py",
    "camapp.py",
    "main.py",
]


def run(args):
    p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="COM15")
    ap.add_argument("--keep-debug", action="store_true")
    a = ap.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))

    if not os.path.exists(MP):
        print("ERROR: mpremote 不在 " + MP)
        return 1

    print("=== 相机接收端 · 烧录到 %s ===" % a.port)
    print("")

    for f in FILES:
        p = os.path.join(here, f)
        if not os.path.exists(p):
            print("ERROR: 缺少 " + f)
            return 1
        size = os.path.getsize(p)
        print("  upload %-16s %8d B" % (f, size))
        rc, out = run([MP, "connect", a.port, "fs", "cp", p, ":" + f])
        if rc != 0:
            print("FAILED on %s" % f)
            print(out)
            return 1

    if not a.keep_debug:
        print("")
        print("=== 删除 debug.on ===")
        run([MP, "connect", a.port, "rm", ":debug.on"])

    print("")
    print("=== 软复位 ===")
    run([MP, "connect", a.port, "reset"])

    print("")
    print("完成。屏幕应该亮起来：")
    print("  顶部状态条，底部两行：模式/亮度 + 「A 拍照  长按D 菜单」")
    print("")
    print("全黑就看板上 boot.log 走到第几步：")
    print("  只有 '1 entry'         -> 卡在 import，文件没传全")
    print("  有 '3 camapp imported' -> 程序起来了但屏没亮，查 GPIO10 背光")
    print("  有 crash.log           -> 程序崩了，里面有异常栈")
    print("")
    print("读牌版回滚：")
    print(r"  F:\WorkBuddy\备份\板上最终版_1119\ 里的 main.py / app.py /")
    print(r"  ui.py / core.py / settings.py / i18n.py 一起传回去，")
    print("  fonts.bin 和 font_index.py 也要换成那份（新版字库不兼容旧索引）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())