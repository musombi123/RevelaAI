"""Safe, bounded import adapters for the RevelaAI Files Library.

Uploaded Office files are never executed. Import creates a structured editing
source only for formats whose content can be represented without running macros
or external links. The original uploaded bytes remain the primary file.
"""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Any
from zipfile import ZipFile


_MAX_TEXT_CHARS = 400_000
_MAX_SHEETS = 20
_MAX_ROWS = 5_000
_MAX_COLUMNS = 80
_MAX_SLIDES = 80
_CODE_EXTENSIONS = {".js", ".jsx", ".ts", ".tsx", ".py", ".html", ".css", ".json", ".sql"}


def _bounded_text(value: Any, limit: int = _MAX_TEXT_CHARS) -> str:
    text = str(value or "")
    return text[:limit]


def _sections_from_text(text: str, markdown: bool = False) -> list[dict[str, Any]]:
    """Split text into renderer-sized sections so no paragraphs are dropped on save."""
    sections: list[dict[str, Any]] = []
    current: dict[str, Any] = {"heading": "", "level": 1, "paragraphs": [], "tables": []}
    for raw in text.splitlines():
        line = raw.rstrip()
        heading = re.match(r"^(#{1,3})\s+(.+)$", line) if markdown else None
        if heading:
            if current["heading"] or current["paragraphs"]:
                sections.append(current)
            current = {
                "heading": heading.group(2).strip()[:180],
                "level": len(heading.group(1)),
                "paragraphs": [],
                "tables": [],
            }
        elif line.strip():
            if len(current["paragraphs"]) >= 40:
                sections.append(current)
                current = {"heading": "", "level": 1, "paragraphs": [], "tables": []}
            current["paragraphs"].append(line[:12_000])
        elif current["paragraphs"] and current["paragraphs"][-1] != "":
            if len(current["paragraphs"]) >= 40:
                sections.append(current)
                current = {"heading": "", "level": 1, "paragraphs": [], "tables": []}
            current["paragraphs"].append("")
        if len(sections) >= 80:
            break
    if current["heading"] or current["paragraphs"] or not sections:
        sections.append(current)
    return sections


