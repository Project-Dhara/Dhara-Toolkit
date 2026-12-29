"""Read LGD portal exports and add them to a state file.

The LGD portal's "download" buttons give either a CSV (village-wise list) or
an Excel 2003 XML Spreadsheet saved as ``.xls``. Each Excel export has title
lines ("All Villages of Goa(State code : 30) State"), a header that may run
over two rows ("Village Name" / "(In English)"), the data, and a footer line
with the export time ("Dec 29, 2026, 1:36 PM").

Which export a file is comes from its title, not its file name. Exports this
module does not use are reported, never silently dropped:

* blocks: share their names with sub-districts, so adding them would make
  every sub-district name ambiguous;
* panchayats and panchayat wards: panchayat names mostly equal village names
  (adding them would stop most villages auto-filling) and panchayat wards
  are all named "Ward No N". Each village's panchayat is kept on the village
  (``gram_panchayats``) from the village-to-panchayat mapping instead, as
  data, not as searchable names;
* the urban ward "coverage" export: only partly filled in.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.services.classification.lgd_state_files import (
    LgdBuildError,
    _decode,
    _hierarchy,
    build_state_file,
    downloaded_date_from_name,
    normalize_header,
    parse_village_table,
    validate_state_data,
)

_SS = "{urn:schemas-microsoft-com:office:spreadsheet}"

# Normalised title fragment -> export kind. Order matters (longest first).
_TITLE_KINDS = (
    ("urbanlocalbodiesandwards", "urban_wards"),
    ("urbanlocalbodiesof", "urban_local_bodies"),
    ("villagetogrampanchayatmapping", "village_panchayats"),
    ("prilocalbodiesandwards", "panchayat_wards"),
    ("prilocalbodiesof", "panchayats"),
    ("traditionallocalbodies", "traditional_local_bodies"),
    ("allsubdistrictsof", "sub_districts"),
    ("alldistrictsof", "districts"),
    ("allvillagesof", "villages"),
    ("allblocksof", "blocks"),
)
USED_KINDS = (
    "villages", "districts", "sub_districts",
    "urban_local_bodies", "urban_wards", "village_panchayats",
)
_NOT_USED = {
    "blocks": "block names equal sub-district names; adding them would make those ambiguous",
    "panchayats": "panchayat names mostly equal village names; each village keeps its "
    "panchayat from the village-to-panchayat mapping instead",
    "panchayat_wards": "every panchayat ward is named 'Ward No N', so they can't be matched by name",
    "traditional_local_bodies": "not used yet",
    "urban_wards_coverage": "district / sub-district coverage is only partly filled in",
}
_STATE_IN_TITLE = re.compile(r"of\s+(.+?)\s*\(\s*state\s*code\s*:?\s*(\d+)\s*\)", re.I)
_EXPORT_TIME = re.compile(r"^[A-Z][a-z]{2} \d{1,2}, \d{4}, \d{1,2}:\d{2} [AP]M$")


@dataclass
class LgdExport:
    source: str
    kind: str
    title: str
    header: list[str]
    rows: list[list[str]]
    state: tuple[str, str] | None = None
    downloaded: str | None = None
    sha256: str = ""
    size: int = 0

    def records(self) -> list[dict[str, str]]:
        keys = [normalize_header(h) for h in self.header]
        return [
            {k: (row[i].strip() if i < len(row) else "") for i, k in enumerate(keys) if k}
            for row in self.rows
        ]

    @property
    def used(self) -> bool:
        return self.kind in USED_KINDS

    @property
    def not_used_reason(self) -> str:
        return _NOT_USED.get(self.kind, "not an export the build uses")


def read_xml_spreadsheet(raw: bytes, source: str) -> list[list[str]]:
    """Rows of an Excel 2003 XML Spreadsheet (all worksheets, in order).

    Parsed as a stream, row by row, so a 150 MB export (Uttar Pradesh's
    village-to-panchayat mapping) never sits in memory as an element tree.
    """
    out: list[list[str]] = []
    try:
        events = ET.iterparse(io.BytesIO(raw), events=("start", "end"))
        _event, root = next(events)
        if root.tag != f"{_SS}Workbook":
            raise LgdBuildError(f"{source}: XML, but not an Excel spreadsheet export")
        for event, element in events:
            if event != "end" or element.tag != f"{_SS}Row":
                continue
            cells: list[str] = []
            for cell in element.findall(f"{_SS}Cell"):
                index = cell.get(f"{_SS}Index")
                if index:
                    cells.extend([""] * (int(index) - 1 - len(cells)))
                data = cell.find(f"{_SS}Data")
                cells.append("".join(data.itertext()).strip() if data is not None else "")
            out.append(cells)
            element.clear()
            root.clear()
    except (ET.ParseError, StopIteration) as exc:
        raise LgdBuildError(f"{source}: not a readable LGD Excel export ({exc})") from None
    return out


def _split_table(rows: list[list[str]]) -> tuple[list[str], list[str], list[list[str]], list[str]]:
    """(title lines, header, data rows, footer lines) of an export sheet."""
    filled = lambda r: [c for c in r if c.strip()]  # noqa: E731
    header_at = next((i for i, r in enumerate(rows) if len(filled(r)) >= 3), None)
    if header_at is None:
        return [" ".join(filled(r)) for r in rows if filled(r)], [], [], []
    titles = [" ".join(filled(r)) for r in rows[:header_at] if filled(r)]
    header = [re.sub(r"\s+", " ", c).strip() for c in rows[header_at]]
    start = header_at + 1
    if start < len(rows) and filled(rows[start]) and all(
        c.strip().startswith("(") for c in filled(rows[start])
    ):
        sub = rows[start]
        header = [
            f"{h} {sub[i].strip()}".strip() if i < len(sub) and sub[i].strip() else h
            for i, h in enumerate(header)
        ]
        start += 1
    body, footer = [], []
    for row in rows[start:]:
        cells = filled(row)
        if len(cells) >= 2:
            body.append(row)
        elif cells:
            footer.append(cells[0])
    return titles, header, body, footer


def _export_date(footer: list[str], source: str) -> str | None:
    for line in footer:
        if _EXPORT_TIME.match(line.strip()):
            return datetime.strptime(line.strip(), "%b %d, %Y, %I:%M %p").date().isoformat()
    return downloaded_date_from_name(source)


def read_export(source: str, raw: bytes) -> LgdExport:
    """Classify and read one LGD export (CSV or Excel XML). Raises LgdBuildError."""
    if raw.lstrip()[:5] == b"<?xml" or raw.lstrip()[:1] == b"<":
        rows = read_xml_spreadsheet(raw, source)
        titles, header, body, footer = _split_table(rows)
        title = " | ".join(titles)
        folded = normalize_header(title)
        kind = next((k for frag, k in _TITLE_KINDS if frag in folded), "unknown")
        if kind == "urban_wards" and "districtcode" in {normalize_header(h) for h in header}:
            kind = "urban_wards_coverage"
        match = _STATE_IN_TITLE.search(title)
        state = (match.group(2), match.group(1).strip()) if match else None
        return LgdExport(
            source, kind, title, header, body, state, _export_date(footer, source),
            hashlib.sha256(raw).hexdigest(), len(raw),
        )
    text = _decode(raw, source)
    rows = list(csv.reader(io.StringIO(text)))
    return LgdExport(
        source, "villages", "", [], rows, None, downloaded_date_from_name(source),
        hashlib.sha256(raw).hexdigest(), len(raw),
    )


# ---------------------------------------------------------------------------
# Combining exports
# ---------------------------------------------------------------------------

def _code(value: str) -> str | None:
    text = str(value or "").strip()
    if text.endswith(".0"):
        text = text[:-2]
    if not text or set(text) == {"0"}:
        return None
    if not text.isdigit():
        raise LgdBuildError(f"code {value!r} is not a whole number")
    return text


def _text(value: str) -> str | None:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text or None


def _pick(rec: dict[str, str], *keys: str) -> str:
    for key in keys:
        if rec.get(key):
            return rec[key]
    return ""


def _village_rows(export: LgdExport) -> list[dict]:
    if export.header:  # Excel export: state comes from the title
        if export.state is None:
            raise LgdBuildError(f"{export.source}: no 'State Code' in the title")
        return parse_village_table([export.header, *export.rows], export.source, state=export.state)
    return parse_village_table(export.rows, export.source)


def _merge_village_rows(exports: list[LgdExport]) -> list[dict]:
    """One row per village from every village export; they must agree."""
    merged: dict[str, dict] = {}
    order: list[str] = []
    for export in exports:
        for row in _village_rows(export):
            code = row["village_code"]
            if code not in merged:
                merged[code] = dict(row)
                order.append(code)
                continue
            have = merged[code]
            for key, value in row.items():
                if not value:
                    continue
                if have.get(key) and have[key] != value:
                    raise LgdBuildError(
                        f"village {code}: {key} is {have[key]!r} in one export and "
                        f"{value!r} in {export.source}"
                    )
                have[key] = value
    if len(exports) > 1:
        counts = {e.source: len(_village_rows(e)) for e in exports}
        if len(set(counts.values())) > 1:
            raise LgdBuildError(f"village exports list different villages: {counts}")
    return [merged[c] for c in order]


def _check_name(kind: str, code: str, name: str | None, known: dict[str, str], source: str) -> None:
    if code in known and name and known[code] != name:
        raise LgdBuildError(
            f"{source}: {kind} {code} is named {name!r}, but {known[code]!r} in the village export"
        )


def build_state_from_exports(
    exports: list[LgdExport], *, index_state: dict | None = None
) -> tuple[dict, list[str]]:
    """State file from a set of exports, plus notes on what was used. Raises LgdBuildError."""
    by_kind: dict[str, list[LgdExport]] = {}
    for export in exports:
        by_kind.setdefault(export.kind, []).append(export)
    notes = [
        f"not used: {e.source} ({e.kind.replace('_', ' ')}): {e.not_used_reason}"
        for e in exports if not e.used
    ]
    villages = by_kind.get("villages")
    if not villages:
        raise LgdBuildError("no village export given; it is the base of a state file")
    for kind in USED_KINDS[1:]:
        if len(by_kind.get(kind, [])) > 1:
            raise LgdBuildError(f"more than one {kind.replace('_', ' ')} export given")
    used = [e for e in exports if e.used]
    states = {e.state[0] for e in used if e.state}
    if len(states) > 1:
        raise LgdBuildError(f"exports are for different states: {sorted(states)}")
    dates = sorted(d for d in (e.downloaded for e in used) if d)
    data = build_state_file(
        _merge_village_rows(villages),
        source="",
        downloaded=dates[-1] if dates else None,
        index_state=index_state,
    )
    state = data["revenue"][0]
    if states and state["state_lgd_code"] not in states:
        raise LgdBuildError(
            f"village rows are for state {state['state_lgd_code']}, other exports for {sorted(states)}"
        )
    _add_district_codes(state, by_kind.get("districts"), notes)
    _add_sub_district_codes(state, by_kind.get("sub_districts"), notes)
    _add_village_panchayats(state, by_kind.get("village_panchayats"), notes)
    counts = data["validation"]["counts"]
    counts["district"] = len(state["districts"])
    counts["sub_district"] = sum(len(d["sub_districts"]) for d in state["districts"])
    local_bodies = _urban_local_bodies(
        state, by_kind.get("urban_local_bodies"), by_kind.get("urban_wards"), notes
    )
    if local_bodies:
        data["local_governments"] = {"urban": {"municipalities_and_corporations": local_bodies}}
        data["validation"]["counts"]["local_body"] = len(local_bodies)
        data["validation"]["counts"]["ward"] = sum(len(lb["wards"]) for lb in local_bodies)
    problems = validate_state_data(data)
    if problems:
        raise LgdBuildError(f"built file failed validation: {problems}")
    return data, notes


def _add_district_codes(state: dict, exports: list[LgdExport] | None, notes: list[str]) -> None:
    if not exports:
        return
    export = exports[0]
    nodes = {d["district_lgd_code"]: d for d in state["districts"]}
    known = {c: d["district_name_english"] for c, d in nodes.items()}
    seen = set()
    for rec in export.records():
        code = _code(rec.get("districtcode", ""))
        if not code:
            continue
        name = _text(_pick(rec, "districtnameinenglish", "districtname"))
        _check_name("district", code, name, known, export.source)
        node = nodes.get(code)
        if node is None:
            # A wholly urban district (Kolkata) has no villages but is still a
            # district people name in data: keep it, with no sub-districts.
            state_name = state["state_name_english"]
            node = nodes[code] = {
                "entity_type": "district",
                "district_lgd_code": code,
                "district_name_english": name,
                "hierarchy": _hierarchy(("state", state_name)),
                "hierarchy_parts": {"state": state_name},
                "sub_districts": [],
            }
            state["districts"].append(node)
            notes.append(f"{export.source}: district {code} {name!r} has no villages; kept")
        seen.add(code)
        local = _text(rec.get("districtnameinlocal", ""))
        if local:
            node["district_name_local"] = local
        node["census_2001_code"] = _code(rec.get("census2001code", ""))
        node["census_2011_code"] = _code(rec.get("census2011code", ""))
    state["districts"].sort(key=lambda d: int(d["district_lgd_code"]))
    missing = sorted(set(nodes) - seen)
    if missing:
        notes.append(f"{export.source}: no row for district(s) {missing}")


def _add_sub_district_codes(state: dict, exports: list[LgdExport] | None, notes: list[str]) -> None:
    if not exports:
        return
    export = exports[0]
    districts = {d["district_lgd_code"]: d for d in state["districts"]}
    nodes = {s["sub_district_lgd_code"]: s for d in state["districts"] for s in d["sub_districts"]}
    known = {c: s["sub_district_name_english"] for c, s in nodes.items()}
    for rec in export.records():
        code = _code(_pick(rec, "subdistrictcode", "subdistrictlgdcode"))
        if not code:
            continue
        name = _text(_pick(rec, "subdistrictnameinenglish", "subdistrictname"))
        _check_name("sub-district", code, name, known, export.source)
        node = nodes.get(code)
        if node is None:
            district = districts.get(_code(rec.get("districtcode", "")))
            if district is None:
                notes.append(
                    f"{export.source}: sub-district {code} {name!r} is under an unknown "
                    "district; skipped"
                )
                continue
            state_name = state["state_name_english"]
            dname = district["district_name_english"]
            node = nodes[code] = {
                "entity_type": "sub_district",
                "sub_district_lgd_code": code,
                "sub_district_name_english": name,
                "hierarchy": _hierarchy(("district", dname), ("state", state_name)),
                "hierarchy_parts": {"district": dname, "state": state_name},
                "villages": [],
            }
            district["sub_districts"].append(node)
            district["sub_districts"].sort(key=lambda s: int(s["sub_district_lgd_code"]))
            notes.append(f"{export.source}: sub-district {code} {name!r} has no villages; kept")
        local = _text(rec.get("subdistrictnameinlocal", ""))
        if local:
            node["sub_district_name_local"] = local
        node["census_2001_code"] = _code(rec.get("census2001code", ""))
        node["census_2011_code"] = _code(rec.get("census2011code", ""))


def _add_village_panchayats(state: dict, exports: list[LgdExport] | None, notes: list[str]) -> None:
    """Keep each village's gram panchayat(s) on the village, as data only.

    Stored as a list of ``{lgd_code, name_english}`` dicts: the Directory only
    indexes a node's own scalar fields, so panchayat names never become extra
    names for the village and panchayat codes never resolve to villages.
    """
    if not exports:
        return
    export = exports[0]
    villages = {
        v["village_lgd_code"]: v
        for d in state["districts"] for s in d["sub_districts"] for v in s["villages"]
    }
    links: dict[str, list[dict]] = {}
    for rec in export.records():
        code = _code(rec.get("villagecode", ""))
        if not code:
            continue
        if code not in villages:
            raise LgdBuildError(f"{export.source}: village {code} is not in the village export")
        body = _code(rec.get("localbodycode", ""))
        if not body:
            continue
        entry = {"lgd_code": body, "name_english": _text(rec.get("localbodynameinenglish", ""))}
        if entry not in links.setdefault(code, []):
            links[code].append(entry)
    for code, village in villages.items():
        if code in links:
            village["gram_panchayats"] = sorted(links[code], key=lambda e: int(e["lgd_code"]))
    without = len(villages) - len(links)
    if without:
        notes.append(f"{without} village(s) have no gram panchayat (urban or unmapped)")


_BARE_WARD_RE = re.compile(r"^\s*(ward)?\s*(no\.?|number)?\s*[-.:]?\s*\d*\s*$", re.IGNORECASE)


def _urban_local_bodies(
    state: dict,
    bodies: list[LgdExport] | None,
    wards: list[LgdExport] | None,
    notes: list[str],
) -> list[dict]:
    if not bodies:
        if wards:
            raise LgdBuildError("urban wards given without the urban local bodies export")
        return []
    state_name = state["state_name_english"]
    records = bodies[0].records()
    # LGD's urban local body export has been seen with its census columns
    # shifted: "Census 2011 Code" repeats the body type code (4, 5) on every
    # row and "Census 2001 Code" holds a town code. Then keep that value
    # without claiming a census year.
    coded = [r for r in records if _code(r.get("localbodycode", ""))]
    shifted = bool(coded) and all(
        r.get("census2011code") and r.get("census2011code") == r.get("localbodytypecode")
        for r in coded
    )
    if shifted:
        notes.append(
            f"{bodies[0].source}: census columns look shifted (Census 2011 repeats the body "
            "type code); kept the other value as census_code, with no year"
        )
    out: dict[str, dict] = {}
    for rec in records:
        code = _code(rec.get("localbodycode", ""))
        if not code:
            continue
        name = _text(_pick(rec, "localbodynameinenglish", "localbodyname"))
        if not name:
            raise LgdBuildError(f"{bodies[0].source}: local body {code} has no name")
        if code in out:
            raise LgdBuildError(f"{bodies[0].source}: local body {code} appears twice")
        out[code] = {
            "entity_type": "local_body",
            "local_body_type": _text(rec.get("localbodytypename", "")),
            "local_body_lgd_code": code,
            "local_body_name_english": name,
            "local_body_name_local": _text(rec.get("localbodynameinlocal", "")),
            **(
                {"census_code": _code(rec.get("census2001code", ""))}
                if shifted
                else {
                    "census_2001_code": _code(rec.get("census2001code", "")),
                    "census_2011_code": _code(rec.get("census2011code", "")),
                }
            ),
            "hierarchy": " / ".join(
                p for p in (_text(rec.get("localbodytypename", "")), f"{state_name}(State)") if p
            ),
            "hierarchy_parts": {"state": state_name},
            "wards": [],
        }
    seen_wards: set[str] = set()
    qualified = 0
    for rec in (wards[0].records() if wards else []):
        body = _code(rec.get("localbodycode", ""))
        ward = _code(rec.get("wardcode", ""))
        if not body or not ward:
            continue
        if body not in out:
            raise LgdBuildError(f"{wards[0].source}: ward {ward} is under unknown local body {body}")
        if ward in seen_wards:
            raise LgdBuildError(f"{wards[0].source}: ward {ward} appears twice")
        seen_wards.add(ward)
        lb = out[body]
        listed = _text(rec.get("wardname", ""))
        name = listed
        if _BARE_WARD_RE.match(listed):
            # "Ward No. 1" alone names nothing: UP lists it under 143 bodies.
            # Name it the way LGD names wards elsewhere ("Mapusa (M Cl) -
            # Ward No.7") and keep the listed form, unsearched, beside it.
            name = f"{lb['local_body_name_english']} - {listed or 'Ward'}"
            qualified += 1
        # Ward numbers are left out on purpose: they are bare numbers ("7")
        # and the ward name already carries them ("Mapusa (M Cl) - Ward No.7").
        lb["wards"].append(
            {
                "entity_type": "ward",
                "local_body_lgd_code": body,
                "ward_code": ward,
                "ward_name_english": name,
                **({"listed_as": listed} if name != listed else {}),
                "hierarchy": (
                    f"{lb['local_body_name_english']}({lb['local_body_type'] or 'Local Body'})"
                    f" / {state_name}(State)"
                ),
                "hierarchy_parts": {
                    "local_body": lb["local_body_name_english"],
                    "state": state_name,
                },
            }
        )
    if qualified:
        notes.append(
            f"{qualified} ward(s) are listed by number only (\"Ward No. 1\"); named "
            "\"<local body> - <listed name>\" so they can be told apart"
        )
    for lb in out.values():
        lb["wards"].sort(key=lambda w: int(w["ward_code"]))
    if wards:
        empty = [lb["local_body_name_english"] for lb in out.values() if not lb["wards"]]
        if empty:
            notes.append(f"urban local bodies with no wards: {empty}")
    return sorted(out.values(), key=lambda lb: int(lb["local_body_lgd_code"]))


def describe(exports: list[LgdExport]) -> list[str]:
    """One line per export for the build report."""
    lines = []
    for e in exports:
        mark = "use " if e.used else "skip"
        count = len(e.rows) - (0 if e.header else 1)  # CSV rows include its header
        lines.append(f"  {mark} {e.kind:<24} {count:>5} rows  {e.downloaded or '-'}  {e.source}")
    return lines


def export_manifest(exports: list[LgdExport]) -> list[dict[str, Any]]:
    """What a state file was built from: enough to trace it to the exact downloads."""
    return [
        {
            "file": e.source,
            "kind": e.kind,
            "downloaded": e.downloaded,
            "rows": len(e.rows) - (0 if e.header else 1),
            "sha256": e.sha256,
        }
        for e in exports if e.used
    ]
