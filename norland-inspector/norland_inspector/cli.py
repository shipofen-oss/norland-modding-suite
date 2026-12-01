"""Command-line interface for Norland Inspector & Unpacker."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .exe_scanner import scan_yyc_symbols
from .gm_iff import GameMakerArchive, sanitize_filename
from .modding_audit import audit_modding_surface


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def run_inspection(
    game_dir: Path,
    out_dir: Path,
    *,
    extract_textures: bool,
    extract_audio: bool,
    extract_shaders: bool,
    extract_strings: bool,
    scan_exe: bool,
    audit_modding: bool,
) -> dict[str, object]:
    data_win = game_dir / "data.win"
    if not data_win.is_file():
        raise FileNotFoundError(f"data.win not found in {game_dir}")

    out_dir.mkdir(parents=True, exist_ok=True)
    summary: dict[str, object] = {"game_dir": str(game_dir), "output_dir": str(out_dir)}

    with GameMakerArchive(data_win) as gm:
        gen8 = gm.parse_gen8()
        scripts = gm.parse_scripts()
        objects = gm.parse_objects()
        rooms = gm.parse_rooms()
        sprites = gm.parse_sprites()
        extensions = gm.parse_extensions()
        audio_groups = gm.parse_audio_groups()
        sounds = gm.parse_sounds()

        meta_dir = out_dir / "metadata"
        _write_json(meta_dir / "gen8.json", gen8)
        _write_json(meta_dir / "scripts.json", scripts)
        _write_json(meta_dir / "objects.json", objects)
        _write_json(meta_dir / "rooms.json", rooms)
        _write_json(meta_dir / "sprites.json", sprites)
        _write_json(meta_dir / "extensions.json", extensions)
        _write_json(meta_dir / "audio_groups.json", audio_groups)
        _write_json(meta_dir / "sounds.json", sounds)

        summary["data_win"] = {
            "game_name": gen8.get("game_name"),
            "is_yyc": gen8.get("is_yyc"),
            "bytecode_version": gen8.get("bytecode_version"),
            "scripts_count": len(scripts),
            "objects_count": len(objects),
            "rooms_count": len(rooms),
            "sprites_count": len(sprites),
            "extensions": [e["name"] for e in extensions],
            "audio_groups": audio_groups,
            "sounds_count": len(sounds),
        }

        if extract_shaders:
            shaders = gm.parse_shaders()
            sh_dir = out_dir / "shaders"
            sh_dir.mkdir(parents=True, exist_ok=True)
            for sh in shaders:
                safe = sanitize_filename(str(sh["name"]), f"shader_{sh['index']}")
                if sh["vertex_glsl"]:
                    (sh_dir / f"{safe}.vert.glsl").write_text(str(sh["vertex_glsl"]), encoding="utf-8")
                if sh["fragment_glsl"]:
                    (sh_dir / f"{safe}.frag.glsl").write_text(str(sh["fragment_glsl"]), encoding="utf-8")
            _write_json(meta_dir / "shaders.json", [
                {"index": s["index"], "name": s["name"], "type": s["type"]} for s in shaders
            ])
            summary["shaders_extracted"] = len(shaders)

        if extract_strings:
            strings = gm.parse_strings()
            str_path = meta_dir / "strings.txt"
            str_path.write_text("\n".join(s.replace("\r", "\\r").replace("\n", "\\n") for s in strings), encoding="utf-8")
            summary["strings_extracted"] = len(strings)

        if extract_textures:
            tex_manifest = gm.extract_textures(out_dir / "textures")
            _write_json(meta_dir / "textures_manifest.json", tex_manifest)
            summary["textures_extracted"] = len(tex_manifest)

        if extract_audio:
            # Map (group_id, audio_id) -> SOND file name
            grp_maps: dict[int, dict[int, str]] = {}
            for s in sounds:
                gid = int(s["group_id"])
                aid = int(s["audio_id"])
                grp_maps.setdefault(gid, {})[aid] = str(s["file"] or s["name"])

            audio_summary: dict[str, int] = {}
            default_aud = gm.extract_audio(out_dir / "audio" / "audiogroup_default", grp_maps.get(0))
            audio_summary["audiogroup_default"] = len(default_aud)

            for gid, gname in enumerate(audio_groups):
                if gid == 0:
                    continue
                dat_path = game_dir / f"{gname}.dat"
                if dat_path.is_file():
                    with GameMakerArchive(dat_path) as ag:
                        items = ag.extract_audio(out_dir / "audio" / gname, grp_maps.get(gid))
                        audio_summary[gname] = len(items)
            summary["audio_extracted"] = audio_summary

    exe_path = game_dir / "Norland.exe"
    if scan_exe and exe_path.is_file():
        exe_report = scan_yyc_symbols(exe_path)
        exe_dir = out_dir / "exe_analysis"
        _write_json(exe_dir / "pe_and_summary.json", {
            "pe_info": exe_report["pe_info"],
            "unique_gml_script_symbols": exe_report["unique_gml_script_symbols"],
            "unique_gml_object_symbols": exe_report["unique_gml_object_symbols"],
            "standalone_scripts_count": exe_report["standalone_scripts_count"],
            "owners_count": exe_report["owners_count"],
            "top_owners": exe_report["top_owners"],
            "dll_references": exe_report["dll_references"],
        })
        _write_json(exe_dir / "gml_scripts_by_owner.json", exe_report["grouped_by_owner"])
        (exe_dir / "gml_scripts.txt").write_text("\n".join(exe_report["gml_scripts"]), encoding="utf-8")
        (exe_dir / "gml_objects.txt").write_text("\n".join(exe_report["gml_objects"]), encoding="utf-8")
        summary["exe_analysis"] = {
            "architecture": exe_report["pe_info"]["architecture"],
            "unique_gml_script_symbols": exe_report["unique_gml_script_symbols"],
            "unique_gml_object_symbols": exe_report["unique_gml_object_symbols"],
            "owners_count": exe_report["owners_count"],
        }

    if audit_modding:
        mod_surface = audit_modding_surface(game_dir)
        _write_json(out_dir / "modding_surface.json", mod_surface)
        summary["modding_audit_written"] = True

    _write_json(out_dir / "summary.json", summary)
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="norland-inspector",
        description="Unpack Norland GameMaker data.win/ag_*.dat assets, YYC symbols, and modding surface.",
    )
    parser.add_argument("game_dir", type=Path, help="Path to Norland directory (containing data.win)")
    parser.add_argument("-o", "--out", type=Path, default=Path("extracted"), help="Output directory")
    parser.add_argument("--all", action="store_true", help="Extract everything (metadata, shaders, strings, textures, audio, exe, modding)")
    parser.add_argument("--textures", action="store_true", help="Decode TXTR pages (2zoq->PNG, DDS->DDS)")
    parser.add_argument("--audio", action="store_true", help="Extract AUDO sounds from data.win and ag_*.dat")
    parser.add_argument("--shaders", action="store_true", help="Extract GLSL shaders from SHDR")
    parser.add_argument("--strings", action="store_true", help="Dump STRG strings table")
    parser.add_argument("--exe", action="store_true", help="Scan Norland.exe for PE info and YYC gml_Script_ symbols")
    parser.add_argument("--modding-audit", action="store_true", help="Catalog external JSON/CSV/asset folders")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    # If no specific extraction flag was provided, default to fast inspection (metadata + shaders + strings + exe + audit)
    any_explicit = any([args.all, args.textures, args.audio, args.shaders, args.strings, args.exe, args.modding_audit])
    extract_shaders = args.all or args.shaders or not any_explicit
    extract_strings = args.all or args.strings or not any_explicit
    scan_exe = args.all or args.exe or not any_explicit
    audit_modding = args.all or args.modding_audit or not any_explicit
    extract_textures = args.all or args.textures
    extract_audio = args.all or args.audio

    summary = run_inspection(
        args.game_dir.resolve(),
        args.out.resolve(),
        extract_textures=extract_textures,
        extract_audio=extract_audio,
        extract_shaders=extract_shaders,
        extract_strings=extract_strings,
        scan_exe=scan_exe,
        audit_modding=audit_modding,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0
