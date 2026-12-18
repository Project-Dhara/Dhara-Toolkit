"""Classification code lists: read/rebuild/normalize/persist for the Classify step."""
import json
import re

# Serial / row-index columns are identifiers, not codebook dimensions.
_SERIAL_NAME_HINTS = (
    "sl no", "sl.no", "sl_no", "s.no", "s_no", "serial", "sr no", "sr.no",
    "sr_no", "row no", "row_no", "row#", "#",
)
# TOC / index columns that should never become Classify chips.
# Values-based keep decides free-text vs catalogue match — do not deny
# description/caption headers by name alone.
_NON_CLASSIFICATION_NAME_HINTS = (
    "contents", "content", "page no", "page_no", "page no.", "pageno",
    "page number", "chapter", "particulars", "remarks", "remark", "notes",
    "note", "list of tables", "table of contents",
)
# Row / record identifiers — never classification dimensions.
_IDENTIFIER_COMPACT_NAMES = frozenset({
    "recordid", "rowid", "uuid", "guid", "pk", "id",
})
_IDENTIFIER_NAME_RE = re.compile(
    r"\b(?:record\s*id|row\s*id|uuid|guid)\b|(?:^|_)(?:record_?id|row_?id)(?:_|$)",
    re.I,
)
# Whole-title match for Contents / Index pages — avoid "Price Index" false hits.
_TOC_TITLE_RE = re.compile(
    r"^\s*(?:table\s+of\s+contents|list\s+of\s+tables|contents|index(?:\s+of\s+tables)?)\s*$"
    r"|\b(?:table\s+of\s+contents|list\s+of\s+tables)\b",
    re.I,
)
_PAGE_VALUE_RE = re.compile(
    r"^(?:p\.?\s*)?(?:\d{1,4}|[ivxlcdm]{1,8})(?:\s*[-–—]\s*(?:\d{1,4}|[ivxlcdm]{1,8}))?$",
    re.I,
)
_NEAR_DUP_JACCARD = 0.85
_NEAR_DUP_CONTAINMENT = 0.9
# Deterministic categorical keep thresholds (fixed; not UI-tunable).
_UNIQUENESS_REJECT = 0.85
# High enough for large occupation/job title lists in employee extracts.
_LABEL_LIKE_MAX = 5000
_CATEGORICAL_LABEL_SHARE = 0.8
_STORED_ID_TOKEN_MIN = 8
_ID_TOKEN_RE = re.compile(r"^[A-Za-z0-9._\-]+$")
_OCCUPATION_ID_TOKENS = frozenset({"id", "code", "number", "no", "num", "key"})
# PDF/Excel placeholder headers (failed header detect) and bare numeric leaf names.
_PLACEHOLDER_COL_RE = re.compile(
    r"^(?:col|column)[_\s-]?\d+$|^unnamed(?:[:\s._-]*\d+)?$",
    re.I,
)
_NUMERIC_COL_RE = re.compile(
    r"^\d+(?:[.,]\d+)?$"  # 15, 1, 2023, 15.0
    r"|^\d{4}\s*[-–/]\s*\d{2,4}$"  # 2023-24 measure year headers
    r"|^\(\d+\)$"  # (1)(2) column-index strip labels
)
_NUMERIC_CELL_RE = re.compile(r"^[-+]?\d+(?:[.,]\d+)?$")


def _normalize_col_key(name: str) -> str:
    return re.sub(r"[\s_\-./]+", "", str(name or "").lower())


def _value_sets_near_duplicate(a: set, b: set) -> bool:
    if not a or not b:
        return False
    if _jaccard(a, b) >= _NEAR_DUP_JACCARD:
        return True
    # One list is almost a subset of the other (common when tables add a few labels).
    inter = len(a & b)
    return inter / min(len(a), len(b)) >= _NEAR_DUP_CONTAINMENT


def _looks_like_serial_column_name(name: str) -> bool:
    lowered = re.sub(r"[\s_\-./]+", " ", str(name or "").lower()).strip()
    compact = _normalize_col_key(name)
    if compact in {"slno", "sno", "srno", "serialno", "serialnumber", "rowno", "index"}:
        return True
    return any(hint in lowered for hint in _SERIAL_NAME_HINTS)


def _looks_like_identifier_column_name(name: str) -> bool:
    """True for recordid / uuid / bare id — row keys, not categories."""
    compact = _normalize_col_key(name)
    if compact in _IDENTIFIER_COMPACT_NAMES:
        return True
    if compact.endswith("recordid") or compact.endswith("rowid"):
        return True
    lowered = re.sub(r"[\s_\-./]+", " ", str(name or "").lower()).strip()
    if _IDENTIFIER_NAME_RE.search(lowered):
        return True
    return False


def _looks_like_placeholder_or_numeric_column_name(name: str) -> bool:
    """True for Col_1 / Unnamed / bare numbers — not real classification dims."""
    s = str(name or "").strip()
    if not s:
        return True
    if _PLACEHOLDER_COL_RE.match(s):
        return True
    if _NUMERIC_COL_RE.match(s):
        return True
    return False


