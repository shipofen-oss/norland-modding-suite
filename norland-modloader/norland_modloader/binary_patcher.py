"""Binary GameMaker FORM patcher for TXTR (data.win) and AUDO (data.win / ag_*.dat)."""

from __future__ import annotations

import bz2
import struct
from pathlib import Path

from .png_codec import composite_rgba, decode_gm_fioq_rgba, encode_rgba_to_2zoq, read_png_rgba


def _read_chunks(fp) -> tuple[int, list[tuple[str, int, int]]]:
    fp.seek(0)
    magic, form_size = struct.unpack("<4sI", fp.read(8))
    if magic != b"FORM":
        raise ValueError(f"Expected FORM header, got {magic!r}")
    fp.seek(0, 2)
    fsize = fp.tell()
    pos = 8
    chunks: list[tuple[str, int, int]] = []
    while pos + 8 <= fsize:
        fp.seek(pos)
        name_raw, csize = struct.unpack("<4sI", fp.read(8))
        chunks.append((name_raw.decode("ascii", "replace"), pos + 8, csize))
        pos = pos + 8 + csize
    return form_size, chunks


def _read_gm_str(fp, ptr: int, fsize: int) -> str:
    if ptr <= 4 or ptr >= fsize:
        return ""
    fp.seek(ptr - 4)
    length = struct.unpack("<I", fp.read(4))[0]
    if length > 16_000_000 or ptr + length > fsize:
        return ""
    return fp.read(length).decode("utf-8", "replace")


def build_sound_name_lookup(data_win_path: Path) -> tuple[list[str], dict[tuple[int, int], list[str]]]:
    """Read AGRP + SOND from data.win to map (group_id, audio_id) -> sound names/filenames."""
    with data_win_path.open("rb") as fp:
        fp.seek(0, 2)
        fsize = fp.tell()
        _, chunks = _read_chunks(fp)
        chunk_map = {n: (off, sz) for n, off, sz in chunks}

        groups: list[str] = []
        if "AGRP" in chunk_map:
            fp.seek(chunk_map["AGRP"][0])
            cnt = struct.unpack("<I", fp.read(4))[0]
            ptrs = struct.unpack(f"<{cnt}I", fp.read(4 * cnt))
            for ptr in ptrs:
                if ptr == 0:
                    groups.append("")
                    continue
                fp.seek(ptr)
                np = struct.unpack("<I", fp.read(4))[0]
                groups.append(_read_gm_str(fp, np, fsize))

        mapping: dict[tuple[int, int], list[str]] = {}
        if "SOND" in chunk_map:
            fp.seek(chunk_map["SOND"][0])
            cnt = struct.unpack("<I", fp.read(4))[0]
            ptrs = struct.unpack(f"<{cnt}I", fp.read(4 * cnt))
            for ptr in ptrs:
                if ptr == 0:
                    continue
                fp.seek(ptr)
                name_ptr, _flags, _type_ptr, file_ptr, _eff, _vol, _pitch, grp_id, aud_id = (
                    struct.unpack("<IIIIIffII", fp.read(36))
                )
                sname = _read_gm_str(fp, name_ptr, fsize)
                fname = _read_gm_str(fp, file_ptr, fsize)
                keys = [k for k in (sname, fname, Path(fname).stem if fname else "") if k]
                mapping.setdefault((grp_id, aud_id), []).extend(keys)
        return groups, mapping


