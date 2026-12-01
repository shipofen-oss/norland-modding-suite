"""CLI for Norland Mod Loader."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from .loader import ModLoader
from .manifest import resolve_load_order


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="norland-modloader",
        description="Mod Loader for Norland (JSON/CSV/Files/TXTR/AUDO/Python script hooks).",
    )
    parser.add_argument("--game-dir", type=Path, default=Path("."), help="Path to Norland folder (with data.win)")
    parser.add_argument("--mods-dir", type=Path, default=None, help="Optional custom mods folder (default: <game-dir>/mods)")

    sub = parser.add_subparsers(dest="command")

    sub.add_parser("list", help="List discovered mods and current enabled profile")

    p_val = sub.add_parser("validate", help="Validate dependencies and print resolved load order")
    p_val.add_argument("--mods", nargs="*", default=None, help="Mod IDs to validate (default: enabled config)")

    p_app = sub.add_parser("apply", help="Apply enabled mods (cleanly restores vanilla first)")
    p_app.add_argument("--mods", nargs="*", default=None, help="Explicit ordered list of mod IDs to enable and apply")

    sub.add_parser("restore", help="Restore game directory to pure vanilla state")

    p_new = sub.add_parser("new-mod", help="Create a starter mod template")
    p_new.add_argument("mod_id", help="Lowercase mod ID (e.g. my_cool_mod)")
    p_new.add_argument("--name", default=None, help="Human-readable mod name")
    p_new.add_argument("--author", default="Modder", help="Author name")
    p_new.add_argument("--script", action="store_true", help="Include Python generator script template")

    p_pack = sub.add_parser("pack", help="Package a mod into a distributable .zip")
    p_pack.add_argument("mod_id", help="Mod ID to package")
    p_pack.add_argument("-o", "--out", type=Path, required=True, help="Output .zip path")

    sub.add_parser("build-native", help="Compile native C++ version.dll proxy & SDK via Visual Studio 2022")
    sub.add_parser("install-proxy", help="Install compiled version.dll proxy into Norland folder")
    sub.add_parser("uninstall-proxy", help="Remove version.dll proxy and mods_vfs/mods_native")

    sub.add_parser("launch", help="Launch Norland.exe")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        return 0

    loader = ModLoader(args.game_dir, args.mods_dir)

    if args.command == "list":
        mods = loader.list_mods()
        enabled = set(loader.load_config().get("enabled", []))
        out = [
            {
                "id": m.mod_id,
                "name": m.name,
                "version": m.version,
                "author": m.author,
                "enabled": m.mod_id in enabled,
                "requires": m.requires,
                "conflicts": m.conflicts,
                "entry_script": m.entry_script,
            }
            for m in mods.values()
        ]
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0

    if args.command == "validate":
        mods = loader.list_mods()
        ids = args.mods if args.mods is not None else loader.load_config().get("enabled", [])
        ordered = resolve_load_order(mods, list(ids))
        print(json.dumps([m.mod_id for m in ordered], indent=2, ensure_ascii=False))
        return 0

    if args.command == "apply":
        res = loader.apply_mods(args.mods)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "restore":
        res = loader.restore_vanilla()
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "new-mod":
        p = loader.create_mod_template(
            args.mod_id,
            args.name or args.mod_id,
            author=args.author,
            with_script=args.script,
        )
        print(f"Created mod template at: {p}")
        return 0

    if args.command == "pack":
        out = loader.pack_mod_zip(args.mod_id, args.out)
        print(f"Packed mod to: {out}")
        return 0

    if args.command == "build-native":
        dll = loader.build_native_proxy()
        print(f"Built native proxy: {dll}")
        return 0

    if args.command == "install-proxy":
        dll = loader.install_native_proxy()
        print(f"Installed native proxy: {dll}")
        return 0

    if args.command == "uninstall-proxy":
        loader.uninstall_native_proxy()
        return 0

    if args.command == "launch":
        exe = loader.game_dir / "Norland.exe"
        subprocess.Popen([str(exe)], cwd=str(loader.game_dir))
        print(f"Launched {exe}")
        return 0

    return 1
