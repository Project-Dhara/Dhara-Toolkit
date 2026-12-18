"""Build a downloadable ZIP for one published metadata group (release).

Each linked table is exported as .xlsx with Code and Definition columns
appended at the end for every classified / harmonised dimension column —
looked up from the steward code lists on the dataset (falling back to the
group). LGD / NCO columns use standard-aware code headers. Each workbook
also includes Metadata and NMDS sheets for the release.
"""
from __future__ import annotations

import json
import re
import zipfile
from io import BytesIO
from typing import Any, Optional

import psycopg2.extras

from app.services.classification.classifications import _normalize_classification_values
from app.services.classification.title_places import (
    _candidate_from_title,
    is_delhi_area_short_form,
)
from app.services.ingestion.wizard.table_export import (
    safe_zip_download_stem,
    safe_zip_entry_stem,
    table_to_excel_bytes,
)

# Matches Classify.jsx TITLE_PLACES_COLUMN — synthetic title-place LGD dimension.
_TITLE_PLACE_COLUMN = "District"

# Catalogue fields written to the Metadata sheet (label, db column).
_METADATA_SHEET_FIELDS: tuple[tuple[str, str], ...] = (
    ("title", "title"),
    ("product", "product"),
    ("category", "category"),
    ("geography", "geography"),
    ("frequency", "frequency"),
    ("time_period", "time_period"),
    ("data_source", "data_source"),
    ("description", "description"),
    ("last_updated", "last_updated_date"),
    ("future_release", "future_release"),
    ("key_statistics", "key_statistics"),
    ("remarks", "remarks"),
    ("sector", "sector"),
    ("theme", "theme"),
)


def _metadata_pairs_from_group(group: dict) -> list[tuple[str, Any]]:
    pairs: list[tuple[str, Any]] = []
    for label, key in _METADATA_SHEET_FIELDS:
        val = group.get(key)
        if val is None or (isinstance(val, str) and not val.strip()):
            # Still include blank so the sheet is complete for steward review.
            pairs.append((label, ""))
        else:
            pairs.append((label, val))
    return pairs


def _nmds_pairs_from_raw(raw: Any) -> list[tuple[str, Any]]:
    """Flatten nmds_concepts JSON into Field / Value rows."""
    if not raw:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return []
    # Wrapped { standard, concepts }
    if isinstance(raw, dict) and "concepts" in raw:
        concepts = raw.get("concepts")
        if isinstance(concepts, dict):
            return [
                (str(k), "" if v is None else v)
                for k, v in concepts.items()
                if k != "standard"
            ]
        if isinstance(concepts, list):
            raw = concepts
        else:
            return []
    if isinstance(raw, dict):
        return [
            (str(k), "" if v is None else v)
            for k, v in raw.items()
            if k != "standard"
        ]
    pairs: list[tuple[str, Any]] = []
    if isinstance(raw, list):
        for row in raw:
            if not isinstance(row, dict):
                continue
            concept = str(row.get("concept") or row.get("field") or "").strip()
            details = row.get("details")
            if details is None:
                details = row.get("value") or row.get("code") or ""
            if not concept and not str(details or "").strip():
                continue
            label = concept or str(row.get("item_no") or "concept")
            pairs.append((label, details if details is not None else ""))
    return pairs


