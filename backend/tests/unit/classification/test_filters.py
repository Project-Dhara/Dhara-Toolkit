"""Skip TOC/index tables and serial/contents junk classification columns."""
from __future__ import annotations

from app.services.classification.classifications import (
    _classifications_from_table_data,
    _collapse_near_duplicate_dimensions,
    _filter_classification_dict,
    _filter_columns_to_suggest_chips,
    _looks_like_index_or_toc_table,
    _looks_like_non_classification_column_name,
    _offers_classify_chip,
)


def test_detects_contents_index_table():
    toc = {
        "title": "Contents",
        "columns": ["Sl.No.", "Contents", "Page"],
        "rows": [
            {"Sl.No.": "1", "Contents": "Introduction", "Page": "1"},
            {"Sl.No.": "2", "Contents": "Vital Statistics", "Page": "15"},
        ],
    }
    assert _looks_like_index_or_toc_table(toc)
    assert _classifications_from_table_data([toc]) == {}


def test_detects_list_of_tables_by_title():
    table = {
        "title": "List of Tables",
        "columns": ["S.No", "Title", "Page No"],
        "rows": [
            {"S.No": "1", "Title": "Table A", "Page No": "3"},
            {"S.No": "2", "Title": "Table B", "Page No": "9"},
        ],
    }
    assert _looks_like_index_or_toc_table(table)


def test_real_stats_table_not_treated_as_toc():
    table = {
        "title": "Live births by sex and district",
        "columns": ["Sl.No.", "District", "Male", "Female", "Total"],
        "rows": [
            {"Sl.No.": "1", "District": "North", "Male": 10, "Female": 12, "Total": 22},
            {"Sl.No.": "2", "District": "South", "Male": 8, "Female": 9, "Total": 17},
            {"Sl.No.": "3", "District": "East", "Male": 11, "Female": 10, "Total": 21},
        ],
    }
    assert not _looks_like_index_or_toc_table(table)
    dims = _classifications_from_table_data([table])
    assert "District" in dims or "district" in {k.lower() for k in dims}
    assert not any(_looks_like_non_classification_column_name(k) for k in dims)


def test_serial_and_contents_column_names_excluded():
    assert _looks_like_non_classification_column_name("Sl.No.")
    assert _looks_like_non_classification_column_name("SL_NO")
    assert _looks_like_non_classification_column_name("Contents")
    assert _looks_like_non_classification_column_name("Page No.")
    assert not _looks_like_non_classification_column_name("District")
    assert not _looks_like_non_classification_column_name("Sex")
    # Values-based keep: description/caption headers are not name-denied.
    assert not _looks_like_non_classification_column_name("Description")
    assert not _looks_like_non_classification_column_name("Caption")
    assert not _looks_like_non_classification_column_name("Industry Description")


def test_placeholder_and_numeric_column_names_excluded():
    """Col_1 / bare numbers are extraction stubs, not classification dims."""
    assert _looks_like_non_classification_column_name("Col_1")
    assert _looks_like_non_classification_column_name("Col_12")
    assert _looks_like_non_classification_column_name("column_3")
    assert _looks_like_non_classification_column_name("Unnamed: 0")
    assert _looks_like_non_classification_column_name("15")
    assert _looks_like_non_classification_column_name("2023")
    assert _looks_like_non_classification_column_name("2023-24")
    assert _looks_like_non_classification_column_name("(1)")
    assert not _looks_like_non_classification_column_name("Age_15")
    assert not _looks_like_non_classification_column_name("District")


def test_placeholder_columns_not_rebuilt_as_classifications():
    table = {
        "title": "Broken header extract",
        "columns": ["Col_1", "15", "District"],
        "rows": [
            {"Col_1": "A", "15": "X", "District": "North"},
            {"Col_1": "B", "15": "Y", "District": "South"},
            {"Col_1": "C", "15": "Z", "District": "East"},
        ],
    }
    dims = _classifications_from_table_data([table])
    assert "District" in dims
    assert "Col_1" not in dims
    assert "15" not in dims


