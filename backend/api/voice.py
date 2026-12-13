"""
============================================================
Voice API — Speech-to-Text and Text-to-Speech endpoints
============================================================
Endpoints:
  POST /api/voice/transcribe  → Convert audio → text
  POST /api/voice/synthesize  → Convert text → audio
============================================================
"""

import os
import tempfile

from fastapi import APIRouter, UploadFile, File, Depends, HTTPException
from pydantic import BaseModel

from auth.jwt_handler import get_current_user
from core.config import settings
from database.models import User
from api.rate_limit import query_limiter
from voice.stt import transcribe_audio
from voice.tts import synthesize_speech

_ALLOWED_AUDIO = {".wav", ".webm", ".mp3", ".ogg", ".oga", ".m4a", ".mp4", ".flac", ".aac"}

router = APIRouter()


class TTSRequest(BaseModel):
    text: str


@router.post("/transcribe", dependencies=[Depends(query_limiter)])
async def transcribe(
    audio: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    """
    Receive an audio file and return the transcript.
    Accepts .wav, .webm, .mp3, .ogg formats.
    """
    # ── Validate and save uploaded audio to a temp file ───
    suffix = os.path.splitext(audio.filename or ".wav")[1].lower()
    if suffix not in _ALLOWED_AUDIO:
        raise HTTPException(status_code=400, detail="Unsupported audio format")
    contents = await audio.read(settings.MAX_AUDIO_SIZE_MB * 1024 * 1024 + 1)
    if len(contents) > settings.MAX_AUDIO_SIZE_MB * 1024 * 1024:
        raise HTTPException(status_code=400, detail=f"Audio exceeds {settings.MAX_AUDIO_SIZE_MB}MB limit")
    if not contents:
        raise HTTPException(status_code=400, detail="Empty audio recording")
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(contents)
        tmp_path = tmp.name

    try:
        result = transcribe_audio(tmp_path)
        return {
            "transcript": result.get("transcript", ""),
            "confidence": result.get("confidence", 0.0),
            "language": result.get("language", "en"),
            "model": result.get("model"),
            "error": result.get("error") if not result.get("transcript") else None,
        }
    finally:
        # Clean up temp file
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


@router.post("/synthesize")
def synthesize(
    req: TTSRequest,
    current_user: User = Depends(get_current_user),
):
    """
    Convert text to speech.
    Returns audio metadata (stub returns text echo).
    """
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="Text cannot be empty")
    if len(req.text) > 5000:
        raise HTTPException(status_code=400, detail="Text is too long")

    result = synthesize_speech(req.text)
    return {
        "text": req.text,
        "audio_path": result.get("audio_path"),
        "duration_seconds": result.get("duration_seconds", 0),
        "stub": result.get("stub", True),
    }
