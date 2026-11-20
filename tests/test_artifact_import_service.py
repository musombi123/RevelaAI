from __future__ import annotations

from io import BytesIO

from services.artifact_import_service import build_import_preview


def test_csv_import_creates_editable_spreadsheet_source():
    kind, preview = build_import_preview(
        "sales.csv",
        b"Product,Quantity\nTea,12\nCoffee,8\n",
    )
    source = preview["editable_source"]

    assert kind == "spreadsheet"
    assert source["kind"] == "spreadsheet"
    assert source["payload"]["sheets"][0]["headers"] == ["Product", "Quantity"]
    assert source["payload"]["sheets"][0]["rows"] == [["Tea", "12"], ["Coffee", "8"]]
    assert preview["compatibility"]["level"] == "editable"


def test_markdown_import_preserves_heading_structure():
    kind, preview = build_import_preview(
        "notes.md",
        b"# Overview\nFirst paragraph.\n\n## Next steps\nDo the work.\n",
    )

    assert kind == "document"
    source = preview["editable_source"]["payload"]
    assert source["sections"][0]["heading"] == "Overview"
    assert source["sections"][1]["heading"] == "Next steps"
    assert source["sections"][1]["level"] == 2


def test_docx_import_extracts_text_and_warns_about_formatting_round_trip():
    from docx import Document

    document = Document()
    document.add_heading("Project brief", level=1)
    document.add_paragraph("Preserve the original file.")
    buffer = BytesIO()
    document.save(buffer)

    kind, preview = build_import_preview("project.docx", buffer.getvalue())
    source = preview["editable_source"]["payload"]

    assert kind == "document"
    assert source["sections"][0]["heading"] == "Project brief"
    assert "Preserve the original file." in source["sections"][0]["paragraphs"]
    assert preview["compatibility"]["level"] == "partial"
    assert preview["compatibility"]["warnings"]


def test_xlsx_import_extracts_a_bounded_editable_workbook():
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Sales"
    sheet.append(["Item", "Units"])
    sheet.append(["Tea", 12])
    buffer = BytesIO()
    workbook.save(buffer)

    kind, preview = build_import_preview("sales.xlsx", buffer.getvalue())
    source = preview["editable_source"]["payload"]

    assert kind == "spreadsheet"
    assert source["sheets"][0]["name"] == "Sales"
    assert source["sheets"][0]["headers"] == ["Item", "Units"]
    assert source["sheets"][0]["rows"][0] == ["Tea", 12]
    assert preview["compatibility"]["level"] == "partial"


def test_pptx_import_extracts_slide_text_and_reports_conversion_limits():
    from pptx import Presentation
    from pptx.util import Inches

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = "Quarterly update"
    body = slide.placeholders[1]
    body.text = "Revenue improved"
    buffer = BytesIO()
    presentation.save(buffer)

    kind, preview = build_import_preview("quarterly.pptx", buffer.getvalue())
    source = preview["editable_source"]["payload"]

    assert kind == "slide_deck"
    assert source["slides"][0]["title"] == "Quarterly update"
    assert "Revenue improved" in source["slides"][0]["bullets"]
    assert preview["compatibility"]["level"] == "partial"


def test_code_import_is_text_only_and_never_claims_execution():
    kind, preview = build_import_preview("script.py", b"print('safe import')\n")
    source = preview["editable_source"]["payload"]

    assert kind == "code"
    assert source["source"] == "print('safe import')\n"
    assert source["extension"] == ".py"
    assert "never executed" in preview["compatibility"]["warnings"][0].lower()
