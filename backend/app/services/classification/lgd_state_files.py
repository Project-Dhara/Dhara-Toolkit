"""Per-state LGD data files: build from LGD CSV exports, validate, discover, merge.

Layout under ``backend/data/lgd/``::

    states_index.json            all States / UTs (top level only)
    states/<code>_<slug>.json.gz one detailed tree per state (built by scripts/build_lgd_state.py)

The raw LGD downloads are read once by the build and not kept in the repo
(Uttar Pradesh alone is 1.3 GB); each state file lists them in ``sources``
with their download date, row count and SHA-256, so a file can be traced
back to the exact downloads it came from.

The LGD portal has no API, so each state's export is downloaded by hand and
converted with ``scripts/build_lgd_state.py``. That script is the only
supported way to add a state: the loader checks every state file and skips
(with a logged error) any file that does not have the shape the Directory
needs, rather than indexing it badly without warning.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import logging
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger(__name__)

STATE_FILE_SCHEMA = "dhara.lgd.state/v1"
REVENUE_TYPES = ("state", "district", "sub_district", "village")
_CHILD_KEY = {"state": "districts", "district": "sub_districts", "sub_district": "villages"}
_LABEL = {"state": "State", "district": "District", "sub_district": "Sub-District"}


class LgdBuildError(ValueError):
    """A CSV export cannot be turned into a state file. Message says why."""


# ---------------------------------------------------------------------------
# Locations
# ---------------------------------------------------------------------------

def _data_roots() -> list[Path]:
    here = Path(__file__).resolve().parent
    backend_root = here.parents[2]
    return [backend_root, backend_root.parent, Path.cwd()]


def lgd_data_dir() -> Path | None:
    """``backend/data/lgd`` (or the first root that has a ``data/lgd`` folder)."""
    for root in _data_roots():
        for candidate in (root / "data" / "lgd", root / "backend" / "data" / "lgd"):
            if (candidate / "states").is_dir():
                return candidate
    return None


def state_file_paths() -> list[Path]:
    data_dir = lgd_data_dir()
    if data_dir is None:
        return []
    states = data_dir / "states"
    paths = [*states.glob("*.json"), *states.glob("*.json.gz")]
    return sorted(p for p in paths if p.is_file())


def states_index_path() -> Path | None:
    data_dir = lgd_data_dir()
    if data_dir is not None and (data_dir / "states_index.json").is_file():
        return data_dir / "states_index.json"
    return None


# ---------------------------------------------------------------------------
# Validation (shared by the build script, the loader and the tests)
# ---------------------------------------------------------------------------

def _is_code(value: Any) -> bool:
    return isinstance(value, str) and value.isdigit()


def _has_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def iter_entities(node: Any) -> Iterable[dict]:
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if isinstance(item.get("entity_type"), str):
                yield item
            stack.extend(v for v in item.values() if isinstance(v, (dict, list)))
        elif isinstance(item, list):
            stack.extend(item)


def validate_state_data(data: Any) -> list[str]:
    """Problems that would make the Directory index this file wrongly. Empty = OK."""
    if not isinstance(data, dict):
        return ["file is not a JSON object"]
    revenue = data.get("revenue")
    if not isinstance(revenue, list) or len(revenue) != 1:
        return ["'revenue' must be a list holding exactly one state"]
    state = revenue[0]
    if not isinstance(state, dict) or state.get("entity_type") != "state":
        return ["'revenue[0]' must be an entity with entity_type 'state'"]
    problems: list[str] = []
    declared = data.get("state_lgd_code")
    if declared is not None and str(declared) != str(state.get("state_lgd_code")):
        problems.append(
            f"state_lgd_code {declared!r} does not match the state node "
            f"({state.get('state_lgd_code')!r})"
        )
    shown = 0
    for entity in iter_entities(data):
        etype = entity["entity_type"]
        missing = []
        if etype in REVENUE_TYPES:
            if not _is_code(entity.get(f"{etype}_lgd_code")):
                missing.append(f"{etype}_lgd_code (digits)")
            if not _has_text(entity.get(f"{etype}_name_english")):
                missing.append(f"{etype}_name_english")
        else:
            if not any(k.endswith("_code") and _is_code(v) for k, v in entity.items()):
                missing.append("a *_code field (digits)")
            if not any("name" in k and _has_text(v) for k, v in entity.items()):
                missing.append("a *name* field")
        if missing:
            if shown < 5:
                problems.append(f"{etype} entity missing {', '.join(missing)}: {_brief(entity)}")
            shown += 1
    if shown > 5:
        problems.append(f"... and {shown - 5} more entities with missing fields")
    return problems


def _brief(entity: dict) -> str:
    scalars = {k: v for k, v in entity.items() if not isinstance(v, (dict, list))}
    text = json.dumps(scalars, ensure_ascii=False)
    return text if len(text) <= 160 else text[:157] + "..."


# ---------------------------------------------------------------------------
# Loading and merging
# ---------------------------------------------------------------------------

def _read_json(path: Path) -> Any:
    if path.name.endswith(".gz"):
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            return json.load(handle)
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def write_state_file(path: Path, data: dict) -> None:
    """Compact gzipped JSON, byte-for-byte reproducible (no timestamp in the gzip header)."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as raw, gzip.GzipFile(
        filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9
    ) as handle:
        handle.write(text.encode("utf-8"))


