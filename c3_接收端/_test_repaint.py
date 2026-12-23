# -*- coding: utf-8 -*-
"""验证「只重画变化行」的局部刷新没留残影。

做法：同一块画布上依次换行，不做整屏重绘，然后把结果和
「整屏重画一遍」的参考图逐像素对比 —— 只要一致，就说明
局部刷新等价于整屏刷新，不会出现旧框擦不掉、字叠字。
"""
import os
import sys

from PIL import Image

import render_preview as rp
import camapp

HERE = os.path.dirname(os.path.abspath(__file__))


def snap(cv):
    return cv.im.point(lambda v: v).copy()


def to_gray(cv):
    return [cv.px[x, y] for y in range(camapp.H) for x in range(camapp.W)]


def diff(a, b):
    n = 0
    for y in range(camapp.H):
        for x in range(camapp.W):
            if a[y * camapp.W + x] != b[y * camapp.W + x]:
                n += 1
    return n


ok = True

# ---------- 菜单换行 ----------
rp.new_canvas(0, 1, 1, online=False)
camapp.VIEW = camapp.VIEW_MENU      # redraw_if_dirty 按 VIEW 分派，不设就不画
camapp.MENU_SEL = 0
camapp.draw_menu()
for sel in (1, 2, 1, 0):
    camapp.MENU_SEL = sel
    camapp.MENU_DIRTY = True
    camapp.redraw_if_dirty()          # 走局部刷新
    incr = to_gray(rp.camapp.lcd)

    # 参考图：新画布 + 整屏重画
    rp.new_canvas(0, 1, 1, online=False)
    camapp.VIEW = camapp.VIEW_MENU
    camapp.MENU_SEL = sel
    camapp.draw_menu()
    full = to_gray(rp.camapp.lcd)

    d = diff(incr, full)
    print('菜单 SEL=%d  逐像素差异 %d' % (sel, d))
    if d:
        ok = False
        img = Image.new('RGB', (camapp.W, camapp.H))
        for y in range(camapp.H):
            for x in range(camapp.W):
                i = y * camapp.W + x
                img.putpixel((x, y), (255, 0, 0) if incr[i] != full[i] else (0, 0, 0))
        img.resize((camapp.W * 2, camapp.H * 2), Image.NEAREST).save(
            os.path.join(HERE, '_diff_menu_%d.png' % sel))

# ---------- 子菜单换项（2 项 / 3 项各一次） ----------
for owner in (0, 1):
    rp.new_canvas(0, 1, 1, online=False)
    camapp.VIEW = camapp.VIEW_SUB
    camapp.SUB_OWNER = owner
    n = len(camapp.SUB_OPTIONS[owner])
    camapp.SUB_SEL = 0
    camapp.draw_sub()
    for sel in list(range(1, n)) + [0]:
        camapp.SUB_SEL = sel
        camapp.MENU_DIRTY = True
        camapp.redraw_if_dirty()
        incr = to_gray(rp.camapp.lcd)

        rp.new_canvas(0, 1, 1, online=False)
        camapp.VIEW = camapp.VIEW_SUB
        camapp.SUB_OWNER = owner
        camapp.SUB_SEL = sel
        camapp.draw_sub()
        full = to_gray(rp.camapp.lcd)

        d = diff(incr, full)
        print('子菜单 owner=%d SEL=%d  逐像素差异 %d' % (owner, sel, d))
        if d:
            ok = False
            img = Image.new('RGB', (camapp.W, camapp.H))
            for y in range(camapp.H):
                for x in range(camapp.W):
                    i = y * camapp.W + x
                    img.putpixel((x, y), (255, 0, 0) if incr[i] != full[i] else (0, 0, 0))
            img.resize((camapp.W * 2, camapp.H * 2), Image.NEAREST).save(
                os.path.join(HERE, '_diff_sub_%d_%d.png' % (owner, sel)))

print('=== %s ===' % ('全部一致，局部刷新等价于整屏' if ok else '有残影，见 _diff_*.png'))
sys.exit(0 if ok else 1)
