from __future__ import annotations

import asyncio
import json

from fastapi.responses import JSONResponse

from fastapi_routes import chat


class FakeUpload:
    filename = "students.xlsx"
    content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    async def read(self, _limit):
        return b"validated-workbook-bytes"


class FakeRequest:
    headers = {"authorization": "Bearer test-token"}

    async def form(self):
        return {
            "file": FakeUpload(),
            "message": "Read the student register.",
            "hub": "elimu",
            "sessionId": "conversation-1",
            "conversationId": "conversation-1",
            "context": json.dumps([{"role": "system", "content": "Elimu context"}]),
        }


def test_chat_document_upload_authenticates_extracts_and_uses_chat_pipeline(monkeypatch):
    captured = {}

    monkeypatch.setattr(
        chat,
        "authenticate_identity",
        lambda *_args: (None, "user-1", None),
    )

    def extract(file_storage, *, prompt=None):
        captured["filename"] = file_storage.filename
        captured["prompt"] = prompt
        return (
            "Read the student register.\n\nWorksheet: Students\nAdmission Number\tName",
            {
                "type": "xlsx",
                "filename": "students.xlsx",
                "mime_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "macros_executed": False,
                "truncated_for_model": False,
                "context_processing": {"service": "context_guardian", "source_count": 1},
            },
        )

    def run_chat(payload, headers):
        captured["payload"] = payload
        captured["headers"] = headers
        return JSONResponse({
            "status": "success",
            "data": {"reply": "I read the student register."},
        })

    monkeypatch.setattr(chat, "process_uploaded_document", extract)
    monkeypatch.setattr(chat, "_chat_sync", run_chat)

    response = asyncio.run(chat.chat_document_upload(FakeRequest()))
    body = json.loads(response.body)

    assert response.status_code == 200
    assert captured["filename"] == "students.xlsx"
    assert captured["payload"]["hub"] == "elimu"
    assert captured["payload"]["sessionId"] == "conversation-1"
    assert "Worksheet: Students" in captured["payload"]["message"]
    assert captured["payload"]["context"][0]["content"] == "Elimu context"
    assert body["data"]["reply"] == "I read the student register."
    assert body["upload"]["status"] == "extracted"
    assert body["upload"]["filename"] == "students.xlsx"
    assert body["upload"]["macros_executed"] is False


def test_chat_document_upload_rejects_missing_authentication_before_reading(monkeypatch):
    class UnreadableUpload(FakeUpload):
        async def read(self, _limit):
            raise AssertionError("Unauthenticated uploads must not be read")

    class UnauthenticatedRequest(FakeRequest):
        headers = {}

        async def form(self):
            raise AssertionError("Unauthenticated multipart bodies must not be parsed")

    from fastapi.responses import JSONResponse

    monkeypatch.setattr(
        chat,
        "authenticate_identity",
        lambda *_args: (None, None, JSONResponse({"status": "error"}, status_code=401)),
    )

    response = asyncio.run(chat.chat_document_upload(UnauthenticatedRequest()))
    assert response.status_code == 401


def test_chat_document_upload_rejects_oversized_files(monkeypatch):
    class OversizedUpload(FakeUpload):
        async def read(self, limit):
            return b"x" * limit

    monkeypatch.setattr(
        chat,
        "authenticate_identity",
        lambda *_args: (None, "user-1", None),
    )
    monkeypatch.setattr(chat, "_max_chat_upload_bytes", lambda: 1024 * 1024)

    class OversizedRequest(FakeRequest):
        async def form(self):
            return {"file": OversizedUpload(), "message": "Read this."}

    response = asyncio.run(chat.chat_document_upload(OversizedRequest()))
    body = json.loads(response.body)
    assert response.status_code == 413
    assert body["code"] == "upload_too_large"