def _looks_like_non_classification_column_name(name: str) -> bool:
    from app.services.catalogue.row_storage import is_pos_key

    # Positional storage keys (__i0…) are never Classify dimensions.
    if is_pos_key(name):
        return True
    if _looks_like_placeholder_or_numeric_column_name(name):
        return True
    if _looks_like_serial_column_name(name):
        return True
    if _looks_like_identifier_column_name(name):
        return True
    lowered = re.sub(r"[\s_\-./]+", " ", str(name or "").lower()).strip()
    compact = _normalize_col_key(name)
    if compact in {"page", "pages", "pageno", "pagenumber", "contents", "content", "chapter"}:
        return True
    if lowered in {"page", "pages", "title"}:
        return True
    return any(hint in lowered for hint in _NON_CLASSIFICATION_NAME_HINTS)


def _is_numeric_cell(value: str) -> bool:
    return bool(_NUMERIC_CELL_RE.fullmatch(str(value or "").strip().replace(",", "")))


def _column_names_from_table(table) -> list:
    raw_columns = (table or {}).get("columns") or []
    columns = []
    for i, col in enumerate(raw_columns):
        if isinstance(col, str):
            columns.append(col)
        elif isinstance(col, dict):
            columns.append(str(col.get("name") or f"column_{i + 1}"))
        else:
            columns.append(f"column_{i + 1}")
    return columns


def _looks_like_index_or_toc_table(table) -> bool:
    """True for Contents / List-of-tables / serial+page index grids."""
    title = " ".join(
        str((table or {}).get(k) or "")
        for k in ("title", "description", "caption", "table_id")
    )
    if _TOC_TITLE_RE.search(title):
        return True

    columns = _column_names_from_table(table)
    if not columns:
        return False
    lowered = [re.sub(r"[\s_\-./]+", " ", c.lower()).strip() for c in columns]
    has_serial = any(_looks_like_serial_column_name(c) for c in columns)
    has_contents = any(
        any(h in c for h in ("content", "particular", "chapter", "title", "subject"))
        for c in lowered
    )
    has_page = any(
        c == "page" or c.startswith("page ") or "page no" in c or c.endswith(" page")
        for c in lowered
    )
    # Classic TOC shape: Sl.No + Contents (+ Page), or Contents + Page.
    if has_serial and (has_contents or has_page) and len(columns) <= 5:
        return True
    if has_contents and has_page and len(columns) <= 4:
        return True
    return False


def _value_set(entries) -> set:
    out = set()
    for e in entries or []:
        if isinstance(e, dict):
            v = str(e.get("value") or e.get("code") or "").strip().lower()
        else:
            v = str(e).strip().lower()
        if v:
            out.add(v)
    return out


def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    return inter / len(a | b)


def _values_look_like_free_text(values: list, n_non_empty: int) -> bool:
    """Near-unique long labels (chapter titles, TOC lines) are not code lists."""
    if not values or n_non_empty <= 0:
        return False
    n_unique = len(values)
    # Almost every row is a distinct string → inventory/TOC text, not a dimension.
    if n_unique >= 8 and n_unique / max(n_non_empty, 1) >= 0.85:
        avg_len = sum(len(str(e.get("value") or "")) for e in values) / n_unique
        if avg_len >= 24:
            return True
    # Mostly page-like tokens.
    pageish = sum(
        1 for e in values
        if _PAGE_VALUE_RE.match(str(e.get("value") or "").strip())
    )
    if pageish >= max(2, int(0.8 * n_unique)):
        return True
    return False


def _value_texts(values: list) -> list[str]:
    out = []
    for e in values or []:
        if isinstance(e, dict):
            t = str(e.get("value") or "").strip()
        else:
            t = str(e).strip()
        if t:
            out.append(t)
    return out


_UUID_VALUE_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _value_looks_like_id_token(text: str) -> bool:
    """True for code/id tokens (REC001, uuid) — not plain category words (Delhi)."""
    t = str(text or "").strip()
    if not t or " " in t or len(t) > 64:
        return False
    if not _ID_TOKEN_RE.fullmatch(t):
        return False
    if _UUID_VALUE_RE.fullmatch(t):
        return True
    # Digits in a compact token → identifier/code, not a place/sex label.
    return any(c.isdigit() for c in t)


def _values_look_like_id_tokens(values: list) -> bool:
    """Mostly compact id/code tokens — used for value-based identifier rejection."""
    texts = _value_texts(values)
    if len(texts) < _STORED_ID_TOKEN_MIN:
        return False
    idish = sum(1 for t in texts if _value_looks_like_id_token(t))
    return (idish / len(texts)) >= 0.8


def _is_occupation_name(name):
    """Occupation and job columns are owned by NCO matching."""
    text = name or ""
    if re.search(r"occupat", text, re.I):
        return True
    tokens = re.findall(r"[a-z]+", text.lower())
    if "job" not in tokens and "jobs" not in tokens:
        return False
    return not any(tok in _OCCUPATION_ID_TOKENS for tok in tokens)


