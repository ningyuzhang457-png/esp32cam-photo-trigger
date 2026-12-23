# -*- coding: utf-8 -*-
"""把 font_index.py 里那个 Python 字典转成定长二进制 font_idx.bin。

为什么要这一步：
    font_index.py 是一个 23KB 的 Python 字典字面量。MicroPython 每次开机都要
    词法分析 -> 编译成字节码 -> 逐条求值建表，在 160MHz 的 C3 上实测 3.9 秒。
    换成定长二进制后只需要 read 一次（约 9KB），实测 30 毫秒，同时 RAM 也省 40 多 KB。

格式（全部小端，记录定长 9 字节，按 codepoint 升序，可直接二分）：
    'FIDX'                      4B   magic
    n_tables                    <H
    表头 × n_tables:
        len(name)               1B
        name                    UTF-8，len(name) 字节
        count                   <H   该表记录数
        seg_off                 <I   该表数据段在文件里的绝对偏移
    数据段 × n_tables:
        count × [ cp:<H  off:<I  w:B  h:B  parts:B ]   共 9B

用法：
    python gen_idx_bin.py            # 读本目录 font_index.py，写 font_idx.bin
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAGIC = b'FIDX'
REC = 9


def pack_index(index, path):
    """index: {表名: {cp: (w, h, off, parts)}}  ->  写二进制索引文件"""
    # 表头是变长的，得先把每段的偏移算出来再写
    hdr_len = 4 + 2
    for name in index:
        hdr_len += 1 + len(name.encode('utf8')) + 2 + 4

    head = []
    body = []
    cur = hdr_len
    for name, table in index.items():
        rows = sorted(table.items())          # 按 cp 升序，运行时才能二分
        buf = bytearray(len(rows) * REC)
        p = 0
        for cp, (w, h, off, parts) in rows:
            buf[p] = cp & 0xFF
            buf[p + 1] = (cp >> 8) & 0xFF
            buf[p + 2] = off & 0xFF
            buf[p + 3] = (off >> 8) & 0xFF
            buf[p + 4] = (off >> 16) & 0xFF
            buf[p + 5] = (off >> 24) & 0xFF
            buf[p + 6] = w
            buf[p + 7] = h
            buf[p + 8] = parts
            p += REC
        head.append((name, len(rows), cur))
        body.append(bytes(buf))
        cur += len(buf)

    with open(path, 'wb') as f:
        f.write(MAGIC)
        f.write(bytes((len(head) & 0xFF, (len(head) >> 8) & 0xFF)))
        for name, cnt, off in head:
            nb = name.encode('utf8')
            f.write(bytes((len(nb),)))
            f.write(nb)
            f.write(bytes((cnt & 0xFF, (cnt >> 8) & 0xFF)))
            f.write(bytes((off & 0xFF, (off >> 8) & 0xFF,
                           (off >> 16) & 0xFF, (off >> 24) & 0xFF)))
        for b in body:
            f.write(b)
    return len(head), sum(len(b) for b in body) // REC


def main():
    src = ROOT / 'font_index.py'
    dst = ROOT / 'font_idx.bin'
    sys.path.insert(0, str(ROOT))
    from font_index import INDEX             # noqa: E402

    n_tables, n_glyph = pack_index(INDEX, dst)
    print('生成 %s' % dst)
    print('  表 %d 个，字形 %d 个，文件 %d 字节'
          % (n_tables, n_glyph, dst.stat().st_size))
    print('  原来是 %d 字节的 Python 源码' % src.stat().st_size)


if __name__ == '__main__':
    main()