def _import_docx(content: bytes) -> tuple[dict[str, Any], dict[str, Any]]:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = Document(io.BytesIO(content))
    paragraph_count = len(document.paragraphs)
    table_count = len(document.tables)
    native_editable = paragraph_count <= 2_000 and table_count <= 80
    warnings: list[str] = []
    if paragraph_count > 2_000:
        warnings.append("The document exceeds the 2,000-paragraph native editor limit. The original is preserved in read-only mode.")
    if table_count > 80:
        warnings.append("The document contains more than 80 tables. The original is preserved in read-only mode.")

    images_present = bool(getattr(document, "inline_shapes", []))
    try:
        images_present = images_present or bool(document.element.body.xpath(".//w:drawing"))
    except Exception:
        pass
    if images_present:
        native_editable = False
        warnings.append("Embedded pictures or drawing objects are preserved in the original but are not yet round-tripped by the native editor.")

    for section in document.sections:
        regions = (
            section.header, section.footer, section.first_page_header,
            section.first_page_footer, section.even_page_header, section.even_page_footer,
        )
        has_text = any(
            paragraph.text.strip()
            for region in regions
            for paragraph in region.paragraphs
        )
        has_table = any(region.tables for region in regions)
        has_image = any(region._element.xpath(".//a:blip") for region in regions)
        if has_text or has_table or has_image:
            native_editable = False
            warnings.append("Header or footer content is not represented in the native document editor. The original is preserved in read-only mode.")
            break

    sections: list[dict[str, Any]] = []
    current: dict[str, Any] = {
        "heading": "",
        "level": 1,
        "paragraphs": [],
        "tables": [],
        "blocks": [],
    }
    parsed_paragraphs = 0

    def current_has_content() -> bool:
        return bool(current["heading"] or current["blocks"])

    def finish_section() -> None:
        nonlocal current
        if current_has_content():
            sections.append(current)
        current = {
            "heading": "",
            "level": 1,
            "paragraphs": [],
            "tables": [],
            "blocks": [],
        }

    for block in document.element.body.iterchildren():
        if block.tag == qn("w:p"):
            parsed_paragraphs += 1
            paragraph = Paragraph(block, document)
            raw_value = str(paragraph.text or "")
            value = _bounded_text(raw_value, 12_000)
            if len(raw_value) > 12_000:
                native_editable = False
                warnings.append("A paragraph exceeds the 12,000-character native editor limit. The original is preserved in read-only mode.")
            if parsed_paragraphs > 2_000:
                continue
            if not value.strip():
                continue
            style = str(getattr(paragraph.style, "name", "") or "")
            if style.lower().startswith("heading"):
                finish_section()
                try:
                    level = max(1, min(3, int(re.search(r"\d+", style).group(0))))
                except (AttributeError, ValueError):
                    level = 1
                current["heading"] = value[:180]
                current["level"] = level
            else:
                if len(current["paragraphs"]) >= 40:
                    finish_section()
                current["paragraphs"].append(value)
                current["blocks"].append({"type": "paragraph", "text": value})
        elif block.tag == qn("w:tbl"):
            table = Table(block, document)
            if len(table.rows) > 500 or any(
                len(row.cells) > 20 or any(len(cell.text or "") > 1_000 for cell in row.cells[:20])
                for row in table.rows[:500]
            ):
                native_editable = False
                warnings.append("A table exceeds the native editor's 500-row, 20-column or 1,000-character-cell limit. The original is preserved in read-only mode.")
            if block.xpath(".//w:tbl"):
                native_editable = False
                warnings.append("Nested Word tables are not represented by the native editor. The original is preserved in read-only mode.")

            rows = []
            for row in table.rows[:500]:
                rows.append([_bounded_text(cell.text, 1_000) for cell in row.cells[:20]])
            if rows:
                if len(current["tables"]) >= 4:
                    finish_section()
                table_data = {"headers": rows[0], "rows": rows[1:]}
                current["tables"].append(table_data)
                current["blocks"].append({"type": "table", **table_data})

        if len(sections) >= 80:
            native_editable = False
            warnings.append("The document exceeds the 80-section native editor limit. The original is preserved in read-only mode.")
            break

    finish_section()
    if len(sections) > 80:
        native_editable = False
        warnings.append("The document exceeds the 80-section native editor limit. The original is preserved in read-only mode.")
        sections = sections[:80]
    if not sections:
        sections = [{
            "heading": "",
            "level": 1,
            "paragraphs": [],
            "tables": [],
            "blocks": [],
        }]

    payload = {
        "title": "Imported document",
        "sections": sections,
        "document_style": "standard",
        "official_metadata": {},
    }
    compatibility_warnings = [
        "The native editor preserves paragraph and simple-table order, not the full original Word layout or styling.",
        *warnings,
    ]
    preview = {
        "type": "document",
        "sections": sections,
        "images_embedded": 1 if images_present else 0,
        "native_editable": native_editable,
        "compatibility": {
            "level": "partial" if native_editable else "read_only",
            "warnings": compatibility_warnings,
        },
    }
    return payload, preview