def test_filter_drops_stored_junk_keeps_real_dims():
    filtered = _filter_classification_dict({
        "Contents": [
            {"code": "", "value": "Introduction", "definition": None},
            {"code": "", "value": "Annexure", "definition": None},
        ],
        "Sl_No": [
            {"code": "", "value": "a", "definition": None},
            {"code": "", "value": "b", "definition": None},
        ],
        "Col_1": [
            {"code": "", "value": "foo", "definition": None},
            {"code": "", "value": "bar", "definition": None},
        ],
        "15": [
            {"code": "", "value": "x", "definition": None},
            {"code": "", "value": "y", "definition": None},
        ],
        "Sex": [
            {"code": "M", "value": "Male", "definition": None},
            {"code": "F", "value": "Female", "definition": None},
        ],
    })
    assert "Sex" in filtered
    assert "Contents" not in filtered
    assert "Sl_No" not in filtered
    assert "Col_1" not in filtered
    assert "15" not in filtered


def test_collapse_near_duplicate_dimensions():
    merged = _collapse_near_duplicate_dimensions({
        "State": [
            {"code": "", "value": "Delhi", "definition": None},
            {"code": "", "value": "Haryana", "definition": None},
            {"code": "", "value": "Punjab", "definition": None},
        ],
        "Name_of_State": [
            {"code": "", "value": "Delhi", "definition": None},
            {"code": "", "value": "Haryana", "definition": None},
            {"code": "", "value": "Punjab", "definition": None},
            {"code": "", "value": "UP", "definition": None},
        ],
        "Sex": [
            {"code": "", "value": "Male", "definition": None},
            {"code": "", "value": "Female", "definition": None},
        ],
    })
    assert "Sex" in merged
    # Near-identical state lists collapse to one canonical short name.
    state_keys = [k for k in merged if "state" in k.lower()]
    assert len(state_keys) == 1
    assert len(merged[state_keys[0]]) == 4


def test_positional_storage_keys_never_become_dimensions():
    """``__iN`` keys from dataset_rows must not surface as Classify chips."""
    assert _looks_like_non_classification_column_name("__i0")
    assert _looks_like_non_classification_column_name("__i2")
    filtered = _filter_classification_dict({
        "__i2": [
            {"code": "", "value": "Fitter", "definition": None},
            {"code": "", "value": "Welder", "definition": None},
        ],
        "Occupation": [
            {"code": "", "value": "Fitter", "definition": None},
            {"code": "", "value": "Welder", "definition": None},
            {"code": "", "value": "Machinist", "definition": None},
        ],
    })
    assert "Occupation" in filtered
    assert "__i2" not in filtered


def test_collapse_prefers_leaf_name_over_positional_key():
    """When Occupation and ``__i2`` share values, keep Occupation as the name."""
    merged = _collapse_near_duplicate_dimensions({
        "__i2": [
            {"code": "", "value": "Fitter", "definition": None},
            {"code": "", "value": "Welder", "definition": None},
        ],
        "Occupation": [
            {"code": "", "value": "Fitter", "definition": None},
            {"code": "", "value": "Welder", "definition": None},
        ],
    })
    assert list(merged.keys()) == ["Occupation"]


def test_free_text_contents_column_skipped_even_without_toc_shape():
    """Chapter-title text columns must not become Classify chips."""
    table = {
        "title": "Chapter overview",
        "columns": ["Section", "Summary"],
        "rows": [
            {
                "Section": "A very long chapter title about births in urban areas",
                "Summary": "Another long free-text summary line for chapter one",
            },
            {
                "Section": "A very long chapter title about deaths in rural areas",
                "Summary": "Another long free-text summary line for chapter two",
            },
            {
                "Section": "A very long chapter title about infant mortality trends",
                "Summary": "Another long free-text summary line for chapter three",
            },
            {
                "Section": "A very long chapter title about maternal health indicators",
                "Summary": "Another long free-text summary line for chapter four",
            },
            {
                "Section": "A very long chapter title about registration completeness",
                "Summary": "Another long free-text summary line for chapter five",
            },
            {
                "Section": "A very long chapter title about cause of death patterns",
                "Summary": "Another long free-text summary line for chapter six",
            },
            {
                "Section": "A very long chapter title about fertility differentials",
                "Summary": "Another long free-text summary line for chapter seven",
            },
            {
                "Section": "A very long chapter title about migration statistics",
                "Summary": "Another long free-text summary line for chapter eight",
            },
        ],
    }
    assert _classifications_from_table_data([table]) == {}


def test_job_column_is_an_occupation_column():
    from app.services.classification.classifications import _is_occupation_name

    assert _is_occupation_name("Job")
    assert _is_occupation_name("Jobs")
    assert _is_occupation_name("Job Title")
    assert _is_occupation_name("Occupation")
    assert not _is_occupation_name("Job ID")
    assert not _is_occupation_name("Sector")


def test_keeps_code_list_with_more_than_80_values():
    """A long category list is still a classification dimension."""
    labels = [f"Occupation {i}" for i in range(120)]
    table = {
        "title": "Workers by occupation",
        "columns": ["Occupation"],
        "rows": [{"Occupation": label} for label in labels],
    }
    dims = _classifications_from_table_data([table])
    assert "Occupation" in dims
    assert len(dims["Occupation"]) == 120


def test_identifier_column_names_excluded():
    assert _looks_like_non_classification_column_name("recordid")
    assert _looks_like_non_classification_column_name("Record_ID")
    assert _looks_like_non_classification_column_name("Record ID")
    assert _looks_like_non_classification_column_name("UUID")
    assert _looks_like_non_classification_column_name("guid")
    assert _looks_like_non_classification_column_name("id")
    assert _looks_like_non_classification_column_name("rowid")
    assert not _looks_like_non_classification_column_name("Organisation")
    assert not _looks_like_non_classification_column_name("State")


def test_recordid_not_rebuilt_as_classification():
    """Employee-style near-unique short IDs are not categorical dimensions."""
    rows = [
        {
            "recordid": f"REC{i:03d}",
            "Organisation": "Org A" if i % 2 == 0 else "Org B",
            "State": "Delhi" if i % 3 == 0 else "Haryana" if i % 3 == 1 else "Punjab",
        }
        for i in range(30)
    ]
    table = {
        "title": "Employee Details by Organisation and State",
        "columns": ["recordid", "Organisation", "State"],
        "rows": rows,
    }
    dims = _classifications_from_table_data([table])
    keys = {k.lower() for k in dims}
    assert "recordid" not in keys
    assert "organisation" in keys
    assert "state" in keys


def test_filter_drops_stored_recordid_and_id_tokens():
    filtered = _filter_classification_dict({
        "recordid": [
            {"code": "", "value": f"REC{i:03d}", "definition": None}
            for i in range(10)
        ],
        "MysteryId": [
            {"code": "", "value": f"X{i:04d}", "definition": None}
            for i in range(12)
        ],
        "State": [
            {"code": "", "value": "Delhi", "definition": None},
            {"code": "", "value": "Haryana", "definition": None},
        ],
    })
    assert "State" in filtered
    assert "recordid" not in filtered
    assert "MysteryId" not in filtered


def test_value_based_drops_renamed_id_column():
    """Near-unique code tokens are dropped even when the name is not deny-listed."""
    rows = [
        {
            "emp_key": f"REC{i:03d}",
            "Organisation": f"Org {i % 5}",
            "State": "Delhi" if i % 2 == 0 else "Haryana",
        }
        for i in range(40)
    ]
    table = {
        "title": "Employee Details",
        "columns": ["emp_key", "Organisation", "State"],
        "rows": rows,
    }
    dims = _classifications_from_table_data([table])
    keys = {k.lower() for k in dims}
    assert "emp_key" not in keys
    assert "organisation" in keys
    assert "state" in keys


def test_keeps_large_near_unique_occupation_list():
    """Employee microdata often has hundreds of distinct occupation titles."""
    titles = [f"Manager (Unit {i})" for i in range(831)]
    # Mostly unique titles across rows (near-unique), still a classification dim.
    rows = [{"Occupation": titles[i % 831], "State": "Delhi" if i % 2 == 0 else "Goa"} for i in range(900)]
    dims = _classifications_from_table_data([{
        "title": "Employee Details",
        "columns": ["Occupation", "State"],
        "rows": rows,
    }])
    assert "Occupation" in dims
    assert len(dims["Occupation"]) == 831
    assert "State" in dims