def _probe_column_values(values: list) -> dict:
    """Run values-based match probe; never raises into rebuild paths."""
    try:
        from app.services.classification.column_match_probe import (
            probe_column_values,
            probe_result_to_suggest_meta,
        )
        texts = _value_texts(values)
        return probe_result_to_suggest_meta(probe_column_values(texts))
    except Exception as exc:
        print(f"[classify-probe] probe failed: {exc}")
        return {
            "matchable": False,
            "suggest_candidates": [],
            "domain_key": None,
            "domain_confidence": "inconclusive",
            "selected_standard_id": None,
            "auto_selected": False,
            "sample_hash": "",
        }


def _probe_column_lgd(values: list) -> dict:
    """Run the shared LGD name-hit probe; never raises into rebuild paths."""
    try:
        from app.services.classification.lgd_column_probe import (
            lgd_probe_to_column_fields,
            probe_lgd_column_values,
        )
        return lgd_probe_to_column_fields(probe_lgd_column_values(values))
    except Exception as exc:
        print(f"[lgd-probe] column probe failed: {exc}")
        return {
            "lgd_matchable": False,
            "lgd_hits": 0,
            "lgd_hit_rate": 0.0,
        }


def _is_categorical_column(
    name: str,
    values: list,
    n_non_empty: int,
    n_label: int | None = None,
    *,
    allow_probe_rescue: bool = True,
) -> bool:
    """Keep categorical dimensions via value shape; name deny-list is a safety net.

    Value-based confidence (primary):
      - mostly non-numeric labels
      - not long free-text (unless match-probe finds a qualifying catalogue)
      - not near-unique id/code tokens (works even if column is renamed)
      - absolute distinct cap so runaway sets are dropped
    Occupation/job columns are always kept when they have a real value list
    (NCO dimensions; titles are often numerous and near-unique in employee files).
    Name deny-list (additional): recordid/uuid/serial/TOC/etc.
    """
    if not values or len(values) < 2:
        return False
    if _looks_like_non_classification_column_name(name):
        return False
    n_non_empty = max(int(n_non_empty or 0), 1)
    if n_label is not None and (n_label / n_non_empty) < _CATEGORICAL_LABEL_SHARE:
        return False

    # Occupation / job titles are classification dimensions even when nearly
    # unique in employee microdata (many distinct role strings).
    if _is_occupation_name(name):
        return True

    free_text = _values_look_like_free_text(values, n_non_empty)
    if free_text:
        # Free-text alone must not drop industry / activity columns that
        # match a configured catalogue (NIC/NCO). Deny-list still applies above.
        if allow_probe_rescue:
            meta = _probe_column_values(values)
            if meta.get("matchable"):
                return True
            # Joined multi-line stub labels (e.g. "Metal products and Parts,
            # Machinery & Transport, …") rarely clear the full-match bar but
            # still hit the catalogue; Classify shows such partial matches.
            if int(meta.get("best_hits") or 0) >= 1 or meta.get("partial_candidates"):
                return True
        return False

    n_unique = len(values)
    uniqueness = n_unique / n_non_empty

    # Primary value-based ID filter: near-unique + id/code-shaped values.
    # Plain category words (Delhi, Male) are not id tokens, so codebooks stay.
    if (
        n_non_empty >= _STORED_ID_TOKEN_MIN
        and uniqueness >= _UNIQUENESS_REJECT
        and _values_look_like_id_tokens(values)
    ):
        return False

    # Absolute cap only — avoids dropping real high-cardinality categories.
    return n_unique <= _LABEL_LIKE_MAX


def _should_keep_classification_column(
    name: str,
    values: list,
    n_non_empty: int,
    n_label: int | None = None,
) -> bool:
    return _is_categorical_column(name, values, n_non_empty, n_label=n_label)


def _filter_classification_dict(classifications: dict) -> dict:
    """Drop serial/TOC/page/identifier dimensions from a stored or rebuilt map.

    Stored lists have unique values only (no row counts), so uniqueness bands
    are not applied here — deny-list + page/id-token shape filters only.
    """
    out = {}
    for name, codes in (classifications or {}).items():
        if _looks_like_non_classification_column_name(name):
            continue
        norm = _normalize_classification_values(codes)
        if len(norm) < 2:
            continue
        pageish = sum(
            1 for e in norm
            if _PAGE_VALUE_RE.match(str(e.get("value") or "").strip())
        )
        if pageish >= max(2, int(0.8 * len(norm))):
            continue
        if _values_look_like_id_tokens(norm):
            continue
        out[str(name)] = norm
    return _collapse_near_duplicate_dimensions(out)


def _pick_canonical_dim_name(names: list) -> str:
    """Prefer steward-facing leaf names over positional ``__iN`` storage keys."""
    from app.services.catalogue.row_storage import is_pos_key

    pool = [n for n in names if n is not None and not is_pos_key(n)] or list(names)
    return sorted(pool, key=lambda n: (len(str(n)), str(n).lower()))[0]


