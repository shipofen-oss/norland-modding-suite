"""GameMaker 2zoq (BZ2 + pre-v1.0 QOI 'fioq') texture decoder and pure-Python PNG writer."""

from __future__ import annotations

import bz2
import struct
import zlib
from typing import BinaryIO


def bz2_stream_decompress(file_obj: BinaryIO, chunk_size: int = 65536) -> bytes:
    """Decompress a BZip2 stream from current file position until its EOS marker."""
    dec = bz2.BZ2Decompressor()
    parts: list[bytes] = []
    while not dec.eof:
        buf = file_obj.read(chunk_size)
        if not buf:
            break
        parts.append(dec.decompress(buf))
    return b"".join(parts)


def decode_gm_fioq(data: bytes) -> tuple[int, int, bytes]:
    """Decode GameMaker's little-endian pre-v1.0 QOI ('fioq') payload into RGBA bytes."""
    if len(data) < 12:
        raise ValueError("fioq data too short")
    magic, width, height, payload_len = struct.unpack("<4sHHI", data[:12])
    if magic != b"fioq":
        raise ValueError(f"Unexpected QOI magic: {magic!r}")

    stream = memoryview(data)[12 : 12 + payload_len]
    px_count = width * height
    out = bytearray(px_count * 4)

    index_r = [0] * 64
    index_g = [0] * 64
    index_b = [0] * 64
    index_a = [0] * 64

    r = g = b = a = 0
    p = 0
    i = 0
    n = len(stream)

    while p < px_count and i < n:
        b1 = stream[i]
        i += 1
        top2 = b1 & 0xC0
        if top2 == 0x00:  # QOI_INDEX
            r = index_r[b1]
            g = index_g[b1]
            b = index_b[b1]
            a = index_a[b1]
            run = 1
        elif (b1 & 0xE0) == 0x40:  # QOI_RUN_8
            run = (b1 & 0x1F) + 1
        elif (b1 & 0xE0) == 0x60:  # QOI_RUN_16
            b2 = stream[i]
            i += 1
            run = (((b1 & 0x1F) << 8) | b2) + 33
        elif top2 == 0x80:  # QOI_DIFF_8
            r = (r + ((b1 >> 4) & 3) - 2) & 0xFF
            g = (g + ((b1 >> 2) & 3) - 2) & 0xFF
            b = (b + (b1 & 3) - 2) & 0xFF
            run = 1
        elif (b1 & 0xE0) == 0xC0:  # QOI_DIFF_16
            b2 = stream[i]
            i += 1
            vr = (b1 & 0x1F) - 16
            r = (r + vr) & 0xFF
            g = (g + vr + ((b2 >> 4) & 0xF) - 8) & 0xFF
            b = (b + vr + (b2 & 0xF) - 8) & 0xFF
            run = 1
        elif (b1 & 0xF0) == 0xE0:  # QOI_DIFF_24
            b2 = stream[i]
            b3 = stream[i + 1]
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
        else:  # 0xF0..0xFF QOI_COLOR
            if b1 & 8:
                r = stream[i]
                i += 1
            if b1 & 4:
                g = stream[i]
                i += 1
            if b1 & 2:
                b = stream[i]
                i += 1
            if b1 & 1:
                a = stream[i]
                i += 1
            run = 1

        idx = (r ^ g ^ b ^ a) & 63
        index_r[idx] = r
        index_g[idx] = g
        index_b[idx] = b
        index_a[idx] = a

        pixel = bytes((r, g, b, a))
        end_p = min(p + run, px_count)
        count = end_p - p
        out[p * 4 : end_p * 4] = pixel * count
        p = end_p

    return width, height, bytes(out)


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(tag)
    crc = zlib.crc32(payload, crc) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)


def rgba_to_png(width: int, height: int, rgba: bytes) -> bytes:
    """Encode raw RGBA bytes into a PNG byte buffer using only stdlib zlib."""
    stride = width * 4
    raw_rows = bytearray((stride + 1) * height)
    mv_in = memoryview(rgba)
    for y in range(height):
        dst_off = y * (stride + 1)
        raw_rows[dst_off] = 0  # Filter type 0 (None)
        raw_rows[dst_off + 1 : dst_off + 1 + stride] = mv_in[y * stride : (y + 1) * stride]

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )
