"""Core ModLoader engine: backup/restore, mod application, scaffolding, and packaging."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Any, Callable

from .binary_patcher import (
    build_sound_name_lookup,
    patch_audo_archive,
    patch_data_win_txtr_and_audo,
)
from .csv_patcher import apply_csv_patch, write_csv_rows
from .json_patcher import apply_json_patch_spec, dump_json, load_relaxed_json
from .manifest import ModManifest, discover_mods, resolve_load_order
from .mod_api import ModScriptAPI

_TXTR_FILE_RE = re.compile(r"^tex_(\d+)(?:_\d+x\d+)?\.(png|dds)$", re.IGNORECASE)
_AUDO_ID_RE = re.compile(r"^(\d+)_")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class ModLoader:
    """Manages mods, backups, profiles, and deployment into a Norland game directory."""

    def __init__(self, game_dir: Path, mods_dir: Path | None = None) -> None:
        self.game_dir = game_dir.resolve()
        if not (self.game_dir / "data.win").is_file():
            raise FileNotFoundError(f"data.win not found in {self.game_dir}")
        self.mods_dir = (mods_dir or (self.game_dir / "mods")).resolve()
        self.backup_dir = self.game_dir / ".norland_modloader_backup"
        self.state_path = self.backup_dir / "state.json"
        self.config_path = self.mods_dir / "mods_config.json"
        self.repo_root = Path(__file__).resolve().parent.parent
        self.native_dir = self.repo_root / "native"
        self.native_bin_dir = self.native_dir / "bin"

    def build_native_proxy(self, log: Callable[[str], None] = print) -> Path:
        """Compile native C++ version.dll proxy, SDK example, and test host using VS2022."""
        build_bat = self.native_dir / "build.bat"
        if not build_bat.is_file():
            raise FileNotFoundError(f"build.bat not found at {build_bat}")
        res = subprocess.run(["cmd", "/c", str(build_bat)], capture_output=True, text=True)
        if res.stdout:
            for line in res.stdout.strip().splitlines():
                log(line)
        if res.returncode != 0:
            raise RuntimeError(f"Native C++ build failed:\n{res.stderr}\n{res.stdout}")
        dll_path = self.native_bin_dir / "version.dll"
        if not dll_path.is_file():
            raise FileNotFoundError(f"Expected compiled DLL at {dll_path}")
        return dll_path

    def install_native_proxy(self, log: Callable[[str], None] = print) -> Path:
        """Install compiled version.dll proxy and default norland_modloader.ini into game_dir."""
        dll_src = self.native_bin_dir / "version.dll"
        if not dll_src.is_file():
            dll_src = self.build_native_proxy(log=log)
        dll_dst = self.game_dir / "version.dll"
        shutil.copy2(dll_src, dll_dst)
        ini_dst = self.game_dir / "norland_modloader.ini"
        if not ini_dst.is_file():
            ini_dst.write_text(
                "[ModLoader]\n"
                "enable_vfs=1\n"
                "enable_native_plugins=1\n"
                "enable_console=0\n"
                "vfs_dir=mods_vfs\n"
                "plugins_dir=mods_native\n",
                encoding="utf-8",
            )
        (self.game_dir / "mods_vfs").mkdir(exist_ok=True)
        (self.game_dir / "mods_native").mkdir(exist_ok=True)
        log(f"Installed native proxy: {dll_dst}")
        return dll_dst

    def uninstall_native_proxy(self, log: Callable[[str], None] = print) -> None:
        """Remove installed version.dll proxy and native staging folders."""
        for fname in ("version.dll", "norland_modloader.ini", "norland_native_loader.log"):
            p = self.game_dir / fname
            if p.is_file():
                p.unlink()
        for dname in ("mods_vfs", "mods_native"):
            d = self.game_dir / dname
            if d.is_dir():
                shutil.rmtree(d)
        log("Uninstalled native proxy (version.dll) and mods_vfs/mods_native.")

    def load_config(self) -> dict[str, Any]:
        if self.config_path.is_file():
            return json.loads(self.config_path.read_text(encoding="utf-8"))
        return {"enabled": []}

    def save_config(self, config: dict[str, Any]) -> None:
        self.mods_dir.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")

    def list_mods(self) -> dict[str, ModManifest]:
        return discover_mods(self.mods_dir)

    def _load_state(self) -> dict[str, Any]:
        if self.state_path.is_file():
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        return {"applied_mods": [], "backed_up": {}, "created": []}

    def _save_state(self, state: dict[str, Any]) -> None:
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")

    def restore_vanilla(self, log: Callable[[str], None] = print) -> dict[str, int]:
        """Restore all backed-up files and remove files created by mods."""
        state = self._load_state()
        restored = 0
        removed = 0

        for rel_created in state.get("created", []):
            p = self.game_dir / rel_created
            if p.is_file():
                p.unlink()
                removed += 1

        for dname in ("mods_vfs", "mods_native"):
            d = self.game_dir / dname
            if d.is_dir() and not any(d.rglob("*")):
                shutil.rmtree(d)

        for rel_orig, meta in state.get("backed_up", {}).items():
            backup_file = self.backup_dir / "files" / rel_orig
            target = self.game_dir / rel_orig
            if backup_file.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(backup_file, target)
                restored += 1

        if self.backup_dir.is_dir():
            shutil.rmtree(self.backup_dir)

        log(f"Restored {restored} original file(s), removed {removed} mod-created file(s).")
        return {"restored": restored, "removed": removed}

    def apply_mods(
        self,
        enabled_ids: list[str] | None = None,
        log: Callable[[str], None] = print,
    ) -> dict[str, Any]:
        """Restore vanilla cleanly, resolve dependencies, and apply enabled mods in order."""
        mods = self.list_mods()
        if enabled_ids is None:
            enabled_ids = list(self.load_config().get("enabled", []))

        ordered = resolve_load_order(mods, enabled_ids)

        if self.state_path.is_file():
            log("Restoring vanilla state before applying mod list...")
            self.restore_vanilla(log=log)

        if not ordered:
            log("No mods enabled. Game is in vanilla state.")
            return {"applied_mods": [], "files_touched": 0}

        state: dict[str, Any] = {
            "applied_mods": [m.mod_id for m in ordered],
            "backed_up": {},
            "created": [],
        }
        created_set: set[str] = set()

        def ensure_backup(target: Path) -> None:
            rel = target.resolve().relative_to(self.game_dir).as_posix()
            if rel in created_set or rel in state["backed_up"]:
                return
            if target.is_file():
                dst = self.backup_dir / "files" / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, dst)
                state["backed_up"][rel] = {"sha256": _sha256(target)}
            else:
                mark_created(target)

        def mark_created(target: Path) -> None:
            rel = target.resolve().relative_to(self.game_dir).as_posix()
            if rel not in state["backed_up"] and rel not in created_set:
                created_set.add(rel)
                state["created"].append(rel)

        # Queues for binary GameMaker archives & native runtime staging
        txtr_replacements: dict[int, Path] = {}
        txtr_overlays: dict[int, list[dict[str, Any]]] = {}
        audio_queue: dict[str, dict[str | int, Path]] = {}
        needs_native_proxy = False

        def queue_txtr_replace(idx: int, img_path: Path) -> None:
            txtr_replacements[idx] = img_path

        def queue_txtr_overlay(idx: int, spec: dict[str, Any]) -> None:
            txtr_overlays.setdefault(idx, []).append(spec)

        def queue_audio(group_name: str, key: str | int, audio_path: Path) -> None:
            audio_queue.setdefault(group_name, {})[key] = audio_path

        for mod in ordered:
            log(f"Applying mod '{mod.mod_id}' ({mod.name} v{mod.version})...")

            # 0a. Runtime VFS overrides (mods_vfs/)
            vfs_root = mod.path / "vfs"
            if vfs_root.is_dir():
                for src in sorted(vfs_root.rglob("*")):
                    if not src.is_file():
                        continue
                    rel = src.relative_to(vfs_root)
                    dst = (self.game_dir / "mods_vfs" / rel).resolve()
                    if not str(dst).startswith(str((self.game_dir / "mods_vfs").resolve())):
                        raise ValueError(f"Unsafe VFS path in mod {mod.mod_id}: {rel}")
                    if dst.exists():
                        ensure_backup(dst)
                    else:
                        mark_created(dst)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    needs_native_proxy = True

            # 0b. Native C/C++ plugins (mods_native/*.dll)
            native_root = mod.path / "native"
            if native_root.is_dir():
                for dll in sorted(native_root.glob("*.dll")):
                    if not dll.is_file():
                        continue
                    dst = (self.game_dir / "mods_native" / f"{mod.mod_id}__{dll.name}").resolve()
                    if dst.exists():
                        ensure_backup(dst)
                    else:
                        mark_created(dst)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dll, dst)
                    needs_native_proxy = True

            # 1. Direct file overrides / new files
            files_root = mod.path / "files"
            if files_root.is_dir():
                for src in sorted(files_root.rglob("*")):
                    if not src.is_file():
                        continue
                    rel = src.relative_to(files_root)
                    dst = (self.game_dir / rel).resolve()
                    if not str(dst).startswith(str(self.game_dir)):
                        raise ValueError(f"Unsafe path in mod {mod.mod_id}: {rel}")
                    if dst.exists():
                        ensure_backup(dst)
                    else:
                        mark_created(dst)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)

            # 2. JSON patches (direct mirroring paths + optional rules.json globs)
            jp_root = mod.path / "json_patches"
            if jp_root.is_dir():
                rules_file = jp_root / "_rules.json"
                if rules_file.is_file():
                    rules_list = load_relaxed_json(rules_file)
                    for item in rules_list:
                        pattern = str(item["glob"])
                        patch_spec = item["patch"]
                        for target in sorted(self.game_dir.glob(pattern)):
                            if target.is_file():
                                ensure_backup(target)
                                doc = load_relaxed_json(target)
                                dump_json(target, apply_json_patch_spec(doc, patch_spec))

                for patch_file in sorted(jp_root.rglob("*.json")):
                    if patch_file.name == "_rules.json":
                        continue
                    rel = patch_file.relative_to(jp_root)
                    target = (self.game_dir / rel).resolve()
                    if not target.is_file():
                        raise FileNotFoundError(f"[{mod.mod_id}] JSON patch target missing: {rel}")
                    ensure_backup(target)
                    doc = load_relaxed_json(target)
                    spec = load_relaxed_json(patch_file)
                    dump_json(target, apply_json_patch_spec(doc, spec))

            # 3. CSV patches
            cp_root = mod.path / "csv_patches"
            if cp_root.is_dir():
                for patch_file in sorted(cp_root.rglob("*.json")):
                    rel = patch_file.relative_to(cp_root).with_suffix(".csv")
                    target = (self.game_dir / rel).resolve()
                    if not target.is_file():
                        raise FileNotFoundError(f"[{mod.mod_id}] CSV patch target missing: {rel}")
                    ensure_backup(target)
                    spec = load_relaxed_json(patch_file)
                    header, rows = apply_csv_patch(target, spec)
                    write_csv_rows(target, header, rows)

            # 4. Texture replacements & overlays
            tex_root = mod.path / "textures"
            if tex_root.is_dir():
                for img in sorted(tex_root.iterdir()):
                    if not img.is_file():
                        continue
                    m = _TXTR_FILE_RE.match(img.name)
                    if m:
                        queue_txtr_replace(int(m.group(1)), img)
                ov_file = tex_root / "overlays.json"
                if ov_file.is_file():
                    for ov in load_relaxed_json(ov_file):
                        img_path = (tex_root / str(ov["image"])).resolve()
                        queue_txtr_overlay(
                            int(ov["txtr_index"]),
                            {
                                "image": str(img_path),
                                "x": int(ov.get("x", 0)),
                                "y": int(ov.get("y", 0)),
                                "mode": str(ov.get("mode", "replace")),
                            },
                        )

            # 5. Audio replacements (audio/<group_name>/<sound_name_or_id>.ogg|.wav)
            aud_root = mod.path / "audio"
            if aud_root.is_dir():
                for grp_dir in sorted(aud_root.iterdir()):
                    if not grp_dir.is_dir():
                        continue
                    for af in sorted(grp_dir.iterdir()):
                        if af.is_file():
                            m_id = _AUDO_ID_RE.match(af.name)
                            key: str | int = int(m_id.group(1)) if m_id else af.stem
                            queue_audio(grp_dir.name, key, af)

            # 6. Python entry script hook
            if mod.entry_script:
                script_path = (mod.path / mod.entry_script).resolve()
                if not script_path.is_file():
                    raise FileNotFoundError(f"[{mod.mod_id}] Missing entry_script: {mod.entry_script}")
                api = ModScriptAPI(
                    mod_id=mod.mod_id,
                    mod_dir=mod.path,
                    game_dir=self.game_dir,
                    ensure_backup=ensure_backup,
                    mark_created=mark_created,
                    queue_txtr_replace=queue_txtr_replace,
                    queue_txtr_overlay=queue_txtr_overlay,
                    queue_audio=queue_audio,
                    logger=log,
                )
                spec = importlib.util.spec_from_file_location(f"norland_mod_{mod.mod_id}", script_path)
                if spec is None or spec.loader is None:
                    raise RuntimeError(f"Failed to load script {script_path}")
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                if not hasattr(module, "apply"):
                    raise AttributeError(f"[{mod.mod_id}] {mod.entry_script} must define apply(api)")
                module.apply(api)

        # Resolve queued audio replacements to audio_id per group using SOND table
        data_win = self.game_dir / "data.win"
        default_audo_reps: dict[int, bytes] = {}
        group_audo_reps: dict[str, dict[int, bytes]] = {}

        if audio_queue:
            group_names, sond_map = build_sound_name_lookup(data_win)
            # Invert sond_map per group_name: sound_key -> audio_id
            name_to_id: dict[str, dict[str, int]] = {}
            for (gid, aid), keys in sond_map.items():
                gname = group_names[gid] if gid < len(group_names) else f"group_{gid}"
                bucket = name_to_id.setdefault(gname, {})
                for k in keys:
                    bucket[k] = aid

            for gname, items in audio_queue.items():
                resolved: dict[int, bytes] = {}
                gmap = name_to_id.get(gname, {})
                for key, af in items.items():
                    if isinstance(key, int):
                        aid = key
                    elif key in gmap:
                        aid = gmap[key]
                    else:
                        raise KeyError(f"Sound '{key}' not found in audio group '{gname}'")
                    resolved[aid] = af.read_bytes()
                if gname == "audiogroup_default":
                    default_audo_reps.update(resolved)
                else:
                    group_audo_reps[gname] = resolved

        # Flush data.win TXTR + default AUDO patches
        if txtr_replacements or txtr_overlays or default_audo_reps:
            ensure_backup(data_win)
            tx_cnt, au_cnt = patch_data_win_txtr_and_audo(
                data_win,
                txtr_replacements,
                txtr_overlays,
                default_audo_reps,
            )
            log(f"Patched data.win: {tx_cnt} texture page(s), {au_cnt} default sound(s).")

        # Flush ag_*.dat AUDO patches
        for gname, reps in group_audo_reps.items():
            dat_path = self.game_dir / f"{gname}.dat"
            if not dat_path.is_file():
                raise FileNotFoundError(f"Audio group archive not found: {dat_path}")
            ensure_backup(dat_path)
            cnt = patch_audo_archive(dat_path, reps)
            log(f"Patched {dat_path.name}: {cnt} sound(s).")

        # Install native version.dll proxy automatically if any mod uses vfs/ or native/*.dll
        if needs_native_proxy:
            proxy_dll = self.game_dir / "version.dll"
            proxy_ini = self.game_dir / "norland_modloader.ini"
            if not proxy_dll.is_file():
                mark_created(proxy_dll)
            if not proxy_ini.is_file():
                mark_created(proxy_ini)
            self.install_native_proxy(log=log)

        self._save_state(state)
        self.save_config({"enabled": [m.mod_id for m in ordered]})
        log(f"Done! Applied {len(ordered)} mod(s).")
        return {
            "applied_mods": [m.mod_id for m in ordered],
            "backed_up_files": len(state["backed_up"]),
            "created_files": len(state["created"]),
        }

    def create_mod_template(
        self,
        mod_id: str,
        name: str,
        author: str = "Modder",
        description: str = "",
        with_script: bool = False,
    ) -> Path:
        """Create a starter mod directory inside mods_dir."""
        mod_dir = self.mods_dir / mod_id
        mod_dir.mkdir(parents=True, exist_ok=True)
        manifest: dict[str, Any] = {
            "id": mod_id,
            "name": name,
            "version": "1.0.0",
            "author": author,
            "description": description or f"{name} mod for Norland",
            "requires": [],
            "conflicts": [],
            "load_after": [],
        }
        if with_script:
            manifest["entry_script"] = "scripts/mod.py"
            (mod_dir / "scripts").mkdir(exist_ok=True)
            (mod_dir / "scripts" / "mod.py").write_text(
                '"""Advanced Python hook for Norland Mod Loader."""\n\n\n'
                "def apply(api):\n"
                '    api.log("Running custom generator script!")\n',
                encoding="utf-8",
            )
        (mod_dir / "mod.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        (mod_dir / "json_patches").mkdir(exist_ok=True)
        (mod_dir / "csv_patches").mkdir(exist_ok=True)
        (mod_dir / "files").mkdir(exist_ok=True)
        return mod_dir

    def pack_mod_zip(self, mod_id: str, out_zip: Path) -> Path:
        """Package a mod directory into a distributable .zip archive."""
        mods = self.list_mods()
        if mod_id not in mods:
            raise KeyError(f"Mod '{mod_id}' not found")
        mod_dir = mods[mod_id].path
        out_zip.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in sorted(mod_dir.rglob("*")):
                if item.is_file() and "__pycache__" not in item.parts:
                    zf.write(item, arcname=f"{mod_id}/{item.relative_to(mod_dir).as_posix()}")
        return out_zip