def _collapse_near_duplicate_dimensions(classifications: dict) -> dict:
    """Merge dimensions with nearly identical value sets (redundant chips)."""
    items = [
        (str(name), _normalize_classification_values(codes))
        for name, codes in (classifications or {}).items()
    ]
    items = [(n, c) for n, c in items if c]
    if len(items) <= 1:
        return {n: c for n, c in items}

    used = set()
    merged = {}
    for i, (name_i, codes_i) in enumerate(items):
        if i in used:
            continue
        group_names = [name_i]
        group_codes = list(codes_i)
        set_i = _value_set(codes_i)
        for j in range(i + 1, len(items)):
            if j in used:
                continue
            name_j, codes_j = items[j]
            # Same normalized name, or highly overlapping value sets.
            same_name = _normalize_col_key(name_i) == _normalize_col_key(name_j)
            overlap = _value_sets_near_duplicate(set_i, _value_set(codes_j))
            if not (same_name or overlap):
                continue
            used.add(j)
            group_names.append(name_j)
            existing = {(e.get("value") or "").lower() for e in group_codes}
            for e in codes_j:
                key = (e.get("value") or "").lower()
                if key and key not in existing:
                    group_codes.append(e)
                    existing.add(key)
            set_i = _value_set(group_codes)
        used.add(i)
        canon = _pick_canonical_dim_name(group_names)
        merged[canon] = group_codes
    return merged


# Steward / reconcile bookkeeping kept on stored code entries when present.
ENTRY_PASSTHROUGH_KEYS = ("origin", "in_current_data", "confirmed", "suggest_standard")


def _normalize_code_entry(entry):
    """A classification entry is normally {code, value, definition} (from the
    real metadata-excel parse). But when no metadata-excel sheet covered a
    dimension, the LLM-guessed fallback stores it as a flat list of plain
    value strings instead — normalize those too so the frontend always gets
    a consistent {code, value, definition} shape.

    Value comes from the data; code starts empty unless a real code was stored
    (not an identity copy of the value)."""
    if isinstance(entry, dict):
        value = entry.get("value")
        code = entry.get("code")
        definition = entry.get("definition")
        if definition in (None, "") and entry.get("description") not in (None, ""):
            definition = entry.get("description")
        if value in (None, "") and code not in (None, ""):
            # Legacy shapes sometimes only set code; treat it as the value.
            value = code
            code = ""
        # Identity placeholders only when still unfilled (no definition yet).
        # Code may equal value when the steward typed it; Fill with AI no longer
        # copies value → code (only NCO matching auto-fills codes).
        if (
            code not in (None, "")
            and value not in (None, "")
            and str(code).strip().lower() == str(value).strip().lower()
            and not str(definition or "").strip()
        ):
            code = ""
        out = {
            "code": "" if code is None else code,
            "value": value,
            "definition": definition,
        }
        for key in ENTRY_PASSTHROUGH_KEYS:
            if key in entry:
                out[key] = entry[key]
        return out
    # Plain string = observed value only; steward fills code later.
    return {"code": "", "value": entry, "definition": None}


def get_metadata_group_classifications(conn, metadata_id):
    """Read metadata_groups.classifications for the Classify step, reshaped
    into the [{name, concept, note, codes}] array the frontend expects."""
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT classifications FROM metadata_groups WHERE metadata_id = %s",
                (metadata_id,),
            )
            row = cur.fetchone()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    if not row:
        return None

    classifications = row[0] or {}
    if isinstance(classifications, str):
        try:
            classifications = json.loads(classifications) or {}
        except Exception:
            classifications = {}
    if not isinstance(classifications, dict):
        classifications = {}

    try:
        linked = _classifications_from_linked_datasets(conn, metadata_id) or {}
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        print(f"[catalogue] rebuild classifications failed for {metadata_id}: {exc}")
        linked = {}

    # Group JSON alone can miss labels that only one sibling table kept
    # (same-named Description across sheets). Union linked row/dataset lists
    # while preserving steward-filled codes already on the group.
    if classifications and linked:
        classifications = _union_classification_maps(linked, classifications)
    elif not classifications:
        classifications = linked

    raw_classifications = classifications if isinstance(classifications, dict) else {}
    classifications = _filter_classification_dict(classifications)

    columns = []
    for name, codes in classifications.items():
        norm = _normalize_classification_values(codes)
        if not norm:
            continue
        columns.append(_enrich_column_with_probe(
            {
                "name": name,
                "concept": name,
                "note": "",
                "codes": norm,
            },
            lgd_codes=_lgd_probe_source(raw_classifications, name, codes),
        ))
    if not columns:
        # Last resort: rebuild from linked dataset rows (SQL / no workbook).
        try:
            raw_rebuilt = _classifications_from_linked_datasets(conn, metadata_id) or {}
            rebuilt = _filter_classification_dict(raw_rebuilt)
        except Exception as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            print(f"[catalogue] linked-dataset rebuild failed for {metadata_id}: {exc}")
            raw_rebuilt = {}
            rebuilt = {}
        for name, codes in rebuilt.items():
            norm = _normalize_classification_values(codes)
            if norm:
                columns.append(_enrich_column_with_probe(
                    {
                        "name": name,
                        "concept": name,
                        "note": "",
                        "codes": norm,
                    },
                    lgd_codes=_lgd_probe_source(raw_rebuilt, name, codes),
                ))
    # Suggest-only chips: drop Sex/Age/etc. with no catalogue/LGD/occupation path.
    return _filter_columns_to_suggest_chips(columns)