def test_keeps_many_organisations_and_state_codebook():
    """High-cardinality real categories must not be dropped by distinct-band rules."""
    orgs = [f"Organisation {i}" for i in range(40)]
    states = [
        "Andhra Pradesh", "Bihar", "Delhi", "Goa", "Gujarat", "Haryana",
        "Karnataka", "Kerala", "Maharashtra", "Odisha", "Punjab", "Rajasthan",
        "Tamil Nadu", "Telangana", "Uttar Pradesh", "West Bengal",
        "Assam", "Jharkhand", "Chhattisgarh", "Uttarakhand",
    ]
    rows = []
    for i in range(100):
        rows.append({
            "Organisation": orgs[i % len(orgs)],
            "State": states[i % len(states)],
        })
    # Codebook-shaped extract: one row per state label (single-word + multi-word).
    state_book = {
        "title": "State list",
        "columns": ["State"],
        "rows": [{"State": s} for s in states],
    }
    employee = {
        "title": "Employees",
        "columns": ["Organisation", "State"],
        "rows": rows,
    }
    dims = _classifications_from_table_data([employee, state_book])
    keys = {k.lower() for k in dims}
    assert "organisation" in keys
    assert "state" in keys
    assert len(dims[[k for k in dims if k.lower() == "organisation"][0]]) == 40


def test_suggest_only_chips_drop_sex_and_age_and_unmatched_occupation():
    """Classify API filter: Sex/Age/unmatched Occupation with no value hits → no chip."""
    sex = {
        "name": "Sex",
        "codes": [
            {"code": "", "value": "Male", "definition": None},
            {"code": "", "value": "Female", "definition": None},
        ],
        "matchable": False,
        "suggest_candidates": [],
    }
    age = {
        "name": "AGE_(Years)",
        "codes": [
            {"code": "", "value": "0-4", "definition": None},
            {"code": "", "value": "5-9", "definition": None},
            {"code": "", "value": "10-14", "definition": None},
        ],
        "matchable": False,
        "suggest_candidates": [],
    }
    occupation = {
        "name": "OCCUPATION",
        "codes": [
            {"code": "", "value": "CLERICAL WORKERS", "definition": None},
            {"code": "", "value": "SERVICE WORKERS", "definition": None},
        ],
        "matchable": False,
        "suggest_candidates": [],
    }
    matchable_nic = {
        "name": "Industry",
        "codes": [
            {"code": "", "value": "Growing of wheat", "definition": None},
            {"code": "", "value": "Growing of rice", "definition": None},
        ],
        "matchable": True,
        "suggest_candidates": [{"standard_id": "nic_2008", "name": "NIC 2008"}],
    }
    district = {
        "name": "District",
        "codes": [
            {"code": "", "value": "North", "definition": None},
            {"code": "", "value": "South", "definition": None},
        ],
        "matchable": False,
        "suggest_candidates": [],
    }
    assert not _offers_classify_chip(sex)
    assert not _offers_classify_chip(age)
    assert not _offers_classify_chip(occupation)
    assert _offers_classify_chip(matchable_nic)
    assert not _offers_classify_chip(district)  # header is not a keep shortcut
    district["lgd_matchable"] = True
    assert _offers_classify_chip(district)
    filtered = _filter_columns_to_suggest_chips(
        [sex, age, occupation, matchable_nic, district]
    )
    names = {c["name"] for c in filtered}
    assert names == {"Industry", "District"}


# --- Part C: display rules (industry header, partial probe hits) -------------

import json

from app.services.classification.classifications import (
    _is_industry_display_name,
    _is_occupation_name,
)
from app.services.classification.column_match_probe import probe_result_to_suggest_meta
from tests.support.paths import FIXTURES_DIR


def _codes(*values):
    return [{"code": "", "value": v, "definition": None} for v in values]


