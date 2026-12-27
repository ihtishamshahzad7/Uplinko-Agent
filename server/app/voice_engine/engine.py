"""Speech to text with Faster-Whisper on CPU (INT8)."""
import io
import threading
from functools import lru_cache

from ..core.config import get_settings

_lock = threading.Lock()  # one transcription at a time; the CPU is shared with the language model


class VoiceError(Exception):
    pass


@lru_cache(maxsize=1)
def _model():
    from faster_whisper import WhisperModel
    s = get_settings()
    try:
        return WhisperModel(s.whisper_model, device="cpu", compute_type="int8", cpu_threads=s.whisper_threads,
                            download_root=s.whisper_dir, local_files_only=True)
    except Exception as e:
        raise VoiceError("The speech model is not installed. Run: sudo uplinko-agent models") from e


def transcribe(audio: bytes, vocabulary: list[str] | None = None) -> dict:
    # The result is always English text: English speech is written down, any other speech is translated by the model.
    # Known names bias the decoder towards the right spelling.
    prompt = ("Network terms: MikroTik, Cisco, VLAN, primary, backup, transmission, switch, router. "
              + ", ".join((vocabulary or [])[:60]))[:800]
    with _lock:
        model = _model()
        try:
            segments, info = model.transcribe(io.BytesIO(audio), task="translate", beam_size=5, vad_filter=True, initial_prompt=prompt)
            text = " ".join(seg.text.strip() for seg in segments).strip()
        except Exception as e:
            raise VoiceError("The audio could not be read. Use WAV, MP3, M4A, OGG or WebM.") from e
    if not text:
        raise VoiceError("No speech was found in the recording")
    return {"text": text, "language": info.language, "probability": round(info.language_probability, 3),
            "duration": round(info.duration, 1), "model": get_settings().whisper_model}


def installed() -> bool:
    try:
        from faster_whisper.utils import download_model
        s = get_settings()
        download_model(s.whisper_model, cache_dir=s.whisper_dir, local_files_only=True)
        return True
    except Exception:
        return False