def _lgd_probe_source(raw_map, name, fallback):
    """Prefer the stored pre-normalize list so LGD never probes copied codes."""
    if not isinstance(raw_map, dict):
        return fallback
    if name in raw_map:
        return raw_map.get(name)
    want = _normalize_col_key(name)
    for key, codes in raw_map.items():
        if _normalize_col_key(key) == want:
            return codes
    return fallback


def _enrich_column_with_probe(column: dict, *, lgd_codes=None) -> dict:
    """Attach NCO/NIC and LGD values-probe metadata."""
    if not isinstance(column, dict):
        return column
    codes = column.get("codes") or []
    meta = _probe_column_values(codes)
    lgd = _probe_column_lgd(codes if lgd_codes is None else lgd_codes)
    column = {**column, **meta, **lgd}
    return column


# Identifier headers ("Industry ID") never get the industry name shortcut.
_INDUSTRY_ID_TOKENS = frozenset({"id", "ids", "uuid", "guid"})


def _is_industry_display_name(name) -> bool:
    """Display-only header shortcut for industry / NIC columns.

    Tokens: lower-case, split on non-alphanumerics. A token starting with
    ``industr`` or equal to ``nic`` qualifies. "Economic activity" and a lone
    "activity"/"activities" get no shortcut (they go through value probing).
    Does not affect Suggest availability or matching.
    """
    tokens = [t for t in re.split(r"[^a-z0-9]+", str(name or "").lower()) if t]
    if any(t in _INDUSTRY_ID_TOKENS for t in tokens):
        return False
    return any(t.startswith("industr") or t == "nic" for t in tokens)


def _is_classify_display_column(column: dict) -> bool:
    """Whether a column is shown in Classify. Steps 1–2 (structural and
    value-shape exclusions) run earlier in ``_filter_classification_dict``.
    Display keep uses backend probe flags only:

    3. NCO/NIC: ``matchable``, ``suggest_candidates``, ``best_hits >= 1``,
       or ``partial_candidates``.
    4. LGD: ``lgd_matchable``.
    5. Missing flags hide the chip. Header names are not a keep shortcut.
    """
    if not isinstance(column, dict):
        return False
    if column.get("matchable") is True:
        return True
    cands = column.get("suggest_candidates")
    if isinstance(cands, list) and len(cands) > 0:
        return True
    if column.get("lgd_matchable") is True:
        return True
    try:
        if int(column.get("best_hits") or 0) >= 1:
            return True
    except (TypeError, ValueError):
        pass
    partial = column.get("partial_candidates")
    if isinstance(partial, list) and len(partial) > 0:
        return True
    return False


def _offers_classify_chip(column: dict) -> bool:
    """Classify display rule (see ``_is_classify_display_column``)."""
    return _is_classify_display_column(column)


def _filter_columns_to_suggest_chips(columns: list) -> list:
    """Drop Classify chips with no Suggest path (NCO/NIC matchable, occupation, LGD)."""
    return [c for c in (columns or []) if _offers_classify_chip(c)]


def get_definition_facts(conn, metadata_id):
    """Compact catalogue + workbook facts for filling classification definitions."""
    if not metadata_id:
        return {}
    with conn.cursor() as cur:
        cur.execute("""
            SELECT title, description, product, category, geography, frequency,
                   time_period, data_source, key_statistics, full_record
            FROM metadata_groups WHERE metadata_id = %s
        """, (metadata_id,))
        row = cur.fetchone()
    if not row:
        return {}
    rec = row[9] or {}
    inventory = rec.get("dataset_inventory_list") or []
    return {
        "title": row[0],
        "description": row[1],
        "product": row[2],
        "category": row[3],
        "geography": row[4],
        "frequency": row[5],
        "time_period": row[6],
        "data_source": row[7],
        "key_statistics": row[8],
        "tables": [
            {
                "title": t.get("title"),
                "short_description": t.get("short_description"),
            }
            for t in inventory[:10]
            if isinstance(t, dict)
        ],
    }


def get_recent_classification_columns(conn, user_email, limit=12):
    """Fallback when the frontend has no metadataIds in session: the most
    recently pushed groups for this user."""
    with conn.cursor() as cur:
        cur.execute("""
            SELECT metadata_id FROM metadata_groups
            WHERE user_email = %s
            ORDER BY last_updated_date DESC NULLS LAST, metadata_id DESC
            LIMIT %s
        """, (user_email, limit))
        ids = [r[0] for r in cur.fetchall()]
    columns = []
    for mid in ids:
        cols = get_metadata_group_classifications(conn, mid) or []
        for c in cols:
            columns.append({**c, "_metadataId": mid})
    return columns


