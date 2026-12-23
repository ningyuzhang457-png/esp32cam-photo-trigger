# -*- coding: utf-8 -*-
"""Windows 版字模生成器 —— 修掉原版两个缺陷。

原版 gen_font.py（Linux/Noto）的做法：
    w = 墨迹宽                    → 每个字画布宽度不同 → "关"只有 12px 宽，"牌"16px，看起来左右缺
    y = 按各自墨迹在 H 内居中      → 墨迹高的字整体下移 → 三个字不共基线
结果：F16 里汉字墨迹上边界散在 0..3（个别 6），同行的字高低不齐。

本版改两点：
    1. 统一基线（anchor='ls'），所有字按各自 bbox 相对基线定位，基线永远对齐
    2. 画布宽度用字体 advance（同字号汉字等宽），不再按墨迹裁

用法（必须用带 Pillow 的解释器）：
    F:\\WorkBuddy\\venvs\\mp\\Scripts\\python.exe tools\\gen_font_win.py [输出目录]
默认输出到 ../src_new，验证 OK 再手动替换 src。
"""
import sys
from pathlib import Path

from PIL import Image, ImageFont, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
ROOT = HERE
sys.path.insert(0, str(HERE))
import i18n
from gen_idx_bin import pack_index

# Windows 自带字体。雅黑粗最接近原设计的 Noto Sans CJK Bold。
CJK = r"C:\Windows\Fonts\msyhbd.ttc"
KOR = r"C:\Windows\Fonts\malgunbd.ttf"
LAT = r"C:\Windows\Fonts\arialbd.ttf"
SYMBOL = LAT


def choose(ch):
    n = ord(ch)
    # ①②③ 在 Arial 里几乎是空框（16px 下只剩几像素），必须交给中文字体。
    if ch in '♠♥♣♦○↑↓×✓' and ch not in '①②③':
        return SYMBOL
    if 0xAC00 <= n <= 0xD7A3:
        return KOR
    if n < 0x0250 or 0x0400 <= n <= 0x052f:
        return LAT
    return CJK


_cache = {}


def font_for(ch, size):
    p = choose(ch)
    key = (p, size)
    if key not in _cache:
        if not Path(p).exists():
            raise OSError('Missing font: ' + p)
        _cache[key] = ImageFont.truetype(p, size)
    return _cache[key]


def tobitmap(mask):
    w, h = mask.size
    s = (w + 7) // 8
    d = bytearray(s * h)
    px = mask.load()
    for y in range(h):
        base = y * s
        for x in range(w):
            if px[x, y] > 100:
                d[base + (x >> 3)] |= 0x80 >> (x & 7)
    return bytes(d)


def metrics(chars, size):
    """对整组字符求统一基线位置和画布高度。"""
    tops, bots, widths = [], [], []
    for ch in chars:
        f = font_for(ch, size)
        a, d = f.getmetrics()
        bb = f.getbbox(ch)
        tops.append(bb[1] - a)      # 相对基线，负值是基线以上
        bots.append(bb[3] - a)
        widths.append(max(f.getlength(ch), bb[2] - bb[0]))
    return min(tops), max(bots), max(widths)


def render(ch, size, baseline, height, stroke=False):
    f = font_for(ch, size)
    pad = 3 if stroke else 0
    adv = f.getlength(ch)
    bb = f.getbbox(ch)
    W = int(round(max(adv, bb[2] - bb[0]))) + pad * 2
    H = height + pad * 2
    im = Image.new('L', (W, H), 0)
    draw = ImageDraw.Draw(im)
    # anchor='ls' = 左基线，基线固定在 pad+height 的位置
    draw.text((pad, pad + baseline), ch, font=f, fill=255, anchor='ls')
    if stroke:
        outer = im.filter(ImageFilter.MaxFilter(5))
        return W, H, tobitmap(outer), tobitmap(im)
    return W, H, tobitmap(im)


common = ''.join(i18n.NAMES) + ''.join(''.join(v) for v in i18n.TEXT.values()) \
    + ''.join(''.join(v) for v in i18n.RESULT_TITLES.values())
# 2026-11-19 相机接收端新增界面用字。
# 只补"读牌界面没有、相机界面要用"的，重复的字交给 dict.fromkeys 去重。
# 追加在末尾，不改变前面任何字的相对顺序，所以已有字的显示不会变样。
# 三轮补齐：
#   1) 基础界面词（命连接断线自动弱强照片秒内累计冻结拍摄显示无级切）
#   2) 提示语（功失开手机查检相收端败）—— 第一轮漏了，上板才显示空白
#   3) 菜单（模式改选菜）—— 长按进菜单那版新增
#   4) UI v2（已第）—— 顶部状态条「已连接」+「第N张」照片计数
CAM_EXTRA = ('命连接断线自动弱强照片秒内累计冻结拍摄显示无级切'
             '功失开手机查检相收端败'
             '模式改选菜长'
             '已第'
             '闪光灯屏'
             '未法效先离存设'
             # 2026-12-03 主界面连接阶段提示（照片区大字/小字）
             #   正在连接 / 寻找相机热点 / 建立数据通道
             #   检查拍照端电源 / 通道被占用 / 断线 / 未连接
             '正在寻找热点建立数据通道电源重被占用'
             # 2026-12-17 按 A 后的进度提示（底部行中间）：
             #   已发信号 等照片 / 无照片返回 / 发送失败
             '发信送超')