def patch_audo_archive(
    archive_path: Path,
    replacements: dict[int, bytes],
) -> int:
    """Rebuild the final AUDO chunk in a GameMaker FORM file (ag_*.dat or data.win AUDO)."""
    if not replacements:
        return 0

    with archive_path.open("rb") as fp:
        _, chunks = _read_chunks(fp)
        if not chunks or chunks[-1][0] != "AUDO":
            raise ValueError(f"{archive_path} does not end with AUDO chunk (chunks={[c[0] for c in chunks]})")
        audo_payload_off, _audo_size = chunks[-1][1], chunks[-1][2]
        prefix_bytes = b""
        fp.seek(0)
        prefix_bytes = fp.read(audo_payload_off - 8)

        fp.seek(audo_payload_off)
        cnt = struct.unpack("<I", fp.read(4))[0]
        ptrs = list(struct.unpack(f"<{cnt}I", fp.read(4 * cnt)))

        entries: list[bytes] = []
        for idx, ptr in enumerate(ptrs):
            if idx in replacements:
                entries.append(replacements[idx])
            elif ptr == 0:
                entries.append(b"")
            else:
                fp.seek(ptr)
                length = struct.unpack("<I", fp.read(4))[0]
                entries.append(fp.read(length))

    # Rebuild AUDO chunk starting at audo_payload_off - 8
    header_size = 4 + 4 * cnt
    cur_offset = audo_payload_off + header_size
    # Align first entry to 4 bytes
    pad0 = (-cur_offset) % 4
    cur_offset += pad0

    new_ptrs: list[int] = []
    body = bytearray(b"\x00" * pad0)
    for idx, blob in enumerate(entries):
        if ptrs[idx] == 0 and idx not in replacements:
            new_ptrs.append(0)
            continue
        new_ptrs.append(cur_offset)
        body.extend(struct.pack("<I", len(blob)))
        body.extend(blob)
        cur_offset += 4 + len(blob)
        if idx + 1 < len(entries):
            pad = (-cur_offset) % 4
            if pad:
                body.extend(b"\x00" * pad)
                cur_offset += pad

    new_audo_payload = struct.pack("<I", cnt) + struct.pack(f"<{cnt}I", *new_ptrs) + bytes(body)
    new_audo_chunk = b"AUDO" + struct.pack("<I", len(new_audo_payload)) + new_audo_payload

    out_bytes = bytearray(prefix_bytes)
    out_bytes.extend(new_audo_chunk)
    # Update FORM size (total_bytes - 8)
    struct.pack_into("<I", out_bytes, 4, len(out_bytes) - 8)
    archive_path.write_bytes(bytes(out_bytes))
    return len(replacements)


