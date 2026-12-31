"""Fonts: clears the "overlapping contours" flag and freezes variable fonts.

Google's fonts come from a variable font and carry this flag. Above roughly 110 px, Android draws the
glyph as a path and tries to merge its contours: digits come out damaged, or not at all.
"""
import struct
from functools import cache

VARIABLE = {'fvar', 'gvar', 'avar', 'HVAR', 'MVAR', 'VVAR', 'STAT', 'cvar'}


def u16(d, at): return struct.unpack_from('>H', d, at)[0]


def tables_of(d):
    """{tag: (checksum, offset, size, position of this entry in the directory)}"""
    return {bytes(d[p:p + 4]).decode(): (*struct.unpack_from('>III', d, p + 4), p) for p in range(12, 12 + 16 * u16(d, 4), 16)}


@cache
def font_metrics(path):
    """(distance from line centre to baseline, cap height), in em."""
    d = path.read_bytes(); at = {tag: t[1] for tag, t in tables_of(d).items()}
    asc, desc = struct.unpack_from('>hh', d, at['hhea'] + 4); upm = u16(d, at['head'] + 18)
    has_cap = 'OS/2' in at and u16(d, at['OS/2']) >= 2
    return (asc + desc) / 2 / upm, (struct.unpack_from('>h', d, at['OS/2'] + 88)[0] / upm if has_cap else 0.71)


def prepare(data, tight=0):
    """tight: reduction of the glyph advance, in em. Done through letterSpacing, it would clip every letter."""
    d = bytearray(clear_overlap(freeze(data)))
    if tight:
        at = {tag: t[1] for tag, t in tables_of(d).items()}
        cut = round(tight * u16(d, at['head'] + 18))
        for p in range(at['hmtx'], at['hmtx'] + 4 * u16(d, at['hhea'] + 34), 4): struct.pack_into('>H', d, p, max(0, u16(d, p) - cut))
    return bytes(d)


def freeze(data):
    """Without its variation tables a font keeps its default design; otherwise Android forces its own weight on it."""
    tables = tables_of(data)
    if 'fvar' not in tables: return data
    tables = {tag: t for tag, t in tables.items() if tag not in VARIABLE}; n = len(tables)
    top = 1 << (n.bit_length() - 1); head, body = data[:4] + struct.pack('>4H', n, top * 16, top.bit_length() - 1, (n - top) * 16), b''
    for tag, (check, off, size, _) in tables.items():
        head += struct.pack('>4sIII', tag.encode(), check, 12 + 16 * n + len(body), size)
        body += data[off:off + size] + b'\0' * (-size % 4)
    return head + body


def clear_overlap(data):
    d = bytearray(data); tables = tables_of(d)
    if 'glyf' not in tables: return bytes(d)
    _, glyf, size, entry = tables['glyf']; loca, count = tables['loca'][1], u16(d, tables['maxp'][1] + 4)
    long = u16(d, tables['head'][1] + 50)
    off = struct.unpack_from(f'>{count + 1}{"I" if long else "H"}', d, loca)
    for a, b in zip(off, off[1:]):
        if a == b: continue
        p = glyf + a * (1 if long else 2); n = struct.unpack_from('>h', d, p)[0]
        if n >= 0:
            p += 10 + 2 * n; p += 2 + u16(d, p)
            if n: d[p] &= ~0x40
        else:  # composite glyph: flag 0x0400 of the first component
            d[p + 10] &= ~0x04
    words = bytes(d[glyf:glyf + size]) + b'\0' * (-size % 4)
    struct.pack_into('>I', d, entry + 4, sum(struct.unpack(f'>{len(words) // 4}I', words)) & 0xFFFFFFFF)
    return bytes(d)