def read_state_file(path: Path) -> Any:
    return _read_json(path)


def load_state_files(paths: Iterable[Path] | None = None) -> list[tuple[Path, dict]]:
    """Valid state files, in path order. Invalid or duplicate ones are skipped and logged."""
    out: list[tuple[Path, dict]] = []
    seen_codes: dict[str, Path] = {}
    for path in state_file_paths() if paths is None else paths:
        try:
            data = _read_json(path)
        except (OSError, ValueError) as exc:
            logger.error("LGD state file %s skipped: cannot read JSON (%s)", path, exc)
            continue
        problems = validate_state_data(data)
        if problems:
            logger.error("LGD state file %s skipped: %s", path, "; ".join(problems))
            continue
        code = str(data["revenue"][0].get("state_lgd_code"))
        if code in seen_codes:
            logger.error(
                "LGD state file %s skipped: state %s already loaded from %s",
                path, code, seen_codes[code],
            )
            continue
        seen_codes[code] = path
        out.append((path, data))
    return out


def merge_state_files(files: list[tuple[Path, dict]]) -> dict:
    """One hierarchy dict (the shape ``Directory`` walks) from several state files.

    Each state's ``local_governments`` block is kept under that state's name,
    so local bodies from different states never share a group.
    """
    revenue: list[dict] = []
    local_governments: dict[str, Any] = {}
    sources: list[str] = []
    for _path, data in files:
        state = data["revenue"][0]
        revenue.append(state)
        if data.get("local_governments"):
            name = str(state.get("state_name_english") or state.get("state_lgd_code"))
            local_governments[name] = data["local_governments"]
        if data.get("source"):
            sources.append(str(data["source"]))
    merged: dict[str, Any] = {
        "source": " + ".join(sources),
        "description": "Local Government Directory hierarchy, one detailed tree per state.",
        "revenue": revenue,
    }
    if local_governments:
        merged["local_governments"] = local_governments
    return merged


def state_summaries(files: list[tuple[Path, dict]]) -> list[dict]:
    """Per-state counts for Settings (code, name, download date, entity counts)."""
    out = []
    for path, data in files:
        state = data["revenue"][0]
        counts = Counter(e["entity_type"] for e in iter_entities(data))
        out.append(
            {
                "state_lgd_code": str(state.get("state_lgd_code")),
                "state_name_english": state.get("state_name_english"),
                "downloaded": data.get("downloaded"),
                "file": path.name,
                "counts": dict(counts),
            }
        )
    return out


def lgd_data_version(paths: Iterable[Path] | None = None) -> str:
    """Content hash of every bundled LGD file; changes whenever a state is added or edited."""
    files = list(state_file_paths() if paths is None else paths)
    index = states_index_path()
    if index is not None:
        files.append(index)
    digest = hashlib.sha1()
    for path in sorted(files):
        digest.update(path.name.encode("utf-8"))
        digest.update(hashlib.sha1(path.read_bytes()).digest())
    return digest.hexdigest()[:16]


# ---------------------------------------------------------------------------
# Building a state file from an LGD CSV export
# ---------------------------------------------------------------------------

# Canonical field -> accepted header spellings, compared after dropping
# everything but letters and digits ("State Name(In English)" -> "statenameinenglish").
_VILLAGE_COLUMNS: dict[str, tuple[str, ...]] = {
    "state_code": ("statecode", "statelgdcode"),
    "state_name": ("statenameinenglish", "statenameenglish", "statename"),
    "district_code": ("districtcode", "districtlgdcode"),
    "district_name": ("districtnameinenglish", "districtnameenglish", "districtname"),
    "sub_district_code": ("subdistrictcode", "subdistrictlgdcode"),
    "sub_district_name": (
        "subdistrictnameinenglish", "subdistrictnameenglish", "subdistrictname",
    ),
    "village_code": ("villagecode", "villagelgdcode"),
    "village_name": ("villagenameinenglish", "villagenameenglish", "villagename"),
    "village_name_local": (
        "villagenameinlocal", "villagenamelocal", "villagenameinlocallanguage",
    ),
    "village_category": ("villagecategory",),
    "village_status": ("villagestatus",),
    "census_2011_code": ("census2011code",),
    "census_2001_code": ("census2001code",),
}
_REQUIRED = (
    "state_code", "state_name", "district_code", "district_name",
    "sub_district_code", "sub_district_name", "village_code", "village_name",
)
_CODE_FIELDS = ("state_code", "district_code", "sub_district_code", "village_code")
_OPTIONAL_CODE_FIELDS = ("census_2011_code", "census_2001_code")
_EXCEL_NUMBER_RE = re.compile(r"^\d+\.0+$|^\d+(?:\.\d+)?[eE][+-]?\d+$")


def normalize_header(text: str) -> str:
    return re.sub(r"[^0-9a-z]", "", str(text or "").casefold())


def _decode(raw: bytes, source: str) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise LgdBuildError(
            f"{source}: not UTF-8 ({exc}). Re-download the CSV from LGD, or save it "
            "as 'CSV UTF-8' if it was opened in Excel; other encodings lose local-language names."
        ) from None


def _map_header(row: list[str]) -> dict[str, int] | None:
    normalized = [normalize_header(cell) for cell in row]
    mapping: dict[str, int] = {}
    for field, spellings in _VILLAGE_COLUMNS.items():
        for index, cell in enumerate(normalized):
            if cell in spellings:
                mapping[field] = index
                break
    return mapping if "village_code" in mapping else None


def _clean_code(value: str, field: str, line: int, source: str, *, optional: bool) -> str | None:
    text = str(value or "").strip()
    if not text or set(text) == {"0"}:
        if optional:
            return None  # census placeholder (0 / 000000) or blank: no code
        raise LgdBuildError(f"{source} line {line}: {field} is blank or zero")
    if _EXCEL_NUMBER_RE.match(text):
        raise LgdBuildError(
            f"{source} line {line}: {field} {text!r} looks converted to a number by "
            "Excel. Use the CSV as downloaded from LGD."
        )
    if not text.isdigit():
        raise LgdBuildError(f"{source} line {line}: {field} {text!r} is not a whole number")
    return text


def parse_village_csv(raw: bytes, source: str = "csv") -> list[dict]:
    """Rows of an LGD village export (CSV) as canonical dicts. Raises LgdBuildError."""
    rows = list(csv.reader(io.StringIO(_decode(raw, source))))
    return parse_village_table(rows, source)


