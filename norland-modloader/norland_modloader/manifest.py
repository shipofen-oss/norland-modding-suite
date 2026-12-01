"""Mod manifest schema, dependency resolution, and load-order sorting."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,63}$")


@dataclass
class ModManifest:
    mod_id: str
    name: str
    version: str
    author: str
    description: str
    path: Path
    requires: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    load_after: list[str] = field(default_factory=list)
    load_before: list[str] = field(default_factory=list)
    entry_script: str | None = None
    priority: int = 0

    @classmethod
    def from_dir(cls, mod_dir: Path) -> "ModManifest":
        manifest_path = mod_dir / "mod.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Missing mod.json in {mod_dir}")
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        mod_id = str(data.get("id", "")).strip()
        if not _ID_RE.match(mod_id):
            raise ValueError(f"Invalid mod id {mod_id!r} in {manifest_path}")
        return cls(
            mod_id=mod_id,
            name=str(data.get("name", mod_id)),
            version=str(data.get("version", "1.0.0")),
            author=str(data.get("author", "Unknown")),
            description=str(data.get("description", "")),
            path=mod_dir,
            requires=[str(x) for x in data.get("requires", [])],
            conflicts=[str(x) for x in data.get("conflicts", [])],
            load_after=[str(x) for x in data.get("load_after", [])],
            load_before=[str(x) for x in data.get("load_before", [])],
            entry_script=data.get("entry_script"),
            priority=int(data.get("priority", 0)),
        )


def discover_mods(mods_dir: Path) -> dict[str, ModManifest]:
    """Scan mods_dir for valid mod folders containing mod.json."""
    mods: dict[str, ModManifest] = {}
    if not mods_dir.is_dir():
        return mods
    for child in sorted(mods_dir.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        if (child / "mod.json").is_file():
            m = ModManifest.from_dir(child)
            if m.mod_id in mods:
                raise ValueError(f"Duplicate mod id {m.mod_id!r}: {mods[m.mod_id].path} and {m.path}")
            mods[m.mod_id] = m
    return mods


def resolve_load_order(
    mods: dict[str, ModManifest],
    enabled_ids: list[str],
) -> list[ModManifest]:
    """Validate dependencies/conflicts and return enabled mods in deterministic load order."""
    enabled_set = set(enabled_ids)
    active = {mid: mods[mid] for mid in enabled_ids if mid in mods}

    missing_enabled = [mid for mid in enabled_ids if mid not in mods]
    if missing_enabled:
        raise ValueError(f"Enabled mods not found: {', '.join(missing_enabled)}")

    for m in active.values():
        for req in m.requires:
            if req not in enabled_set or req not in active:
                raise ValueError(f"Mod '{m.mod_id}' requires missing/disabled mod '{req}'")
        for conf in m.conflicts:
            if conf in active:
                raise ValueError(f"Mod '{m.mod_id}' conflicts with '{conf}'")

    # Build directed graph: edge A -> B means A must load before B
    adj: dict[str, set[str]] = {mid: set() for mid in active}
    indegree: dict[str, int] = {mid: 0 for mid in active}

    def add_edge(before: str, after: str) -> None:
        if before in active and after in active and before != after:
            if after not in adj[before]:
                adj[before].add(after)
                indegree[after] += 1

    for m in active.values():
        for dep in m.requires:
            add_edge(dep, m.mod_id)
        for dep in m.load_after:
            add_edge(dep, m.mod_id)
        for target in m.load_before:
            add_edge(m.mod_id, target)

    # Preserve user list order + priority as tie-breaker
    user_rank = {mid: idx for idx, mid in enumerate(enabled_ids)}
    ready = sorted(
        [mid for mid, deg in indegree.items() if deg == 0],
        key=lambda mid: (active[mid].priority, user_rank[mid]),
    )
    ordered: list[ModManifest] = []

    while ready:
        cur = ready.pop(0)
        ordered.append(active[cur])
        for nxt in adj[cur]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
                ready.sort(key=lambda mid: (active[mid].priority, user_rank[mid]))

    if len(ordered) != len(active):
        stuck = [mid for mid, deg in indegree.items() if deg > 0]
        raise ValueError(f"Cyclic mod load order involving: {', '.join(stuck)}")

    return ordered