def _leaf_names_from_columns_schema(schema) -> list[str]:
    """Ordered leaf names from datasets.columns_schema JSON (list or {columns})."""
    if schema is None or schema == "":
        return []
    if isinstance(schema, str):
        try:
            schema = json.loads(schema)
        except Exception:
            return []
    if isinstance(schema, list):
        cols = schema
    elif isinstance(schema, dict):
        cols = schema.get("columns") or []
    else:
        return []
    names: list[str] = []
    for i, col in enumerate(cols):
        if isinstance(col, str):
            names.append(col or f"column_{i + 1}")
        elif isinstance(col, dict):
            names.append(str(col.get("name") or f"column_{i + 1}"))
        else:
            names.append(f"column_{i + 1}")
    return names


def _column_names_for_linked_rows(rows: list, schema=None) -> list[str]:
    """Ordered classify columns for stored rows — never raw ``row.keys()``.

    Prefer ``columns_schema`` (publish order). Fall back to unique leaf keys
    only (``data_keys``), skipping positional ``__iN`` storage keys.
    """
    from app.services.catalogue.row_storage import data_keys

    names = _leaf_names_from_columns_schema(schema)
    if names:
        return names
    if not rows:
        return []
    first = rows[0]
    if isinstance(first, dict):
        return data_keys(first)
    return []


def _classifications_from_linked_datasets(conn, metadata_id):
    """Rebuild group dimensions from per-dataset JSON plus stored rows.

    Dataset JSON may omit a same-named column on one table (e.g. Description
    dropped as free-text on sheet 1 while sheet 2 kept it). Row scan pools
    every table first so both sheets contribute labels; filled codes from
    dataset JSON still win when the same value appears in both.
    """
    merged = {}
    with conn.cursor() as cur:
        cur.execute(
            "SELECT classifications FROM datasets WHERE metadata_id = %s ORDER BY dataset_id",
            (metadata_id,),
        )
        seen: dict = {}
        for (ds_cls,) in cur.fetchall():
            for name, codes in (ds_cls or {}).items():
                norm = _normalize_classification_values(codes)
                if not norm:
                    continue
                # Same-named columns across the group's tables form one dimension.
                keys = seen.setdefault(name, set())
                bucket = merged.setdefault(name, [])
                for e in norm:
                    key = str(e.get("value") or e.get("code") or "").strip().lower()
                    if key and key not in keys:
                        keys.add(key)
                        bucket.append(e)
        cur.execute("""
            SELECT d.dataset_id, d.columns_schema, dr.row_data
            FROM datasets d
            JOIN dataset_rows dr ON dr.dataset_id = d.dataset_id
            WHERE d.metadata_id = %s
            ORDER BY d.dataset_id, dr.row_index
        """, (metadata_id,))
        by_ds: dict[str, dict] = {}
        for dataset_id, columns_schema, row_data in cur.fetchall():
            ds_id = str(dataset_id)
            bucket = by_ds.setdefault(ds_id, {"schema": columns_schema, "rows": []})
            if bucket.get("schema") is None and columns_schema is not None:
                bucket["schema"] = columns_schema
            bucket["rows"].append(row_data or {})
    from_rows = {}
    if by_ds:
        tables = []
        for entry in by_ds.values():
            rows = entry.get("rows") or []
            if not rows:
                continue
            cols = _column_names_for_linked_rows(rows, entry.get("schema"))
            if cols:
                tables.append({"columns": cols, "rows": rows})
        if tables:
            from_rows = _classifications_from_table_data(tables) or {}
    combined = _union_classification_maps(from_rows, merged)
    if not combined:
        return {}
    # Strip identifiers (RecordID etc.) persisted before the categorical filter.
    return _filter_classification_dict(combined)


def _normalize_classification_values(vals) -> list:
    """Coerce LLM / workbook / heuristic classification entries to a list of
    {code, value, definition} dicts. Handles list[str], list[dict], a lone
    string (must not iterate characters), and empty/invalid inputs."""
    if vals is None:
        return []
    if isinstance(vals, str):
        s = vals.strip()
        return [{"code": "", "value": s, "definition": None}] if s else []
    if isinstance(vals, dict):
        # Single code-list entry shaped as a dict.
        if any(k in vals for k in ("code", "value", "definition")):
            return [_normalize_code_entry(vals)]
        # Rare LLM shape: {"values": [...]}
        if isinstance(vals.get("values"), list):
            return _normalize_classification_values(vals.get("values"))
        return []
    if not isinstance(vals, (list, tuple)):
        s = str(vals).strip()
        return [{"code": "", "value": s, "definition": None}] if s else []

    out = []
    seen = set()
    for v in vals:
        if isinstance(v, str):
            s = v.strip()
            if not s:
                continue
            entry = {"code": "", "value": s, "definition": None}
        else:
            entry = _normalize_code_entry(v)
        key = (str(entry.get("value") or entry.get("code") or "").strip().lower())
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(entry)
    return out


