"""
============================================================
Speech-to-Text (STT) Module — Converts audio → text
============================================================
PRIMARY:  OpenAI Whisper (local DL model, no API key needed)
          DL Concept: Transformer Seq2Seq Encoder-Decoder model
          trained on 680k hours of audio. Much more accurate
          than Google's STT, especially for:
            - Technical terms (PM2.5, AQI, regression)
            - Indian English / non-native accents
            - Domain-specific vocabulary
          Models: tiny (39MB), base (74MB), small (244MB)

FALLBACK:  Groq-hosted Whisper (when local Whisper isn't installed,
           e.g. on a small hosted instance; needs GROQ_API_KEY)
FALLBACK2: Gemini audio understanding (needs GEMINI_API_KEY)
FALLBACK3: Google SpeechRecognition (if installed)

Install Whisper: pip install openai-whisper
============================================================
"""

import os
import logging
from typing import Dict, Any

logger = logging.getLogger(__name__)


def transcribe_audio(audio_filepath: str) -> Dict[str, Any]:
    """
    Transcribe an audio file to text.

    Tries in order:
    1. OpenAI Whisper (local DL model — best accuracy)
    2. Whisper hosted on Groq (GROQ_API_KEY)
    3. Gemini audio understanding (GEMINI_API_KEY)
    4. Google SpeechRecognition (web API — fallback)

    Parameters:
        audio_filepath: Path to the audio file (.wav, .webm, .mp3, .ogg)

    Returns:
        {"transcript": str, "confidence": float, "language": str, "model": str}
    """
    if not os.path.exists(audio_filepath):
        return {
            "transcript": "",
            "confidence": 0.0,
            "language": "en",
            "model": "none",
            "error": "Audio file not found",
        }

    # ── Try Whisper first (best accuracy) ────────────────
    result = _transcribe_whisper(audio_filepath)
    if result.get("transcript"):
        return result

    if "not_installed" not in result.get("error", ""):
        # Whisper was installed but failed for another reason — don't fallback
        return result

    # ── Fallback 1: Whisper hosted on Groq (lightweight deployments) ──
    groq_result = _transcribe_groq(audio_filepath)
    if groq_result.get("transcript"):
        return groq_result

    # ── Fallback 2: Gemini audio understanding ──
    gemini_result = _transcribe_gemini(audio_filepath)
    if gemini_result.get("transcript"):
        return gemini_result

    # ── Fallback 3: Google SpeechRecognition ─────────────
    google_result = _transcribe_google(audio_filepath)
    if google_result.get("transcript") or "No STT library" not in google_result.get("error", ""):
        return google_result
    # Report the failure of the AI provider that is actually configured
    if groq_result.get("error") != "GROQ_API_KEY not set":
        return groq_result
    return gemini_result if gemini_result.get("error") else google_result


# ─────────────────────────────────────────────────────────
# Whisper (Primary — DL Transformer)
# ─────────────────────────────────────────────────────────

# Singleton: load Whisper model once and reuse
_whisper_model = None
try:
    from core.config import settings as _settings
    _whisper_model_size = _settings.WHISPER_MODEL  # tiny, base, small, medium, large
except Exception:  # pragma: no cover — config unavailable in isolated use
    _whisper_model_size = "base"


def _get_whisper_model():
    """Lazy-load the Whisper model (only once per process)."""
    global _whisper_model
    if _whisper_model is None:
        try:
            import whisper
            logger.info("STT-Whisper: Loading '%s' model...", _whisper_model_size)
            _whisper_model = whisper.load_model(_whisper_model_size)
            logger.info("STT-Whisper: Model loaded successfully")
        except ImportError:
            return None, "not_installed"
        except Exception as e:
            return None, str(e)
    return _whisper_model, None


def _transcribe_whisper(audio_filepath: str) -> Dict[str, Any]:
    """
    Use OpenAI Whisper for transcription.

    DL Concept: Whisper is a Transformer-based encoder-decoder model.
    The audio is converted to a mel spectrogram, encoded by the
    encoder, then decoded into text tokens by the decoder.
    """
    model, error = _get_whisper_model()
    if model is None:
        return {
            "transcript": "",
            "confidence": 0.0,
            "language": "en",
            "model": "whisper",
            "error": f"not_installed: {error}. Run: pip install openai-whisper",
        }

    try:
        import whisper

        # Whisper handles .wav, .mp3, .ogg, .webm natively
        result = model.transcribe(
            audio_filepath,
            language="en",       # Force English for speed; remove for auto-detect
            fp16=False,          # Use float32 (works on CPU without CUDA)
            temperature=0.0,     # Deterministic output
            best_of=1,
            verbose=False,
        )

        transcript = result.get("text", "").strip()
        detected_lang = result.get("language", "en")

        # Whisper doesn't return a confidence score directly;
        # we use a fixed high score as it's the superior model
        return {
            "transcript": transcript,
            "confidence": 0.95,
            "language": detected_lang,
            "model": f"whisper-{_whisper_model_size}",
        }

    except Exception as e:
        return {
            "transcript": "",
            "confidence": 0.0,
            "language": "en",
            "model": "whisper",
            "error": f"Whisper transcription failed: {str(e)}",
        }


# ─────────────────────────────────────────────────────────
# Groq-hosted Whisper (Fallback 1)
# ─────────────────────────────────────────────────────────