def _col(name, values, **probe):
    base = {"matchable": False, "suggest_candidates": [], "best_hits": 0, "partial_candidates": []}
    return {"name": name, "codes": _codes(*values), **base, **probe}


def test_header_rules_fixture_shared_with_frontend():
    path = FIXTURES_DIR / "classification" / "classify_header_rules.json"
    for case in json.loads(path.read_text(encoding="utf-8"))["cases"]:
        assert _is_industry_display_name(case["header"]) is case["industry_display"], case
        assert _is_occupation_name(case["header"]) is case["occupation"], case


def test_partial_hit_description_column_is_kept():
    description = _col(
        "Description",
        ["Food Products", "Textiles products", "Paper & Paper products"],
        best_hits=1,
        best_hit_rate=0.33,
        partial_candidates=[{"standard_id": "nic_2008", "name": "NIC 2008", "hits": 1}],
    )
    assert _offers_classify_chip(description)
    assert description["matchable"] is False


def test_industry_header_with_zero_hits_is_dropped():
    assert not _offers_classify_chip(_col("Industry", ["Food", "Paper"]))
    assert not _offers_classify_chip(_col("NIC code description", ["Food", "Paper"]))


def test_payload_with_no_flags_hides_the_chip():
    assert not _offers_classify_chip({"name": "Occupation", "codes": _codes("Clerk", "Driver")})
    assert not _offers_classify_chip({"name": "Territory", "codes": _codes("Delhi", "Kerala")})
    assert not _offers_classify_chip({"name": "Industry", "codes": _codes("Food", "Paper")})


def test_sex_with_no_hits_still_dropped():
    assert not _offers_classify_chip(_col("Sex", ["Male", "Female"]))
    assert not _offers_classify_chip(_col("Industry ID", ["Food", "Paper"]))


def test_economic_activity_uses_value_matching_only():
    no_hits = _col("Economic activity", ["A", "B"])
    generic = _col("Category", ["A", "B"])
    assert _offers_classify_chip(no_hits) == _offers_classify_chip(generic) is False
    matched = _col("Economic activity", ["A", "B"], matchable=True, suggest_candidates=[{"standard_id": "nic_2008"}])
    assert _offers_classify_chip(matched)
    assert _offers_classify_chip(_col("Activity", ["A", "B"], best_hits=1))


def test_numeric_industry_column_excluded_before_header_rule():
    table = {
        "columns": ["Industry", "Count"],
        "rows": [{"Industry": str(i), "Count": str(i * 3)} for i in range(10)],
    }
    assert _classifications_from_table_data([table]) == {}


def test_probe_meta_adds_partial_fields_only():
    probe = {
        "matchable": False,
        "suggest_candidates": [],
        "domain_key": None,
        "domain_confidence": "weak",
        "selected_standard_id": None,
        "auto_selected": False,
        "sample_hash": "h",
        "all_results": [
            {"standard_id": "nco_2015", "name": "NCO", "qualifies": False, "hits": 0, "attempted": 3, "hit_rate": 0.0, "path": "verify"},
            {"standard_id": "nic_2008", "name": "NIC", "qualifies": False, "hits": 1, "attempted": 3, "hit_rate": 0.3333, "path": "verify"},
        ],
    }
    meta = probe_result_to_suggest_meta(probe)
    assert meta["matchable"] is False and meta["suggest_candidates"] == []
    assert meta["best_hits"] == 1 and meta["best_hit_rate"] == 0.3333
    assert [c["standard_id"] for c in meta["partial_candidates"]] == ["nic_2008"]
    qualified = dict(probe, matchable=True, suggest_candidates=[{"standard_id": "nic_2008"}])
    qualified["all_results"] = [dict(r, qualifies=r["standard_id"] == "nic_2008", hits=3) for r in probe["all_results"]]
    meta_q = probe_result_to_suggest_meta(qualified)
    assert meta_q["matchable"] is True
    assert all(c["standard_id"] != "nic_2008" for c in meta_q["partial_candidates"])


