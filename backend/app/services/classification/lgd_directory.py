"""Shared LGD hierarchy index and search."""

from __future__ import annotations

import bisect
import functools
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from rapidfuzz import process as _rf_process
from rapidfuzz.distance import Levenshtein as _RfLevenshtein

TOKEN_RE = re.compile(r"[0-9a-z]+")
# Drop parenthetical qualifiers for index variants only (display names stay intact).
PARENTHETICAL_RE = re.compile(r"\([^)]*\)")
PALETTE = [
    "#e7d3b0",
    "#7eb6d6",
    "#e9c46a",
    "#f4a261",
    "#2a9d8f",
    "#e76f51",
    "#cdb4db",
    "#90be6d",
    "#f4f1de",
    "#ffb703",
]
GROUP_COLOR = "#c4b6a0"


def _data_roots() -> list[Path]:
    here = Path(__file__).resolve().parent
    backend_root = here.parents[2]  # .../backend/app/services/classification -> backend
    repo_root = backend_root.parent
    return [backend_root, repo_root, here, Path.cwd()]


def find_hierarchy_path() -> Path:
    """Legacy single-file LGD hierarchy (``hierarchy_lgd.json``).

    Used only when ``backend/data/lgd/states/`` is absent (older checkouts or
    hand-placed files). Bundled data now lives in per-state files; see
    ``lgd_state_files``.
    """
    roots = _data_roots()
    backend_root, repo_root, here, cwd = roots[0], roots[1], roots[2], roots[3]
    candidates = [
        backend_root / "data" / "hierarchy_lgd.json",
        repo_root / "hierarchy_lgd.json",
        repo_root / "LGD and NCO" / "output" / "hierarchy_lgd.json",
        here / "output" / "hierarchy_lgd.json",
        cwd / "output" / "hierarchy_lgd.json",
        cwd / "LGD" / "output" / "hierarchy_lgd.json",
        cwd / "LGD and NCO" / "output" / "hierarchy_lgd.json",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "Could not find LGD data. Expected backend/data/lgd/states/*.json."
    )


