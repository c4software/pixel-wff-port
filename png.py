"""Pele "mask" images: grey PNGs without alpha, where luminance means opacity."""
import struct, zlib


def _chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))


def mask_to_alpha(data):
    """Grey PNG (type 0) -> white + alpha; any other PNG is returned unchanged."""
    pos, idat, head = 8, b'', None
    while pos < len(data):
        n, kind = struct.unpack('>I4s', data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]; pos += 12 + n
        if kind == b'IHDR': head = struct.unpack('>IIBBBBB', body)
        elif kind == b'IDAT': idat += body
        elif kind == b'tRNS': return data
    w, h, depth, ctype, _, _, interlace = head
    if ctype != 0:
        return data
    if interlace or depth == 16:
        raise ValueError('interlaced or 16-bit grey PNG not supported')
    stride, raw = (w * depth + 7) // 8, zlib.decompress(idat)
    prev, out, top = bytearray(stride), bytearray(), (1 << depth) - 1
    for y in range(h):
        o = y * (stride + 1); f = raw[o]; row = bytearray(raw[o + 1:o + 1 + stride])
        for i in range(stride):
            a, b, c = (row[i - 1], prev[i], prev[i - 1]) if i else (0, prev[i], 0)
            if f == 1: p = a
            elif f == 2: p = b
            elif f == 3: p = (a + b) // 2
            elif f == 4:
                q = a + b - c; pa, pb, pc = abs(q - a), abs(q - b), abs(q - c)
                p = a if pa <= pb and pa <= pc else b if pb <= pc else c
            else: p = 0
            row[i] = (row[i] + p) & 255
        prev = row; out.append(0)
        for x in range(w):
            v = row[x * depth // 8] >> (8 - depth - x * depth % 8) & top
            out += bytes((255, v * 255 // top))
    return (data[:8] + _chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 4, 0, 0, 0))
            + _chunk(b'IDAT', zlib.compress(bytes(out), 9)) + _chunk(b'IEND', b''))
