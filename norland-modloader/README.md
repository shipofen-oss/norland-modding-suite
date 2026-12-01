# Norland Mod Loader

Open-source CLI mod loader, binary asset patcher, Python scripting host, and native C++ proxy/SDK for **Norland** (Python 3.12+ stdlib + optional MSVC C++20 native proxy).

## Capabilities

1. **Clean Backup & Restore (`restore`):** Hashes and backs up modified vanilla files into `.norland_modloader_backup/` and tracks newly created files so `restore` cleanly returns the game directory to vanilla state.
2. **Dependency & Load Order Resolver (`mod.json`):** Supports `requires`, `conflicts`, `load_after`, `load_before`, and cycle detection.
3. **Smart JSON Patching (`json_patches/`):**
   - Handles GameMaker's relaxed JSON (trailing commas).
   - **RFC 7396 JSON Merge Patch** for conflict-free partial overrides.
   - **RFC 6902 JSON Patch** (`add`, `remove`, `replace`, `copy`, `move`, `test`) for arrays and precise edits.
   - **Arithmetic & Wildcard Rules (`$math` + `_rules.json` globs)** to scale or clamp fields across dozens of files (e.g., all buildings or technologies).
4. **Smart CSV Patching (`csv_patches/`):** Upsert or delete keys and update individual language columns in `localization/main.csv`, `hints*.csv`, and `names_*.csv` without overwriting other columns.
5. **Direct Asset & Content Injection (`files/`):** Add or replace technologies (`knowledge/`), buildings (`building_constructor/`), actor parts (`actor_constructor/`), map templates (`maps/`), `.ogg` music, `.ttf` fonts, and `.obj`/`.mtl` meshes.
6. **Binary `data.win` & `ag_*.dat` Patching:**
   - Full `TXTR` page replacement (`2zoq` <-> PNG and `DDS`) plus **sub-rectangle sprite overlays (`textures/overlays.json`)** so multiple mods can edit different icons on the same texture atlas.
   - `AUDO` sound replacement in `data.win` (`audiogroup_default`), `ag_sounds.dat`, `ag_gui.dat`, and `ag_voice.dat` by `SOND` name or `audio_id`.
7. **Python Scripting Hooks (`scripts/mod.py`):** Full `ModScriptAPI` (`apply(api)`) for procedural balance overhauls, dynamic config generation, and cross-mod compatibility.
8. **Native C++ Proxy (`version.dll`) + Runtime VFS + Plugin SDK (`native/`):**
   - Compiles cleanly with Visual Studio 2022 (`build-native`).
   - Forwards all 17 `VERSION.dll` exports to System32.
   - Hooks `KERNEL32.dll` (`CreateFileW`, `GetFileAttributesW`, `GetFileAttributesExW`) via IAT for zero-overwrite **Runtime VFS** (`mods_vfs/`).
   - Loads native C/C++ plugins from `mods_native/*.dll` outside Loader Lock with [norland_sdk.h](native/include/norland_sdk.h) (`FindPattern`, `FindString`, `FindLeaRefs`, `HookIAT`, `PatchBytes`, `RegisterVfsRedirect`).

## Quick Start (CLI)

```bash
# List discovered mods
python main.py --game-dir "D:\Norland" list

# Scaffold a new mod (with optional Python hook)
python main.py --game-dir "D:\Norland" new-mod my_mod --name "My Mod" --script

# Validate load order and dependencies
python main.py --game-dir "D:\Norland" validate --mods mod_a mod_b

# Apply mods (cleanly restores vanilla first, then applies in order)
python main.py --game-dir "D:\Norland" apply --mods mod_a mod_b

# Restore vanilla game files
python main.py --game-dir "D:\Norland" restore

# Build & manage native C++ version.dll proxy (requires Visual Studio 2022 C++)
python main.py --game-dir "D:\Norland" build-native
python main.py --game-dir "D:\Norland" install-proxy
python main.py --game-dir "D:\Norland" uninstall-proxy

# Package a mod into a distributable .zip
python main.py --game-dir "D:\Norland" pack my_mod -o dist/my_mod.zip

# Launch Norland.exe
python main.py --game-dir "D:\Norland" launch
```

## Running Tests

```bash
python -m unittest discover -s tests -v
```

See [MODDING_GUIDE.md](MODDING_GUIDE.md) for the full mod authoring specification.
