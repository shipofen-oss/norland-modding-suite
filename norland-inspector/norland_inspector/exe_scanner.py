"""PE metadata and YYC symbol-string scanner for Norland.exe."""

from __future__ import annotations

import re
import struct
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

_GML_SCRIPT_RE = re.compile(rb"gml_Script_([A-Za-z0-9_@$.]{2,200})")
_GML_OBJECT_RE = re.compile(rb"gml_Object_([A-Za-z0-9_@$.]{2,200})")
_DLL_IMPORT_RE = re.compile(rb"[A-Za-z0-9_.-]{2,64}\.dll", re.IGNORECASE)


def parse_pe_summary(exe_path: Path) -> dict[str, object]:
    """Read basic PE/COFF header information and section list from a Windows executable."""
    with exe_path.open("rb") as fp:
        dos = fp.read(64)
        if len(dos) < 64 or dos[:2] != b"MZ":
            raise ValueError(f"{exe_path} is not a valid MZ executable")
        pe_offset = struct.unpack("<I", dos[0x3C:0x40])[0]
        fp.seek(pe_offset)
        pe_sig = fp.read(4)
        if pe_sig != b"PE\x00\x00":
            raise ValueError(f"{exe_path} missing PE signature")
        machine, num_sections, timestamp, _sym_ptr, _num_syms, opt_size, characteristics = (
            struct.unpack("<HHIIIHH", fp.read(20))
        )
        fp.seek(opt_size, 1)
        sections: list[dict[str, object]] = []
        for _ in range(num_sections):
            sec_raw = fp.read(40)
            if len(sec_raw) < 40:
                break
            name = sec_raw[:8].rstrip(b"\x00").decode("ascii", "replace")
            virt_size, virt_addr, raw_size, raw_ptr = struct.unpack("<4I", sec_raw[8:24])
            sections.append({
                "name": name,
                "virtual_address": hex(virt_addr),
                "virtual_size": virt_size,
                "raw_size": raw_size,
                "raw_offset": hex(raw_ptr),
            })

    arch = {0x8664: "x86-64", 0x014C: "x86", 0xAA64: "ARM64"}.get(machine, hex(machine))
    compiled_utc = datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()
    return {
        "file": exe_path.name,
        "size_bytes": exe_path.stat().st_size,
        "architecture": arch,
        "compiled_timestamp_utc": compiled_utc,
        "characteristics": hex(characteristics),
        "sections": sections,
    }


def scan_yyc_symbols(exe_path: Path) -> dict[str, object]:
    """Extract embedded gml_Script_ / gml_Object_ symbol names from a YYC executable."""
    data = exe_path.read_bytes()

    script_names = sorted({m.decode("utf-8", "replace") for m in _GML_SCRIPT_RE.findall(data)})
    object_names = sorted({m.decode("utf-8", "replace") for m in _GML_OBJECT_RE.findall(data)})
    dll_refs = sorted({m.decode("ascii", "replace") for m in _DLL_IMPORT_RE.findall(data)})

    # Group script symbols by owning constructor/struct (e.g., ...@GlobalMapManager)
    by_owner: dict[str, list[str]] = defaultdict(list)
    standalone: list[str] = []
    for sym in script_names:
        if "@" in sym:
            owner = sym.rsplit("@", 1)[-1]
            by_owner[owner].append(sym)
        else:
            standalone.append(sym)

    owner_summary = {
        owner: len(items)
        for owner, items in sorted(by_owner.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    }

    return {
        "pe_info": parse_pe_summary(exe_path),
        "unique_gml_script_symbols": len(script_names),
        "unique_gml_object_symbols": len(object_names),
        "standalone_scripts_count": len(standalone),
        "owners_count": len(by_owner),
        "top_owners": dict(list(owner_summary.items())[:100]),
        "dll_references": dll_refs,
        "gml_scripts": script_names,
        "gml_objects": object_names,
        "grouped_by_owner": dict(sorted(by_owner.items())),
    }