def _transcribe_groq(audio_filepath: str) -> Dict[str, Any]:
    """Send the recording to Whisper on Groq (whisper-large-v3-turbo by default)."""
    from llm.llm_engine import llm_engine
    if not llm_engine.has_provider("groq"):
        return {"transcript": "", "confidence": 0.0, "language": "en", "model": "groq-whisper",
                "error": "GROQ_API_KEY not set"}
    text = llm_engine.transcribe_audio(audio_filepath)
    if not text:
        return {"transcript": "", "confidence": 0.0, "language": "en", "model": "groq-whisper",
                "error": "Groq transcription unavailable"}
    from core.config import settings
    return {"transcript": text.strip().strip('"'), "confidence": 0.9, "language": "en",
            "model": settings.GROQ_STT_MODEL}


# ─────────────────────────────────────────────────────────
# Gemini audio transcription (Fallback 2)
# ─────────────────────────────────────────────────────────

_AUDIO_MIME = {
    ".ogg": "audio/ogg", ".oga": "audio/ogg", ".wav": "audio/wav", ".mp3": "audio/mp3",
    ".flac": "audio/flac", ".aac": "audio/aac", ".m4a": "audio/mp4", ".mp4": "audio/mp4",
    ".webm": "audio/webm", ".aiff": "audio/aiff",
}


def _transcribe_gemini(audio_filepath: str) -> Dict[str, Any]:
    """Send the recording to Gemini and ask for a verbatim transcript."""
    try:
        from llm.llm_engine import llm_engine, genai_types
    except ImportError:
        return {"transcript": "", "confidence": 0.0, "language": "en", "model": "gemini",
                "error": "Gemini SDK not installed"}

    if not llm_engine.has_provider("gemini"):
        return {"transcript": "", "confidence": 0.0, "language": "en", "model": "gemini",
                "error": "Voice transcription needs Whisper, a GROQ_API_KEY or a GEMINI_API_KEY"}

    ext = os.path.splitext(audio_filepath)[1].lower()
    with open(audio_filepath, "rb") as fh:
        audio_bytes = fh.read()
    contents = [
        genai_types.Part.from_bytes(data=audio_bytes, mime_type=_AUDIO_MIME.get(ext, "audio/ogg")),
        "Transcribe this short spoken question about a dataset exactly as spoken. "
        "Return only the transcript text, with no quotes or commentary.",
    ]
    text = llm_engine.generate_text(contents, temperature=0.0, max_output_tokens=512)
    if not text:
        return {"transcript": "", "confidence": 0.0, "language": "en", "model": "gemini",
                "error": "Transcription service unavailable. Please type your question."}
    return {"transcript": text.strip().strip('"'), "confidence": 0.9, "language": "en",
            "model": llm_engine.last_model_used or "gemini"}


# ─────────────────────────────────────────────────────────
# Google SpeechRecognition (Fallback 3)
# ─────────────────────────────────────────────────────────

def _transcribe_google(audio_filepath: str) -> Dict[str, Any]:
    """
    Fallback: Google Web Speech API via SpeechRecognition library.
    Lower accuracy than Whisper, especially for technical terms.
    """
    try:
        import speech_recognition as sr

        recognizer = sr.Recognizer()
        file_ext = os.path.splitext(audio_filepath)[1].lower()

        if file_ext in (".wav",):
            with sr.AudioFile(audio_filepath) as source:
                audio = recognizer.record(source)
        else:
            # Convert non-WAV via pydub
            try:
                from pydub import AudioSegment
                import tempfile

                format_map = {".webm": "webm", ".mp3": "mp3", ".ogg": "ogg"}
                fmt = format_map.get(file_ext, None)
                audio_segment = (
                    AudioSegment.from_file(audio_filepath, format=fmt)
                    if fmt
                    else AudioSegment.from_file(audio_filepath)
                )
                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                    wav_path = tmp.name
                    audio_segment.export(wav_path, format="wav")
                with sr.AudioFile(wav_path) as source:
                    audio = recognizer.record(source)
                os.remove(wav_path)

            except ImportError:
                return {
                    "transcript": "",
                    "confidence": 0.0,
                    "language": "en",
                    "model": "google-stt",
                    "error": "pydub required for non-WAV. Run: pip install pydub",
                }
            except Exception as e:
                return {
                    "transcript": "",
                    "confidence": 0.0,
                    "language": "en",
                    "model": "google-stt",
                    "error": f"Audio conversion failed: {str(e)}",
                }

        try:
            transcript = recognizer.recognize_google(audio)
            return {
                "transcript": transcript,
                "confidence": 0.80,
                "language": "en",
                "model": "google-stt",
            }
        except sr.UnknownValueError:
            return {
                "transcript": "",
                "confidence": 0.0,
                "language": "en",
                "model": "google-stt",
                "error": "Could not understand audio. Try speaking more clearly.",
            }
        except sr.RequestError as e:
            return {
                "transcript": "",
                "confidence": 0.0,
                "language": "en",
                "model": "google-stt",
                "error": f"Speech recognition service error: {str(e)}",
            }

    except ImportError:
        return {
            "transcript": "",
            "confidence": 0.0,
            "language": "en",
            "model": "none",
            "error": (
                "No STT library installed. "
                "Install Whisper: pip install openai-whisper  (recommended) "
                "OR: pip install SpeechRecognition"
            ),
        }
