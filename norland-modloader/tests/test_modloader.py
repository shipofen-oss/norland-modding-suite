"""Automated test suite for Norland Mod Loader."""

from __future__ import annotations

import bz2
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from norland_modloader.binary_patcher import patch_audo_archive, patch_data_win_txtr_and_audo
from norland_modloader.csv_patcher import apply_csv_patch, read_csv_rows, write_csv_rows
from norland_modloader.json_patcher import apply_json_patch_spec, load_relaxed_json
from norland_modloader.loader import ModLoader
from norland_modloader.manifest import ModManifest, resolve_load_order
from norland_modloader.png_codec import (
    decode_gm_fioq_rgba,
    encode_rgba_to_2zoq,
    read_png_rgba,
)


def _make_png(width: int, height: int, rgba: bytes) -> bytes:
    def chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag)
        crc = zlib.crc32(payload, crc) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    stride = width * 4
    rows = bytearray((stride + 1) * height)
    for y in range(height):
        rows[y * (stride + 1)] = 0
        rows[y * (stride + 1) + 1 : (y + 1) * (stride + 1)] = rgba[y * stride : (y + 1) * stride]
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(rows))) + chunk(b"IEND", b"")


def _build_synthetic_data_win(txtr_2zoq: bytes, audio_blob: bytes) -> bytes:
    """Build a minimal valid GameMaker FORM archive with GEN8, TXTR, and AUDO."""
    gen8 = b"GEN8" + struct.pack("<I", 4) + b"\x00\x11\x00\x00"
    txtr_start = 8 + len(gen8)
    txtr_payload_off = txtr_start + 8
    # TXTR layout: count(4) + ptr0(4) + 7*uint32 struct(28) + padding to 128-byte boundary + blob
    ptr0 = txtr_payload_off + 8
    blob_off = ptr0 + 28
    pad = (-blob_off) % 128
    blob_off += pad
    txtr_payload = (
        struct.pack("<II", 1, ptr0)
        + struct.pack("<7I", 0, 0, 0, 4, 4, 0, blob_off)
        + (b"\x00" * pad)
        + txtr_2zoq
    )
    txtr_chunk = b"TXTR" + struct.pack("<I", len(txtr_payload)) + txtr_payload

    audo_payload_off = txtr_payload_off + len(txtr_payload) + 8
    audo_entry_ptr = audo_payload_off + 8
    audo_payload = struct.pack("<III", 1, audo_entry_ptr, len(audio_blob)) + audio_blob
    audo_chunk = b"AUDO" + struct.pack("<I", len(audo_payload)) + audo_payload

    body = gen8 + txtr_chunk + audo_chunk
    return b"FORM" + struct.pack("<I", len(body)) + body


