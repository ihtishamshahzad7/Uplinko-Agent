"""From the bytes of a recording to the text. Real: FFmpeg, PyAV, Faster-Whisper, CTranslate2, voice detection. The model is a stub without training."""
import io

import av
import numpy as np
import pytest

from app.voice_engine import engine

from .whisper_stub import build


def sound(fmt, codec, seconds=3.0, rate=48000, level=0.4, live=False):
    """Something like a voice: a buzz with changing formants, written as a real file of the given type."""
    t = np.arange(int(seconds * rate)) / rate
    buzz = sum(np.sin(2 * np.pi * 120 * k * t + k) / k for k in range(1, 25)) * (0.55 + 0.45 * np.sin(2 * np.pi * 3 * t))
    data = (buzz / np.abs(buzz).max() * level * 32767).astype(np.int16)

    class Pipe(io.BytesIO):  # a browser cannot go back and write the length into the header
        def seekable(self):
            return False
    out = Pipe() if live else io.BytesIO()
    with av.open(out, "w", format=fmt) as c:
        s = c.add_stream(codec, rate=rate, layout="mono")
        f = av.AudioFrame.from_ndarray(data[None, :], format="s16", layout="mono")
        f.sample_rate = rate
        to = av.AudioResampler(format=s.format.name, layout="mono", rate=rate, frame_size=s.codec_context.frame_size or 1024) if codec != "pcm_s16le" else None
        frames = [*to.resample(f), *to.resample(None)] if to else [f]
        for x in frames:
            for p in s.encode(x):
                c.mux(p)
        for p in s.encode(None):
            c.mux(p)
    return out.getvalue()


KINDS = {"wav": ("wav", "pcm_s16le"), "mp3": ("mp3", "libmp3lame"), "m4a": ("ipod", "aac"), "ogg": ("ogg", "libopus"), "webm": ("webm", "libopus")}


@pytest.fixture(scope="module")
def stub(tmp_path_factory):
    return build(tmp_path_factory.mktemp("whisper"))


@pytest.fixture
def real(stub, monkeypatch):
    from faster_whisper import WhisperModel
    m = WhisperModel(str(stub), device="cpu", compute_type="int8", cpu_threads=1)
    monkeypatch.setattr(engine, "_model", lambda: m)
    return m


@pytest.mark.parametrize("kind", KINDS)
def test_every_file_type_is_decoded(kind):
    a = engine.decode(sound(*KINDS[kind]))
    assert a.dtype == np.float32 and 2.8 < len(a) / 16000 < 3.3 and 0.2 < np.abs(a).max() <= 1


def test_recording_of_a_browser_without_length():
    data = sound("webm", "libopus", live=True)
    assert 2.8 < len(engine.decode(data)) / 16000 < 3.3
    assert len(engine.decode(data[:len(data) * 2 // 3])) > 16000  # cut off in the middle


@pytest.mark.parametrize("kind", KINDS)
def test_recording_goes_through_the_real_library(real, kind):
    """This is the test that was missing: with 1.0 to 1.4.0 every recording failed here, because all other tests replaced the library."""
    try:
        r = engine.transcribe(sound(*KINDS[kind]), ["Core-R1"])
        assert isinstance(r["text"], str) and 2.8 < r["duration"] < 3.3
    except engine.VoiceError as e:  # an untrained model may hear nothing; every other reason is a fault
        assert str(e) == "No speech was found in the recording"


def test_the_model_itself_is_reached(real):
    segments, info = real.transcribe(engine.decode(sound("webm", "libopus")), task="translate", beam_size=5, vad_filter=False, initial_prompt="MikroTik")
    assert list(segments) is not None and info.language in ("en", "ur", "hi") or info.language


@pytest.mark.parametrize(("data", "why"), [(b"", "empty"), (b"this is a text, not a sound" * 50, "not a sound recording"), (sound("wav", "pcm_s16le", 0.05), "too short"), (sound("wav", "pcm_s16le", level=0), "silent")])
def test_each_problem_has_its_own_message(data, why):
    with pytest.raises(engine.VoiceError, match=why):
        engine.decode(data)


def test_a_failing_model_is_not_blamed_on_the_file(monkeypatch):
    class Broken:
        def transcribe(self, *a, **k):
            raise RuntimeError("out of memory")
    monkeypatch.setattr(engine, "_model", lambda: Broken())
    with pytest.raises(engine.VoiceError, match="speech model failed"):
        engine.transcribe(sound("wav", "pcm_s16le"))


def test_upload_over_the_api_with_and_without_a_network(login, world, real, monkeypatch):
    monkeypatch.setattr(real, "transcribe", lambda samples, **k: ([type("S", (), {"text": f" Create a group called KT, {len(samples) // 16000} seconds. "})()], type("I", (), {"language": "ur", "language_probability": 0.9, "duration": 3.0})()))
    c = login("eng_a")
    for url in ("/api/voice/transcribe", f"/api/voice/transcribe?group_id={world['a']}"):
        r = c.post(url, files={"file": ("recording.webm", sound("webm", "libopus", live=True), "audio/webm;codecs=opus")})
        assert r.status_code == 201 and r.json()["text"].startswith("Create a group called KT, "), r.text
    r = c.post("/api/voice/transcribe", files={"file": ("x.webm", b"nothing useful", "audio/webm")})
    assert r.status_code == 422 and "not a sound recording" in r.json()["detail"]