def patch_data_win_txtr_and_audo(
    data_win_path: Path,
    txtr_full_replacements: dict[int, Path],
    txtr_overlays: dict[int, list[dict[str, object]]],
    audo_replacements: dict[int, bytes],
) -> tuple[int, int]:
    """Patch TXTR textures (2zoq->PNG overlays/replacements or DDS) and trailing AUDO in data.win.

    Because TXTR and AUDO are the final two chunks of data.win, no preceding chunk pointers
    (SCPT/OBJT/SPRT/STRG/SHDR/ROOM) are shifted.
    """
    if not txtr_full_replacements and not txtr_overlays and not audo_replacements:
        return 0, 0

    with data_win_path.open("rb") as fp:
        _, chunks = _read_chunks(fp)
        names = [c[0] for c in chunks]
        if len(chunks) < 2 or names[-2:] != ["TXTR", "AUDO"]:
            raise ValueError(f"Expected data.win to end with TXTR, AUDO (got {names[-3:]})")

        txtr_payload_off, txtr_size = chunks[-2][1], chunks[-2][2]
        audo_payload_off, audo_size = chunks[-1][1], chunks[-1][2]

        fp.seek(0)
        prefix_bytes = fp.read(txtr_payload_off - 8)

        # Read TXTR entry structs and original blobs
        fp.seek(txtr_payload_off)
        tcnt = struct.unpack("<I", fp.read(4))[0]
        tptrs = list(struct.unpack(f"<{tcnt}I", fp.read(4 * tcnt)))

        txtr_headers: list[list[int]] = []
        for tp in tptrs:
            fp.seek(tp)
            txtr_headers.append(list(struct.unpack("<7I", fp.read(28))))

        txtr_end = txtr_payload_off + txtr_size
        orig_blobs: list[bytes] = []
        for idx, hdr in enumerate(txtr_headers):
            start = hdr[6]
            end = txtr_headers[idx + 1][6] if idx + 1 < tcnt else txtr_end
            fp.seek(start)
            orig_blobs.append(fp.read(max(0, end - start)))

        # Read AUDO entries too so we can relocate AUDO cleanly after TXTR
        fp.seek(audo_payload_off)
        acnt = struct.unpack("<I", fp.read(4))[0]
        aptrs = list(struct.unpack(f"<{acnt}I", fp.read(4 * acnt)))
        audo_entries: list[bytes] = []
        for idx, ptr in enumerate(aptrs):
            if idx in audo_replacements:
                audo_entries.append(audo_replacements[idx])
            elif ptr == 0:
                audo_entries.append(b"")
            else:
                fp.seek(ptr)
                ln = struct.unpack("<I", fp.read(4))[0]
                audo_entries.append(fp.read(ln))

    # Apply texture edits
    patched_txtr_count = 0
    new_blobs = list(orig_blobs)
    for idx in range(tcnt):
        if idx not in txtr_full_replacements and idx not in txtr_overlays:
            continue
        blob = orig_blobs[idx]
        if idx in txtr_full_replacements:
            rep_path = txtr_full_replacements[idx]
            if rep_path.suffix.lower() == ".dds":
                raw_dds = rep_path.read_bytes()
                new_blobs[idx] = raw_dds
                patched_txtr_count += 1
                continue
            w, h, rgba = read_png_rgba(rep_path)
            txtr_headers[idx][3] = w
            txtr_headers[idx][4] = h
        else:
            if not blob.startswith(b"2zoq"):
                raise ValueError(f"TXTR[{idx}] is not 2zoq (cannot apply PNG overlay to DDS)")
            dec = bz2.BZ2Decompressor()
            raw_fioq = dec.decompress(blob[12:])
            w, h, rgba = decode_gm_fioq_rgba(raw_fioq)

        for ov in txtr_overlays.get(idx, []):
            ow, oh, orgba = read_png_rgba(Path(str(ov["image"])))
            rgba = composite_rgba(
                w,
                h,
                rgba,
                ow,
                oh,
                orgba,
                int(ov.get("x", 0)),
                int(ov.get("y", 0)),
                str(ov.get("mode", "replace")),
            )

        new_blobs[idx] = encode_rgba_to_2zoq(w, h, rgba)
        patched_txtr_count += 1

    # Rebuild TXTR chunk preserving original header area up to first blob
    first_blob_off = txtr_headers[0][6]
    txtr_header_len = first_blob_off - txtr_payload_off
    # Align cur_off at first_blob_off
    cur_off = txtr_payload_off + txtr_header_len
    blob_data = bytearray()
    for idx, blob in enumerate(new_blobs):
        pad = (-cur_off) % 128
        if pad:
            blob_data.extend(b"\x00" * pad)
            cur_off += pad
        txtr_headers[idx][6] = cur_off
        blob_data.extend(blob)
        cur_off += len(blob)

    # Construct TXTR header table buffer
    # Original TXTR chunk payload from txtr_payload_off to first_blob_off holds pointer list + structs
    with data_win_path.open("rb") as fp:
        fp.seek(txtr_payload_off)
        txtr_meta_buf = bytearray(fp.read(txtr_header_len))
    for idx, tp in enumerate(tptrs):
        rel = tp - txtr_payload_off
        struct.pack_into("<7I", txtr_meta_buf, rel, *txtr_headers[idx])

    new_txtr_payload = bytes(txtr_meta_buf) + bytes(blob_data)
    new_txtr_chunk = b"TXTR" + struct.pack("<I", len(new_txtr_payload)) + new_txtr_payload

    # Rebuild AUDO chunk right after TXTR
    new_audo_payload_off = (txtr_payload_off - 8) + len(new_txtr_chunk) + 8
    audo_hdr_size = 4 + 4 * acnt
    acur = new_audo_payload_off + audo_hdr_size
    apad0 = (-acur) % 4
    acur += apad0
    new_aptrs: list[int] = []
    abody = bytearray(b"\x00" * apad0)
    for idx, blob in enumerate(audo_entries):
        if aptrs[idx] == 0 and idx not in audo_replacements:
            new_aptrs.append(0)
            continue
        new_aptrs.append(acur)
        abody.extend(struct.pack("<I", len(blob)))
        abody.extend(blob)
        acur += 4 + len(blob)
        if idx + 1 < len(audo_entries):
            pad = (-acur) % 4
            if pad:
                abody.extend(b"\x00" * pad)
                acur += pad

    new_audo_payload = struct.pack("<I", acnt) + struct.pack(f"<{acnt}I", *new_aptrs) + bytes(abody)
    new_audo_chunk = b"AUDO" + struct.pack("<I", len(new_audo_payload)) + new_audo_payload

    out = bytearray(prefix_bytes)
    out.extend(new_txtr_chunk)
    out.extend(new_audo_chunk)
    struct.pack_into("<I", out, 4, len(out) - 8)
    data_win_path.write_bytes(bytes(out))
    return patched_txtr_count, len(audo_replacements)
