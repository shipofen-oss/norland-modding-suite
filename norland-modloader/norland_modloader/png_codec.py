"""Pure-Python PNG reader/writer and GameMaker 2zoq (fioq + bz2) texture codec."""

from __future__ import annotations

import bz2
import struct
import zlib
from pathlib import Path


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def read_png_rgba(path: Path) -> tuple[int, int, bytes]:
    """Read an 8-bit PNG (RGBA, RGB, Gray, Gray+Alpha, Indexed) into (width, height, rgba_bytes)."""
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path} is not a valid PNG")

    pos = 8
    width = height = bit_depth = color_type = interlace = 0
    palette: bytes = b""
    trns: bytes = b""
    idat_parts: list[bytes] = []

    while pos + 8 <= len(data):
        length, tag = struct.unpack(">I4s", data[pos : pos + 8])
        pos += 8
        payload = data[pos : pos + length]
        pos += length + 4  # skip CRC
        if tag == b"IHDR":
            width, height, bit_depth, color_type, _comp, _filt, interlace = struct.unpack(
                ">IIBBBBB", payload
            )
            if bit_depth != 8 or interlace != 0:
                raise ValueError(f"Only non-interlaced 8-bit PNGs are supported (got depth={bit_depth}, interlace={interlace})")
        elif tag == b"PLTE":
            palette = payload
        elif tag == b"tRNS":
            trns = payload
        elif tag == b"IDAT":
            idat_parts.append(payload)
        elif tag == b"IEND":
            break

    bpp_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    if color_type not in bpp_map:
        raise ValueError(f"Unsupported PNG color_type: {color_type}")
    bpp = bpp_map[color_type]
    stride = width * bpp

    raw = zlib.decompress(b"".join(idat_parts))
    prev = bytearray(stride)
    out = bytearray(width * height * 4)

    src = 0
    for y in range(height):
        flt = raw[src]
        src += 1
        row = bytearray(raw[src : src + stride])
        src += stride

        if flt == 1:  # Sub
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif flt == 2:  # Up
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif flt == 3:  # Average
            for i in range(stride):
                a_val = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((a_val + prev[i]) >> 1)) & 0xFF
        elif flt == 4:  # Paeth
            for i in range(stride):
                a_val = row[i - bpp] if i >= bpp else 0
                b_val = prev[i]
                c_val = prev[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + _paeth(a_val, b_val, c_val)) & 0xFF
        elif flt != 0:
            raise ValueError(f"Unsupported PNG filter {flt}")

        prev = row
        dst_base = y * width * 4
        if color_type == 6:  # RGBA
            out[dst_base : dst_base + width * 4] = row
        elif color_type == 2:  # RGB
            for x in range(width):
                s = x * 3
                d = dst_base + x * 4
                out[d : d + 4] = bytes((row[s], row[s + 1], row[s + 2], 255))
        elif color_type == 0:  # Gray
            for x in range(width):
                v = row[x]
                d = dst_base + x * 4
                out[d : d + 4] = bytes((v, v, v, 255))
        elif color_type == 4:  # Gray+Alpha
            for x in range(width):
                v, al = row[x * 2], row[x * 2 + 1]
                d = dst_base + x * 4
                out[d : d + 4] = bytes((v, v, v, al))
        elif color_type == 3:  # Indexed
            for x in range(width):
                idx = row[x]
                pr, pg, pb = palette[idx * 3 : idx * 3 + 3]
                pa = trns[idx] if idx < len(trns) else 255
                d = dst_base + x * 4
                out[d : d + 4] = bytes((pr, pg, pb, pa))

    return width, height, bytes(out)


def decode_gm_fioq_rgba(data: bytes) -> tuple[int, int, bytes]:
    """Decode GameMaker pre-v1.0 QOI ('fioq') payload into (width, height, rgba_bytes)."""
    magic, width, height, payload_len = struct.unpack("<4sHHI", data[:12])
    if magic != b"fioq":
        raise ValueError(f"Unexpected QOI magic: {magic!r}")
    stream = memoryview(data)[12 : 12 + payload_len]
    px_count = width * height
    out = bytearray(px_count * 4)
    index = [(0, 0, 0, 0)] * 64
    r = g = b = a = 0
    p = i = 0
    n = len(stream)
    while p < px_count and i < n:
        b1 = stream[i]
        i += 1
        top2 = b1 & 0xC0
        if top2 == 0x00:
            r, g, b, a = index[b1]
            run = 1
        elif (b1 & 0xE0) == 0x40:
            run = (b1 & 0x1F) + 1
        elif (b1 & 0xE0) == 0x60:
            b2 = stream[i]
            i += 1
            run = (((b1 & 0x1F) << 8) | b2) + 33
        elif top2 == 0x80:
            r = (r + ((b1 >> 4) & 3) - 2) & 0xFF
            g = (g + ((b1 >> 2) & 3) - 2) & 0xFF
            b = (b + (b1 & 3) - 2) & 0xFF
            run = 1
        elif (b1 & 0xE0) == 0xC0:
            b2 = stream[i]
            i += 1
            vr = (b1 & 0x1F) - 16
            r = (r + vr) & 0xFF
            g = (g + vr + ((b2 >> 4) & 0xF) - 8) & 0xFF
            b = (b + vr + (b2 & 0xF) - 8) & 0xFF
            run = 1
        elif (b1 & 0xF0) == 0xE0:
            b2, b3 = stream[i], stream[i + 1]
            i += 2
            vr = (((b1 & 0xF) << 1) | (b2 >> 7)) - 16
            vg = ((b2 >> 2) & 0x1F) - 16
            vb = (((b2 & 3) << 3) | (b3 >> 5)) - 16
            va = (b3 & 0x1F) - 16
            r = (r + vr) & 0xFF
            g = (g + vg) & 0xFF
            b = (b + vb) & 0xFF
            a = (a + va) & 0xFF
            run = 1
        else:
            if b1 & 8:
                r = stream[i]; i += 1
            if b1 & 4:
                g = stream[i]; i += 1
            if b1 & 2:
                b = stream[i]; i += 1
            if b1 & 1:
                a = stream[i]; i += 1
            run = 1

        index[(r ^ g ^ b ^ a) & 63] = (r, g, b, a)
        pixel = bytes((r, g, b, a))
        end_p = min(p + run, px_count)
        out[p * 4 : end_p * 4] = pixel * (end_p - p)
        p = end_p
    return width, height, bytes(out)


