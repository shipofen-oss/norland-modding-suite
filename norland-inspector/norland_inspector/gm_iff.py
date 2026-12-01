"""Parser and unpacker for GameMaker IFF FORM files (data.win and ag_*.dat)."""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from .qoi_gm import bz2_stream_decompress, decode_gm_fioq, rgba_to_png

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_.\-@]+")


def sanitize_filename(name: str, fallback: str = "unnamed") -> str:
    cleaned = _SAFE_NAME_RE.sub("_", name).strip("._")
    return cleaned[:120] if cleaned else fallback


@dataclass(frozen=True)
class ChunkInfo:
    name: str
    offset: int  # offset of chunk payload (after 8-byte header)
    size: int


class GameMakerArchive:
    """Reader for GameMaker IFF FORM containers (data.win / audio groups)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fp: BinaryIO = path.open("rb")
        magic, total_size = struct.unpack("<4sI", self._fp.read(8))
        if magic != b"FORM":
            self._fp.close()
            raise ValueError(f"{path} is not a GameMaker FORM file (got {magic!r})")
        self.total_size = total_size
        self.file_size = path.stat().st_size
        self.chunks: dict[str, ChunkInfo] = {}
        self._scan_chunks()

    def close(self) -> None:
        self._fp.close()

    def __enter__(self) -> "GameMakerArchive":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _scan_chunks(self) -> None:
        pos = 8
        while pos + 8 <= self.file_size:
            self._fp.seek(pos)
            name_raw, size = struct.unpack("<4sI", self._fp.read(8))
            name = name_raw.decode("ascii", "replace")
            payload_off = pos + 8
            self.chunks[name] = ChunkInfo(name=name, offset=payload_off, size=size)
            pos = payload_off + size

    def read_gm_string(self, ptr: int) -> str:
        """Read a GameMaker string pointer (points to UTF-8 data; uint32 length is at ptr-4)."""
        if ptr <= 4 or ptr >= self.file_size:
            return ""
        self._fp.seek(ptr - 4)
        raw_len = self._fp.read(4)
        if len(raw_len) < 4:
            return ""
        length = struct.unpack("<I", raw_len)[0]
        if length > 16_000_000 or ptr + length > self.file_size:
            return ""
        return self._fp.read(length).decode("utf-8", "replace")

    def _read_pointer_list(self, chunk_name: str) -> list[int]:
        chunk = self.chunks.get(chunk_name)
        if not chunk:
            return []
        self._fp.seek(chunk.offset)
        count = struct.unpack("<I", self._fp.read(4))[0]
        if count == 0:
            return []
        return list(struct.unpack(f"<{count}I", self._fp.read(4 * count)))

    def parse_gen8(self) -> dict[str, object]:
        chunk = self.chunks.get("GEN8")
        if not chunk:
            return {}
        self._fp.seek(chunk.offset)
        debug_disabled, bytecode_ver, _pad = struct.unpack("<BBH", self._fp.read(4))
        filename_ptr, config_ptr, last_obj, last_tile, game_id = struct.unpack("<5I", self._fp.read(20))
        self._fp.seek(16, 1)  # DirectPlay GUID
        name_ptr, major, minor, release, build = struct.unpack("<5I", self._fp.read(20))
        return {
            "game_name": self.read_gm_string(name_ptr),
            "filename": self.read_gm_string(filename_ptr),
            "config": self.read_gm_string(config_ptr),
            "bytecode_version": bytecode_ver,
            "debug_disabled": bool(debug_disabled),
            "is_yyc": "CODE" not in self.chunks,
            "game_id": game_id,
            "engine_version_field": f"{major}.{minor}.{release}.{build}",
            "last_object_id": last_obj,
            "last_tile_id": last_tile,
            "chunks": {k: v.size for k, v in self.chunks.items()},
        }

    def parse_scripts(self) -> list[dict[str, object]]:
        items: list[dict[str, object]] = []
        for idx, ptr in enumerate(self._read_pointer_list("SCPT")):
            if ptr == 0:
                continue
            self._fp.seek(ptr)
            name_ptr, code_id = struct.unpack("<II", self._fp.read(8))
            items.append({
                "index": idx,
                "name": self.read_gm_string(name_ptr),
                "code_id": code_id,
                "is_constructor_or_struct": bool(code_id & 0x80000000),
            })
        return items

    def parse_objects(self) -> list[dict[str, object]]:
        items: list[dict[str, object]] = []
        for idx, ptr in enumerate(self._read_pointer_list("OBJT")):
            if ptr == 0:
                continue
            self._fp.seek(ptr)
            name_ptr, sprite_idx, visible, managed, solid, depth, persistent, parent_id, mask_id = (
                struct.unpack("<IiIIIiIii", self._fp.read(36))
            )
            items.append({
                "index": idx,
                "name": self.read_gm_string(name_ptr),
                "sprite_index": sprite_idx,
                "visible": bool(visible),
                "solid": bool(solid),
                "depth": depth,
                "persistent": bool(persistent),
                "parent_id": parent_id,
                "mask_id": mask_id,
            })
        return items

    def parse_rooms(self) -> list[dict[str, object]]:
        items: list[dict[str, object]] = []
        for idx, ptr in enumerate(self._read_pointer_list("ROOM")):
            if ptr == 0:
                continue
            self._fp.seek(ptr)
            name_ptr, caption_ptr, width, height = struct.unpack("<IIII", self._fp.read(16))
            items.append({
                "index": idx,
                "name": self.read_gm_string(name_ptr),
                "caption": self.read_gm_string(caption_ptr),
                "width": width,
                "height": height,
            })
        return items

    def parse_sprites(self) -> list[dict[str, object]]:
        items: list[dict[str, object]] = []
        for idx, ptr in enumerate(self._read_pointer_list("SPRT")):
            if ptr == 0:
                continue
            self._fp.seek(ptr)
            name_ptr, width, height = struct.unpack("<III", self._fp.read(12))
            items.append({
                "index": idx,
                "name": self.read_gm_string(name_ptr),
                "width": width,
                "height": height,
            })
        return items

    def parse_extensions(self) -> list[dict[str, object]]:
        items: list[dict[str, object]] = []
        for idx, ptr in enumerate(self._read_pointer_list("EXTN")):
            if ptr == 0:
                continue
            self._fp.seek(ptr)
            folder_ptr, name_ptr, ver_ptr, class_ptr = struct.unpack("<4I", self._fp.read(16))
            items.append({
                "index": idx,
                "name": self.read_gm_string(name_ptr),
                "version": self.read_gm_string(ver_ptr),
                "folder": self.read_gm_string(folder_ptr),
                "class_name": self.read_gm_string(class_ptr),
            })
        return items

    def parse_audio_groups(self) -> list[str]:
        groups: list[str] = []
        for ptr in self._read_pointer_list("AGRP"):
            if ptr == 0:
                groups.append("")
                continue
            self._fp.seek(ptr)
            name_ptr = struct.unpack("<I", self._fp.read(4))[0]
            groups.append(self.read_gm_string(name_ptr))
        return groups

    def parse_sounds(self) -> list[dict[str, object]]:
        items: list[dict[str, object]] = []
        for idx, ptr in enumerate(self._read_pointer_list("SOND")):
            if ptr == 0:
                continue
            self._fp.seek(ptr)
            name_ptr, flags, type_ptr, file_ptr, effects, vol, pitch, grp_id, aud_id = struct.unpack(
                "<IIIIIffII", self._fp.read(36)
            )
            items.append({
                "index": idx,
                "name": self.read_gm_string(name_ptr),
                "file": self.read_gm_string(file_ptr),
                "type": self.read_gm_string(type_ptr),
                "flags": flags,
                "volume": round(vol, 4),
                "pitch": round(pitch, 4),
                "group_id": grp_id,
                "audio_id": aud_id,
            })
        return items

    def parse_shaders(self) -> list[dict[str, object]]:
        items: list[dict[str, object]] = []
        for idx, ptr in enumerate(self._read_pointer_list("SHDR")):
            if ptr == 0:
                continue
            self._fp.seek(ptr)
            name_ptr, stype, vs_glsl_ptr, fs_glsl_ptr, vs_hlsl_ptr, fs_hlsl_ptr = struct.unpack(
                "<6I", self._fp.read(24)
            )
            items.append({
                "index": idx,
                "name": self.read_gm_string(name_ptr),
                "type": hex(stype),
                "vertex_glsl": self.read_gm_string(vs_glsl_ptr),
                "fragment_glsl": self.read_gm_string(fs_glsl_ptr),
                "vertex_hlsl": self.read_gm_string(vs_hlsl_ptr),
                "fragment_hlsl": self.read_gm_string(fs_hlsl_ptr),
            })
        return items

    def parse_strings(self) -> list[str]:
        strings: list[str] = []
        for ptr in self._read_pointer_list("STRG"):
            if ptr == 0 or ptr + 4 > self.file_size:
                continue
            self._fp.seek(ptr)
            length = struct.unpack("<I", self._fp.read(4))[0]
            if length > 16_000_000 or ptr + 4 + length > self.file_size:
                continue
            strings.append(self._fp.read(length).decode("utf-8", "replace"))
        return strings

    def extract_textures(self, out_dir: Path) -> list[dict[str, object]]:
        chunk = self.chunks.get("TXTR")
        if not chunk:
            return []
        out_dir.mkdir(parents=True, exist_ok=True)
        ptrs = self._read_pointer_list("TXTR")
        entries: list[tuple[int, int, int, int]] = []
        for idx, ptr in enumerate(ptrs):
            if ptr == 0:
                continue
            self._fp.seek(ptr)
            scaled, gen_mips, tex_group, width, height, _unk, blob_off = struct.unpack(
                "<7I", self._fp.read(28)
            )
            entries.append((idx, blob_off, width, height))

        txtr_end = chunk.offset + chunk.size
        manifest: list[dict[str, object]] = []

        for i, (idx, blob_off, hdr_w, hdr_h) in enumerate(entries):
            next_off = entries[i + 1][1] if i + 1 < len(entries) else txtr_end
            blob_size = max(0, next_off - blob_off)
            self._fp.seek(blob_off)
            magic = self._fp.read(4)
            self._fp.seek(blob_off)

            if magic == b"2zoq":
                _, w, h, uncomp_len = struct.unpack("<4sHHI", self._fp.read(12))
                raw_fioq = bz2_stream_decompress(self._fp)
                dec_w, dec_h, rgba = decode_gm_fioq(raw_fioq)
                png_bytes = rgba_to_png(dec_w, dec_h, rgba)
                out_file = out_dir / f"tex_{idx:03d}_{dec_w}x{dec_h}.png"
                out_file.write_bytes(png_bytes)
                manifest.append({
                    "index": idx,
                    "source_format": "2zoq",
                    "output_file": out_file.name,
                    "width": dec_w,
                    "height": dec_h,
                    "fioq_size": len(raw_fioq),
                })
            elif magic == b"DDS ":
                data = self._fp.read(blob_size)
                out_file = out_dir / f"tex_{idx:03d}.dds"
                out_file.write_bytes(data)
                manifest.append({
                    "index": idx,
                    "source_format": "DDS",
                    "output_file": out_file.name,
                    "bytes": len(data),
                    "header_size": f"{hdr_w}x{hdr_h}",
                })
            elif magic == b"\x89PNG":
                data = self._fp.read(blob_size)
                out_file = out_dir / f"tex_{idx:03d}.png"
                out_file.write_bytes(data)
                manifest.append({
                    "index": idx,
                    "source_format": "PNG",
                    "output_file": out_file.name,
                    "bytes": len(data),
                })
            else:
                data = self._fp.read(blob_size)
                out_file = out_dir / f"tex_{idx:03d}.bin"
                out_file.write_bytes(data)
                manifest.append({
                    "index": idx,
                    "source_format": magic.hex(),
                    "output_file": out_file.name,
                    "bytes": len(data),
                })

        return manifest

    def extract_audio(self, out_dir: Path, name_map: dict[int, str] | None = None) -> list[dict[str, object]]:
        ptrs = self._read_pointer_list("AUDO")
        if not ptrs:
            return []
        out_dir.mkdir(parents=True, exist_ok=True)
        manifest: list[dict[str, object]] = []
        for idx, ptr in enumerate(ptrs):
            if ptr == 0:
                continue
            self._fp.seek(ptr)
            length = struct.unpack("<I", self._fp.read(4))[0]
            data = self._fp.read(length)
            ext = ".bin"
            if data.startswith(b"RIFF"):
                ext = ".wav"
            elif data.startswith(b"OggS"):
                ext = ".ogg"
            base = sanitize_filename(name_map[idx], f"audio_{idx:04d}") if name_map and idx in name_map else f"audio_{idx:04d}"
            # Avoid double extension if SOND file name already includes .ogg/.wav
            stem = base.rsplit(".", 1)[0] if "." in base else base
            out_file = out_dir / f"{idx:04d}_{stem}{ext}"
            out_file.write_bytes(data)
            manifest.append({
                "audio_id": idx,
                "output_file": out_file.name,
                "bytes": length,
                "format": ext.lstrip("."),
            })
        return manifest
