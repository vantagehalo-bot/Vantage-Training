"""Short sound grains. Timbre carries *what*, pitch band carries *height*, HRTF carries *where*.

* marimba  - person / moving object (soft wooden knock, low annoyance)
* bell     - static obstacle or structure (BBeep used a bell for static obstacles)
* ping     - head-height obstacle (bright, high band)
* sweep    - drop-off: low downward pitch sweep
* stop     - quick, rounded double tone (paired with all four vibration motors)
* beacon   - soft breathy tone at the free-path heading
* lost     - two-note descending earcon: camera lost
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np


def _env(n: int, sr: int, attack: float, decay: float) -> np.ndarray:
    t = np.arange(n) / sr
    a = np.clip(t / max(attack, 1e-4), 0, 1)
    return a * np.exp(-t / max(decay, 1e-4))


@lru_cache(maxsize=256)
def _pink(n: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    w = rng.standard_normal(n)
    f = np.fft.rfft(w)
    k = np.arange(f.size)
    k[0] = 1
    p = np.fft.irfft(f / np.sqrt(k), n)
    return (p / (np.abs(p).max() + 1e-9)).astype(np.float32)


@lru_cache(maxsize=512)
def grain(timbre: str, pitch_hz: float, sr: int) -> np.ndarray:
    """Mono grain, peak-normalised to ~0.9 (cached)."""
    pitch_hz = float(pitch_hz)
    if timbre == "marimba":
        n = int(0.16 * sr); t = np.arange(n) / sr
        x = (np.sin(2 * np.pi * pitch_hz * t) * _env(n, sr, 0.002, 0.05)
             + 0.35 * np.sin(2 * np.pi * 3.93 * pitch_hz * t) * _env(n, sr, 0.001, 0.015))
    elif timbre == "bell":
        n = int(0.22 * sr); t = np.arange(n) / sr
        x = sum(a * np.sin(2 * np.pi * pitch_hz * r * t) * _env(n, sr, 0.001, d)
                for a, r, d in ((1.0, 1.0, 0.09), (0.5, 2.76, 0.05), (0.25, 5.4, 0.025)))
    elif timbre == "ping":
        n = int(0.09 * sr); t = np.arange(n) / sr
        x = np.sin(2 * np.pi * pitch_hz * t) * _env(n, sr, 0.001, 0.025)
    elif timbre == "sweep":
        n = int(0.24 * sr); t = np.arange(n) / sr
        f = pitch_hz * (1.0 - 0.55 * t / t[-1])
        ph = 2 * np.pi * np.cumsum(f) / sr
        x = (np.sin(ph) + 0.3 * np.sin(2 * ph)) * _env(n, sr, 0.01, 0.18)
    elif timbre == "stop":
        # two quick, rounded tones (not a harsh square beep): unmistakable, but not shouting
        n = int(0.13 * sr); t = np.arange(n) / sr
        def blip(t0, dur):
            u = np.clip((t - t0) / dur, 0, 1)
            return np.sin(np.pi * u) ** 2 * ((t >= t0) & (t <= t0 + dur))
        x = (np.sin(2 * np.pi * 880 * t) + 0.25 * np.sin(2 * np.pi * 1760 * t)) * (blip(0.0, 0.05) + blip(0.07, 0.05))
    elif timbre == "beacon":
        n = int(0.25 * sr); t = np.arange(n) / sr
        tone = np.sin(2 * np.pi * pitch_hz * t) + 0.15 * np.sin(2 * np.pi * 2 * pitch_hz * t)
        noise = _pink(n, 7) * 0.25
        x = (tone + noise) * np.sin(np.pi * t / t[-1]) ** 2
    elif timbre == "lost":
        n = int(0.5 * sr); t = np.arange(n) / sr
        f = np.where(t < 0.22, 660.0, 440.0)
        x = np.sin(2 * np.pi * np.cumsum(f) / sr) * ((t < 0.2) | ((t > 0.25) & (t < 0.47))) * 0.8
    elif timbre == "noise":
        n = int(0.08 * sr)
        x = _pink(n, 3) * _env(n, sr, 0.001, 0.02)
    else:
        raise ValueError(f"unknown timbre {timbre!r}")
    x = np.asarray(x, dtype=np.float32)
    return (0.9 * x / (np.abs(x).max() + 1e-9)).astype(np.float32)
