# Norland Modding Suite

Open-source modding toolkit and asset inspector for **Norland** (GameMaker x64 YYC).

## Components

1. **[norland-inspector](./norland-inspector/README.md)** — Zero-dependency Python 3.12+ tool to inspect and unpack `data.win` metadata (`GEN8`, `SCPT`, `OBJT`, `ROOM`, `SPRT`, `EXTN`, `SOND`), GLSL shaders (`SHDR`), strings (`STRG`), `2zoq`/DDS textures (`TXTR`), `ag_*.dat` audio archives (`AUDO`), YYC `gml_Script_*` symbols from `Norland.exe`, and external JSON/CSV schemas.
2. **[norland-modloader](./norland-modloader/README.md)** — CLI mod loader, conflict-free JSON/CSV patcher (`RFC 7396`, `RFC 6902`, `$math` glob rules), binary `TXTR`/`AUDO` patcher (`2zoq` <-> PNG + sprite overlays), Python `ModScriptAPI` hook host, and an optional MSVC C++20 `version.dll` Proxy + Runtime VFS + C/C++ Plugin SDK ([norland_sdk.h](./norland-modloader/native/include/norland_sdk.h)).

## Requirements

- **Python 3.12+** (pure standard library — no `pip install` needed)
- **Optional (only for compiling `native/` C++ proxy & plugins):** Visual Studio 2022 C++ x64 toolset (`build.bat` / `build-native`)

## Quick Start

Inspect game assets & modding surface:

```bash
python norland-inspector/main.py "D:\Norland" --out "./extracted"
```

Manage and apply mods:

```bash
python norland-modloader/main.py --game-dir "D:\Norland" list
python norland-modloader/main.py --game-dir "D:\Norland" new-mod my_mod --name "My Mod" --script
python norland-modloader/main.py --game-dir "D:\Norland" apply --mods my_mod
python norland-modloader/main.py --game-dir "D:\Norland" restore
```

See [MODDING_GUIDE.md](./norland-modloader/MODDING_GUIDE.md) for the complete mod specification.

## License

MIT — see [LICENSE](./LICENSE).