def _import_xlsx(content: bytes) -> tuple[dict[str, Any], dict[str, Any]]:
    from openpyxl import load_workbook

    with ZipFile(io.BytesIO(content)) as archive:
        names = set(archive.namelist())
    unsupported_parts = any(
        name.startswith((
            "xl/charts/", "xl/drawings/", "xl/pivot", "xl/slicers/",
            "xl/externalLinks/", "xl/activeX/", "xl/ctrlProps/",
        ))
        for name in names
    )
    workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
    sheets = []
    warnings = []
    total_cells = 0
    native_editable = True
    if len(workbook.worksheets) > _MAX_SHEETS:
        native_editable = False
        warnings.append(f"Workbooks with more than {_MAX_SHEETS} worksheets are preserved in read-only mode.")
    if unsupported_parts:
        native_editable = False
        warnings.append("This workbook contains charts, drawings, external links or interactive objects that the native grid cannot round-trip. The original is preserved in read-only mode.")
    try:
        for worksheet in list(workbook.worksheets)[:_MAX_SHEETS]:
            if not native_editable:
                # Still collect a small preview, but never present truncated source as editable.
                row_limit, column_limit = 31, 20
            else:
                row_limit, column_limit = _MAX_ROWS + 1, _MAX_COLUMNS
            if (worksheet.max_row or 0) > _MAX_ROWS + 1 or (worksheet.max_column or 0) > _MAX_COLUMNS:
                native_editable = False
                warnings.append("A worksheet exceeds the 5,000-row or 80-column native grid limit. The original is preserved in read-only mode.")
                row_limit, column_limit = 31, 20
            rows: list[list[Any]] = []
            for row in worksheet.iter_rows(max_row=row_limit, max_col=column_limit, values_only=True):
                values = [None if value is None else value for value in row]
                while values and values[-1] is None:
                    values.pop()
                if not values:
                    continue
                rows.append(values)
                total_cells += len(values)
                if total_cells > 80_000:
                    native_editable = False
                    warnings.append("This workbook exceeds the 80,000-cell native editor limit. The original file is preserved in read-only mode.")
                    break
                if native_editable and any(
                    isinstance(value, str)
                    and value.startswith("=")
                    and (
                        len(value) > 250
                        or not re.fullmatch(r"=[A-Z0-9_.$():,+*/ -]+", value.upper())
                        or re.search(r"\[[^]]+\]|!|WEBSERVICE|HYPERLINK|DDE|INDIRECT|OFFSET", value, re.I)
                    )
                    for value in values
                ):
                    native_editable = False
                    warnings.append("This workbook contains external or unsupported formulas. It is available in read-only mode to avoid recalculating untrusted workbook expressions.")
                    break
            if not rows:
                sheets.append({"name": worksheet.title[:31], "headers": [], "rows": []})
                continue
            headers = [str(value)[:200] if value is not None else "" for value in rows[0]]
            body_rows = rows[1:]
            sheets.append({"name": worksheet.title[:31], "headers": headers, "rows": body_rows})
            if not native_editable:
                break
    finally:
        workbook.close()
    payload = {"title": "Imported workbook", "sheets": sheets or [{"name": "Sheet1", "headers": [], "rows": []}]}
    preview = {
        "type": "table",
        "sheets": [
            {"sheet": item["name"], "rows": [item["headers"], *item["rows"][:30]], "truncated": len(item["rows"]) > 30}
            for item in sheets
        ],
        "compatibility": {"level": "partial" if warnings else "editable", "warnings": warnings + ["Complex Excel formatting, charts, pivot tables, macros and external connections are retained in the original but are not imported into the native workbook model."]},
    }
    preview["native_editable"] = native_editable
    return payload, preview


