"""JSON patching engine supporting relaxed GameMaker JSON, RFC 7396, RFC 6902, and math ops."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

# Strip trailing commas before } or ] outside strings safely
_TRAILING_COMMA_RE = re.compile(r'("(?:\\.|[^"\\])*")|,\s*([}\]])')


def load_relaxed_json(path: Path) -> Any:
    """Parse JSON file, tolerating GameMaker trailing commas if strict parsing fails."""
    raw = path.read_text(encoding="utf-8")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        cleaned = _TRAILING_COMMA_RE.sub(lambda m: m.group(1) if m.group(1) else m.group(2), raw)
        return json.loads(cleaned)


def dump_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent="\t", ensure_ascii=False) + "\n", encoding="utf-8")


def apply_merge_patch(target: Any, patch: Any) -> Any:
    """RFC 7396 JSON Merge Patch (dict keys merged recursively; null deletes key)."""
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    if not isinstance(target, dict):
        target = {}
    else:
        target = copy.deepcopy(target)
    for key, val in patch.items():
        if val is None:
            target.pop(key, None)
        else:
            target[key] = apply_merge_patch(target.get(key), val)
    return target


def _parse_pointer(pointer: str) -> list[str]:
    if pointer == "":
        return []
    if not pointer.startswith("/"):
        raise ValueError(f"Invalid JSON pointer: {pointer!r}")
    return [p.replace("~1", "/").replace("~0", "~") for p in pointer[1:].split("/")]


def _resolve_parent(doc: Any, tokens: list[str]) -> tuple[Any, str]:
    if not tokens:
        raise ValueError("Cannot resolve parent of root pointer")
    cur = doc
    for tok in tokens[:-1]:
        if isinstance(cur, list):
            cur = cur[int(tok)]
        elif isinstance(cur, dict):
            cur = cur[tok]
        else:
            raise KeyError(f"Cannot traverse into {type(cur).__name__} at {tok!r}")
    return cur, tokens[-1]


def _get_by_pointer(doc: Any, pointer: str) -> Any:
    cur = doc
    for tok in _parse_pointer(pointer):
        if isinstance(cur, list):
            cur = cur[int(tok)]
        elif isinstance(cur, dict):
            cur = cur[tok]
        else:
            raise KeyError(f"Cannot traverse into {type(cur).__name__} at {tok!r}")
    return cur


def apply_rfc6902_ops(doc: Any, ops: list[dict[str, Any]]) -> Any:
    """Apply RFC 6902 JSON Patch operations (add, remove, replace, move, copy, test)."""
    result = copy.deepcopy(doc)
    for op in ops:
        kind = op["op"]
        path = op["path"]
        tokens = _parse_pointer(path)

        if kind == "test":
            actual = _get_by_pointer(result, path)
            if actual != op["value"]:
                raise ValueError(f"JSON Patch test failed at {path}: {actual!r} != {op['value']!r}")
            continue

        if not tokens:
            if kind in ("add", "replace"):
                result = copy.deepcopy(op["value"])
                continue
            raise ValueError(f"Op {kind!r} not supported on root")

        parent, leaf = _resolve_parent(result, tokens)
        if kind == "add":
            val = copy.deepcopy(op["value"])
            if isinstance(parent, list):
                if leaf == "-":
                    parent.append(val)
                else:
                    parent.insert(int(leaf), val)
            elif isinstance(parent, dict):
                parent[leaf] = val
            else:
                raise TypeError(f"Cannot add to {type(parent).__name__}")
        elif kind == "remove":
            if isinstance(parent, list):
                parent.pop(int(leaf))
            elif isinstance(parent, dict):
                del parent[leaf]
            else:
                raise TypeError(f"Cannot remove from {type(parent).__name__}")
        elif kind == "replace":
            val = copy.deepcopy(op["value"])
            if isinstance(parent, list):
                parent[int(leaf)] = val
            elif isinstance(parent, dict):
                if leaf not in parent:
                    raise KeyError(f"Missing key {leaf!r} for replace")
                parent[leaf] = val
            else:
                raise TypeError(f"Cannot replace in {type(parent).__name__}")
        elif kind == "copy":
            val = _get_by_pointer(result, op["from"])
            result = apply_rfc6902_ops(result, [{"op": "add", "path": path, "value": val}])
        elif kind == "move":
            val = _get_by_pointer(result, op["from"])
            result = apply_rfc6902_ops(result, [
                {"op": "remove", "path": op["from"]},
                {"op": "add", "path": path, "value": val},
            ])
        else:
            raise ValueError(f"Unsupported RFC 6902 op: {kind!r}")
    return result


def apply_math_ops(doc: Any, rules: list[dict[str, Any]]) -> Any:
    """Apply arithmetic transforms (mul, add, sub, div, min, max, set) along dotted/wildcard paths."""
    result = copy.deepcopy(doc)

    def _transform(val: Any, rule: dict[str, Any]) -> Any:
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            return val
        out = float(val)
        if "mul" in rule:
            out *= float(rule["mul"])
        if "div" in rule:
            out /= float(rule["div"])
        if "add" in rule:
            out += float(rule["add"])
        if "sub" in rule:
            out -= float(rule["sub"])
        if "min" in rule:
            out = max(out, float(rule["min"]))
        if "max" in rule:
            out = min(out, float(rule["max"]))
        if rule.get("round") == "int":
            return int(round(out))
        if isinstance(val, int) and out.is_integer():
            return int(out)
        return out

    def _walk(node: Any, parts: list[str], rule: dict[str, Any]) -> Any:
        if not parts:
            return _transform(node, rule)
        head, tail = parts[0], parts[1:]
        if head == "*" and isinstance(node, dict):
            for k in list(node.keys()):
                node[k] = _walk(node[k], tail, rule)
            return node
        if head == "*" and isinstance(node, list):
            for idx in range(len(node)):
                node[idx] = _walk(node[idx], tail, rule)
            return node
        if isinstance(node, dict) and head in node:
            node[head] = _walk(node[head], tail, rule)
        elif isinstance(node, list):
            idx = int(head)
            if 0 <= idx < len(node):
                node[idx] = _walk(node[idx], tail, rule)
        return node

    for rule in rules:
        path_str = str(rule["path"])
        parts = [p for p in path_str.split(".") if p != ""]
        result = _walk(result, parts, rule)
    return result


def apply_json_patch_spec(target_doc: Any, spec: Any) -> Any:
    """Apply either a direct merge-patch dict, an RFC 6902 list, or a structured patch bundle."""
    if isinstance(spec, list):
        return apply_rfc6902_ops(target_doc, spec)
    if isinstance(spec, dict) and ("$merge" in spec or "$ops" in spec or "$math" in spec):
        cur = target_doc
        if "$merge" in spec:
            cur = apply_merge_patch(cur, spec["$merge"])
        if "$ops" in spec:
            cur = apply_rfc6902_ops(cur, spec["$ops"])
        if "$math" in spec:
            cur = apply_math_ops(cur, spec["$math"])
        return cur
    return apply_merge_patch(target_doc, spec)