chars = ''.join(dict.fromkeys(
    common + 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz①②③♠♥♣♦○↑↓×✓>0123456789+-/!? .:()' + CAM_EXTRA))
common_main = ''.join(dict.fromkeys(
    '①②③♠♥♣♦○↑↓× 0123456789+正反' + ''.join(v[0] + v[1] + v[2] + v[3] + v[4] for v in i18n.TEXT.values())))

SETS = {
    'F12': chars, 'F16': chars,     'F20': common_main,
    # 2026-11-19 相机接收端菜单新增两档：
    #   标题「设置」要 28px 中文，菜单行标签/选项要 20px 中文。
    # 为什么不复用 F28/F20：那两档是读牌界面专用 —— F28 里只有数字、
    # F20 里只有读牌词，往里加字会改变它们「整组统一基线 + 画布高度」，
    # 连带把读牌界面所有字号布局推歪。单开新档互不影响，代价只是
    # fonts.bin 多几 KB（C3 有 4MB flash，不心疼）。
    'F20C': '模式亮度弱中强自动按键0123456789拍照方式闪光灯显示',
    # 2026-12-03 这一档原来只有「设置」，现在还要做连接阶段的大字：
    #   正在连接 / 未连接 / 断线 / 正在重连 / 已连接 / 连接失败
    # 全是同字号汉字，高度一致，加字不会把「设置」的位置推歪。
    'F28C': '设置已正在连接未断线重失败',
    'F28': '0123456789♠♥♣♦○× ',
    'F36': '0123456789♠♥♣♦',
    'F44': '0123456789',
    'F52': '0123456789♠♥♣♦',
    'F64': '正反0123456789',
    'STROKE_S48': '♠♥♣♦', 'STROKE_N52': '0123456789',
    'STROKE_S40': '♠♥♣♦', 'STROKE_N44': '0123456789',
    # 2026-11-19 加档：结果页「关键牌」区放大后，原先最大的 48 号花色配 64 号
    # 数字比例失衡（33 vs 45 高）。补一档 60 号，墨迹约 40 高，与数字协调。
    'S60': '♠♥♣♦', 'STROKE_S60': '♠♥♣♦',
    # 关键牌区再放大一档：块高 83（y73..155），72 号数字墨迹约 50 高，上下各留 16。
    'F72': '0123456789', 'S72': '♠♥♣♦', 'STROKE_S72': '♠♥♣♦',
    'F80': '0123456789', 'S80': '♠♥♣♦', 'STROKE_S80': '♠♥♣♦',
    'STROKE_N72': '0123456789',
}


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'src_new'
    out.mkdir(parents=True, exist_ok=True)
    index_path = out / 'font_index.py'
    blob_path = out / 'fonts.bin'
    idx_bin_path = out / 'font_idx.bin'
    total = 0
    index = {}
    with open(index_path, 'w', encoding='utf8') as ix, open(blob_path, 'wb') as fb:
        ix.write('# Autogenerated glyph index (Windows/msyhbd); bitmaps in fonts.bin.\nINDEX={\n')
        for name, seq in SETS.items():
            size = int(''.join(c for c in name if c.isdigit()))
            stroke = name.startswith('STROKE')
            uniq = list(dict.fromkeys(seq))
            top, bot, maxw = metrics(uniq, size)
            height = bot - top + 1
            baseline = -top
            table = {}
            ix.write('%r:{\n' % name)
            for ch in sorted(uniq, key=ord):
                g = render(ch, size, baseline, height, stroke)
                w, h = g[:2]
                off = fb.tell()
                fb.write(b''.join(g[2:]))
                ix.write(' %d:(%d,%d,%d,%d),\n' % (ord(ch), w, h, off, len(g)))
                table[ord(ch)] = (w, h, off, len(g))
                total += 1
            index[name] = table
            ix.write('},\n')
        ix.write('}\n')

    # ★ 板上真正读的是 font_idx.bin，不是上面那个 py ★
    #   那个 23KB 的字典字面量开机要解析+编译 3.9 秒，二进制版 30 毫秒。
    n_tables, n_glyph = pack_index(index, idx_bin_path)
    print('生成完成: %s  glyphs=%d(索引 %d)  blob=%d B  index=%d B  idxbin=%d B'
          % (out, total, n_glyph, blob_path.stat().st_size,
             index_path.stat().st_size, idx_bin_path.stat().st_size))


if __name__ == '__main__':
    main()