def _import_pptx(content: bytes) -> tuple[dict[str, Any], dict[str, Any]]:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    presentation = Presentation(io.BytesIO(content))
    slides = []
    has_media = False
    has_unrepresented_shapes = False
    truncated_bullets = False
    native_editable = len(presentation.slides) <= _MAX_SLIDES
    if not native_editable:
        warnings = [f"Presentations with more than {_MAX_SLIDES} slides are preview-only in the native editor."]
    else:
        warnings = []
    for slide in list(presentation.slides)[:_MAX_SLIDES]:
        title = ""
        subtitle = ""
        bullets = []
        for shape in slide.shapes:
            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                has_media = True
                native_editable = False
                continue
            if shape.shape_type != MSO_SHAPE_TYPE.PLACEHOLDER:
                has_unrepresented_shapes = True
                native_editable = False
            if not getattr(shape, "has_text_frame", False):
                continue
            text = _bounded_text(shape.text, 4_000).strip()
            if not text:
                continue
            if getattr(shape, "is_placeholder", False):
                placeholder_type = getattr(getattr(shape, "placeholder_format", None), "type", None)
                if str(placeholder_type).lower().find("title") >= 0 and not title:
                    title = text
                    continue
                if not subtitle and str(placeholder_type).lower().find("subtitle") >= 0:
                    subtitle = text
                    continue
            if not title:
                title = text
            else:
                bullets.extend([line.strip()[:500] for line in text.splitlines() if line.strip()])
        if len(bullets) > 12:
            truncated_bullets = True
        slides.append({"title": title[:180], "subtitle": subtitle[:250], "bullets": bullets[:12], "notes": ""})
    if not slides:
        slides = [{"title": "Imported presentation", "subtitle": "", "bullets": [], "notes": ""}]
    if has_media:
        warnings.append("Embedded pictures are preserved in the original but cannot yet be safely round-tripped by the native slide editor.")
    if has_unrepresented_shapes:
        warnings.append("This presentation contains custom shapes, text boxes, charts or other layout elements that the native editor cannot preserve. The original is available in read-only mode.")
    if truncated_bullets:
        warnings.append("Only the first 12 bullet lines per slide are represented. The original presentation is preserved in read-only mode.")
        native_editable = False
    warnings.append("Animations, transitions, charts, SmartArt, master layouts and speaker notes may not be represented in the native slide model.")
    payload = {"title": "Imported presentation", "slides": slides}
    preview = {
        "type": "slides",
        "slides": slides,
        "images_embedded": 1 if has_media else 0,
        "native_editable": native_editable,
        "compatibility": {"level": "partial" if native_editable else "read_only", "warnings": warnings},
    }
    return payload, preview


def _import_csv(content: bytes) -> tuple[dict[str, Any], dict[str, Any]]:
    text = content.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text, newline=""))
    rows = []
    truncated = False
    warnings = []
    for row in reader:
        if len(rows) >= _MAX_ROWS + 1:
            truncated = True
            warnings.append("This CSV exceeds the 5,000-row native editor limit. The original is preserved in read-only mode.")
            break
        if len(row) > _MAX_COLUMNS:
            truncated = True
            warnings.append(f"This CSV exceeds the {_MAX_COLUMNS}-column native editor limit. The original is preserved in read-only mode.")
            break
        rows.append([cell[:2_000] for cell in row])
    if not rows:
        rows = [[]]
    headers = rows[0]
    body = rows[1:]
    payload = {"title": "Imported CSV", "headers": headers, "rows": body}
    preview = {
        "type": "table",
        "headers": headers[:20],
        "rows": body[:30],
        "native_editable": not truncated,
        "compatibility": {"level": "read_only" if truncated else "editable", "warnings": warnings},
    }
    return payload, preview