class TestNorlandModLoader(unittest.TestCase):
    def test_json_relaxed_merge_rfc6902_and_math(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "test.json"
            p.write_text('{\n\t"a": 10,\n\t"arr": [1, 2],\n}\n', encoding="utf-8")
            doc = load_relaxed_json(p)
            self.assertEqual(doc, {"a": 10, "arr": [1, 2]})

            spec = {
                "$merge": {"b": {"c": 4}},
                "$math": [{"path": "a", "mul": 1.5, "round": "int"}],
                "$ops": [{"op": "add", "path": "/arr/-", "value": 99}],
            }
            updated = apply_json_patch_spec(doc, spec)
            self.assertEqual(updated, {"a": 15, "arr": [1, 2, 99], "b": {"c": 4}})

    def test_csv_smart_patch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "main.csv"
            write_csv_rows(csv_path, ["Key", "Russian", "English"], [["k1", "Привет", "Hello"]])
            hdr, rows = apply_csv_patch(
                csv_path,
                {
                    "upsert": {
                        "k1": {"Russian": "Здравствуй"},
                        "k2": {"English": "Mod", "Russian": "Мод"},
                    }
                },
            )
            self.assertEqual(hdr, ["Key", "Russian", "English"])
            self.assertEqual(rows, [["k1", "Здравствуй", "Hello"], ["k2", "Мод", "Mod"]])

    def test_manifest_dependency_and_conflict_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            mods = {
                "base": ModManifest("base", "Base", "1.0", "A", "", t),
                "addon": ModManifest("addon", "Addon", "1.0", "A", "", t, requires=["base"]),
                "bad": ModManifest("bad", "Bad", "1.0", "A", "", t, conflicts=["base"]),
            }
            ordered = resolve_load_order(mods, ["addon", "base"])
            self.assertEqual([m.mod_id for m in ordered], ["base", "addon"])
            with self.assertRaises(ValueError):
                resolve_load_order(mods, ["base", "bad"])
            with self.assertRaises(ValueError):
                resolve_load_order(mods, ["addon"])

    def test_png_to_2zoq_roundtrip_and_binary_patching(self) -> None:
        # 4x4 gradient + repeated pixels
        rgba = bytes([
            10, 20, 30, 255, 10, 20, 30, 255, 40, 50, 60, 128, 255, 0, 0, 255,
            10, 20, 30, 255, 11, 21, 31, 255, 12, 22, 32, 255, 0, 255, 0, 255,
            0, 0, 255, 255, 0, 0, 255, 255, 0, 0, 255, 255, 0, 0, 255, 255,
            200, 100, 50, 200, 200, 100, 50, 200, 1, 2, 3, 4, 250, 250, 250, 255,
        ])
        blob_2zoq = encode_rgba_to_2zoq(4, 4, rgba)
        self.assertTrue(blob_2zoq.startswith(b"2zoq"))
        raw_fioq = bz2.decompress(blob_2zoq[12:])
        w, h, decoded = decode_gm_fioq_rgba(raw_fioq)
        self.assertEqual((w, h, decoded), (4, 4, rgba))

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            overlay_png = t / "ov.png"
            ov_rgba = bytes([255, 255, 0, 255] * 4)  # 2x2 yellow
            overlay_png.write_bytes(_make_png(2, 2, ov_rgba))
            ow, oh, odec = read_png_rgba(overlay_png)
            self.assertEqual((ow, oh, odec), (2, 2, ov_rgba))

            dw = t / "data.win"
            dw.write_bytes(_build_synthetic_data_win(blob_2zoq, b"RIFF_OLD"))
            tx_cnt, au_cnt = patch_data_win_txtr_and_audo(
                dw,
                {},
                {0: [{"image": str(overlay_png), "x": 1, "y": 1, "mode": "replace"}]},
                {0: b"OggS_NEW_SOUND"},
            )
            self.assertEqual((tx_cnt, au_cnt), (1, 1))

            # Verify patched data.win FORM size and AUDO payload
            patched = dw.read_bytes()
            form_size = struct.unpack("<I", patched[4:8])[0]
            self.assertEqual(form_size, len(patched) - 8)
            self.assertIn(b"OggS_NEW_SOUND", patched)

    def test_real_ag_gui_dat_patch_copy(self) -> None:
        src_dat = Path(r"d:\Norland\ag_gui.dat")
        if not src_dat.is_file():
            self.skipTest("ag_gui.dat not present")
        with tempfile.TemporaryDirectory() as tmp:
            copy_dat = Path(tmp) / "ag_gui.dat"
            shutil.copy2(src_dat, copy_dat)
            cnt = patch_audo_archive(copy_dat, {0: b"RIFF_CUSTOM_TEST_WAVE"})
            self.assertEqual(cnt, 1)
            raw = copy_dat.read_bytes()
            self.assertEqual(struct.unpack("<I", raw[4:8])[0], len(raw) - 8)
            audo_ptr0 = struct.unpack("<I", raw[20:24])[0]
            alen = struct.unpack("<I", raw[audo_ptr0 : audo_ptr0 + 4])[0]
            self.assertEqual(raw[audo_ptr0 + 4 : audo_ptr0 + 4 + alen], b"RIFF_CUSTOM_TEST_WAVE")

    def test_end_to_end_apply_restore_and_pack(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp) / "Norland"
            (game / "localization").mkdir(parents=True)
            (game / "building_constructor" / "buildings").mkdir(parents=True)

            # Minimal synthetic data.win
            rgba = bytes([0, 0, 0, 255] * 16)
            (game / "data.win").write_bytes(_build_synthetic_data_win(encode_rgba_to_2zoq(4, 4, rgba), b"RIFF1"))
            (game / "gameplay_variables.json").write_text(
                '{"global_map": {"ai_economy": {"initial_budget": 100}, "vassal": {"tribute_factor": 1},},\n}',
                encoding="utf-8",
            )
            (game / "building_constructor" / "buildings" / "mill.json").write_text(
                '{"repair_cost_per_level": {"wood": 10}}',
                encoding="utf-8",
            )
            write_csv_rows(game / "localization" / "main.csv", ["Key", "English", "Russian"], [["k1", "Hi", "Привет"]])

            mods_dir = game / "mods"
            shutil.copytree(ROOT / "examples" / "example_economy_rebalance", mods_dir / "example_economy_rebalance")
            shutil.copytree(ROOT / "examples" / "example_scripted_generator", mods_dir / "example_scripted_generator")

            loader = ModLoader(game)
            res = loader.apply_mods(["example_scripted_generator", "example_economy_rebalance"], log=lambda _s: None)
            # load_after guarantees example_economy_rebalance runs before example_scripted_generator
            self.assertEqual(
                res["applied_mods"],
                ["example_economy_rebalance", "example_scripted_generator"],
            )

            gv = load_relaxed_json(game / "gameplay_variables.json")
            self.assertEqual(gv["global_map"]["trade_quests_chance"], 0.65)
            self.assertEqual(gv["global_map"]["ai_economy"]["initial_budget"], 125)
            self.assertEqual(gv["global_map"]["vassal"]["tribute_factor"], 1.5)

            mill = load_relaxed_json(game / "building_constructor" / "buildings" / "mill.json")
            self.assertEqual(mill["repair_cost_per_level"]["wood"], 5)

            _, rows = read_csv_rows(game / "localization" / "main.csv")
            self.assertEqual(len(rows), 2)

            zip_path = loader.pack_mod_zip("example_economy_rebalance", Path(tmp) / "out.zip")
            self.assertTrue(zip_path.is_file())

            restored = loader.restore_vanilla(log=lambda _s: None)
            self.assertGreaterEqual(restored["restored"], 3)
            gv_vanilla = load_relaxed_json(game / "gameplay_variables.json")
            self.assertEqual(gv_vanilla["global_map"]["ai_economy"]["initial_budget"], 100)

    def test_native_cpp_proxy_vfs_and_plugin_staging(self) -> None:
        bin_dir = ROOT / "native" / "bin"
        if not (bin_dir / "version.dll").is_file() or not (bin_dir / "test_host.exe").is_file():
            self.skipTest("Native binaries not built")

        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp) / "Game"
            game.mkdir()
            (game / "data.win").write_bytes(b"FORM\x00\x00\x00\x00")
            shutil.copy2(bin_dir / "test_host.exe", game / "test_host.exe")
            (game / "sample.txt").write_text("VANILLA_SAMPLE", encoding="utf-8")
            (game / "dynamic_mod.txt").write_text("DYNAMIC_NATIVE_PLUGIN_OK", encoding="utf-8")

            mod_dir = game / "mods" / "native_test_mod"
            (mod_dir / "vfs").mkdir(parents=True)
            (mod_dir / "native").mkdir(parents=True)
            (mod_dir / "mod.json").write_text(
                '{"id":"native_test_mod","name":"Native Test","version":"1.0","author":"Test","description":""}',
                encoding="utf-8",
            )
            (mod_dir / "vfs" / "sample.txt").write_text("MODDED_VFS_SAMPLE", encoding="utf-8")
            shutil.copy2(bin_dir / "example_native_plugin.dll", mod_dir / "native" / "example_native_plugin.dll")

            loader = ModLoader(game)
            loader.apply_mods(["native_test_mod"], log=lambda _s: None)
            self.assertTrue((game / "version.dll").is_file())
            self.assertTrue((game / "mods_native" / "native_test_mod__example_native_plugin.dll").is_file())

            proc = subprocess.run([str(game / "test_host.exe")], cwd=str(game), capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            self.assertIn("PASS:", proc.stdout)

            loader.restore_vanilla(log=lambda _s: None)
            self.assertFalse((game / "version.dll").is_file())
            self.assertFalse((game / "mods_vfs").exists())
            self.assertFalse((game / "mods_native").exists())


if __name__ == "__main__":
    unittest.main()
