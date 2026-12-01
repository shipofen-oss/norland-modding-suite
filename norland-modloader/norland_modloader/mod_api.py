"""Programmatic ModScriptAPI exposed to advanced Python generator mods."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from .csv_patcher import apply_csv_patch, write_csv_rows
from .json_patcher import (
    apply_json_patch_spec,
    apply_math_ops,
    dump_json,
    load_relaxed_json,
)


class ModScriptAPI:
    """API object passed to a mod's `apply(api)` entry function."""

    def __init__(
        self,
        mod_id: str,
        mod_dir: Path,
        game_dir: Path,
        ensure_backup: Callable[[Path], None],
        mark_created: Callable[[Path], None],
        queue_txtr_replace: Callable[[int, Path], None],
        queue_txtr_overlay: Callable[[int, dict[str, Any]], None],
        queue_audio: Callable[[str, str | int, Path], None],
        logger: Callable[[str], None],
    ) -> None:
        self.mod_id = mod_id
        self.mod_dir = mod_dir
        self.game_dir = game_dir
        self._ensure_backup = ensure_backup
        self._mark_created = mark_created
        self._queue_txtr_replace = queue_txtr_replace
        self._queue_txtr_overlay = queue_txtr_overlay
        self._queue_audio = queue_audio
        self._logger = logger

    def _safe_game_path(self, rel_path: str) -> Path:
        target = (self.game_dir / rel_path).resolve()
        if not str(target).startswith(str(self.game_dir.resolve())):
            raise ValueError(f"Path escapes game directory: {rel_path!r}")
        return target

    def log(self, message: str) -> None:
        self._logger(f"[{self.mod_id}] {message}")

    def glob_files(self, pattern: str) -> list[str]:
        return sorted(
            p.relative_to(self.game_dir).as_posix()
            for p in self.game_dir.glob(pattern)
            if p.is_file()
        )

    def read_json(self, rel_path: str) -> Any:
        return load_relaxed_json(self._safe_game_path(rel_path))

    def write_json(self, rel_path: str, data: Any) -> None:
        target = self._safe_game_path(rel_path)
        if target.exists():
            self._ensure_backup(target)
        else:
            self._mark_created(target)
        dump_json(target, data)

    def patch_json(self, rel_path: str, spec: Any) -> None:
        target = self._safe_game_path(rel_path)
        self._ensure_backup(target)
        doc = load_relaxed_json(target)
        updated = apply_json_patch_spec(doc, spec)
        dump_json(target, updated)

    def math_json(self, pattern: str, rules: list[dict[str, Any]]) -> list[str]:
        matched = self.glob_files(pattern)
        for rel in matched:
            target = self._safe_game_path(rel)
            self._ensure_backup(target)
            doc = load_relaxed_json(target)
            updated = apply_math_ops(doc, rules)
            dump_json(target, updated)
        return matched

    def patch_csv(self, rel_path: str, patch_spec: dict[str, Any]) -> None:
        target = self._safe_game_path(rel_path)
        self._ensure_backup(target)
        header, rows = apply_csv_patch(target, patch_spec)
        write_csv_rows(target, header, rows)

    def copy_file(self, mod_rel_src: str, game_rel_dst: str) -> None:
        src = (self.mod_dir / mod_rel_src).resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Mod source file not found: {src}")
        dst = self._safe_game_path(game_rel_dst)
        if dst.exists():
            self._ensure_backup(dst)
        else:
            self._mark_created(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())

    def delete_file(self, game_rel_path: str) -> None:
        target = self._safe_game_path(game_rel_path)
        if target.is_file():
            self._ensure_backup(target)
            target.unlink()

    def patch_texture(self, txtr_index: int, mod_rel_image: str) -> None:
        img = (self.mod_dir / mod_rel_image).resolve()
        if not img.is_file():
            raise FileNotFoundError(f"Texture file not found: {img}")
        self._queue_txtr_replace(int(txtr_index), img)

    def overlay_texture(
        self,
        txtr_index: int,
        mod_rel_image: str,
        x: int = 0,
        y: int = 0,
        mode: str = "replace",
    ) -> None:
        img = (self.mod_dir / mod_rel_image).resolve()
        if not img.is_file():
            raise FileNotFoundError(f"Overlay image not found: {img}")
        self._queue_txtr_overlay(
            int(txtr_index),
            {"image": str(img), "x": int(x), "y": int(y), "mode": mode},
        )

    def patch_audio(self, group_name: str, sound_name_or_id: str | int, mod_rel_audio: str) -> None:
        aud = (self.mod_dir / mod_rel_audio).resolve()
        if not aud.is_file():
            raise FileNotFoundError(f"Audio file not found: {aud}")
        self._queue_audio(group_name, sound_name_or_id, aud)