def parse_village_table(
    rows: list[list[str]], source: str, *, state: tuple[str, str] | None = None
) -> list[dict]:
    """Village rows from a table whose header is in its first 15 lines.

    ``state`` (code, name) fills in State columns that an export leaves out
    (the LGD Excel village export names the state only in its title).
    """
    header_at, mapping = None, None
    for index, row in enumerate(rows[:15]):  # LGD exports may start with title lines
        mapping = _map_header(row)
        if mapping:
            header_at = index
            break
    if header_at is None or mapping is None:
        raise LgdBuildError(
            f"{source}: no header row with a 'Village Code' column in the first 15 lines. "
            "Is this an LGD village-wise export?"
        )
    required = [f for f in _REQUIRED if not (state and f in ("state_code", "state_name"))]
    missing = [f for f in required if f not in mapping]
    if missing:
        raise LgdBuildError(
            f"{source}: missing required column(s) {', '.join(missing)}. "
            f"Header found: {rows[header_at]}"
        )
    out = []
    for offset, row in enumerate(rows[header_at + 1:], start=header_at + 2):
        if not any(str(cell).strip() for cell in row):
            continue
        rec = {f: (str(row[i]).strip() if i < len(row) else "") for f, i in mapping.items()}
        if state:
            rec.setdefault("state_code", state[0])
            rec.setdefault("state_name", state[1])
            if not rec["state_code"]:
                rec["state_code"], rec["state_name"] = state
        for field in _CODE_FIELDS:
            rec[field] = _clean_code(rec[field], field, offset, source, optional=False)
        for field in _OPTIONAL_CODE_FIELDS:
            if field in rec:
                rec[field] = _clean_code(rec[field], field, offset, source, optional=True)
        for field in ("state_name", "district_name", "sub_district_name", "village_name"):
            if not rec[field]:
                raise LgdBuildError(f"{source} line {offset}: {field} is blank")
        out.append(rec)
    if not out:
        raise LgdBuildError(f"{source}: header found but no data rows")
    return out


def _hierarchy(*parts: tuple[str, str]) -> str:
    return " / ".join(f"{name}({_LABEL[etype]})" for etype, name in parts)


