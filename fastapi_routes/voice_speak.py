"""Authenticated hosted speech synthesis for conversational voice chat."""
from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from ai.ai_client import generate_hf_speech
from fastapi_routes.auth import resolve_revelacode_user
from services.audio_utils import audio_extension_for_mime
from services.revenue_entitlements import check_entitlement
from services.runtime_config import (
    AUDIO_DIR,
    REVELAAI_BUILD_ID,
    REVELAAI_ENABLE_HF_TTS,
    cleanup_generated_files,
)

router = APIRouter(tags=["Voice"])
logger = logging.getLogger("revelaai.fastapi.voice_speak")
MAX_SEGMENTS = 16
MAX_SEGMENT_CHARS = 700
MAX_TOTAL_CHARS = 3200


def _error(code: str, message: str, status_code: int) -> JSONResponse:
    return JSONResponse(
        {
            "status": "error",
            "error": {"code": code, "message": message},
            "build_id": REVELAAI_BUILD_ID,
        },
        status_code=status_code,
    )


@router.post("/voice/speak")
async def speak_segments(request: Request):
    """Synthesize validated speech segments and return temporary playable URLs."""
    authorization = request.headers.get("Authorization", "")
    subject, auth_error = await run_in_threadpool(
        resolve_revelacode_user, authorization
    )
    if auth_error is not None:
        return auth_error
    if not subject:
        return _error("AUTHENTICATION_REQUIRED", "Sign in to use hosted voice.", 401)

    _, entitlement_error = await run_in_threadpool(
        check_entitlement,
        authorization,
        hub="smart_ai",
        feature="voice_generation",
    )
    if entitlement_error is not None:
        return entitlement_error

    if not REVELAAI_ENABLE_HF_TTS:
        return _error(
            "HOSTED_TTS_DISABLED",
            "Hosted natural speech is not enabled on this RevelaAI deployment.",
            503,
        )

    try:
        payload: Any = await request.json()
    except Exception:
        return _error("INVALID_REQUEST", "A valid JSON request is required.", 400)

    raw_segments = payload.get("segments") if isinstance(payload, dict) else None
    if not isinstance(raw_segments, list) or not raw_segments or len(raw_segments) > MAX_SEGMENTS:
        return _error(
            "INVALID_SEGMENTS",
            f"Provide between 1 and {MAX_SEGMENTS} speech segments.",
            400,
        )

    segments: list[dict[str, str]] = []
    total_chars = 0
    for item in raw_segments:
        if not isinstance(item, dict):
            return _error("INVALID_SEGMENT", "Each speech segment must be an object.", 400)
        text = str(item.get("text") or "").strip()
        language = str(item.get("language") or "en").strip().lower()
        if not text or len(text) > MAX_SEGMENT_CHARS:
            return _error(
                "INVALID_SEGMENT_TEXT",
                f"Each speech segment must contain 1 to {MAX_SEGMENT_CHARS} characters.",
                400,
            )
        if language not in {"en", "sw"}:
            return _error("INVALID_SEGMENT_LANGUAGE", "Supported speech languages are English and Kiswahili.", 400)
        total_chars += len(text)
        segments.append({"text": text, "language": language})

    if total_chars > MAX_TOTAL_CHARS:
        return _error(
            "SPEECH_TOO_LONG",
            f"Keep the complete spoken response below {MAX_TOTAL_CHARS} characters.",
            413,
        )

    mime_type = str(os.getenv("HF_TTS_MIME_TYPE", "audio/wav")).strip() or "audio/wav"
    extension = audio_extension_for_mime(mime_type)
    audio_segments: list[dict[str, str]] = []
    cleanup_generated_files()

    for segment in segments:
        try:
            audio_bytes = await run_in_threadpool(
                generate_hf_speech,
                segment["text"],
            )
            if not audio_bytes:
                raise RuntimeError("The speech provider returned empty audio.")
            filename = f"revelaai_voice_{uuid.uuid4().hex}{extension}"
            output_path = Path(AUDIO_DIR) / filename
            await run_in_threadpool(output_path.parent.mkdir, parents=True, exist_ok=True)
            await run_in_threadpool(output_path.write_bytes, audio_bytes)
            audio_segments.append(
                {
                    "text": segment["text"],
                    "language": segment["language"],
                    "audio_url": str(request.base_url).rstrip("/") + "/voice/audio/" + filename,
                }
            )
        except Exception as exc:
            logger.warning(
                "Hosted speech synthesis failed | error_type=%s | language=%s",
                type(exc).__name__,
                segment["language"],
            )
            return _error(
                "HOSTED_TTS_FAILED",
                "RevelaAI could not generate hosted speech right now. Please retry shortly.",
                502,
            )

    return {
        "status": "success",
        "audio_segments": audio_segments,
        "voice": {
            "provider": "huggingface",
            "model": os.getenv("HF_TTS_MODEL", "hexgrad/Kokoro-82M"),
            "segments": len(audio_segments),
            "available": True,
        },
        "build_id": REVELAAI_BUILD_ID,
    }
