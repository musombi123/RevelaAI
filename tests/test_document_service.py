from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace

import pytest
from openpyxl import Workbook

from services import document_service


def _xlsx_bytes() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Student Register"
    sheet.append(["Admission Number", "Student Name", "Class", "Gender"])
    sheet.append(["JUA-001", "Amina Wekesa", "Grade 4", "Female"])
    sheet.append(["JUA-002", "Brian Otieno", "Grade 5", "Male"])
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


def _file_storage(data: bytes, filename: str = "students.xlsx"):
    stream = BytesIO(data)
    return SimpleNamespace(
        filename=filename,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        read=stream.read,
    )


def test_process_uploaded_xlsx_extracts_sheet_names_headers_and_rows(monkeypatch):
    monkeypatch.setattr(document_service, "_screen_untrusted_text", lambda content, _filename: content)
    monkeypatch.setattr(
        document_service,
        "_document_context_processing",
        lambda content, filename, document_type: {
            "service": "context_guardian",
            "kind": document_type,
            "source_count": 1,
        },
    )

    message, metadata = document_service.process_uploaded_document(
        _file_storage(_xlsx_bytes()),
        prompt="Place these student records in Jumuiya Academy.",
    )

    assert "Student Register" in message
    assert "Admission Number" in message
    assert "Amina Wekesa" in message
    assert "Brian Otieno" in message
    assert metadata["type"] == "xlsx"
    assert metadata["macros_executed"] is False
    assert metadata["truncated_for_model"] is False


def test_process_uploaded_xlsx_rejects_invalid_office_file():
    with pytest.raises(ValueError, match="not a valid Office Open XML workbook"):
        document_service.process_uploaded_document(
            _file_storage(b"not-an-xlsx"),
            prompt="Read this workbook",
        )


def test_process_uploaded_document_rejects_empty_file():
    with pytest.raises(ValueError, match="empty"):
        document_service.process_uploaded_document(
            _file_storage(b""),
            prompt="Read this file",
        )


def test_process_uploaded_document_rejects_unsupported_extension():
    with pytest.raises(ValueError, match="Unsupported file type"):
        document_service.process_uploaded_document(
            _file_storage(b"not a document", filename="students.xls"),
            prompt="Read this file",
        )


def test_process_uploaded_xlsx_reports_bounded_row_extraction(monkeypatch):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Large Register"
    sheet.append(["Admission Number", "Student Name"])
    for index in range(1, 502):
        sheet.append([f"JUA-{index:03d}", f"Student {index}"])
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()

    monkeypatch.setattr(document_service, "_screen_untrusted_text", lambda content, _filename: content)
    monkeypatch.setattr(
        document_service,
        "_document_context_processing",
        lambda content, filename, document_type: {"kind": document_type},
    )

    message, metadata = document_service.process_uploaded_document(
        _file_storage(stream.getvalue()),
        prompt="Analyze this register.",
    )

    assert metadata["truncated_for_model"] is True
    assert "[worksheet excerpt truncated after 500 rows]" in message
    assert "Do not claim that the entire workbook was reviewed." in message