def find_all_states_path() -> Path | None:
    """All-India states / UTs index (top-level revenue states only)."""
    from app.services.classification.lgd_state_files import states_index_path

    index = states_index_path()
    if index is not None:
        return index
    roots = _data_roots()
    backend_root, repo_root, cwd = roots[0], roots[1], roots[3]
    candidates = [
        backend_root / "data" / "hierarchy_all_states.json",
        repo_root / "hierarchy_all_states.json",
        cwd / "hierarchy_all_states.json",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def lgd_state_files() -> list[tuple[Path, dict]]:
    """Valid detailed state files, or the legacy single file when none are bundled."""
    from app.services.classification.lgd_state_files import (
        load_state_files,
        state_file_paths,
    )

    if state_file_paths():
        files = load_state_files()
        if files:
            return files
        raise FileNotFoundError("No valid LGD state file in backend/data/lgd/states/.")
    return load_state_files([find_hierarchy_path()])


def merge_all_states_into_hierarchy(primary: dict, all_states: dict | None) -> dict:
    """Append index states that have no detailed tree into primary revenue.

    A state already present in ``primary`` (matched by LGD code, or by name
    when a code is missing) keeps its detailed tree; the index adds only the
    top-level node for every other State / UT.
    """
    if not isinstance(all_states, dict):
        return primary
    extra = all_states.get("revenue")
    if not isinstance(extra, list) or not extra:
        return primary
    out = dict(primary)
    revenue = list(primary.get("revenue") or [])
    existing_codes = {
        str(s.get("state_lgd_code") or "").strip()
        for s in revenue
        if isinstance(s, dict)
    } - {""}
    existing_names = {
        normalize_name(s.get("state_name_english") or "")
        for s in revenue
        if isinstance(s, dict)
    } - {""}
    for state in extra:
        if not isinstance(state, dict):
            continue
        code = str(state.get("state_lgd_code") or "").strip()
        name = normalize_name(state.get("state_name_english") or "")
        if (code and code in existing_codes) or (name and name in existing_names):
            continue
        revenue.append(state)
        if code:
            existing_codes.add(code)
        if name:
            existing_names.add(name)
    out["revenue"] = revenue
    sources = []
    if primary.get("source"):
        sources.append(str(primary.get("source")))
    if all_states.get("source"):
        sources.append(str(all_states.get("source")))
    if sources:
        out["source"] = " + ".join(sources)
    desc_bits = [str(primary.get("description") or "").strip()]
    extra_desc = str(all_states.get("description") or "").strip()
    if extra_desc and extra_desc not in desc_bits[0]:
        desc_bits.append(extra_desc)
    out["description"] = " | ".join(b for b in desc_bits if b)
    return out


_WHITESPACE_RE = re.compile(r"\s+")


def normalize_name(name: str) -> str:
    return _WHITESPACE_RE.sub(" ", str(name).strip().casefold())


def tokenize(name: str) -> tuple[str, ...]:
    return tuple(TOKEN_RE.findall(normalize_name(name)))


def compact_name(name: str) -> str:
    return "".join(tokenize(name))


# State-only fallback prefixes used in government tables. Stripped only for
# the state fuzzy pass so village / local-body search stays unchanged.
_STATE_QUERY_PREFIX_RE = re.compile(
    r"^(?:nct(?:\s+of)?|state\s+of|ut\s+of|union\s+territory(?:\s+of)?)\s+",
    re.IGNORECASE,
)


# A list number in front of a place name: "1. Andhra Pradesh", "10) Goa",
# "(3) Goa", "2 - Bihar". A dash or colon needs a space after it, so codes
# such as "4-A Block" keep their number.
_LIST_NUMBER_RE = re.compile(r"^(?:\(\s*\d{1,3}\s*\)\s*|\d{1,3}\s*[.)]\s*|\d{1,3}\s*[-–:]\s+)")


def strip_list_number(label: str) -> str | None:
    """The label without a leading list number, or None when it has none.

    Only strips when a name follows (at least two letters), so "10",
    "1.5 lakh" and "2011-12" are left alone.
    """
    raw = str(label or "").strip()
    m = _LIST_NUMBER_RE.match(raw)
    if not m:
        return None
    rest = raw[m.end():].strip()
    if not rest or not rest[0].isalpha() or sum(ch.isalpha() for ch in rest) < 2:
        return None
    return rest


def strip_parentheticals(name: str) -> str:
    """Remove ``(...)`` qualifiers; used only for matching variants."""
    return normalize_name(PARENTHETICAL_RE.sub(" ", str(name or "")))


def indexable_name_forms(name: str) -> list[str]:
    """Normalized spelling variants for indexing — no place-name lexicon.

    Adds the parenthetical-stripped form so compact/token search treats
    ``Foo Bar (Un-Inhabited)`` like ``Foo Bar`` without changing display text.
    """
    forms: list[str] = []
    seen: set[str] = set()
    for candidate in (normalize_name(name), strip_parentheticals(name)):
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        forms.append(candidate)
    return forms


def consecutive_token_joins(tokens: tuple[str, ...], *, max_span: int = 3) -> list[str]:
    """Join adjacent tokens (``daulat``+``pur`` → ``daulatpur``).

    Handles compound vs spaced spellings without hardcoding any place names.
    """
    if len(tokens) < 2:
        return []
    span_limit = min(max_span, len(tokens))
    joins: list[str] = []
    seen: set[str] = set()
    for span in range(2, span_limit + 1):
        for start in range(0, len(tokens) - span + 1):
            joined = "".join(tokens[start : start + span])
            if len(joined) < 4 or joined in seen:
                continue
            seen.add(joined)
            joins.append(joined)
    return joins


def scalar_text(value) -> str | None:
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def humanize(label: str) -> str:
    parts = [part.capitalize() for part in str(label).split("_") if part]
    return " ".join("and" if part == "And" else part for part in parts)


def display_name(node: dict) -> str:
    entity_type = str(node.get("entity_type") or "")
    named = []
    for key, value in node.items():
        text = scalar_text(value)
        if text and "name" in key:
            named.append((key, text))
    preferred = [text for key, text in named if entity_type and entity_type in key and "english" in key]
    if not preferred:
        preferred = [text for key, text in named if entity_type and entity_type in key]
    if not preferred:
        preferred = [text for key, text in named if "english" in key]
    if not preferred and named:
        preferred = [named[0][1]]
    return preferred[0] if preferred else entity_type


def ancestor_names(ancestors: list[dict]) -> set[str]:
    names = set()
    for ancestor in ancestors:
        for key, value in ancestor.items():
            text = scalar_text(value)
            if text and "name" in key:
                names.add(normalize_name(text))
    return names


def own_alias_texts(
    node: dict, ancestors: list[dict], taken: set[str] | None = None
) -> list[str]:
    entity_type = str(node.get("entity_type") or "")
    if taken is None:
        taken = ancestor_names(ancestors)
    texts = []
    seen = set()
    for key, value in node.items():
        text = scalar_text(value)
        if not text or ("name" not in key and "number" not in key):
            continue
        if entity_type not in key and normalize_name(text) in taken:
            continue
        folded = normalize_name(text)
        if folded in seen:
            continue
        seen.add(folded)
        texts.append(text)
    return texts


def ancestor_codes(ancestors: list[dict]) -> dict[str, set[str]]:
    inherited: dict[str, set[str]] = {}
    for ancestor in ancestors:
        for key, value in ancestor.items():
            text = scalar_text(value)
            if text and key.endswith("_code"):
                inherited.setdefault(key, set()).add(text)
    return inherited


def own_codes(
    node: dict, ancestors: list[dict], inherited: dict[str, set[str]] | None = None
) -> list[tuple[str, str]]:
    if inherited is None:
        inherited = ancestor_codes(ancestors)
    pairs = []
    for key, value in node.items():
        text = scalar_text(value)
        if not text or not key.endswith("_code"):
            continue
        # Census placeholders (0 / 000 / 000000) are "no code", not a searchable code.
        if set(text) == {"0"}:
            continue
        if text in inherited.get(key, set()):
            continue
        pairs.append((key, text))
    return pairs


def primary_code(pairs: list[tuple[str, str]], entity_type: str) -> str | None:
    if not pairs:
        return None
    chosen = sorted(
        pairs,
        key=lambda item: (
            not ("lgd" in item[0] and entity_type in item[0]),
            entity_type not in item[0],
            "lgd" not in item[0],
            item[0],
        ),
    )
    return chosen[0][1]


def contains_entity(node) -> bool:
    if isinstance(node, dict):
        if isinstance(node.get("entity_type"), str):
            return True
        return any(contains_entity(value) for value in node.values() if isinstance(value, (dict, list)))
    if isinstance(node, list):
        return any(contains_entity(item) for item in node)
    return False


def detect_hierarchy_separator(root) -> str:
    def walk_for_separator(node):
        if isinstance(node, dict):
            hierarchy = node.get("hierarchy")
            if isinstance(hierarchy, str):
                match = re.search(r"\)([^0-9A-Za-z]+)(?=\S)", hierarchy)
                if match:
                    return match.group(1)
            for value in node.values():
                found = walk_for_separator(value)
                if found:
                    return found
        elif isinstance(node, list):
            for item in node:
                found = walk_for_separator(item)
                if found:
                    return found
        return None

    return walk_for_separator(root) or " "


def levenshtein(left: str, right: str, budget: int) -> int | None:
    if left == right:
        return 0
    if budget <= 0 or abs(len(left) - len(right)) > budget:
        return None
    previous = list(range(len(right) + 1))
    for i, left_char in enumerate(left, 1):
        current = [i]
        row_min = i
        for j, right_char in enumerate(right, 1):
            value = min(
                current[j - 1] + 1,
                previous[j] + 1,
                previous[j - 1] + (left_char != right_char),
            )
            current.append(value)
            if value < row_min:
                row_min = value
        if row_min > budget:
            return None
        previous = current
    distance = previous[-1]
    return distance if distance <= budget else None


def add_to_bucket(index: dict, key: str, record: dict, *, contiguous: bool = False) -> None:
    """Append ``record`` to ``index[key]`` unless it is already there.

    ``contiguous=True`` is for the hierarchy walk, which indexes all of one
    record's keys before moving on: a repeat can then only be the bucket's
    last element, so the check is O(1) instead of a scan. With every state
    loaded, a common token like "ward" has tens of thousands of records and
    the full scan made loading quadratic.
    """
    if not key:
        return
    bucket = index.setdefault(key, [])
    if contiguous:
        if not bucket or bucket[-1] is not record:
            bucket.append(record)
    elif all(existing is not record for existing in bucket):
        bucket.append(record)


class Directory:
    def __init__(self, data: dict, source: Path):
        self.data = data
        self.source = source
        self.lookup: dict[str, list[dict]] = {}
        self.compact_lookup: dict[str, list[dict]] = {}
        self.code_lookup: dict[str, list[dict]] = {}
        self.token_index: dict[str, list[dict]] = {}
        # State/UT abbrevs only — never written to lookup / token_index.
        self.state_abbrev_lookup: dict[str, list[dict]] = {}
        self.state_abbrev_compact: dict[str, list[dict]] = {}
        self.record_by_id: dict[int, dict] = {}
        self.name_token_count: dict[int, int] = {}
        self.entities: list[dict] = []
        self.nodes: list[dict] = []
        self.edges: list[dict] = []
        self.parent_of: dict[str, str | None] = {}
        self.hierarchy_separator = detect_hierarchy_separator(data)
        self._ancestor_cache: dict[tuple[int, ...], tuple[set[str], dict[str, set[str]]]] = {}
        # Normalized state name -> code, filled as state nodes are walked, so a
        # state's local_governments group (keyed by its name) knows its state.
        self._state_code_by_name: dict[str, str] = {}
        self._walk(data, None, [])
        del self._ancestor_cache
        self._apply_extra_aliases()
        self._apply_state_abbrevs()
        self._state_records = [
            rec for rec in self.entities if str(rec.get("entity_type") or "") == "state"
        ]
        self._layout()
        self.legend = self._legend()
        self._build_search_tables()

    def _build_search_tables(self) -> None:
        """Lookup tables for the prefix, fuzzy and similar-name stages.

        Built once after every alias is indexed. With all states loaded the
        token index has ~10^5 tokens and the directory ~2x10^5 entities, so
        these stages must not walk them in Python per query.
        """
        self._sorted_tokens = sorted(self.token_index)
        by_length: dict[int, list[str]] = defaultdict(list)
        for token in self._sorted_tokens:
            by_length[len(token)].append(token)
        self._tokens_by_length = dict(by_length)
        # Every compact name form of every record, flat, for "similar name".
        forms: list[str] = []
        owners: list[int] = []
        for position, record in enumerate(self.entities):
            seen: set[str] = set()
            for text in [record.get("name_english"), *(record.get("aliases") or [])]:
                if not text:
                    continue
                for form in indexable_name_forms(text):
                    compact = compact_name(form)
                    if compact in seen:
                        continue
                    seen.add(compact)
                    forms.append(compact)
                    owners.append(position)
        self._similar_forms = forms
        self._similar_owner = owners
        self._similar_forms_by_length: dict[int, list[int]] = defaultdict(list)
        for index, form in enumerate(forms):
            self._similar_forms_by_length[len(form)].append(index)

    def _tokens_with_prefix(self, prefix: str):
        tokens = self._sorted_tokens
        start = bisect.bisect_left(tokens, prefix)
        for index in range(start, len(tokens)):
            token = tokens[index]
            if not token.startswith(prefix):
                return
            yield token

    def _tokens_within(self, query: str, budget: int) -> list[tuple[str, int]]:
        """(token, distance) for index tokens within ``budget`` edits of ``query``."""
        out: list[tuple[str, int]] = []
        for length in range(len(query) - budget, len(query) + budget + 1):
            choices = self._tokens_by_length.get(length)
            if not choices:
                continue
            for token, distance, _ in _rf_process.extract(
                query, choices, scorer=_RfLevenshtein.distance,
                score_cutoff=budget, limit=None,
            ):
                out.append((token, int(distance)))
        return out

    def _index_alias_text(self, record: dict, text: str) -> None:
        """Index one steward alias onto an existing directory record."""
        display = str(record.get("name_english") or "")
        folded_display = normalize_name(display)
        alias = str(text or "").strip()
        if not alias:
            return
        if normalize_name(alias) == folded_display:
            return
        aliases = list(record.get("aliases") or [])
        if normalize_name(alias) not in {normalize_name(a) for a in aliases}:
            aliases.append(alias)
            record["aliases"] = aliases
        for form in indexable_name_forms(alias):
            add_to_bucket(self.lookup, form, record)
            tokens = tokenize(form)
            compact = "".join(tokens)
            if compact:
                add_to_bucket(self.compact_lookup, compact, record)
            for token in tokens:
                add_to_bucket(self.token_index, token, record)
            for joined in consecutive_token_joins(tokens):
                add_to_bucket(self.token_index, joined, record)
                add_to_bucket(self.compact_lookup, joined, record)

    def _apply_extra_aliases(self) -> None:
        """Attach curated short forms (NDMC, MCD, Delhi cantt, …) after walk."""
        from app.services.classification.lgd_aliases import iter_extra_alias_attachments

        for record, alias in iter_extra_alias_attachments(self.entities):
            self._index_alias_text(record, alias)

    def _index_state_abbrev_text(self, record: dict, text: str) -> None:
        """Index a state/UT abbrev into dedicated maps only (no token_index)."""
        alias = str(text or "").strip()
        if not alias:
            return
        folded = normalize_name(alias)
        if folded:
            add_to_bucket(self.state_abbrev_lookup, folded, record)
        compact = compact_name(alias)
        if compact:
            add_to_bucket(self.state_abbrev_compact, compact, record)

    def _apply_state_abbrevs(self) -> None:
        """Attach curated state/UT abbreviations after the hierarchy walk."""
        from app.services.classification.lgd_aliases import (
            ENABLE_STATE_ABBREV_ALIASES,
            iter_state_abbrev_attachments,
        )

        if not ENABLE_STATE_ABBREV_ALIASES:
            return
        for record, alias in iter_state_abbrev_attachments(self.entities):
            self._index_state_abbrev_text(record, alias)

    def lookup_state_abbrev(self, raw: str) -> list[dict]:
        """Return state records for a pure abbrev cell (dedicated maps only)."""
        text = str(raw or "").strip()
        if not text:
            return []
        hits: list[dict] = []
        folded = normalize_name(text)
        compact = compact_name(text)
        for key in (folded, compact):
            if not key:
                continue
            for index in (self.state_abbrev_lookup, self.state_abbrev_compact):
                for record in index.get(key, []):
                    if all(existing is not record for existing in hits):
                        hits.append(record)
        return hits

    @classmethod
    def load(cls) -> Directory:
        from app.services.classification.lgd_state_files import (
            lgd_data_dir,
            merge_state_files,
        )

        files = lgd_state_files()
        primary = merge_state_files(files)
        all_states_path = find_all_states_path()
        all_states = None
        if all_states_path is not None:
            with all_states_path.open(encoding="utf-8") as handle:
                all_states = json.load(handle)
        merged = merge_all_states_into_hierarchy(primary, all_states)
        return cls(merged, lgd_data_dir() or files[0][0])

    def _add_node(self, node: dict, parent_id: str | None) -> None:
        node["parent_id"] = parent_id
        self.nodes.append(node)
        self.parent_of[node["id"]] = parent_id
        if parent_id:
            self.edges.append({"from": parent_id, "to": node["id"]})

    def _index_entity(self, node: dict, ancestors: list[dict], parent_id: str | None) -> dict:
        entity_type = str(node["entity_type"])
        display = display_name(node)
        # Siblings share their ancestors: work out the ancestors' names and
        # codes once per parent, not once per village.
        chain = tuple(id(a) for a in ancestors)
        cached = self._ancestor_cache.get(chain)
        if cached is None:
            cached = self._ancestor_cache[chain] = (
                ancestor_names(ancestors), ancestor_codes(ancestors)
            )
        alias_texts = own_alias_texts(node, ancestors, cached[0])
        if normalize_name(display) not in {normalize_name(text) for text in alias_texts}:
            alias_texts.insert(0, display)

        code_pairs = own_codes(node, ancestors, cached[1])
        code = primary_code(code_pairs, entity_type)
        source_hierarchy = node.get("hierarchy")
        if isinstance(source_hierarchy, str) and source_hierarchy.strip():
            hierarchy = source_hierarchy.strip()
        else:
            labels = [
                f"{display_name(ancestor)}({humanize(ancestor['entity_type'])})"
                for ancestor in reversed(ancestors)
            ]
            hierarchy = self.hierarchy_separator.join(labels) if labels else None

        source_parts = node.get("hierarchy_parts")
        if isinstance(source_parts, dict) and source_parts:
            hierarchy_parts = dict(source_parts)
        elif ancestors:
            hierarchy_parts = {
                str(ancestor["entity_type"]): display_name(ancestor) for ancestor in ancestors
            }
        else:
            hierarchy_parts = None

        folded_display = normalize_name(display)
        aliases = [text for text in alias_texts if normalize_name(text) != folded_display]
        node_id = f"{entity_type}:{code}" if code else f"{entity_type}:{len(self.entities)}"
        if node_id in self.parent_of:
            node_id = f"{node_id}:{len(self.entities)}"

        record = {
            "node_id": node_id,
            "entity_type": entity_type,
            "lgd_code": code,
            "name_english": display,
            "aliases": aliases,
            "hierarchy": hierarchy,
            "hierarchy_parts": hierarchy_parts,
        }
        add = functools.partial(add_to_bucket, record=record, contiguous=True)
        for text in alias_texts:
            for form in indexable_name_forms(text):
                add(self.lookup, form)
                tokens = tokenize(form)
                compact = "".join(tokens)
                if compact:
                    add(self.compact_lookup, compact)
                for token in tokens:
                    add(self.token_index, token)
                # Spaced official names ↔ compound query tokens (general).
                for joined in consecutive_token_joins(tokens):
                    add(self.token_index, joined)
                    add(self.compact_lookup, joined)
        for _, coded in code_pairs:
            add(self.code_lookup, coded)
            add(self.code_lookup, coded.casefold())

        self.record_by_id[id(record)] = record
        self.name_token_count[id(record)] = len(tokenize(display))
        self.entities.append(record)
        self._add_node(
            {
                "id": node_id,
                "label": display,
                "kind": "entity",
                "entity_type": entity_type,
                "lgd_code": code,
                "hierarchy": hierarchy,
            },
            parent_id,
        )
        return record

    def _walk(
        self, node, parent_id: str | None, ancestors: list[dict], state_code: str | None = None
    ) -> None:
        if isinstance(node, dict) and isinstance(node.get("entity_type"), str):
            record = self._index_entity(node, ancestors, parent_id)
            if record["entity_type"] == "state" and record["lgd_code"]:
                state_code = str(record["lgd_code"])
                self._state_code_by_name.setdefault(
                    normalize_name(record["name_english"]), state_code
                )
            # The state an entity belongs to, for matching within chosen states.
            record["state_code"] = state_code
            next_ancestors = ancestors + [node]
            for value in node.values():
                if isinstance(value, list):
                    for item in value:
                        if isinstance(item, dict) and isinstance(item.get("entity_type"), str):
                            self._walk(item, record["node_id"], next_ancestors, state_code)
            return
        if isinstance(node, list):
            for item in node:
                self._walk(item, parent_id, ancestors, state_code)
            return
        if isinstance(node, dict):
            for key, value in node.items():
                if not isinstance(value, (dict, list)) or not contains_entity(value):
                    continue
                group_state = self._state_code_by_name.get(normalize_name(key), state_code)
                group_id = f"group:{key}:{len(self.nodes)}"
                self._add_node(
                    {
                        "id": group_id,
                        "label": humanize(key),
                        "kind": "group",
                        "entity_type": None,
                        "lgd_code": None,
                        "hierarchy": None,
                    },
                    parent_id,
                )
                self._walk(value, group_id, ancestors, group_state)

    def _layout(self) -> None:
        children: dict[str, list[str]] = defaultdict(list)
        seen_child = set()
        for edge in self.edges:
            children[edge["from"]].append(edge["to"])
            seen_child.add(edge["to"])
        by_id = {node["id"]: node for node in self.nodes}

        def place(node_id: str, depth: int) -> None:
            node = by_id[node_id]
            node["depth"] = depth
            for child in children.get(node_id, []):
                place(child, depth + 1)

        for node in self.nodes:
            if node["id"] not in seen_child:
                place(node["id"], 0)

    def _legend(self) -> list[dict]:
        counts = Counter(record["entity_type"] for record in self.entities)
        legend = []
        for index, (entity_type, count) in enumerate(counts.most_common()):
            color = PALETTE[index % len(PALETTE)]
            legend.append(
                {
                    "entity_type": entity_type,
                    "label": humanize(entity_type),
                    "color": color,
                    "count": count,
                }
            )
        colors = {item["entity_type"]: item["color"] for item in legend}
        for node in self.nodes:
            node["color"] = colors.get(node.get("entity_type") or "", GROUP_COLOR)
        return legend

    def path(self, node_id: str) -> list[str]:
        chain = []
        seen = set()
        while node_id and node_id not in seen:
            seen.add(node_id)
            chain.append(node_id)
            node_id = self.parent_of.get(node_id)
        chain.reverse()
        return chain

    def graph_payload(self) -> dict:
        counts = Counter(record["entity_type"] for record in self.entities)
        return {
            "source": str(self.source),
            "description": self.data.get("description"),
            "entity_count": len(self.entities),
            "counts": dict(counts),
            "legend": self.legend,
            "nodes": self.nodes,
            "edges": self.edges,
        }

    def _pack(self, query: str, matches: list[dict], kind: str, cap: int) -> dict:
        shown = []
        for record in matches[:cap]:
            shown.append(
                {
                    "node_id": record["node_id"],
                    "entity_type": record["entity_type"],
                    "lgd_code": record["lgd_code"],
                    "name_english": record["name_english"],
                    "aliases": record["aliases"],
                    "hierarchy": record["hierarchy"],
                    "hierarchy_parts": record["hierarchy_parts"],
                    "state_code": record.get("state_code"),
                    "path": self.path(record["node_id"]),
                }
            )
        return {"query": query, "kind": kind, "total": len(matches), "matches": shown}

    def _costs_for_token(self, query_token: str, fuzzy: bool) -> dict[int, int]:
        options: dict[int, int] = {}

        def offer(record: dict, cost: int) -> None:
            record_id = id(record)
            current = options.get(record_id)
            if current is None or cost < current:
                options[record_id] = cost

        for record in self.token_index.get(query_token, []):
            offer(record, 0)
        for token in self._tokens_with_prefix(query_token):
            if token == query_token:
                continue
            gap = len(token) - len(query_token)
            for record in self.token_index[token]:
                offer(record, gap)
        if fuzzy:
            budget = len(query_token) // 4
            if budget:
                for token, distance in self._tokens_within(query_token, budget):
                    if not distance or token.startswith(query_token):
                        continue
                    for record in self.token_index[token]:
                        offer(record, distance)
        return options

    def _match_tokens(self, query_tokens: tuple[str, ...], fuzzy: bool) -> list[dict]:
        combined: dict[int, int] | None = None
        for query_token in query_tokens:
            options = self._costs_for_token(query_token, fuzzy)
            if not options:
                return []
            if combined is None:
                combined = options
                continue
            shared = {
                record_id: combined[record_id] + cost
                for record_id, cost in options.items()
                if record_id in combined
            }
            if not shared:
                return []
            combined = shared
        ranked = []
        for record_id, cost in (combined or {}).items():
            record = self.record_by_id[record_id]
            extra = max(0, self.name_token_count.get(record_id, 0) - len(query_tokens))
            # Sort key must stay comparable — never include the record dict.
            ranked.append(
                (
                    cost,
                    extra,
                    record["name_english"] or "",
                    str(record["lgd_code"] or ""),
                    record,
                )
            )
        ranked.sort(key=lambda item: item[:-1])
        return [item[-1] for item in ranked]

    def _similar_records(self, query: str) -> list[dict]:
        # Compare against parenthetical-stripped compact forms so qualifiers
        # like "(Un-Inhabited)" do not exhaust the Levenshtein budget.
        folded = compact_name(strip_parentheticals(query) or query)
        budget = len(folded) // 4
        if budget <= 0:
            return []
        best_by_position: dict[int, int] = {}
        forms = self._similar_forms
        for length in range(len(folded) - budget, len(folded) + budget + 1):
            indexes = self._similar_forms_by_length.get(length)
            if not indexes:
                continue
            for _form, distance, at in _rf_process.extract(
                folded, [forms[i] for i in indexes], scorer=_RfLevenshtein.distance,
                score_cutoff=budget, limit=None,
            ):
                position = self._similar_owner[indexes[at]]
                current = best_by_position.get(position)
                if current is None or distance < current:
                    best_by_position[position] = int(distance)
        ranked = []
        for position in sorted(best_by_position):
            record = self.entities[position]
            best = best_by_position[position]
            ranked.append(
                (
                    best,
                    abs(len(compact_name(strip_parentheticals(record.get("name_english") or ""))) - len(folded)),
                    record.get("name_english") or "",
                    str(record.get("lgd_code") or ""),
                    record,
                )
            )
        ranked.sort(key=lambda item: item[:-1])
        return [item[-1] for item in ranked]

    def by_code(self, code: str) -> list[dict]:
        raw = str(code).strip()
        if not raw:
            return []
        hits = []
        for key in (raw, raw.casefold()):
            for record in self.code_lookup.get(key, []):
                if all(existing is not record for existing in hits):
                    hits.append(record)
        return hits

    @staticmethod
    def in_scope(record: dict, states: frozenset[str] | None) -> bool:
        """Whether a record is inside the chosen states. State/UT nodes always are."""
        return (
            states is None
            or record.get("entity_type") == "state"
            or record.get("state_code") in states
        )

    def search(
        self,
        query: str,
        limit: int = 30,
        suggestions: int = 3,
        states: frozenset[str] | None = None,
    ) -> dict:
        """Search cascade: code, exact, normalized, partial, fuzzy, similar, state-fuzzy.

        ``states`` (LGD state codes) limits every stage to entities in those
        states, before the stage decides whether it matched: an in-scope
        partial match wins over an exact match elsewhere. ``None`` = all.
        """
        raw = str(query).strip()
        folded = normalize_name(raw)
        if not folded:
            return {"query": "", "kind": None, "total": 0, "matches": []}
        if states is not None:
            states = frozenset(str(code) for code in states)

        def scoped(records: list[dict]) -> list[dict]:
            if states is None:
                return records
            return [r for r in records if self.in_scope(r, states)]

        code_hits = scoped(self.by_code(raw))
        if code_hits:
            return self._pack(raw, code_hits, "code", limit)

        exact = scoped(self.lookup.get(folded, []))
        if exact:
            return self._pack(raw, exact, "exact name", limit)

        compact_hits = scoped(self.compact_lookup.get(compact_name(raw), []))
        if compact_hits:
            return self._pack(raw, compact_hits, "normalized name", limit)

        query_tokens = tokenize(raw)
        if not query_tokens:
            return {"query": raw, "kind": None, "total": 0, "matches": []}

        partial = scoped(self._match_tokens(query_tokens, fuzzy=False))
        if partial:
            return self._pack(raw, partial, "partial name", limit)

        fuzzy = scoped(self._match_tokens(query_tokens, fuzzy=True))
        if fuzzy:
            return self._pack(raw, fuzzy, "fuzzy name", limit)

        similar = scoped(self._similar_records(raw))
        if similar:
            return self._pack(raw, similar, "similar name", suggestions)

        # State-only fuzzy / historical spelling fallback. Runs only when the
        # general cascade found nothing, so district / village / alias hits
        # (and their ranking) stay unchanged.
        state_hits, state_kind = self._state_fuzzy_records(raw)
        if state_hits:
            return self._pack(raw, state_hits, state_kind, limit)

        return {"query": raw, "kind": None, "total": 0, "matches": []}

    def _state_query_forms(self, query: str) -> list[str]:
        raw = str(query or "").strip()
        if not raw:
            return []
        forms = [raw]
        stripped = _STATE_QUERY_PREFIX_RE.sub("", raw).strip()
        if stripped and normalize_name(stripped) != normalize_name(raw):
            forms.append(stripped)
        return forms

    def _state_fuzzy_records(self, query: str) -> tuple[list[dict], str]:
        """Closest state/UT records when general search missed.

        Uses a slightly wider Levenshtein budget than village ``similar name``
        so common state misspellings (``Orissa`` → Odisha) still resolve, but
        only against the 36 state nodes. Ties at the same best distance stay
        multi-hit so matching can refuse auto-fill.
        """
        states = self._state_records
        if not states:
            return [], ""
        best_by_id: dict[int, tuple[int, dict]] = {}
        for form in self._state_query_forms(query):
            folded = compact_name(strip_parentheticals(form) or form)
            if len(folded) < 4:
                continue
            budget = min(4, max(2, (len(folded) + 1) // 3))
            for record in states:
                best: int | None = None
                texts = [record.get("name_english"), *(record.get("aliases") or [])]
                for text in texts:
                    if not text:
                        continue
                    for name_form in indexable_name_forms(text):
                        compact = compact_name(name_form)
                        if not compact:
                            continue
                        if compact == folded:
                            best = 0
                            break
                        distance = levenshtein(folded, compact, budget)
                        if distance is None:
                            continue
                        if best is None or distance < best:
                            best = distance
                    if best == 0:
                        break
                if best is None:
                    continue
                rec_id = id(record)
                current = best_by_id.get(rec_id)
                if current is None or best < current[0]:
                    best_by_id[rec_id] = (best, record)
        if not best_by_id:
            return [], ""
        best_distance = min(item[0] for item in best_by_id.values())
        ranked = [
            record
            for dist, record in best_by_id.values()
            if dist == best_distance
        ]
        ranked.sort(
            key=lambda rec: (
                rec.get("name_english") or "",
                str(rec.get("lgd_code") or ""),
            )
        )
        kind = "normalized name" if best_distance == 0 else "fuzzy name"
        return ranked, kind