# Labour 6.2: steward joined multi-line industry labels, making the stub column
# "free text" (near-unique, long). A partial NIC hit must keep it.
_JOINED_INDUSTRY = [
    "Food Products",
    "Beverages, Tobacco & Tobacco products",
    "Textiles products",
    "Wood products, Furniture & Fixtures",
    "Paper & Paper products, Printing publishing & allied",
    "Leather & Leather Fur, prod. (except repair)",
    "Rubber, Plastic, Petroleum Coal Products",
    "Chemical & Chemical products, (except Petrol lium & Coal)",
    "Non-metallic Mineral products",
    "Basic Metal & Alloy Industry",
    "Metal products and Parts, Machinery & Transport, Equipment-Machine tools, including Eletrical appliances",
]


def _stub_table(labels):
    return {
        "columns": ["2022", "Description"],
        "rows": [{"2022": str(100 + i), "Description": v} for i, v in enumerate(labels)],
    }


def _no_probe_hits(values):
    return {"matchable": False, "suggest_candidates": [], "best_hits": 0, "partial_candidates": []}


def test_free_text_label_column_kept_on_partial_catalogue_hit(monkeypatch):
    from app.services.classification import classifications as cls

    monkeypatch.setattr(
        cls,
        "_probe_column_values",
        lambda values: {
            "matchable": False,
            "suggest_candidates": [],
            "best_hits": 1,
            "partial_candidates": [{"standard_id": "nic_2008", "hits": 1}],
        },
    )
    out = _classifications_from_table_data([_stub_table(_JOINED_INDUSTRY)])
    assert [e["value"] for e in out["Description"]] == _JOINED_INDUSTRY


def test_free_text_label_column_without_catalogue_hit_still_dropped(monkeypatch):
    from app.services.classification import classifications as cls

    monkeypatch.setattr(cls, "_probe_column_values", _no_probe_hits)
    assert _classifications_from_table_data([_stub_table(_JOINED_INDUSTRY)]) == {}


class _LinkedCursor:
    def __init__(self, ds_rows, row_triples=None):
        self._ds_rows = ds_rows
        # Optional (dataset_id, columns_schema, row_data) rows for the JOIN query.
        self._row_triples = row_triples or []
        self._result = []
        self.sql = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.sql.append(sql)
        if "dataset_rows" in sql:
            self._result = list(self._row_triples)
        elif "classifications" in sql:
            self._result = [(c,) for c in self._ds_rows]
        else:
            self._result = []

    def fetchall(self):
        return self._result


class _LinkedConn:
    def __init__(self, ds_rows, row_triples=None):
        self.cur = _LinkedCursor(ds_rows, row_triples=row_triples)

    def cursor(self):
        return self.cur


def test_linked_rebuild_unions_same_named_columns_across_tables():
    from app.services.classification.classifications import _classifications_from_linked_datasets

    sheet_a = {"Description": [{"code": "C1", "value": "Food Products"}, {"code": "", "value": "Textiles"}]}
    sheet_b = {
        "Description": [{"code": "", "value": "textiles"}, {"code": "", "value": "Sanitary Services"}],
        "District": [{"code": "", "value": "North"}, {"code": "", "value": "South"}],
    }
    conn = _LinkedConn([sheet_a, {}, sheet_b])
    out = _classifications_from_linked_datasets(conn, "M1")
    assert [e["value"] for e in out["Description"]] == ["Food Products", "Textiles", "Sanitary Services"]
    assert out["Description"][0]["code"] == "C1"
    assert [e["value"] for e in out["District"]] == ["North", "South"]
    assert any("ORDER BY dataset_id" in s for s in conn.cur.sql)


