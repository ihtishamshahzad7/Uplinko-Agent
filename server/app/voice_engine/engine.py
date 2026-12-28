"""Speech to text with Faster-Whisper on CPU (INT8)."""
import io
import logging
import threading
from functools import lru_cache

from ..core.config import get_settings

log = logging.getLogger("uplinko.voice")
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


def decode(audio: bytes):
    """Any container and codec that FFmpeg knows, as 16 kHz mono samples. Faster-Whisper has a decoder of its own, but it calls PyAV with an
    argument that newer versions of PyAV do not have, so that every recording failed. It also reads recordings without a length, as a browser makes them."""
    import av
    import numpy as np
    if not audio:
        raise VoiceError("The recording is empty. Check that the right microphone is selected in Windows.")
    out, broken = [], 0
    try:
        with av.open(io.BytesIO(audio), mode="r") as c:
            if not c.streams.audio:
                raise VoiceError("The file contains no sound track.")
            to = av.AudioResampler(format="s16", layout="mono", rate=16000)
            for packet in c.demux(c.streams.audio[0]):
                try:
                    frames = packet.decode()
                except av.FFmpegError:  # a damaged part is left out; the rest can still be understood
                    broken += 1
                    continue
                out += [f.to_ndarray().reshape(-1) for x in frames for f in to.resample(x)]
            out += [f.to_ndarray().reshape(-1) for f in to.resample(None)]
    except av.FFmpegError as e:
        raise VoiceError("This file is not a sound recording that can be read. Use WAV, MP3, M4A, OGG or WebM.") from e
    samples = np.concatenate(out).astype(np.float32) / 32768.0 if out else np.zeros(0, np.float32)
    if broken:
        log.warning("%s damaged parts of a recording were left out", broken)
    if len(samples) < 1600:
        raise VoiceError("The recording is too short. Hold the recording for at least one second.")
    if float(np.abs(samples).max()) < 0.001:
        raise VoiceError("The recording is silent. Check the microphone in the Windows sound settings.")
    return samples


def transcribe(audio: bytes, vocabulary: list[str] | None = None) -> dict:
    # The result is always English text: English speech is written down, any other speech is translated by the model.
    # Known names bias the decoder towards the right spelling.
    prompt = ("Network terms: MikroTik, Cisco, VLAN, primary, backup, transmission, switch, router. "
              + ", ".join((vocabulary or [])[:60]))[:800]
    with _lock:
        model = _model()  # first, so that a missing model is not blamed on the recording
    samples = decode(audio)
    with _lock:
        try:
            segments, info = model.transcribe(samples, task="translate", beam_size=5, vad_filter=True, initial_prompt=prompt)
            text = " ".join(seg.text.strip() for seg in segments).strip()
        except Exception as e:
            log.exception("Transcription failed")
            raise VoiceError("The recording was read, but the speech model failed. The details are in the server log (sudo uplinko-agent logs ai).") from e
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
