"""Smart CSV patcher for Norland localization tables and parameter CSVs."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any


def read_csv_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    with path.open("r", encoding="utf-8-sig", newline="") as fp:
        reader = csv.reader(fp)
        rows = list(reader)
    if not rows:
        return [], []
    return rows[0], rows[1:]


def write_csv_rows(path: Path, header: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fp:
        writer = csv.writer(fp, lineterminator="\n")
        if header:
            writer.writerow(header)
        writer.writerows(rows)


def apply_csv_patch(target_path: Path, patch_spec: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    """Patch a CSV by key column (e.g. 'Key') or append raw rows without overwriting unrelated columns.

    Supported patch_spec format:
    {
      "key_column": "Key",                # default: first column
      "upsert": {                         # update existing row columns or insert new row
        "tech.my_mod": {"English": "My Tech", "Russian": "Моя технология"}
      },
      "delete_keys": ["old_key"],
      "append_rows": [["col1", "col2"]]   # for headerless or list-style CSVs
    }
    """
    header, rows = read_csv_rows(target_path)
    if not header:
        raise ValueError(f"CSV file {target_path} has no header")

    key_col_name = str(patch_spec.get("key_column", header[0]))
    if key_col_name not in header:
        raise ValueError(f"Key column {key_col_name!r} not found in {target_path}")
    key_idx = header.index(key_col_name)
    col_map = {name: idx for idx, name in enumerate(header)}

    # Normalize row widths to header length
    norm_rows: list[list[str]] = []
    key_to_row: dict[str, int] = {}
    for row in rows:
        padded = row + [""] * max(0, len(header) - len(row))
        norm_rows.append(padded[: len(header)])
        k = padded[key_idx]
        if k and k not in key_to_row:
            key_to_row[k] = len(norm_rows) - 1

    delete_set = {str(k) for k in patch_spec.get("delete_keys", [])}
    if delete_set:
        norm_rows = [r for r in norm_rows if r[key_idx] not in delete_set]
        key_to_row = {r[key_idx]: idx for idx, r in enumerate(norm_rows) if r[key_idx]}

    upsert_map: dict[str, dict[str, Any]] = patch_spec.get("upsert", {})
    for key_val, col_updates in upsert_map.items():
        if key_val in key_to_row:
            row = norm_rows[key_to_row[key_val]]
        else:
            row = [""] * len(header)
            row[key_idx] = key_val
            key_to_row[key_val] = len(norm_rows)
            norm_rows.append(row)

        for col_name, new_val in col_updates.items():
            if col_name in col_map:
                row[col_map[col_name]] = str(new_val)

    for extra in patch_spec.get("append_rows", []):
        padded = [str(x) for x in extra] + [""] * max(0, len(header) - len(extra))
        norm_rows.append(padded[: len(header)])

    return header, norm_rows
