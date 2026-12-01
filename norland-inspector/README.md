# Norland Inspector & Unpacker

Zero-dependency Python 3.12+ tool for inspecting and unpacking metadata, assets, shaders, textures, audio groups, YYC script symbols, and external modding surfaces from **Norland** (GameMaker x64 YYC build).

> **Note on YYC builds:** Norland is compiled via GameMaker's YoYo Compiler (LLVM to native x86-64 machine code inside `Norland.exe`), so `data.win` contains no `CODE`, `FUNC`, or `VARI` bytecode chunks. This tool does not decompile native machine code back into GML (use Ghidra or IDA for x64 pseudo-C analysis), but extracts all metadata, GLSL shaders, strings, `2zoq`/DDS textures, `ag_*.dat` audio archives, embedded `gml_Script_*` / `gml_Object_*` symbol names, and external JSON/CSV schemas.

## Features

- **`data.win` Metadata (`GEN8`, `SCPT`, `OBJT`, `ROOM`, `SPRT`, `EXTN`, `AGRP`, `SOND`):** Exports structured JSON indexes of scripts, objects, rooms, sprites, extensions, and sound definitions.
- **Shaders (`SHDR`):** Extracts GLSL vertex and fragment shader sources (`.vert.glsl` / `.frag.glsl`).
- **Strings (`STRG`):** Dumps the full UTF-8 string table (`strings.txt`).
- **Textures (`TXTR`):** Decodes GameMaker `2zoq` (`BZip2` + pre-v1.0 QOI `fioq`) texture pages to standard `.png` using pure Python + `zlib`, and exports `.dds` pages directly.
- **Audio (`AUDO` + `ag_*.dat`):** Unpacks embedded `.wav` / `.ogg` files from `data.win` (`audiogroup_default`), `ag_sounds.dat`, `ag_gui.dat`, and `ag_voice.dat`, named using `SOND` mappings.
- **Executable Symbol Scanner (`Norland.exe`):** Reads PE/COFF headers and extracts unique `gml_Script_*` and `gml_Object_*` symbol strings grouped by owning manager/constructor.
- **Modding Surface Audit:** Catalogs external JSON/CSV configuration files and asset directories (`gameplay_variables.json`, `knowledge/`, `building_constructor/`, `actor_constructor/`, `localization/`, `maps/`, etc.).

## Usage

Fast inspection (metadata, shaders, strings, `.exe` symbols, and external modding audit — skips heavy texture/audio unpacking):

```bash
python main.py "D:\Norland" --out "./extracted"
```

Full extraction including textures (`2zoq` -> PNG, DDS) and all audio groups:

```bash
python main.py "D:\Norland" --out "./extracted" --all
```

Individual flags:

- `--textures`: Decode `TXTR` pages (`2zoq` -> PNG, `DDS` -> DDS)
- `--audio`: Extract `AUDO` entries from `data.win` and `ag_*.dat`
- `--shaders`: Extract GLSL shaders from `SHDR`
- `--strings`: Dump `STRG` string table
- `--exe`: Scan `Norland.exe` for PE info and YYC symbol names
- `--modding-audit`: Generate `modding_surface.json`
