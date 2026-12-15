"""Tiny TTS front-end: espeak-ng when present (the CM5 has it), otherwise a placeholder.

The waveform is returned mono; the renderer spatialises it at the tag's azimuth so the
words come *from* the thing they name.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import wave
from functools import lru_cache

import numpy as np


def _resample(x: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    if sr_in == sr_out:
        return x
    from scipy.signal import resample_poly
    import math
    g = math.gcd(sr_in, sr_out)
    return resample_poly(x, sr_out // g, sr_in // g).astype(np.float32)


@lru_cache(maxsize=256)
def synth(text: str, sample_rate: int, wpm: int = 185) -> np.ndarray:
    exe = shutil.which("espeak-ng") or shutil.which("espeak")
    if exe:
        try:
            out = subprocess.run([exe, "-s", str(wpm), "-v", "en-us", "--stdout", text],
                                 capture_output=True, timeout=5, check=True).stdout
            with wave.open(io.BytesIO(out)) as w:
                sr = w.getframerate()
                data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
            # trim leading/trailing silence
            nz = np.flatnonzero(np.abs(data) > 0.01)
            if nz.size:
                data = data[max(0, nz[0] - 100): nz[-1] + 100]
            data = _resample(data, sr, sample_rate)
            return (0.9 * data / (np.abs(data).max() + 1e-9)).astype(np.float32)
        except Exception:
            pass
    # placeholder: one voiced "syllable" per word so timing/levels stay realistic
    words = max(1, len(text.split()))
    n_syl = int(0.32 * sample_rate)
    t = np.arange(n_syl) / sample_rate
    syl = (np.sin(2 * np.pi * 140 * t) * (1 + 0.5 * np.sin(2 * np.pi * 700 * t))) * np.sin(np.pi * t / t[-1])
    x = np.concatenate([np.concatenate([syl, np.zeros(int(0.03 * sample_rate))]) for _ in range(words)])
    return (0.6 * x / (np.abs(x).max() + 1e-9)).astype(np.float32)