def encode_rgba_to_2zoq(width: int, height: int, rgba: bytes) -> bytes:
    """Encode RGBA bytes into GameMaker '2zoq' (BZip2-compressed 'fioq' pre-v1.0 QOI)."""
    px_count = width * height
    if len(rgba) != px_count * 4:
        raise ValueError("RGBA buffer length does not match dimensions")

    mv = memoryview(rgba)
    stream = bytearray()
    index = [(0, 0, 0, 0)] * 64
    pr = pg = pb = pa = 0
    run = 0

    def flush_run() -> None:
        nonlocal run
        while run > 0:
            if run <= 32:
                stream.append(0x40 | (run - 1))
                run = 0
            else:
                chunk = min(run, 8224)  # 0x1FFF + 33
                val = chunk - 33
                stream.append(0x60 | ((val >> 8) & 0x1F))
                stream.append(val & 0xFF)
                run -= chunk

    for p in range(px_count):
        off = p * 4
        r, g, b, a = mv[off], mv[off + 1], mv[off + 2], mv[off + 3]
        if r == pr and g == pg and b == pb and a == pa:
            run += 1
            continue
        if run > 0:
            flush_run()

        idx = (r ^ g ^ b ^ a) & 63
        if index[idx] == (r, g, b, a):
            stream.append(idx)
        else:
            index[idx] = (r, g, b, a)
            vr = ((r - pr + 128) & 0xFF) - 128
            vg = ((g - pg + 128) & 0xFF) - 128
            vb = ((b - pb + 128) & 0xFF) - 128
            va = ((a - pa + 128) & 0xFF) - 128

            if va == 0 and -2 <= vr <= 1 and -2 <= vg <= 1 and -2 <= vb <= 1:
                stream.append(0x80 | ((vr + 2) << 4) | ((vg + 2) << 2) | (vb + 2))
            else:
                mask = 0xF0
                extra = bytearray()
                if r != pr:
                    mask |= 8
                    extra.append(r)
                if g != pg:
                    mask |= 4
                    extra.append(g)
                if b != pb:
                    mask |= 2
                    extra.append(b)
                if a != pa:
                    mask |= 1
                    extra.append(a)
                stream.append(mask)
                stream.extend(extra)

        pr, pg, pb, pa = r, g, b, a

    if run > 0:
        flush_run()

    fioq = struct.pack("<4sHHI", b"fioq", width, height, len(stream)) + bytes(stream)
    compressed = bz2.compress(fioq, compresslevel=9)
    return struct.pack("<4sHHI", b"2zoq", width, height, len(fioq)) + compressed


def composite_rgba(
    base_w: int,
    base_h: int,
    base_rgba: bytes,
    over_w: int,
    over_h: int,
    over_rgba: bytes,
    dst_x: int,
    dst_y: int,
    mode: str = "replace",
) -> bytes:
    """Overlay or replace a sub-rectangle on an RGBA texture atlas."""
    out = bytearray(base_rgba)
    for sy in range(over_h):
        dy = dst_y + sy
        if dy < 0 or dy >= base_h:
            continue
        for sx in range(over_w):
            dx = dst_x + sx
            if dx < 0 or dx >= base_w:
                continue
            soff = (sy * over_w + sx) * 4
            doff = (dy * base_w + dx) * 4
            if mode == "alpha":
                sr, sg, sb, sa = over_rgba[soff : soff + 4]
                if sa == 0:
                    continue
                if sa == 255:
                    out[doff : doff + 4] = over_rgba[soff : soff + 4]
                else:
                    inv = 255 - sa
                    br, bg, bb, ba = out[doff : doff + 4]
                    out[doff] = (sr * sa + br * inv) // 255
                    out[doff + 1] = (sg * sa + bg * inv) // 255
                    out[doff + 2] = (sb * sa + bb * inv) // 255
                    out[doff + 3] = min(255, sa + (ba * inv) // 255)
            else:
                out[doff : doff + 4] = over_rgba[soff : soff + 4]
    return bytes(out)
