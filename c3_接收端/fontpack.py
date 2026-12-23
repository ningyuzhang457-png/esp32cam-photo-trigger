# -*- coding: utf-8 -*-
"""从磁盘按需载入已生成字模，避免大字典耗尽 ESP32-C3 RAM。

索引也不放 Python 里了 —— font_index.py 是个 23KB 的字典字面量，MicroPython
每次开机都要重新解析、编译、逐条求值，真机实测 **3.9 秒**，比字库本身还慢。
现在改读 font_idx.bin（定长 9 字节记录，按 codepoint 升序），一次 read 完事，
实测 30 毫秒，RAM 还省 40 多 KB。

两个文件缺一不可：
    font_idx.bin   索引（本模块读）
    fonts.bin      字模位图（本模块按需 seek）

格式见 gen_idx_bin.py 顶部说明。
"""

_FILE = None
_FILE_IDX = None
_SEG = {}          # 表名 -> bytes，该表全部记录（定长 9 字节，按 cp 升序）
_LOADED = False
_CACHE = {}
_ORDER = []
_MAX = 22
_REC = 9


def _load_index():
    """把索引整块读进内存。每个表只有几十到几百条，全部加起来 9KB。"""
    global _LOADED, _FILE_IDX
    if _LOADED:
        return
    _LOADED = True
    try:
        f = open('font_idx.bin', 'rb')
    except OSError:
        return
    _FILE_IDX = f
    try:
        if f.read(4) != b'FIDX':
            return
        b = f.read(2)
        n = b[0] | (b[1] << 8)
        for _ in range(n):
            ln = f.read(1)[0]
            name = f.read(ln).decode()
            b = f.read(2)
            cnt = b[0] | (b[1] << 8)
            b = f.read(4)
            off = b[0] | (b[1] << 8) | (b[2] << 16) | (b[3] << 24)
            back = f.tell()
            f.seek(off)
            _SEG[name] = f.read(cnt * _REC)
            f.seek(back)
    except Exception:
        pass


def _entry(table, cp):
    """在表里二分查找一个 codepoint。表小，但二分几乎不花时间，没理由线性扫。"""
    _load_index()
    seg = _SEG.get(table)
    if seg is None:
        return None
    lo = 0
    hi = len(seg) // _REC - 1
    while lo <= hi:
        mid = (lo + hi) >> 1
        p = mid * _REC
        c = seg[p] | (seg[p + 1] << 8)
        if c < cp:
            lo = mid + 1
        elif c > cp:
            hi = mid - 1
        else:
            return (seg[p + 6], seg[p + 7],
                    seg[p + 2] | (seg[p + 3] << 8)
                    | (seg[p + 4] << 16) | (seg[p + 5] << 24),
                    seg[p + 8])
    return None


def glyph(table, char):
    global _FILE
    cp = ord(char) if isinstance(char, str) else char
    key = (table, cp)
    hit = _CACHE.get(key)
    if hit is not None:
        return hit
    entry = _entry(table, cp)
    if entry is None:
        return None
    w, h, off, parts = entry
    n = ((w + 7) // 8) * h
    if _FILE is None:
        _FILE = open('fonts.bin', 'rb')
    _FILE.seek(off)
    if parts == 3:
        out = (w, h, _FILE.read(n))
    else:
        out = (w, h, _FILE.read(n), _FILE.read(n))
    _CACHE[key] = out
    _ORDER.append(key)
    if len(_ORDER) > _MAX:
        expired = _ORDER.pop(0)
        del _CACHE[expired]
    return out
