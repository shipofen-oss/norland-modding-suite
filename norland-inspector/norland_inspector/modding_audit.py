"""Catalog external JSON/CSV/asset modding surface in a Norland installation."""

from __future__ import annotations

import json
import re
from pathlib import Path

_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")

KNOWN_ROOT_CONFIGS = (
    "gameplay_variables.json",
    "battle_params.json",
    "director_params.json",
    "debug_params.json",
    "audio_settings.json",
    "road_tileset.json",
    "NewWorldParams.csv",
)

MODDABLE_DIRS = (
    "knowledge",
    "building_constructor",
    "actor_constructor",
    "localization",
    "maps",
    "generator",
    "sounds",
    "fonts",
    "videos",
)


def _describe_json_top_level(path: Path) -> dict[str, object]:
    raw = path.read_text(encoding="utf-8")
    relaxed = False
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        try:
            data = json.loads(_TRAILING_COMMA_RE.sub(r"\1", raw))
            relaxed = True
        except Exception as exc:
            return {"parse_error": str(exc)}
    except Exception as exc:
        return {"parse_error": str(exc)}

    if isinstance(data, dict):
        info: dict[str, object] = {"type": "object", "top_keys": list(data.keys())[:40], "total_keys": len(data)}
    elif isinstance(data, list):
        info = {"type": "array", "length": len(data)}
    else:
        info = {"type": type(data).__name__}
    if relaxed:
        info["has_trailing_commas"] = True
    return info


def audit_modding_surface(game_dir: Path) -> dict[str, object]:
    """Inspect external data files that can be modded without binary patching."""
    root_configs: dict[str, object] = {}
    for name in KNOWN_ROOT_CONFIGS:
        p = game_dir / name
        if not p.exists():
            continue
        entry: dict[str, object] = {"size_bytes": p.stat().st_size}
        if p.suffix.lower() == ".json":
            entry["schema"] = _describe_json_top_level(p)
        root_configs[name] = entry

    directories: dict[str, object] = {}
    for dname in MODDABLE_DIRS:
        dpath = game_dir / dname
        if not dpath.is_dir():
            continue
        ext_counts: dict[str, int] = {}
        total_files = 0
        sample_files: list[str] = []
        for item in sorted(dpath.rglob("*")):
            if item.is_file():
                total_files += 1
                ext = item.suffix.lower() or "<no_ext>"
                ext_counts[ext] = ext_counts.get(ext, 0) + 1
                if len(sample_files) < 15:
                    sample_files.append(item.relative_to(game_dir).as_posix())
        directories[dname] = {
            "total_files": total_files,
            "extensions": dict(sorted(ext_counts.items())),
            "sample_files": sample_files,
        }

    return {
        "game_dir": str(game_dir),
        "root_configs": root_configs,
        "directories": directories,
    }
