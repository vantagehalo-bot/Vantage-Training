"""Text to speech, tuned to sound calm rather than robotic or shouty.

Order of preference:

1. **Piper** (neural, offline, runs on a Raspberry Pi in real time): set ``PIPER_MODEL`` to a voice
   ``.onnx`` file (e.g. en_US-lessac-medium or en_GB-jenny_dioco-medium from rhasspy/piper-voices)
   and ``pip install piper-tts`` (used in-process, so the model loads once). ``PIPER_SPEAKER`` picks a
   speaker in multi-speaker voices.
2. **espeak-ng** with gentler settings: unhurried rate, slightly lower pitch, a soft low-pass that
   takes the edge off its buzz, and fades so words never click in.
3. A placeholder (one voiced syllable per word) so timing and levels stay realistic in CI.

The waveform is returned mono and peak-normalised to 0.7; the renderer spatialises it at the
answer's azimuth so the words come *from* the thing they name.
"""

from __future__ import annotations

import io
import json
import math
import os
import shutil
import subprocess
import wave
from functools import lru_cache

import numpy as np

PEAK = 0.7


def _resample(x: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    if sr_in == sr_out:
        return x
    from scipy.signal import resample_poly
    g = math.gcd(sr_in, sr_out)
    return resample_poly(x, sr_out // g, sr_in // g).astype(np.float32)


def _soften(x: np.ndarray, sr: int, cutoff_hz: float = 4200.0) -> np.ndarray:
    """Trim silence, gentle low-pass, 15 ms fades, calm peak level."""
    nz = np.flatnonzero(np.abs(x) > 0.01)
    if nz.size:
        x = x[max(0, nz[0] - int(0.005 * sr)): nz[-1] + int(0.02 * sr)]
    if cutoff_hz and cutoff_hz < sr / 2:
        from scipy.signal import butter, lfilter
        b, a = butter(2, cutoff_hz / (sr / 2))
        x = lfilter(b, a, x)
    n = min(x.size // 2, int(0.015 * sr))
    if n > 1:
        ramp = np.sin(np.linspace(0, np.pi / 2, n)) ** 2
        x = x.copy()
        x[:n] *= ramp
        x[-n:] *= ramp[::-1]
    return (PEAK * x / (np.abs(x).max() + 1e-9)).astype(np.float32)


_PIPER_VOICE = {}


def _piper_api(model: str, text: str, wpm: int):
    """In-process Piper (model stays loaded: ~0.3 s per sentence on a laptop, ~1 s on a CM5)."""
    try:
        from piper_tts import PiperVoice, SynthesisConfig
    except ImportError:
        from piper import PiperVoice, SynthesisConfig  # older package name
    voice = _PIPER_VOICE.get(model)
    if voice is None:
        voice = _PIPER_VOICE[model] = PiperVoice.load(model)
    spk = os.environ.get("PIPER_SPEAKER")
    cfg = SynthesisConfig(length_scale=float(np.clip(155.0 / wpm, 0.7, 1.5)), speaker_id=int(spk) if spk else None)
    chunks = list(voice.synthesize(text, cfg))
    if not chunks:
        return None
    gap = np.zeros(int(0.22 * chunks[0].sample_rate), np.float32)
    data = np.concatenate([np.concatenate([np.asarray(c.audio_float_array, np.float32), gap]) for c in chunks])
    return data, chunks[0].sample_rate, 7000.0


def _piper(text: str, wpm: int):
    model = os.environ.get("PIPER_MODEL", "")
    if not model or not os.path.isfile(model):
        return None
    try:
        return _piper_api(model, text, wpm)
    except ImportError:
        pass
    exe = shutil.which("piper")
    if not exe:
        return None
    sr = 22050
    try:
        with open(model + ".json") as f:
            sr = int(json.load(f)["audio"]["sample_rate"])
    except Exception:
        pass
    cmd = [exe, "--model", model, "--output-raw", "--length-scale", f"{float(np.clip(155.0 / wpm, 0.7, 1.5)):.2f}",
           "--sentence-silence", "0.22"]
    if os.environ.get("PIPER_SPEAKER"):
        cmd += ["--speaker", os.environ["PIPER_SPEAKER"]]
    out = subprocess.run(cmd, input=text.encode(), capture_output=True, timeout=20, check=True).stdout
    if not out:
        return None
    return np.frombuffer(out, dtype=np.int16).astype(np.float32) / 32768.0, sr, 7000.0


def _espeak(text: str, wpm: int, voice: str):
    exe = shutil.which("espeak-ng") or shutil.which("espeak")
    if not exe:
        return None
    out = subprocess.run([exe, "-s", str(wpm), "-p", "38", "-g", "3", "-v", voice or "en-us", "--stdout", text],
                         capture_output=True, timeout=5, check=True).stdout
    with wave.open(io.BytesIO(out)) as w:
        sr = w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    return data, sr, 3800.0


@lru_cache(maxsize=256)
def synth(text: str, sample_rate: int, wpm: int = 150, voice: str = "") -> np.ndarray:
    for engine in (lambda: _piper(text, wpm), lambda: _espeak(text, wpm, voice)):
        try:
            r = engine()
        except Exception:
            r = None
        if r is not None:
            data, sr, cutoff = r
            return _soften(_resample(data.astype(np.float32), sr, sample_rate), sample_rate, cutoff)
    # placeholder: one voiced "syllable" per word so timing/levels stay realistic
    words = max(1, len(text.split()))
    n_syl = int(60.0 / max(60, wpm) * sample_rate * 0.9)
    t = np.arange(n_syl) / sample_rate
    syl = (np.sin(2 * np.pi * 140 * t) * (1 + 0.5 * np.sin(2 * np.pi * 700 * t))) * np.sin(np.pi * t / t[-1])
    x = np.concatenate([np.concatenate([syl, np.zeros(int(0.06 * sample_rate))]) for _ in range(words)])
    return (0.6 * x / (np.abs(x).max() + 1e-9)).astype(np.float32)


def backend() -> str:
    """Which voice will be used (for the GUI / logs)."""
    if os.environ.get("PIPER_MODEL") and os.path.isfile(os.environ["PIPER_MODEL"]):
        return "piper"
    if shutil.which("espeak-ng") or shutil.which("espeak"):
        return "espeak-ng"
    return "placeholder"