def _union_classification_maps(*maps: dict) -> dict:
    """Union classification maps by column name; prefer filled code/definition."""
    out: dict[str, list] = {}
    seen: dict[str, set] = {}
    for cls in maps:
        for name, entries in (cls or {}).items():
            key_name = str(name)
            bucket = out.setdefault(key_name, [])
            keys = seen.setdefault(key_name, set())
            for e in _normalize_classification_values(entries):
                val_key = str(e.get("value") or e.get("code") or "").strip().lower()
                if not val_key:
                    continue
                if val_key not in keys:
                    keys.add(val_key)
                    bucket.append(e)
                    continue
                # Upgrade a seed row when a later map has a filled code/definition.
                for i, prior in enumerate(bucket):
                    prior_key = str(
                        prior.get("value") or prior.get("code") or ""
                    ).strip().lower()
                    if prior_key != val_key:
                        continue
                    prior_filled = bool(
                        str(prior.get("code") or "").strip()
                        or str(prior.get("definition") or "").strip()
                    )
                    new_filled = bool(
                        str(e.get("code") or "").strip()
                        or str(e.get("definition") or "").strip()
                    )
                    if new_filled and not prior_filled:
                        bucket[i] = e
                    break
    return out


def _classifications_from_table_data(tables):
    """Treat categorical (non-numeric label) columns as classification dimensions.

    Used for Excel without a classifications workbook and for SQL extracts,
    where there is no metadata-excel code list.

    Skips TOC/index tables and serial/contents/page/identifier/free-text
    columns so the Classify UI only shows true categorical chips.

    Same-named columns across tables (e.g. two ``Description`` stubs) are
    pooled first, then keep/drop runs once on the union — so one sheet's
    free-text false-negative cannot drop the other sheet's labels.
    """
    # name → {values, seen, n_non_empty, n_label, display_name}
    buckets: dict[str, dict] = {}
    for table in tables or []:
        if _looks_like_index_or_toc_table(table):
            continue
        columns = _column_names_from_table(table)
        rows = table.get("rows") or []
        from app.services.catalogue.row_storage import (
            cell_at,
            leaf_name_counts,
        )

        counts = leaf_name_counts(columns)
        for col_idx, col in enumerate(columns):
            if _looks_like_non_classification_column_name(col):
                continue
            # Duplicated leaves (Male under two bands) are not clean chips —
            # only unique leaf names contribute classification dimensions.
            if counts[str(col or "")] > 1:
                continue
            name = re.sub(r"\s+", "_", str(col).strip()) or str(col)
            bucket = buckets.get(name)
            if bucket is None:
                bucket = {
                    "display": name,
                    "values": [],
                    "seen": set(),
                    "n_non_empty": 0,
                    "n_label": 0,
                }
                buckets[name] = bucket
            for row in rows:
                if isinstance(row, dict):
                    raw = cell_at(row, columns, col_idx)
                elif isinstance(row, (list, tuple)):
                    raw = row[col_idx] if col_idx < len(row) else None
                else:
                    continue
                if raw is None or raw == "":
                    continue
                if isinstance(raw, bool):
                    s = "true" if raw else "false"
                else:
                    s = str(raw).strip()
                if not s:
                    continue
                bucket["n_non_empty"] += 1
                # Pure numerics are measures, not category labels.
                if _is_numeric_cell(s):
                    continue
                bucket["n_label"] += 1
                key = s.lower()
                if key in bucket["seen"]:
                    continue
                bucket["seen"].add(key)
                bucket["values"].append({"code": "", "value": s, "definition": None})

    merged = {}
    for name, bucket in buckets.items():
        values = bucket["values"]
        if not _should_keep_classification_column(
            name,
            values,
            bucket["n_non_empty"],
            n_label=bucket["n_label"],
        ):
            continue
        merged[bucket["display"]] = values
    return _collapse_near_duplicate_dimensions(merged)


def _merge_real_classifications(llm_merged, real):
    """Real metadata-excel code lists win per column name; LLM/heuristic
    guesses fill columns the workbook didn't cover. Values are normalized."""
    merged = {
        str(k): _normalize_classification_values(v)
        for k, v in (llm_merged or {}).items()
        if _normalize_classification_values(v)
    }
    for k, v in (real or {}).items():
        norm = _normalize_classification_values(v)
        if norm:
            merged[str(k)] = norm
    return _filter_classification_dict(merged)


def _classification_value_key(entries):
    vals = []
    for e in entries or []:
        if isinstance(e, dict):
            v = str(e.get("value") or "").strip().lower()
        else:
            v = str(e).strip().lower()
        if v:
            vals.append(v)
    return tuple(sorted(vals))