def build_state_file(
    rows: list[dict],
    *,
    source: str,
    downloaded: str | None = None,
    index_state: dict | None = None,
) -> dict:
    """State file (``STATE_FILE_SCHEMA``) from parsed village rows. Raises LgdBuildError."""
    states = {(r["state_code"], r["state_name"]) for r in rows}
    if len({code for code, _ in states}) != 1:
        raise LgdBuildError(f"{source}: rows cover more than one state: {sorted(states)}")
    issues: list[str] = []
    names: dict[tuple[str, str], set[str]] = {}
    seen_villages: dict[str, dict] = {}
    for r in rows:
        for etype in ("state", "district", "sub_district"):
            names.setdefault((etype, r[f"{etype}_code"]), set()).add(r[f"{etype}_name"])
        if r["village_code"] in seen_villages:
            raise LgdBuildError(f"{source}: village code {r['village_code']} appears twice")
        seen_villages[r["village_code"]] = r
    for (etype, code), spelled in sorted(names.items()):
        if len(spelled) > 1:
            raise LgdBuildError(f"{source}: {etype} code {code} has several names: {sorted(spelled)}")
    parent_of_sub: dict[str, str] = {}
    for r in rows:
        prior = parent_of_sub.setdefault(r["sub_district_code"], r["district_code"])
        if prior != r["district_code"]:
            raise LgdBuildError(
                f"{source}: sub-district {r['sub_district_code']} is under districts "
                f"{prior} and {r['district_code']}"
            )

    state_code, state_name = next(iter(states))
    state: dict[str, Any] = {
        "entity_type": "state",
        "state_lgd_code": state_code,
        "state_name_english": state_name,
    }
    for key in ("state_name_local", "state_or_ut", "census_2001_code", "census_2011_code"):
        if index_state and index_state.get(key) is not None:
            state[key] = index_state[key]
    districts: dict[str, dict] = {}
    subs: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: int(r["village_code"])):
        d = districts.get(r["district_code"])
        if d is None:
            d = districts[r["district_code"]] = {
                "entity_type": "district",
                "district_lgd_code": r["district_code"],
                "district_name_english": r["district_name"],
                "hierarchy": _hierarchy(("state", state_name)),
                "hierarchy_parts": {"state": state_name},
                "sub_districts": [],
            }
        s = subs.get(r["sub_district_code"])
        if s is None:
            s = subs[r["sub_district_code"]] = {
                "entity_type": "sub_district",
                "sub_district_lgd_code": r["sub_district_code"],
                "sub_district_name_english": r["sub_district_name"],
                "hierarchy": _hierarchy(("district", r["district_name"]), ("state", state_name)),
                "hierarchy_parts": {"district": r["district_name"], "state": state_name},
                "villages": [],
            }
            d["sub_districts"].append(s)
        village: dict[str, Any] = {
            "entity_type": "village",
            "village_lgd_code": r["village_code"],
            "village_name_english": r["village_name"],
            "village_name_local": r.get("village_name_local") or None,
            "village_category": r.get("village_category") or None,
            "village_status": r.get("village_status") or None,
            "census_2011_code": r.get("census_2011_code"),
            "hierarchy": _hierarchy(
                ("sub_district", r["sub_district_name"]),
                ("district", r["district_name"]),
                ("state", state_name),
            ),
            "hierarchy_parts": {
                "sub_district": r["sub_district_name"],
                "district": r["district_name"],
                "state": state_name,
            },
        }
        if r.get("census_2001_code"):
            village["census_2001_code"] = r["census_2001_code"]
        s["villages"].append(village)
    state["districts"] = sorted(districts.values(), key=lambda d: int(d["district_lgd_code"]))
    for d in state["districts"]:
        d["sub_districts"].sort(key=lambda s: int(s["sub_district_lgd_code"]))

    name_counts = Counter(r["village_name"].casefold() for r in rows)
    repeated = sorted(n for n, c in name_counts.items() if c > 1)
    if repeated:
        issues.append(
            f"{len(repeated)} village name(s) used more than once; these match as "
            f"ambiguous and need review: {', '.join(repeated[:10])}"
            + (" ..." if len(repeated) > 10 else "")
        )
    no_census = sum(1 for r in rows if not r.get("census_2011_code"))
    if no_census:
        issues.append(f"{no_census} village(s) have no Census 2011 code (blank or 0 in the export)")
    data: dict[str, Any] = {
        "schema": STATE_FILE_SCHEMA,
        "state_lgd_code": state_code,
        "state_name_english": state_name,
        "source": source,
        "downloaded": downloaded,
        "description": f"Local Government Directory: {state_name} villages (revenue hierarchy).",
        "validation": {
            "issue_count": len(issues),
            "issues": issues,
            "counts": {
                "state": 1,
                "district": len(districts),
                "sub_district": len(subs),
                "village": len(rows),
            },
            "village_category": dict(sorted(Counter(r.get("village_category") or "" for r in rows).items())),
            "village_status": dict(sorted(Counter(r.get("village_status") or "" for r in rows).items())),
        },
        "revenue": [state],
    }
    problems = validate_state_data(data)
    if problems:  # should never happen: guards the builder itself
        raise LgdBuildError(f"{source}: built file failed validation: {problems}")
    return data


def downloaded_date_from_name(name: str) -> str | None:
    """Download date from an LGD export name.

    ``LGD_Goa_villages_08Dec2026.csv`` -> ``2026-12-08`` (CSV export) and
    ``villageofSpecificState2026:12:29:13:36:10:024.xls`` or
    ``downloadDir2026_12_29_...`` -> ``2026-12-29`` (Excel exports).
    """
    numeric = re.search(r"(20\d\d)[:_-](\d\d)[:_-](\d\d)", name)
    if numeric:
        try:
            return datetime(*map(int, numeric.groups())).date().isoformat()
        except ValueError:
            pass
    match = re.search(r"(\d{1,2})([A-Za-z]{3})(\d{4})", name)
    if not match:
        return None
    try:
        return datetime.strptime("".join(match.groups()), "%d%b%Y").date().isoformat()
    except ValueError:
        return None


def state_file_name(state_code: str, state_name: str) -> str:
    slug = re.sub(r"[^0-9a-z]+", "_", state_name.casefold()).strip("_")
    return f"{int(state_code):02d}_{slug}.json.gz"
