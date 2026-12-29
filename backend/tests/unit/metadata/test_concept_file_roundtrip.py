"""A catalogue ZIP workbook's NMDS sheet uploads back as concept metadata."""
from app.services.ingestion.wizard.table_export import table_to_excel_bytes
from app.services.metadata.metadata_excel import parse_concept_file


def test_release_workbook_nmds_sheet_parses_back():
    table = {"title": "GSDP", "columns": ["Year", "Value"], "rows": [["2024-25", "100"]]}
    nmds = [("Contact Organisation", "DES Delhi"), ("Data description", "GSDP at constant prices")]
    book = table_to_excel_bytes(table, metadata_pairs=[("Title", "GSDP")], nmds_pairs=nmds)

    parsed = parse_concept_file(book, "GSDP.xlsx")

    assert [(r["concept"], r["details"]) for r in parsed] == nmds
