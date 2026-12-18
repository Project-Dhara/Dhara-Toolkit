"""Positional dataset row storage for repeated leaf column names.

Publish used to key cells only by leaf ``name``. When tables repeat the same
leaf under different parent bands, later values overwrote earlier ones and
catalogue download mirrored the right-hand band.

Storage:
  - Always write ``__i0`` … ``__i{n-1}`` for list/tuple rows.
  - Also set ``row[name]`` when that leaf appears exactly once (classification
    and unique-column filters keep working).

Readers/writers must use ``cell_at`` / ``set_cell`` / ``iter_row_values``.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Iterable, Mapping, MutableMapping, Optional, Sequence

POS_KEY_RE = re.compile(r"^__i(\d+)$")
_POS_PREFIX = "__i"


def pos_key(index: int) -> str:
    return f"{_POS_PREFIX}{int(index)}"


def is_pos_key(key: Any) -> bool:
    return bool(POS_KEY_RE.fullmatch(str(key or "")))


def leaf_name_counts(col_names: Sequence[str]) -> Counter:
    return Counter(str(n or "") for n in (col_names or []))


def leaf_names_have_duplicates(col_names: Sequence[str]) -> bool:
    counts = leaf_name_counts(col_names)
    return any(c > 1 for c in counts.values() if c)


def unique_leaf_mask(col_names: Sequence[str]) -> list[bool]:
    counts = leaf_name_counts(col_names)
    return [counts[str(n or "")] == 1 for n in (col_names or [])]


def row_has_positional_keys(row: Any, n: int) -> bool:
    """True when all of ``__i0`` … ``__i{n-1}`` exist as keys (values may be None)."""
    if not isinstance(row, Mapping) or n <= 0:
        return False
    for i in range(n):
        if pos_key(i) not in row:
            return False
    return True


def row_to_positional_dict(
    values: Sequence[Any],
    col_names: Sequence[str],
) -> dict[str, Any]:
    """Convert a list/tuple row into positional storage (+ unique name keys)."""
    names = [str(n or "") for n in (col_names or [])]
    n = len(names)
    counts = leaf_name_counts(names)
    out: dict[str, Any] = {}
    for j, name in enumerate(names):
        val = values[j] if j < len(values) else None
        out[pos_key(j)] = val
        if name and counts[name] == 1:
            out[name] = val
    return out


def cell_at(
    row: Any,
    col_names: Sequence[str],
    index: int,
) -> Any:
    """Read one cell by column index. Never raises KeyError for short rows."""
    names = list(col_names or [])
    n = len(names)
    if index < 0 or index >= n:
        return None
    if isinstance(row, Mapping) and row_has_positional_keys(row, n):
        return row.get(pos_key(index))
    if isinstance(row, Mapping):
        # Legacy / partial: prefer positional key for this index when present,
        # else unique-or-collapsed name key.
        pk = pos_key(index)
        if pk in row:
            return row.get(pk)
        name = names[index]
        return row.get(name) if name else None
    if isinstance(row, (list, tuple)):
        return row[index] if index < len(row) else None
    return None


def set_cell(
    row: MutableMapping[str, Any],
    col_names: Sequence[str],
    index: int,
    value: Any,
) -> None:
    """Write one cell by index into ``__i{index}`` and unique ``name`` when applicable."""
    names = list(col_names or [])
    if index < 0 or index >= len(names):
        return
    if not isinstance(row, MutableMapping):
        return
    row[pos_key(index)] = value
    name = names[index]
    counts = leaf_name_counts(names)
    if name and counts[name] == 1:
        row[name] = value


def iter_row_values(row: Any, col_names: Sequence[str]) -> list[Any]:
    """Ordered cell values aligned to ``col_names``."""
    names = list(col_names or [])
    n = len(names)
    if isinstance(row, (list, tuple)):
        vals = list(row[:n])
        while len(vals) < n:
            vals.append(None)
        return vals
    return [cell_at(row, names, i) for i in range(n)]


def data_keys(row: Any) -> list[str]:
    """Non-positional keys (ignore ``__iN``)."""
    if not isinstance(row, Mapping):
        return []
    return [str(k) for k in row.keys() if not is_pos_key(k)]


def public_row_view(
    row: Any,
    col_names: Optional[Sequence[str]] = None,
) -> dict[str, Any]:
    """API-safe row: unique name keys + ordered ``cells`` when col_names given.

    Never exposes ``__iN`` keys as columns.
    """
    names = list(col_names or [])
    if names:
        cells = iter_row_values(row, names)
        out: dict[str, Any] = {"cells": cells}
        counts = leaf_name_counts(names)
        if isinstance(row, Mapping):
            for name, count in counts.items():
                if name and count == 1 and name in row:
                    out[name] = row.get(name)
                elif name and count == 1:
                    # Fall back to positional value for unique leaf
                    idx = names.index(name)
                    out[name] = cells[idx] if idx < len(cells) else None
        return out
    if not isinstance(row, Mapping):
        return {"value": row}
    return {k: row[k] for k in data_keys(row)}


def ensure_positional_row(
    row: Any,
    col_names: Sequence[str],
) -> dict[str, Any]:
    """Return a dict row with full ``__i0…__i{n-1}`` for ``len(col_names)``."""
    names = list(col_names or [])
    n = len(names)
    if isinstance(row, (list, tuple)):
        return row_to_positional_dict(row, names)
    if isinstance(row, Mapping) and row_has_positional_keys(row, n):
        return dict(row)
    if isinstance(row, Mapping):
        values = iter_row_values(row, names)
        base = row_to_positional_dict(values, names)
        # Preserve any non-column enrichment keys that are not positional.
        for k, v in row.items():
            sk = str(k)
            if is_pos_key(sk):
                continue
            if sk in names and leaf_name_counts(names)[sk] > 1:
                continue
            if sk not in base:
                base[sk] = v
        return base
    return row_to_positional_dict([None] * n, names)


__all__ = [
    "POS_KEY_RE",
    "cell_at",
    "data_keys",
    "ensure_positional_row",
    "is_pos_key",
    "iter_row_values",
    "leaf_name_counts",
    "leaf_names_have_duplicates",
    "pos_key",
    "public_row_view",
    "row_has_positional_keys",
    "row_to_positional_dict",
    "set_cell",
    "unique_leaf_mask",
]