def _expand_alias_names(classifications, names, codes):
    """Include hidden duplicate columns that share the same value list."""
    names = [n for n in names if n]
    target = _classification_value_key(codes)
    if not target:
        return names
    occ = any(_is_occupation_name(n) for n in names)
    extra = [
        n for n, ents in (classifications or {}).items()
        if n not in names
        and _is_occupation_name(n) == occ
        and _classification_value_key(ents) == target
    ]
    return names + extra


def update_metadata_group_classification_column(
    conn, metadata_id, column_name, codes, column_names=None, expand_aliases=True,
):
    """Persist code/definition rows to the metadata group and every linked
    dataset table. expand_aliases copies to hidden same-value columns."""
    names = [n for n in (column_names or [column_name]) if n]
    if not names:
        return False
    with conn.cursor() as cur:
        cur.execute("SELECT classifications FROM metadata_groups WHERE metadata_id = %s FOR UPDATE", (metadata_id,))
        row = cur.fetchone()
        if not row:
            return False
        classifications = row[0] or {}
        if expand_aliases:
            names = _expand_alias_names(classifications, names, codes)
        from app.services.classification.reconcile import carry_origin_on_save

        stored = classifications.get(names[0])
        data_values = None
        if not stored:
            linked = _classifications_from_linked_datasets(conn, metadata_id) or {}
            stored = data_values = linked.get(names[0]) or []
        codes = carry_origin_on_save(stored, codes, data_values)
        for name in names:
            classifications[name] = codes
        cur.execute(
            "UPDATE metadata_groups SET classifications = %s WHERE metadata_id = %s",
            (json.dumps(classifications), metadata_id),
        )
        cur.execute(
            "SELECT dataset_id, classifications FROM datasets WHERE metadata_id = %s FOR UPDATE",
            (metadata_id,),
        )
        for dataset_id, ds_cls in cur.fetchall():
            ds_cls = dict(ds_cls or {})
            ds_names = _expand_alias_names(ds_cls, names, codes) if expand_aliases else names
            changed = False
            for name in ds_names:
                if ds_cls.get(name) != codes:
                    ds_cls[name] = codes
                    changed = True
            if changed:
                cur.execute(
                    "UPDATE datasets SET classifications = %s WHERE dataset_id = %s",
                    (json.dumps(ds_cls), dataset_id),
                )
    conn.commit()
    return True


def remove_metadata_group_classification_columns(conn, metadata_id, column_names):
    """Drop skipped / unused classification dimensions from group + linked datasets.

    Catalogue download only appends Code/Definition for dimensions that remain
    in stored classifications with filled codes or definitions.
    Returns True when the metadata group exists (idempotent if already absent).
    """
    names = [str(n).strip() for n in (column_names or []) if str(n).strip()]
    if not names:
        return False
    with conn.cursor() as cur:
        cur.execute(
            "SELECT classifications FROM metadata_groups WHERE metadata_id = %s FOR UPDATE",
            (metadata_id,),
        )
        row = cur.fetchone()
        if not row:
            return False
        classifications = dict(row[0] or {})
        changed_group = False
        for name in names:
            if name in classifications:
                classifications.pop(name, None)
                changed_group = True
        if changed_group:
            cur.execute(
                "UPDATE metadata_groups SET classifications = %s WHERE metadata_id = %s",
                (json.dumps(classifications), metadata_id),
            )
        cur.execute(
            "SELECT dataset_id, classifications FROM datasets WHERE metadata_id = %s FOR UPDATE",
            (metadata_id,),
        )
        for dataset_id, ds_cls in cur.fetchall():
            ds_cls = dict(ds_cls or {})
            changed = False
            for name in names:
                if name in ds_cls:
                    ds_cls.pop(name, None)
                    changed = True
            if changed:
                cur.execute(
                    "UPDATE datasets SET classifications = %s WHERE dataset_id = %s",
                    (json.dumps(ds_cls), dataset_id),
                )
    conn.commit()
    return True


def _merge_classifications(enriched_data: list) -> dict:
    """Merge classifications across all enriched tables, deduplicating values per dimension."""
    merged: dict = {}
    for enriched in enriched_data:
        cls = enriched.get("classifications") or {}
        for dim, vals in cls.items():
            norm = _normalize_classification_values(vals)
            if not norm:
                continue
            if dim not in merged:
                merged[dim] = []
            existing = {(e.get("value") or "").lower() for e in merged[dim]}
            for entry in norm:
                key = (entry.get("value") or "").lower()
                if key and key not in existing:
                    merged[dim].append(entry)
                    existing.add(key)
    return _filter_classification_dict(merged)


def _classification_fill_ratio(classifications) -> float:
    """Share of classification entries that have a non-empty definition."""
    if not isinstance(classifications, dict) or not classifications:
        return 0.0
    total = 0
    filled = 0
    for codes in classifications.values():
        if not isinstance(codes, list):
            continue
        for entry in codes:
            total += 1
            if isinstance(entry, dict):
                if str(entry.get("definition") or "").strip():
                    filled += 1
            # Plain strings are codes without definitions — not filled.
    if total == 0:
        return 0.0
    return filled / total