def build_import_preview(filename: str, content: bytes) -> tuple[str, dict[str, Any]]:
    """Return an artifact kind plus safe preview/source metadata for supported files."""
    extension = Path(filename).suffix.lower()
    preview: dict[str, Any] = {"filename": Path(filename).name}
    kind = "other"
    payload: dict[str, Any] | None = None

    if extension == ".docx":
        kind = "document"
        payload, details = _import_docx(content)
        if details.pop("native_editable", True) is False:
            payload = None
        preview.update(details)
    elif extension == ".xlsx":
        kind = "spreadsheet"
        payload, details = _import_xlsx(content)
        if details.pop("native_editable", True) is False:
            payload = None
            details["compatibility"]["level"] = "read_only"
        preview.update(details)
    elif extension == ".pptx":
        kind = "slide_deck"
        payload, details = _import_pptx(content)
        if details.pop("native_editable", True) is False:
            payload = None
        preview.update(details)
    elif extension == ".csv":
        kind = "spreadsheet"
        payload, details = _import_csv(content)
        if details.pop("native_editable", True) is False:
            payload = None
        preview.update(details)
        if payload is not None:
            payload = {"title": payload["title"], "sheets": [{"name": "Sheet1", "headers": payload["headers"], "rows": payload["rows"]}]}
    elif extension in {".txt", ".md"}:
        decoded_text = content.decode("utf-8-sig")
        kind = "document"
        if len(decoded_text.encode("utf-8")) > _MAX_TEXT_CHARS:
            payload = None
            preview.update({
                "type": "document",
                "extracted_text": decoded_text[:20_000],
                "compatibility": {
                    "level": "read_only",
                    "warnings": ["This text file exceeds the 400 KB native editor limit. The original is preserved for download."],
                },
            })
        else:
            sections = _sections_from_text(decoded_text, markdown=extension == ".md")
            if len(sections) > 80:
                payload = None
                preview.update({
                    "type": "document",
                    "sections": sections[:80],
                    "compatibility": {
                        "level": "read_only",
                        "warnings": ["This text file exceeds the 80-section native editor limit. The original is preserved for download."],
                    },
                })
            else:
                payload = {
                    "title": Path(filename).stem[:180],
                    "extension": extension,
                    "sections": sections,
                    "document_style": "standard",
                    "official_metadata": {},
                }
                preview.update({
                    "type": "document",
                    "sections": sections,
                    "compatibility": {"level": "editable", "warnings": []},
                })
    elif extension in _CODE_EXTENSIONS:
        source = content.decode("utf-8-sig")
        kind = "code"
        payload = {"source": source, "extension": extension, "language": extension.lstrip(".")}
        preview.update({"type": "code", "source_preview": source[:20_000], "compatibility": {"level": "editable", "warnings": ["Code is treated as text. Imported files are never executed by RevelaAI Studio."]}})
    elif extension == ".pdf":
        kind = "document"
        try:
            import fitz
            document = fitz.open(stream=content, filetype="pdf")
            pages = []
            for page in document[:100]:
                pages.append(page.get_text("text")[:8_000])
            document.close()
            preview.update({"type": "pdf", "page_count": len(pages), "extracted_text": "\n\n".join(pages)[:20_000], "compatibility": {"level": "read_only", "warnings": ["PDFs open in review mode. Text reflow editing and annotation export are not enabled yet."]}})
        except Exception:
            preview.update({"type": "pdf", "compatibility": {"level": "read_only", "warnings": ["PDF preview is available, but text extraction was unavailable."]}})
    elif extension in {".png", ".jpg", ".jpeg"}:
        from PIL import Image

        with Image.open(io.BytesIO(content)) as image:
            width, height = image.size
            dimensions_supported = (
                width >= 1 and height >= 1
                and width <= 8192 and height <= 8192
                and width * height <= 40_000_000
            )
            if dimensions_supported:
                image.verify()
        kind = "image"
        preview.update({"type": "image", "width": width, "height": height})
        if dimensions_supported:
            transform = {
                "rotation": 0,
                "brightness": 100,
                "contrast": 100,
                "saturation": 100,
                "grayscale": 0,
                "flip_x": False,
                "flip_y": False,
            }
            payload = {
                "extension": extension,
                "width": width,
                "height": height,
                "transform": transform,
            }
            preview["compatibility"] = {
                "level": "editable",
                "warnings": ["The native image editor supports rotation, mirroring, grayscale, brightness, contrast and saturation. Layer-based composition and crop tools are not included in this release."],
            }
        else:
            preview["compatibility"] = {
                "level": "read_only",
                "warnings": ["This raster image exceeds the native editor's 8192 × 8192 pixel or 40 megapixel limit. The original is preserved for preview and download."],
            }
    elif extension in {".gif", ".svg"}:
        kind = "image"
        preview.update({"type": "image", "compatibility": {"level": "preview", "warnings": ["This image format is available for preview and original download. Native editing is limited to PNG and JPEG images in this release."]}})

    if payload is not None:
        import json
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
        if len(encoded.encode("utf-8")) > _MAX_TEXT_CHARS:
            payload = None
            compatibility = preview.get("compatibility") if isinstance(preview.get("compatibility"), dict) else {}
            warnings = list(compatibility.get("warnings") or [])
            warnings.append("This file exceeds the native editor's 400 KB structured-source limit. The original upload is preserved and can still be previewed or downloaded.")
            preview["compatibility"] = {"level": "read_only", "warnings": warnings}
        if payload is not None:
            preview["editable_source"] = {"kind": kind, "payload": payload}
    return kind, preview
