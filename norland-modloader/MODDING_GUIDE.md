# Norland Modding Guide

Mods are placed under `<GameDir>/mods/<mod_id>/` (or a custom directory passed via `--mods-dir`).

## 1. Mod Directory Layout

```text
mods/my_overhaul_mod/
├── mod.json                     # Required manifest
├── files/                       # Direct overrides / new files mirroring game_dir
│   ├── knowledge/technology/economic/999!my_tech.json
│   └── snd_mm_mus_main_menu.ogg
├── vfs/                         # Runtime VFS overrides (loaded via version.dll without touching disk originals)
│   └── gameplay_variables.json
├── json_patches/                # Smart JSON patches mirroring game_dir paths
│   ├── _rules.json              # Bulk wildcard/glob rules
│   ├── gameplay_variables.json
│   └── director_params.json
├── csv_patches/                 # Smart CSV patches (.json mirrors .csv path)
│   └── localization/main.json   # Patches localization/main.csv
├── textures/                    # data.win TXTR replacements and sprite overlays
│   ├── tex_005.png              # Full replacement for TXTR[5]
│   ├── overlays.json            # Partial sprite overlays by (x, y)
│   └── my_icon.png
├── audio/                       # AUDO replacements per audio group
│   ├── ag_sounds/snd_action_beer_3.ogg
│   ├── ag_gui/encyclopedia_article_unlock_ding_1.wav
│   └── ag_voice/...
├── native/                      # x64 C/C++ plugin DLLs exporting NorlandMod_Init
│   └── my_plugin.dll
└── scripts/
    └── mod.py                   # Optional Python hook defining apply(api)
```

## 2. Manifest (`mod.json`)

```json
{
  "id": "my_overhaul_mod",
  "name": "My Overhaul Mod",
  "version": "1.0.0",
  "author": "YourName",
  "description": "What this mod changes.",
  "requires": [],
  "conflicts": [],
  "load_after": [],
  "load_before": [],
  "entry_script": "scripts/mod.py"
}
```

- `id`: Lowercase slug (`^[a-z0-9][a-z0-9_.-]{1,63}$`).
- `requires` / `conflicts` / `load_after` / `load_before`: Resolved topologically before any files are modified.

## 3. JSON Patches (`json_patches/`)

### RFC 7396 Merge Patch
`json_patches/gameplay_variables.json`:
```json
{
  "global_map": {
    "ai_economy": {
      "initial_budget": 1500
    }
  }
}
```
Only `initial_budget` is modified; all sibling keys remain intact. Set a key to `null` to delete it.

### Combined Patch Bundle (`$merge`, `$ops`, `$math`)
```json
{
  "$merge": {
    "global_map": { "trade_quests_chance": 0.75 }
  },
  "$math": [
    { "path": "global_map.ai_economy.initial_budget", "mul": 1.5, "round": "int" }
  ],
  "$ops": [
    { "op": "replace", "path": "/squad/banner_size/min", "value": 0.5 }
  ]
}
```

Supported `$math` operators on dotted paths (supports `*` wildcards): `mul`, `div`, `add`, `sub`, `min`, `max`, `round` (`"int"`).

### Bulk Glob Rules (`json_patches/_rules.json`)
Apply one patch across all files matching a glob pattern:
```json
[
  {
    "glob": "building_constructor/buildings/*.json",
    "patch": {
      "$math": [
        { "path": "repair_cost_per_level.*", "mul": 0.5, "min": 1 }
      ]
    }
  }
]
```

## 4. CSV & Localization Patches (`csv_patches/`)

To patch `localization/main.csv`, create `csv_patches/localization/main.json`:
```json
{
  "key_column": "Key",
  "upsert": {
    "tech.my_custom_tech": {
      "English": "Master Brewery",
      "Russian": "Мастерская пивоварня"
    },
    "pause_menu.back_to_main_menu": {
      "Russian": "Exit to Menu"
    }
  },
  "delete_keys": [],
  "append_rows": []
}
```

## 5. Textures & Sprite Overlays (`textures/`)

Use `norland-inspector --textures` first to inspect `TXTR` page indices and sprite coordinates.

- **Full page replacement:** `textures/tex_005.png` (or `tex_005_2048x2048.png` / `tex_005.dds`).
- **Sub-rectangle overlay (`textures/overlays.json`):** Allows multiple mods to patch different icons on the same `TXTR` atlas:
```json
[
  {
    "txtr_index": 5,
    "image": "my_icon.png",
    "x": 128,
    "y": 64,
    "mode": "replace"
  }
]
```
`mode` can be `"replace"` (overwrites RGBA directly) or `"alpha"` (alpha-blends over the base atlas).

## 6. Audio Replacements (`audio/`)

Place `.ogg` or `.wav` files under `audio/<group_name>/`, where `<group_name>` is one of `audiogroup_default`, `ag_sounds`, `ag_gui`, `ag_voice`. Name files after the `SOND` entry (e.g. `snd_action_beer_3.ogg`) or prefix with `<audio_id>_` (e.g. `0000_custom.wav`).

## 7. Python Scripting Hooks (`entry_script`)

In `scripts/mod.py`:
```python
def apply(api):
    vars_doc = api.read_json("gameplay_variables.json")
    vars_doc["global_map"]["ai_economy"]["initial_budget"] += 300
    api.write_json("gameplay_variables.json", vars_doc)

    touched = api.math_json(
        "building_constructor/buildings/*.json",
        [{"path": "repair_cost_per_level.*", "mul": 0.5, "min": 1}],
    )
    api.log(f"Rebalanced {len(touched)} buildings")
```

Available `ModScriptAPI` methods:
- `api.read_json(rel_path)` / `api.write_json(rel_path, data)`
- `api.patch_json(rel_path, spec)` / `api.math_json(glob_pattern, rules)`
- `api.patch_csv(rel_path, patch_spec)`
- `api.glob_files(pattern)`
- `api.copy_file(mod_rel_src, game_rel_dst)` / `api.delete_file(game_rel_path)`
- `api.patch_texture(txtr_index, mod_rel_image)` / `api.overlay_texture(txtr_index, mod_rel_image, x, y, mode)`
- `api.patch_audio(group_name, sound_name_or_id, mod_rel_audio)`
- `api.log(message)`

## 8. Native C/C++ Plugins (`native/*.dll`) & Runtime VFS (`vfs/`)

For in-process mods inside `Norland.exe` (D3D11/ImGui overlays, memory patches, dynamic VFS):

1. Files placed in `mods/<mod_id>/vfs/` are staged to `mods_vfs/` and served transparently via `version.dll` IAT hooks on `CreateFileW`, `GetFileAttributesW`, and `GetFileAttributesExW`.
2. Native x64 DLLs placed in `mods/<mod_id>/native/` are loaded from `mods_native/` outside Loader Lock. Include [norland_sdk.h](native/include/norland_sdk.h) and export:
```cpp
extern "C" __declspec(dllexport) bool __cdecl NorlandMod_Init(const NorlandHostAPI* host);
```
See [example_native_plugin.cpp](native/examples/example_native_plugin.cpp) for a working example using `FindString`, `FindLeaRefs`, and `RegisterVfsRedirect`.