def test_multi_table_description_pools_before_free_text_keep(monkeypatch):
    """Labour 6.2: sheet-1 Description alone looks free-text; sheet-2 keeps.

    Keep must run on the pooled union so both sheets' labels appear (≈28), not
    only the sheet that cleared the per-table free-text bar (≈11).
    """
    from app.services.classification import classifications as cls

    sheet1 = [
        "Food Products",
        "Beverages, Tobacco & Tobacco products",
        "Textiles products",
        "Wood products, Furniture & Fixtures",
        "Paper & Paper products",
        "Printing publishing & allied",
        "Leather & Leather Fur",
        "prod. (except repair)",
        "Rubber, Plastic, Petroleum Coal Products",
        "Chemical  & Chemical products",
        "(except Petrol lium & Coal)",
        "Non-metallic Mineral  products",
        "Basic Metal & Alloy Industry",
        "Metal  products and  Parts",
        "Machinery &  Transport",
        "Equipment-Machine tools",
        "including Eletrical appliances",
    ]
    sheet2 = [
        "Electricity, Gas  and Stream Water",
        "Works and Supply.",
        "Wholesale  Trade in Fuel,",
        "Chemicals, Perfumery, Ceramics Glass",
        "Public Administration  and",
        "Defence  Services",
        "Sanitary Services",
        "Repair of Capital Goods &",
        "Repair Services",
        "Miscellaneous unspecified Group",
        "TOTAL",
    ]

    def _probe(values):
        texts = [str((e or {}).get("value") or "") for e in (values or [])]
        # Mimic sheet-2 alone: short avg_len is categorical; pooled set is
        # free-text but gets a partial catalogue hit (as in production).
        if any("Electricity" in t for t in texts) and any("Food Products" in t for t in texts):
            return {
                "matchable": False,
                "suggest_candidates": [],
                "best_hits": 1,
                "partial_candidates": [{"standard_id": "nic_2008", "hits": 1}],
            }
        if any("Electricity" in t for t in texts):
            return {
                "matchable": False,
                "suggest_candidates": [],
                "best_hits": 0,
                "partial_candidates": [],
            }
        return {
            "matchable": False,
            "suggest_candidates": [],
            "best_hits": 0,
            "partial_candidates": [],
        }

    monkeypatch.setattr(cls, "_probe_column_values", _probe)

    t1 = {
        "columns": ["Description"],
        "rows": [{"Description": v} for v in sheet1],
    }
    t2 = {
        "columns": ["Description"],
        "rows": [{"Description": v} for v in sheet2],
    }
    alone1 = _classifications_from_table_data([t1])
    alone2 = _classifications_from_table_data([t2])
    assert "Description" not in alone1  # free-text, no probe hit
    assert [e["value"] for e in alone2["Description"]] == sheet2

    pooled = _classifications_from_table_data([t1, t2])
    assert [e["value"] for e in pooled["Description"]] == sheet1 + sheet2


def test_linked_rebuild_single_table_unchanged():
    from app.services.classification.classifications import _classifications_from_linked_datasets

    only = {"Sex": [{"code": "1", "value": "Male"}, {"code": "2", "value": "Female"}]}
    out = _classifications_from_linked_datasets(_LinkedConn([only]), "M1")
    assert out == {"Sex": [
        {"code": "1", "value": "Male", "definition": None},
        {"code": "2", "value": "Female", "definition": None},
    ]}


def test_linked_rebuild_uses_schema_not_positional_row_keys():
    """Row scan must use columns_schema / leaf names, never ``__iN`` as dims."""
    from app.services.classification.classifications import _classifications_from_linked_datasets

    schema = {
        "columns": [
            {"name": "Industry"},
            {"name": "Units"},
            {"name": "Occupation"},
        ]
    }
    rows = [
        {
            "Industry": "Metal products",
            "Units": "10",
            "Occupation": "Fitter",
            "__i0": "Metal products",
            "__i1": "10",
            "__i2": "Fitter",
        },
        {
            "Industry": "Textiles",
            "Units": "3",
            "Occupation": "Weaver",
            "__i0": "Textiles",
            "__i1": "3",
            "__i2": "Weaver",
        },
        {
            "Industry": "Food products",
            "Units": "5",
            "Occupation": "Packer",
            "__i0": "Food products",
            "__i1": "5",
            "__i2": "Packer",
        },
    ]
    triples = [("DS1", schema, r) for r in rows]
    out = _classifications_from_linked_datasets(_LinkedConn([{}], row_triples=triples), "M1")
    assert "Occupation" in out
    assert "__i2" not in out
    assert "__i0" not in out
    assert {e["value"] for e in out["Occupation"]} == {"Fitter", "Weaver", "Packer"}
    assert "Industry" in out