def _parse_json(value, fallback):
    if value is None:
        return fallback
    if isinstance(value, type(fallback)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return fallback
    return fallback


def _norm_key(value: Any) -> str:
    return str(value or "").strip().lower()


def _lookup_maps(classifications: dict) -> dict[str, dict[str, tuple[str, str]]]:
    """column_name → {normalized_value → (code, definition)}.

    Only dimensions with at least one non-empty code or definition are
    returned — seed-only / unfilled lists do not get Code/Definition columns.
    """
    out: dict[str, dict[str, tuple[str, str]]] = {}
    if not isinstance(classifications, dict):
        return out
    for name, codes in classifications.items():
        if not name:
            continue
        mapping: dict[str, tuple[str, str]] = {}
        for entry in _normalize_classification_values(codes):
            key = _norm_key(entry.get("value"))
            if not key or key in mapping:
                continue
            mapping[key] = (
                str(entry.get("code") or "").strip(),
                str(entry.get("definition") or "").strip(),
            )
        if mapping and any(code or definition for code, definition in mapping.values()):
            out[str(name)] = mapping
    return out


# Occupation / industry header helpers still drive NCO/NIC export branding.
_OCCUPATION_ID_TOKENS = frozenset({"id", "code", "number", "no", "num", "key"})

NCO_CODE_HEADER = "NCO 2015 codes"
NCO_DEF_HEADER = "NCO definition"
LGD_CODE_HEADER = "LGD codes"
LGD_DEF_HEADER = "LGD definition"
GENERIC_CODE_HEADER = "Code"
GENERIC_DEF_HEADER = "Definition"
_SUGGEST_CATALOGUE_MARKERS = frozenset({"nco_2015", "nic_2008", "nic_2025", "lgd"})
_SUGGEST_STANDARD_MARKERS = _SUGGEST_CATALOGUE_MARKERS | {"manual"}
_SUGGEST_MARKER_HEADERS = {
    "nco_2015": (NCO_CODE_HEADER, NCO_DEF_HEADER),
    "nic_2008": ("NIC 2008 codes", "NIC 2008 definition"),
    "nic_2025": ("NIC 2025 codes", "NIC 2025 definition"),
    "lgd": (LGD_CODE_HEADER, LGD_DEF_HEADER),
}


def _normalize_classif_col_key(name: str) -> str:
    """Collapse spaces/underscores so Marriage Act ↔ Marriage_Act."""
    return re.sub(r"[\s_\-./]+", "", str(name or "").lower())


def _is_occupation_column(name: str) -> bool:
    raw = str(name or "")
    if re.search(r"occupat", raw, re.IGNORECASE):
        return True
    tokens = [t for t in re.split(r"[^a-z]+", raw.lower()) if t]
    if "job" not in tokens and "jobs" not in tokens:
        return False
    return not any(t in _OCCUPATION_ID_TOKENS for t in tokens)


def _is_industry_column(name: str) -> bool:
    raw = str(name or "")
    if not raw or _is_occupation_column(raw):
        return False
    if re.search(r"\bnic\b", raw, re.IGNORECASE):
        return True
    if re.search(r"industr", raw, re.IGNORECASE):
        return True
    if re.search(r"economic[\s_-]*activ", raw, re.IGNORECASE):
        return True
    tokens = [t for t in re.split(r"[^a-z0-9]+", raw.lower()) if t]
    return any(t in {"industry", "industries", "activity", "activities", "nic"} for t in tokens)


def _active_classification_headers() -> tuple[str, str]:
    """Headers from the selected standard config; NCO literals preserved by config."""
    try:
        from app.services.classification.nco_matching import get_active_config

        cfg = get_active_config()
        return cfg.header_code, cfg.header_definition
    except Exception:
        return NCO_CODE_HEADER, NCO_DEF_HEADER


_STANDARD_CODE_INDEX: Optional[dict[str, dict[str, set[str]]]] = None


def _standard_code_index() -> dict[str, dict[str, set[str]]]:
    """``config id → {code → {lowercased titles}}`` from the bundled reference files."""
    global _STANDARD_CODE_INDEX
    if _STANDARD_CODE_INDEX is not None:
        return _STANDARD_CODE_INDEX
    import csv
    import os

    from app.services.classification.standard_config import all_bundled_configs
    from app.services.standards.classification_standards import _DATA_DIR

    index: dict[str, dict[str, set[str]]] = {}
    for cfg in all_bundled_configs():
        codes: dict[str, set[str]] = {}

        def _add(code: Any, title: Any) -> None:
            c = str(code or "").strip()
            if c:
                codes.setdefault(c, set()).add(_norm_key(title))

        try:
            if cfg.hierarchy_nodes_filename:
                path = os.path.join(_DATA_DIR, cfg.hierarchy_nodes_filename)
                with open(path, encoding="utf-8") as fh:
                    for node in json.load(fh) or []:
                        if isinstance(node, dict):
                            _add(node.get("code"), node.get("title"))
            elif cfg.concordance_filename:
                path = os.path.join(_DATA_DIR, cfg.concordance_filename)
                with open(path, encoding="utf-8-sig", newline="") as fh:
                    for row in csv.DictReader(fh):
                        _add(row.get("Division_Code"), row.get("Division_Title"))
                        _add(row.get("SubDivision_Code"), row.get("SubDivision_Title"))
                        _add(row.get("Group_Code"), row.get("Group_Title"))
                        _add(row.get("Family_Code"), row.get("Family_Title"))
                        _add(row.get("NCO_2015_Code"), row.get("Occupation_Title"))
        except Exception:
            codes = {}
        if codes:
            index[cfg.id] = codes
    _STANDARD_CODE_INDEX = index
    return index


def _classification_headers_from_codes(
    mapping: Optional[dict[str, tuple[str, str]]],
) -> Optional[tuple[str, str]]:
    """Headers of the standard the column's filled codes belong to.

    A code + matching definition scores 2. A known code alone scores 1 only
    when the code is longer than one character — single-digit / single-letter
    codes (Sex ``1``, NIC section ``H``) are too ambiguous to brand a column
    unless the definition also matches a bundled title. Ties prefer the
    active standard, then bundled order. None when nothing matches.
    """
    if not mapping:
        return None
    pairs = [
        (str(code or "").strip(), definition)
        for code, definition in mapping.values()
        if str(code or "").strip() not in ("", "-")
    ]
    if not pairs:
        return None
    scores: dict[str, int] = {}
    for cfg_id, codes in _standard_code_index().items():
        score = 0
        for code, definition in pairs:
            titles = codes.get(code)
            if titles is None:
                continue
            if _norm_key(definition) in titles:
                score += 2
            elif len(code) > 1:
                # Ambiguous short codes (NCO division "1", NIC section "A")
                # must not brand Sex / Marriage Act as NCO/NIC.
                score += 1
        if score:
            scores[cfg_id] = score
    if not scores:
        return None
    best = max(scores.values())
    tied = [cfg_id for cfg_id, s in scores.items() if s == best]
    try:
        from app.services.classification.nco_matching import get_active_config
        from app.services.classification.standard_config import get_config

        active = get_active_config()
        chosen = active if active.id in tied else get_config(tied[0])
        return (chosen.header_code, chosen.header_definition) if chosen else None
    except Exception:
        return None


def _is_classification_column(name: str) -> bool:
    return _is_occupation_column(name) or _is_industry_column(name)


# Integrated standards: (predicate, code_header, def_header). Order matters —
# first match wins. Classification headers resolve from the column's codes,
# else the active standard.
STANDARD_COLUMN_HEADERS: tuple[tuple[Any, str, str], ...] = (
    (_is_classification_column, NCO_CODE_HEADER, NCO_DEF_HEADER),
)


def _standard_headers_for(
    col: str,
    mapping: Optional[dict[str, tuple[str, str]]] = None,
) -> Optional[tuple[str, str]]:
    for predicate, code_hdr, def_hdr in STANDARD_COLUMN_HEADERS:
        if predicate(col):
            if predicate is _is_classification_column or predicate == _is_classification_column:
                return _classification_headers_from_codes(mapping) or _active_classification_headers()
            return code_hdr, def_hdr
    return None


def _is_standard_column(col: str) -> bool:
    return _standard_headers_for(col) is not None


def _generic_bracket_headers(col: str) -> tuple[str, str]:
    leaf = str(col or "").strip() or "column"
    return f"{GENERIC_CODE_HEADER} ({leaf})", f"{GENERIC_DEF_HEADER} ({leaf})"


def _normalize_suggest_standard(value: Any) -> str:
    key = str(value or "").strip().lower()
    return key if key in _SUGGEST_STANDARD_MARKERS else ""


def _winning_suggest_standard(codes: Any) -> str:
    """Most common valid marker. Suggest beats manual; stored order breaks Suggest ties."""
    counts: dict[str, int] = {}
    first_index: dict[str, int] = {}
    for index, entry in enumerate(_normalize_classification_values(codes)):
        marker = _normalize_suggest_standard(
            entry.get("suggest_standard") if isinstance(entry, dict) else ""
        )
        if not marker:
            continue
        counts[marker] = counts.get(marker, 0) + 1
        first_index.setdefault(marker, index)
    if not counts:
        return ""
    best = max(counts.values())
    tied = [marker for marker, count in counts.items() if count == best]
    suggest_tied = [marker for marker in tied if marker != "manual"]
    if suggest_tied:
        return min(suggest_tied, key=lambda marker: first_index[marker])
    return "manual"


def _headers_for_suggest_marker(marker: str) -> Optional[tuple[str, str]]:
    return _SUGGEST_MARKER_HEADERS.get(marker)


def _unique_header(base: str, taken: set[str]) -> str:
    if base not in taken:
        return base
    n = 2
    while f"{base} ({n})" in taken:
        n += 1
    return f"{base} ({n})"


def _header_matches_preferred(name: str, preferred: str) -> bool:
    if name == preferred:
        return True
    return bool(re.fullmatch(re.escape(preferred) + r" \(\d+\)", name))


def _lookups_by_norm(
    classifications: dict,
) -> dict[str, dict[str, tuple[str, str]]]:
    raw_lookups = _lookup_maps(classifications)
    out: dict[str, dict[str, tuple[str, str]]] = {}
    for name, mapping in raw_lookups.items():
        nk = _normalize_classif_col_key(name)
        if nk and nk not in out:
            out[nk] = mapping
    return out


def _codes_by_norm(classifications: dict) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not isinstance(classifications, dict):
        return out
    for name, codes in classifications.items():
        nk = _normalize_classif_col_key(name)
        if nk and nk not in out:
            out[nk] = codes
    return out


def _classified_table_cols(
    columns: list[str],
    lookups_by_norm: dict[str, dict[str, tuple[str, str]]],
) -> list[str]:
    """Table leaf names that have a filled classification lookup."""
    out: list[str] = []
    for col in columns:
        if lookups_by_norm.get(_normalize_classif_col_key(col)):
            out.append(col)
    return out


def _unmarked_lgd_from_values(codes: Any) -> bool:
    """True when raw stored labels pass the shared LGD chip probe."""
    try:
        from app.services.classification.lgd_column_probe import (
            probe_lgd_column_values,
        )
        return bool(probe_lgd_column_values(codes).get("lgd_matchable"))
    except Exception:
        return False


def _preferred_pair_bases(
    col: str,
    *,
    bracket_generics: bool = True,
    mapping: Optional[dict[str, tuple[str, str]]] = None,
    codes: Any = None,
) -> tuple[str, str]:
    """Preferred Code/Definition header bases before uniquify.

    Integrated standards keep branded LGD/NCO/NIC headers. Manual / Fill-with-AI
    columns always use ``Code ({leaf})`` / ``Definition ({leaf})``.
    ``bracket_generics`` is kept for call-site compatibility (always treated as True).

    Column leaf names that are not Industry/Occupation (e.g. ``Description``) still
    get NIC/NCO branded headers when the filled codes match a bundled standard.

    A stored ``suggest_standard`` marker overrides that legacy branding:
    Suggest markers keep the matching branded headers, ``manual`` uses generic
    headers. Unmarked LGD branding uses the shared value probe, not the header.
    """
    _ = bracket_generics
    marker = _winning_suggest_standard(codes)
    if marker == "manual":
        return _generic_bracket_headers(col)
    marked = _headers_for_suggest_marker(marker)
    if marked:
        return marked
    std = _standard_headers_for(col, mapping)
    if std:
        return std
    if _unmarked_lgd_from_values(codes):
        return LGD_CODE_HEADER, LGD_DEF_HEADER
    # Codes may belong to NIC/NCO even when the leaf is not named Industry/Occupation.
    from_codes = _classification_headers_from_codes(mapping)
    if from_codes:
        return from_codes
    return _generic_bracket_headers(col)


def _pair_already_present(
    col: str,
    columns: list[str],
    code_base: str,
    def_base: str,
    mapping: Optional[dict[str, tuple[str, str]]] = None,
) -> bool:
    """True when this column's enrichment pair is already in the grid.

    Matches preferred bases (incl. ``Code (2)`` variants), legacy mid-table
    inserts, and ``{col} Code`` synonyms — not an unrelated pair for another
    classified column.
    """
    try:
        i = columns.index(col)
    except ValueError:
        return False

    synonyms = {
        (code_base, def_base),
        (f"{col} Code", f"{col} Definition"),
        (f"{col}_Code", f"{col}_Definition"),
        _generic_bracket_headers(col),
    }
    for std in {_standard_headers_for(col), _standard_headers_for(col, mapping)}:
        if std:
            synonyms.add(std)
            synonyms.add((std[0], GENERIC_DEF_HEADER))

    def _matches_pair(left: str, right: str) -> bool:
        if (left, right) in synonyms:
            return True
        if _header_matches_preferred(left, code_base) and _header_matches_preferred(
            right, def_base
        ):
            return True
        return False

    if i + 2 < len(columns) and _matches_pair(columns[i + 1], columns[i + 2]):
        return True

    for j in range(len(columns) - 1):
        if _matches_pair(columns[j], columns[j + 1]):
            return True
    return False


def append_code_definition_columns(
    columns: list[str],
    rows: list[dict],
    classifications: dict,
) -> tuple[list[str], list[dict]]:
    """Append Code / Definition pairs at the end for classified columns.

    Original column order is preserved. Values are filled by matching each
    row's source cell against the classification code list (case-insensitive).
    Classification keys match leaf names after normalizing spaces/underscores.
    Headers: branded LGD / NCO / NIC when the column name or filled codes match
    an integrated standard; otherwise ``Code ({col})`` / ``Definition ({col})``.
    """
    lookups_by_norm = _lookups_by_norm(classifications)
    codes_by_norm = _codes_by_norm(classifications)
    if not lookups_by_norm or not columns:
        return columns, rows

    classified = _classified_table_cols(columns, lookups_by_norm)
    if not classified:
        return columns, rows

    enrich_cols: list[str] = []
    planned: dict[str, tuple[str, str]] = {}
    taken = set(columns)
    for col in classified:
        col_key = _normalize_classif_col_key(col)
        col_mapping = lookups_by_norm[col_key]
        code_base, def_base = _preferred_pair_bases(
            col, mapping=col_mapping, codes=codes_by_norm.get(col_key),
        )
        if _pair_already_present(col, columns, code_base, def_base, col_mapping):
            continue
        code_name = _unique_header(code_base, taken)
        def_name = _unique_header(def_base, taken | {code_name})
        enrich_cols.append(col)
        planned[col] = (code_name, def_name)
        taken.add(code_name)
        taken.add(def_name)
    if not enrich_cols:
        return columns, rows

    from app.services.catalogue.row_storage import cell_at, set_cell

    new_columns = list(columns)
    # First index of each enrich leaf (classification targets are unique names).
    col_index = {c: i for i, c in enumerate(columns)}
    for col in enrich_cols:
        code_name, def_name = planned[col]
        new_columns.append(code_name)
        new_columns.append(def_name)

    new_rows: list[dict] = []
    for row in rows:
        out = dict(row)
        for ei, col in enumerate(enrich_cols):
            mapping = lookups_by_norm[_normalize_classif_col_key(col)]
            src_idx = col_index.get(col, -1)
            raw_val = cell_at(out, columns, src_idx) if src_idx >= 0 else None
            code, definition = mapping.get(_norm_key(raw_val), ("", ""))
            code_idx = len(columns) + ei * 2
            set_cell(out, new_columns, code_idx, code)
            set_cell(out, new_columns, code_idx + 1, definition)
        new_rows.append(out)
    return new_columns, new_rows


def _district_codes_from_classifications(classifications: dict) -> list:
    """District code list; match key via normalize (District ↔ district)."""
    if not isinstance(classifications, dict):
        return []
    want = _normalize_classif_col_key(_TITLE_PLACE_COLUMN)
    for name, codes in classifications.items():
        if _normalize_classif_col_key(str(name)) != want:
            continue
        if isinstance(codes, list):
            return codes
        return list(codes or [])
    return []


def _district_value_labels(classifications: dict) -> dict[str, str]:
    """normalized value → steward display value for filled District codes."""
    out: dict[str, str] = {}
    raw = _district_codes_from_classifications(classifications)
    for entry in _normalize_classification_values(raw):
        value = str(entry.get("value") or "").strip()
        code = str(entry.get("code") or "").strip()
        definition = str(entry.get("definition") or "").strip()
        if not value or (not code and not definition):
            continue
        key = _norm_key(value)
        if key and key not in out:
            out[key] = value
    return out


def _place_from_text(raw: Any) -> Optional[str]:
    """Extract a place label from a title/geography string (no classification required)."""
    place = _candidate_from_title(str(raw or ""))
    if place:
        return place
    text = str(raw or "").strip()
    if not text:
        return None
    # Per-district folders are often titled just "West" / "Central".
    if is_delhi_area_short_form(text):
        return text
    folded = _norm_key(text)
    # "West — Marriage …" (place first)
    for sep in (" — ", " – ", " - ", "—", "–"):
        if sep in text:
            head = text.split(sep, 1)[0].strip()
            if head and is_delhi_area_short_form(head):
                return head
    if folded and is_delhi_area_short_form(folded):
        return text.strip()
    return None


def resolve_export_title_place(
    table_title: Any,
    group: Optional[dict],
    classifications: dict,
) -> Optional[str]:
    """Pick District label for export inject (canonical steward value when known).

    Only resolves when classifications already have filled District codes
    (Suggest LGD / Save). Order: dataset title → group title → geography →
    single filled District entry. Multiple District values require a
    title/geography match — no guessing and no live LGD lookup.
    """
    labels = _district_value_labels(classifications)
    if not labels:
        return None

    def _match_place(raw: Any) -> Optional[str]:
        place = _place_from_text(raw)
        if place and _norm_key(place) in labels:
            return labels[_norm_key(place)]
        folded = _norm_key(raw)
        if folded in labels:
            return labels[folded]
        # Group folders: "West — Marriage …" leading label vs steward list.
        if folded:
            for key, display in labels.items():
                if not folded.startswith(key):
                    continue
                if len(folded) == len(key):
                    return display
                nxt = folded[len(key)]
                if nxt in " \t—–-,|/":
                    return display
        return None

    found = _match_place(table_title)
    if found:
        return found

    group = group or {}
    for text in (group.get("title"), group.get("geography")):
        found = _match_place(text)
        if found:
            return found

    if len(labels) == 1:
        return next(iter(labels.values()))
    return None


def inject_title_place_column(
    columns: list[str],
    rows: list[dict],
    classifications: dict,
    title: Any,
    group: Optional[dict] = None,
) -> tuple[list[str], list[dict], dict]:
    """Project a title-derived District leaf when steward District LGD is saved.

    Returns ``(columns, rows, classifications)`` unchanged when codes were never
    filled in Classify — download does not invent LGD codes.
    """
    cls = classifications or {}
    if any(str(c or "").strip().lower() == "district" for c in (columns or [])):
        return columns, rows, cls
    place = resolve_export_title_place(title, group, cls)
    if not place:
        return columns, rows, cls
    labels = _district_value_labels(cls)
    key = _norm_key(place)
    if key not in labels:
        return columns, rows, cls
    from app.services.catalogue.row_storage import set_cell

    display = labels[key]
    new_columns = list(columns or []) + [_TITLE_PLACE_COLUMN]
    new_idx = len(new_columns) - 1
    new_rows: list[dict] = []
    for row in rows or []:
        out = dict(row)
        set_cell(out, new_columns, new_idx, display)
        new_rows.append(out)
    return new_columns, new_rows, cls


def _leaf_names_from_schema_columns(columns: list) -> list[str]:
    names: list[str] = []
    for i, col in enumerate(columns or []):
        if isinstance(col, str):
            names.append(col or f"column_{i + 1}")
        elif isinstance(col, dict):
            names.append(str(col.get("name") or f"column_{i + 1}"))
        else:
            names.append(f"column_{i + 1}")
    return names


def _schema_column_objects(schema: Any) -> list[dict]:
    """Normalize columns_schema JSON into ordered column dicts with header_path."""
    parsed = _parse_json(schema, {})
    if isinstance(parsed, list):
        cols = parsed
        raw_header_rows = None
    elif isinstance(parsed, dict):
        cols = parsed.get("columns") or []
        raw_header_rows = parsed.get("raw_header_rows")
    else:
        return []
    out: list[dict] = []
    for i, col in enumerate(cols):
        if isinstance(col, str):
            name = col or f"column_{i + 1}"
            out.append({"name": name, "header_path": [name], "header_group": None})
            continue
        if not isinstance(col, dict):
            name = f"column_{i + 1}"
            out.append({"name": name, "header_path": [name], "header_group": None})
            continue
        name = str(col.get("name") or f"column_{i + 1}")
        path = col.get("header_path")
        if isinstance(path, (list, tuple)) and path:
            header_path = [str(p).strip() for p in path if str(p).strip()] or [name]
        else:
            header_path = [name]
        group = col.get("header_group")
        out.append({
            "name": name,
            "header_path": header_path,
            "header_group": str(group).strip() if group else None,
        })
    # Prefer stored header_path; if paths are leaf-only but raw_header_rows exist,
    # rebuild paths (same as publish-time build_columns_schema).
    if raw_header_rows and out:
        from app.services.ingestion.wizard.table_export import _paths_from_raw_header_rows

        names = _leaf_names_from_schema_columns(out)
        from_raw = _paths_from_raw_header_rows(raw_header_rows, names)
        if from_raw is not None:
            for i, path in enumerate(from_raw):
                if i < len(out):
                    out[i]["header_path"] = path
                    if len(path) >= 2 and not out[i].get("header_group"):
                        out[i]["header_group"] = path[0]
    return out


def _rows_from_dataset(conn, dataset_id: str) -> list[dict]:
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("""
            SELECT row_data
            FROM dataset_rows
            WHERE dataset_id = %s
            ORDER BY row_index ASC NULLS LAST, id ASC
        """, (dataset_id,))
        raw_rows = [r["row_data"] for r in cur.fetchall()]

    rows: list[dict] = []
    for raw in raw_rows:
        data = _parse_json(raw, {})
        if not isinstance(data, dict):
            data = {"value": data}
        rows.append(data)
    return rows


def _columns_from_row_key_walk(rows: list[dict]) -> list[str]:
    """Legacy fallback when columns_schema was never persisted."""
    from app.services.catalogue.row_storage import is_pos_key

    columns: list[str] = []
    seen: set[str] = set()
    for data in rows:
        if not isinstance(data, dict):
            continue
        for k in data.keys():
            sk = str(k)
            if is_pos_key(sk) or sk in seen:
                continue
            seen.add(sk)
            columns.append(sk)
    return columns


def _try_read_source_excel_bytes(source_excel: Optional[str]) -> Optional[bytes]:
    """Best-effort load of publish-time source_excel for legacy downloads."""
    url = (source_excel or "").strip()
    if not url:
        return None
    try:
        from urllib.parse import unquote, urlparse
        from pathlib import Path

        if url.startswith("file://"):
            parsed = urlparse(url)
            path = Path(unquote(parsed.path))
            # Windows: file:///C:/... → path may start with /
            if path.as_posix().startswith("/") and len(path.parts) > 1 and path.parts[0] == "/":
                # Keep as-is on POSIX; on Windows Path(" /C:/...") needs strip
                if len(str(path)) > 2 and str(path)[2] == ":":
                    path = Path(str(path)[1:])
            if path.is_file():
                return path.read_bytes()
        if url.startswith("gs://"):
            from google.cloud import storage as gcs

            # gs://bucket/key
            rest = url[5:]
            bucket_name, _, key = rest.partition("/")
            if not bucket_name or not key:
                return None
            client = gcs.Client()
            return client.bucket(bucket_name).blob(key).download_as_bytes()
        # Relative object key under local store
        if not url.startswith("http"):
            from app.storage.local import LocalFileStore

            path = LocalFileStore().resolve_path(url)
            if path.is_file():
                return path.read_bytes()
    except Exception:
        return None
    return None


def _table_from_source_excel_bytes(
    xlsx_bytes: bytes,
    *,
    title: str,
    table_id: str,
    dataset_id: str,
) -> Optional[dict]:
    """Rebuild a Preview-like table dict from a published source workbook."""
    try:
        import openpyxl
        from io import BytesIO

        wb = openpyxl.load_workbook(BytesIO(xlsx_bytes), data_only=True)
        ws = wb.active
        if ws.max_row is None or ws.max_column is None or ws.max_column < 1:
            return None
        # Treat first row as flat headers when we cannot recover merges easily;
        # prefer using columns_schema when available. This path is legacy only.
        headers = []
        for c in range(1, ws.max_column + 1):
            val = ws.cell(1, c).value
            headers.append(str(val).strip() if val is not None else f"column_{c}")
        rows: list[dict] = []
        for r in range(2, (ws.max_row or 1) + 1):
            row = {}
            empty = True
            for c, name in enumerate(headers, start=1):
                v = ws.cell(r, c).value
                if v is not None and str(v).strip() != "":
                    empty = False
                row[name] = v
            if not empty:
                rows.append(row)
        return {
            "title": title,
            "table_id": table_id,
            "id": dataset_id,
            "columns": [{"name": h, "header_path": [h]} for h in headers],
            "rows": rows,
        }
    except Exception:
        return None


def _schema_header_depth(schema_cols: list[dict]) -> int:
    depth = 1
    for col in schema_cols or []:
        path = col.get("header_path") if isinstance(col, dict) else None
        if isinstance(path, (list, tuple)) and path:
            depth = max(depth, len(path))
    return depth


def _is_stub_index_row(values: list[Any], width: int) -> bool:
    """True when a row is entirely 1..width (column-number stub under headers)."""
    if width <= 0 or len(values) < width:
        return False
    for i in range(width):
        v = values[i]
        if v is None or str(v).strip() == "":
            return False
        try:
            n = int(float(str(v).strip()))
        except (TypeError, ValueError):
            return False
        if n != i + 1:
            return False
    return True


def _norm_compare_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            f = float(value)
            if f.is_integer():
                return str(int(f))
            return f"{f:.6g}"
        except (TypeError, ValueError):
            pass
    text = str(value).strip()
    try:
        f = float(text.replace(",", ""))
        if f.is_integer():
            return str(int(f))
        return f"{f:.6g}"
    except (TypeError, ValueError):
        return text.casefold()


def _pick_data_worksheet(wb: Any):
    """Prefer the first non-Metadata/NMDS sheet."""
    skip = {"metadata", "nmds"}
    for name in wb.sheetnames:
        if str(name or "").strip().casefold() in skip:
            continue
        return wb[name]
    return wb.active


def _rebuild_rows_from_source_excel_positional(
    xlsx_bytes: bytes,
    schema_cols: list[dict],
    stored_rows: list[dict],
) -> Optional[list[dict]]:
    """Rebuild ``__iN`` rows from pre-enrichment source_excel by column index.

    On any sanity failure returns None so the caller keeps collapsed rows.
    """
    from app.services.catalogue.row_storage import (
        leaf_names_have_duplicates,
        pos_key,
        row_has_positional_keys,
        row_to_positional_dict,
        unique_leaf_mask,
    )

    leaf_names = _leaf_names_from_schema_columns(schema_cols)
    n = len(leaf_names)
    if n <= 0 or not leaf_names_have_duplicates(leaf_names):
        return None
    if stored_rows and all(
        row_has_positional_keys(r, n) for r in stored_rows if isinstance(r, dict)
    ):
        return None

    try:
        import openpyxl
        from io import BytesIO

        wb = openpyxl.load_workbook(BytesIO(xlsx_bytes), data_only=True)
        ws = _pick_data_worksheet(wb)
        if ws is None or ws.max_row is None or ws.max_column is None:
            return None
        if int(ws.max_column) < n:
            print(
                f"[group-export] source_excel width {ws.max_column} < schema {n}; "
                "keeping collapsed rows"
            )
            return None

        header_depth = _schema_header_depth(schema_cols)
        start = header_depth + 1
        # Skip column-index stub row (1..n) when present.
        stub_vals = [ws.cell(start, c).value for c in range(1, n + 1)]
        if _is_stub_index_row(stub_vals, n):
            start += 1

        rebuilt: list[dict] = []
        for r in range(start, int(ws.max_row) + 1):
            vals = [ws.cell(r, c).value for c in range(1, n + 1)]
            if all(v is None or str(v).strip() == "" for v in vals):
                continue
            rebuilt.append(row_to_positional_dict(vals, leaf_names))

        stored_n = len(stored_rows or [])
        # Allow empty-row trimming: rebuilt may be slightly smaller.
        if stored_n and abs(len(rebuilt) - stored_n) > max(2, stored_n // 10):
            print(
                f"[group-export] source_excel row count {len(rebuilt)} vs stored "
                f"{stored_n}; keeping collapsed rows"
            )
            return None
        if not rebuilt:
            return None

        # Type/value sanity on unique-name columns across a few rows.
        mask = unique_leaf_mask(leaf_names)
        unique_idxs = [i for i, ok in enumerate(mask) if ok]
        if unique_idxs and stored_rows:
            disagreements = 0
            checked = 0
            for i, stored in enumerate(stored_rows[: min(5, len(stored_rows), len(rebuilt))]):
                if not isinstance(stored, dict):
                    continue
                fresh = rebuilt[i]
                for ui in unique_idxs[:6]:
                    name = leaf_names[ui]
                    left = _norm_compare_cell(stored.get(name))
                    right = _norm_compare_cell(fresh.get(pos_key(ui)))
                    if not left and not right:
                        continue
                    checked += 1
                    if left != right:
                        disagreements += 1
            if checked >= 3 and disagreements > checked // 2:
                print(
                    "[group-export] source_excel unique-column mismatch; "
                    "keeping collapsed rows"
                )
                return None
        return rebuilt
    except Exception as exc:
        print(f"[group-export] source_excel rebuild failed: {exc}")
        return None


def _dataset_export_table(conn, ds: dict) -> dict:
    """Build the Preview-faithful table dict for one published dataset.

    Prefer ``columns_schema`` (ordered + header_path). Fall back to source_excel
    then JSONB key-walk for older publishes.
    """
    from app.services.catalogue.row_storage import (
        leaf_names_have_duplicates,
        row_has_positional_keys,
    )

    dataset_id = str(ds["dataset_id"])
    title = ds.get("title") or dataset_id
    table_id = ds.get("table_id") or dataset_id
    rows = _rows_from_dataset(conn, dataset_id)

    schema_cols = _schema_column_objects(ds.get("columns_schema"))
    if schema_cols:
        leaf_names = _leaf_names_from_schema_columns(schema_cols)
        n = len(leaf_names)
        needs_rebuild = leaf_names_have_duplicates(leaf_names) and (
            not rows
            or any(
                isinstance(r, dict) and not row_has_positional_keys(r, n)
                for r in rows
            )
        )
        if needs_rebuild:
            xlsx = _try_read_source_excel_bytes(ds.get("source_excel"))
            if xlsx:
                rebuilt = _rebuild_rows_from_source_excel_positional(
                    xlsx, schema_cols, rows,
                )
                if rebuilt is not None:
                    rows = rebuilt
        return {
            "title": title,
            "table_id": table_id,
            "id": dataset_id,
            "columns": schema_cols,
            "rows": rows,
            "_leaf_names": leaf_names,
        }

    xlsx = _try_read_source_excel_bytes(ds.get("source_excel"))
    if xlsx:
        rebuilt = _table_from_source_excel_bytes(
            xlsx, title=title, table_id=table_id, dataset_id=dataset_id,
        )
        if rebuilt and rebuilt.get("columns"):
            rebuilt["_leaf_names"] = _leaf_names_from_schema_columns(rebuilt["columns"])
            if not rebuilt.get("rows") and rows:
                rebuilt["rows"] = rows
            return rebuilt

    leaf_names = _columns_from_row_key_walk(rows)
    return {
        "title": title,
        "table_id": table_id,
        "id": dataset_id,
        "columns": [{"name": n, "header_path": [n]} for n in leaf_names],
        "rows": rows,
        "_leaf_names": leaf_names,
    }


def _columns_and_rows_from_dataset(conn, dataset_id: str) -> tuple[list[str], list[dict]]:
    """Legacy helper: leaf names + rows (tests / callers that need flat names)."""
    rows = _rows_from_dataset(conn, dataset_id)
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "SELECT columns_schema, source_excel, title, table_id FROM datasets WHERE dataset_id = %s",
            (dataset_id,),
        )
        ds = cur.fetchone() or {}
    table = _dataset_export_table(
        conn,
        {
            "dataset_id": dataset_id,
            "columns_schema": ds.get("columns_schema"),
            "source_excel": ds.get("source_excel"),
            "title": ds.get("title"),
            "table_id": ds.get("table_id"),
        },
    )
    return list(table.get("_leaf_names") or _leaf_names_from_schema_columns(table.get("columns") or [])), rows


def _classification_list_filled(codes: Any) -> bool:
    """True when any entry has a non-empty code or definition."""
    for entry in _normalize_classification_values(codes):
        if str(entry.get("code") or "").strip() or str(entry.get("definition") or "").strip():
            return True
    return False


def _merge_classifications(primary: dict, fallback: dict) -> dict:
    """Merge dataset + group classification maps for export.

    Same dimension under ``Marriage Act`` / ``Marriage_Act`` is one key
    (normalized). Prefer a list that has filled codes/definitions; when both
    are filled, prefer the dataset (primary). Empty seed lists on the dataset
    must not wipe steward-filled group lists.
    """
    # norm_key → (display_name, codes)
    by_norm: dict[str, tuple[str, Any]] = {}

    def _consider(name: Any, codes: Any, *, prefer_if_tied: bool) -> None:
        if not name or not codes:
            return
        nk = _normalize_classif_col_key(str(name))
        if not nk:
            return
        filled = _classification_list_filled(codes)
        if nk not in by_norm:
            by_norm[nk] = (str(name), codes)
            return
        prev_name, prev_codes = by_norm[nk]
        prev_filled = _classification_list_filled(prev_codes)
        if filled and not prev_filled:
            by_norm[nk] = (str(name), codes)
        elif filled and prev_filled and prefer_if_tied:
            by_norm[nk] = (str(name), codes)
        elif not filled and not prev_filled and prefer_if_tied:
            by_norm[nk] = (str(name), codes)
        else:
            # Keep previous (typically group filled, or earlier display name).
            _ = prev_name

    # Group / fallback first, then dataset / primary (wins when both filled).
    for name, codes in (fallback or {}).items():
        _consider(name, codes, prefer_if_tied=False)
    for name, codes in (primary or {}).items():
        _consider(name, codes, prefer_if_tied=True)

    return {display: codes for display, codes in by_norm.values()}


def _union_filled_dataset_classifications(datasets: list[dict]) -> dict:
    """Merge classifications from every dataset in a folder group (filled wins)."""
    merged: dict = {}
    for ds in datasets or []:
        ds_cls = _parse_json(ds.get("classifications"), {})
        if not isinstance(ds_cls, dict) or not ds_cls:
            continue
        merged = _merge_classifications(ds_cls, merged)
    return merged


def _load_group_and_datasets(conn, metadata_id: str) -> Optional[tuple[dict, list[dict]]]:
    """Load one metadata group and its linked datasets (with table_ids fallback)."""
    mid = (metadata_id or "").strip()
    if not mid:
        return None

    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("""
            SELECT metadata_id, title, description, product, category, geography,
                   frequency, time_period, data_source, last_updated_date,
                   future_release, key_statistics, remarks, sector, theme,
                   classifications, nmds_concepts, table_ids
            FROM metadata_groups
            WHERE metadata_id = %s
        """, (mid,))
        group = cur.fetchone()
        if not group:
            return None
        group = dict(group)
        cur.execute("""
            SELECT dataset_id, title, table_id, classifications,
                   columns_schema, source_excel
            FROM datasets
            WHERE metadata_id = %s
            ORDER BY title ASC NULLS LAST, dataset_id ASC
        """, (mid,))
        datasets = [dict(r) for r in cur.fetchall()]
        # Fallback: older rows may list table_ids on the group but miss metadata_id
        # on some datasets — still include every id from the release inventory.
        linked_ids = {str(d["dataset_id"]) for d in datasets}
        raw_ids = group.get("table_ids") or []
        if isinstance(raw_ids, str):
            try:
                raw_ids = json.loads(raw_ids)
            except json.JSONDecodeError:
                raw_ids = []
        missing = [
            str(i).strip()
            for i in (raw_ids or [])
            if str(i).strip() and str(i).strip() not in linked_ids
        ]
        if missing:
            cur.execute("""
                SELECT dataset_id, title, table_id, classifications,
                       columns_schema, source_excel
                FROM datasets
                WHERE dataset_id = ANY(%s)
                ORDER BY title ASC NULLS LAST, dataset_id ASC
            """, (missing,))
            for row in cur.fetchall():
                d = dict(row)
                if str(d["dataset_id"]) not in linked_ids:
                    datasets.append(d)
                    linked_ids.add(str(d["dataset_id"]))

    seen_ds: set[str] = set()
    unique_datasets: list[dict] = []
    for d in datasets:
        did = str(d.get("dataset_id") or "")
        if not did or did in seen_ds:
            continue
        seen_ds.add(did)
        unique_datasets.append(d)
    return group, unique_datasets


def _write_group_tables_to_zip(
    zf: zipfile.ZipFile,
    conn,
    group: dict,
    datasets: list[dict],
    *,
    path_prefix: str,
    used_names: set[str],
) -> None:
    """Append one group's enriched table workbooks into an open ZIP."""
    group_cls = _parse_json(group.get("classifications"), {})
    if not isinstance(group_cls, dict):
        group_cls = {}
    # Sibling datasets may hold filled District / AI lists the group JSON lacks —
    # union once so every table in the folder can inject LGD + Code/Definition.
    group_export_cls = _merge_classifications(
        _union_filled_dataset_classifications(datasets),
        group_cls,
    )
    metadata_pairs = _metadata_pairs_from_group(group)
    nmds_pairs = _nmds_pairs_from_raw(group.get("nmds_concepts"))
    prefix = path_prefix or ""

    for ds in datasets:
        base = _dataset_export_table(conn, ds)
        leaf_names = list(
            base.pop("_leaf_names", None)
            or _leaf_names_from_schema_columns(base.get("columns") or [])
        )
        rows = list(base.get("rows") or [])
        ds_cls = _parse_json(ds.get("classifications"), {})
        if not isinstance(ds_cls, dict):
            ds_cls = {}
        classifications = _merge_classifications(ds_cls, group_export_cls)
        # Capture length before title-place inject so District + LGD cols append
        # to export_columns (base schema has no synthetic District leaf).
        orig_leaf_count = len(leaf_names)
        table_title = base.get("title") or ds.get("title") or ""
        leaf_names, rows, classifications = inject_title_place_column(
            leaf_names, rows, classifications, table_title, group=group,
        )
        new_leaf_names, rows = append_code_definition_columns(
            leaf_names, rows, classifications,
        )
        # Keep base column objects (with header_path) for multi-level headers;
        # append enrichment as single-level columns on the right.
        export_columns = list(base.get("columns") or [])
        for name in new_leaf_names[orig_leaf_count:]:
            export_columns.append({"name": name, "header_path": [name]})
        table = {
            "title": base.get("title") or ds["dataset_id"],
            "table_id": base.get("table_id") or ds["dataset_id"],
            "id": ds["dataset_id"],
            "columns": export_columns,
            "rows": rows,
            # Do not pass raw_header_rows once enrichment columns exist —
            # header_path on column objects drives merges for the full width.
        }
        stem = safe_zip_entry_stem(table, fallback=ds["dataset_id"])
        name = stem
        n = 2
        while f"{prefix}{name}.xlsx".lower() in used_names:
            name = f"{stem[:36]}_{n}"
            n += 1
        arc = f"{prefix}{name}.xlsx"
        used_names.add(arc.lower())
        zf.writestr(
            arc,
            table_to_excel_bytes(
                table,
                metadata_pairs=metadata_pairs,
                nmds_pairs=nmds_pairs,
            ),
        )


def build_groups_download_zip(conn, metadata_ids: list[str]) -> Optional[tuple[bytes, str]]:
    """ZIP every enriched table across one or more published metadata groups.

    Multiple groups → `{group_stem}/{table}.xlsx`. One group → flat `{table}.xlsx`.
    """
    ids: list[str] = []
    seen: set[str] = set()
    for raw in metadata_ids or []:
        mid = str(raw or "").strip()
        if mid and mid not in seen:
            seen.add(mid)
            ids.append(mid)
    if not ids:
        return None

    loaded: list[tuple[str, dict, list[dict]]] = []
    for mid in ids:
        pair = _load_group_and_datasets(conn, mid)
        if pair:
            loaded.append((mid, pair[0], pair[1]))
    if not loaded:
        return None

    nest = len(loaded) > 1
    buf = BytesIO()
    used_names: set[str] = set()
    used_prefixes: set[str] = set()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for mid, group, datasets in loaded:
            prefix = ""
            if nest:
                gstem = safe_zip_download_stem(
                    (group.get("title") or mid).strip() or mid,
                    mid,
                )
                folder = gstem
                n = 2
                while folder.lower() in used_prefixes:
                    folder = f"{gstem[:36]}_{n}"
                    n += 1
                used_prefixes.add(folder.lower())
                prefix = f"{folder}/"
            _write_group_tables_to_zip(
                zf, conn, group, datasets, path_prefix=prefix, used_names=used_names
            )

    first_mid, first_group, _ = loaded[0]
    title = (first_group.get("title") or first_mid).strip() or first_mid
    zip_stem = safe_zip_download_stem(title, first_mid)
    suffix = "_all_tables.zip" if nest else "_tables.zip"
    return buf.getvalue(), f"{zip_stem}{suffix}"


def build_group_download_zip(conn, metadata_id: str) -> Optional[tuple[bytes, str]]:
    """Return (zip_bytes, filename) — only enriched tables for one group."""
    return build_groups_download_zip(conn, [metadata_id])
