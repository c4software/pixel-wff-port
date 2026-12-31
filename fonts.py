"""Polices : retire le drapeau « contours superposés », et fige les polices variables.

Les polices de Google viennent d'une police variable et portent ce drapeau. Au-delà d'environ 110 px, Android
dessine le glyphe comme un tracé et tente alors de fusionner ses contours : les chiffres sortent abîmés, ou pas du tout.
"""
import struct

VARIABLE = {'fvar', 'gvar', 'avar', 'HVAR', 'MVAR', 'VVAR', 'STAT', 'cvar'}


def prepare(data, tight=0):
    """tight : réduction de l'avance des glyphes, en em. Demandée par letterSpacing, elle ferait rogner chaque lettre."""
    d = bytearray(clear_overlap(freeze(data)))
    if tight:
        off = tables_of(d)
        cut = round(tight * struct.unpack('>H', d[off['head'] + 18:off['head'] + 20])[0])
        for i in range(struct.unpack('>H', d[off['hhea'] + 34:off['hhea'] + 36])[0]):
            p = off['hmtx'] + 4 * i; d[p:p + 2] = struct.pack('>H', max(0, struct.unpack('>H', d[p:p + 2])[0] - cut))
    return bytes(d)


def tables_of(d):
    return {bytes(d[12 + 16 * i:16 + 16 * i]).decode(): struct.unpack('>I', d[20 + 16 * i:24 + 16 * i])[0] for i in range(struct.unpack('>H', d[4:6])[0])}


def freeze(data):
    """Sans ses tables de variation, une police garde son dessin par défaut ; Android lui imposerait sa propre graisse."""
    n = struct.unpack('>H', data[4:6])[0]
    tables = [struct.unpack('>4sIII', data[12 + 16 * i:28 + 16 * i]) for i in range(n)]
    if not any(t[0] == b'fvar' for t in tables): return data
    tables = [t for t in tables if t[0].decode() not in VARIABLE]; n = len(tables)
    top = 1 << (n.bit_length() - 1); head, body = data[:4] + struct.pack('>4H', n, top * 16, top.bit_length() - 1, (n - top) * 16), b''
    for tag, check, off, size in tables:
        head += struct.pack('>4sIII', tag, check, 12 + 16 * n + len(body), size)
        body += data[off:off + size] + b'\0' * (-size % 4)
    return head + body


def clear_overlap(data):
    d = bytearray(data)
    tables = {d[12 + 16 * i:16 + 16 * i].decode(): struct.unpack('>II', d[20 + 16 * i:28 + 16 * i]) + (24 + 16 * i - 8,)
              for i in range(struct.unpack('>H', d[4:6])[0])}
    if 'glyf' not in tables: return bytes(d)
    glyf, size, entry = tables['glyf']; loca, count = tables['loca'][0], struct.unpack('>H', d[tables['maxp'][0] + 4:tables['maxp'][0] + 6])[0]
    long = struct.unpack('>h', d[tables['head'][0] + 50:tables['head'][0] + 52])[0]
    off = struct.unpack(f'>{count + 1}{"I" if long else "H"}', d[loca:loca + (count + 1) * (4 if long else 2)])
    for a, b in zip(off, off[1:]):
        if a == b: continue
        p = glyf + a * (1 if long else 2); n = struct.unpack('>h', d[p:p + 2])[0]
        if n >= 0:
            p += 10 + 2 * n; p += 2 + struct.unpack('>H', d[p:p + 2])[0]
            if n: d[p] &= ~0x40
        else:  # glyphe composé : drapeau 0x0400 du premier composant
            d[p + 10] &= ~0x04
    words = bytes(d[glyf:glyf + size]) + b'\0' * (-size % 4)
    d[entry:entry + 4] = struct.pack('>I', sum(struct.unpack(f'>{len(words) // 4}I', words)) & 0xFFFFFFFF)
    return bytes(d)
