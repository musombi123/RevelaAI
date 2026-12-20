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
    assert source["extension"] == ".md"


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
    assert preview["native_editable"] is True
    assert preview["compatibility"]["level"] == "editable"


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


def test_png_import_creates_a_bounded_non_destructive_image_editor_source():
    from PIL import Image

    image = Image.new("RGBA", (64, 48), (20, 40, 60, 180))
    buffer = BytesIO()
    image.save(buffer, format="PNG")

    kind, preview = build_import_preview("banner.png", buffer.getvalue())
    source = preview["editable_source"]

    assert kind == "image"
    assert source["kind"] == "image"
    assert source["payload"]["width"] == 64
    assert source["payload"]["height"] == 48
    assert source["payload"]["transform"]["rotation"] == 0
    assert source["payload"]["transform"]["brightness"] == 100
    assert preview["compatibility"]["level"] == "editable"


def test_gif_import_is_preview_only_and_preserves_the_original():
    from PIL import Image

    image = Image.new("RGB", (16, 16), (10, 20, 30))
    buffer = BytesIO()
    image.save(buffer, format="GIF")

    kind, preview = build_import_preview("animation.gif", buffer.getvalue())

    assert kind == "image"
    assert preview["type"] == "image"
    assert "editable_source" not in preview


def test_csv_over_native_row_limit_is_preserved_read_only():
    content = ("Column\n" + "\n".join(str(index) for index in range(5_005))).encode()
    kind, preview = build_import_preview("large.csv", content)

    assert kind == "spreadsheet"
    assert "editable_source" not in preview
    assert preview["compatibility"]["level"] == "read_only"
    assert any("5,000-row" in warning for warning in preview["compatibility"]["warnings"])


def test_xlsx_with_too_many_sheets_is_preserved_read_only():
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.active.title = "Sheet 1"
    for index in range(2, 22):
        workbook.create_sheet("Sheet " + str(index))
    buffer = BytesIO()
    workbook.save(buffer)

    kind, preview = build_import_preview("many-sheets.xlsx", buffer.getvalue())

    assert kind == "spreadsheet"
    assert "editable_source" not in preview
    assert preview["compatibility"]["level"] == "read_only"


def test_oversized_text_file_is_not_silently_truncated_for_editing():
    content = ("x" * 400_001).encode()
    kind, preview = build_import_preview("large.txt", content)

    assert kind == "document"
    assert "editable_source" not in preview
    assert preview["compatibility"]["level"] == "read_only"
