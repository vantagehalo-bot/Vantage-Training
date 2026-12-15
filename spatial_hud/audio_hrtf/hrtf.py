"""Head-related transfer functions.

Default: a parametric spherical-head model (Brown & Duda 1998): Woodworth ITD plus a
one-pole/one-zero head-shadow filter per ear. It needs no data files, is smooth in
azimuth (good for moving sources) and conveys left/right well, which is the dimension
bone-conduction headsets carry reliably.

Optional: load a measured HRIR set in SOFA format (e.g. SADIE II KEMAR/KU100, Apache-2.0;
MIT KEMAR; CIPIC) with ``SofaHRTF(path)``. Only h5py is required.
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Tuple

import numpy as np

C_SOUND = 343.0


class ParametricHRTF:
    def __init__(self, sample_rate: int = 24000, head_radius: float = 0.0875, n_taps: int = 96):
        self.sr = sample_rate
        self.a = head_radius
        self.n = n_taps
        self._cache = {}

    def _ear(self, theta_from_ear_deg: float, freqs: np.ndarray) -> np.ndarray:
        """Brown-Duda head shadow for an ear; theta = angle between source and ear axis."""
        w0 = C_SOUND / self.a
        alpha_min, theta_min = 0.1, 150.0
        alpha = (1 + alpha_min / 2) + (1 - alpha_min / 2) * math.cos(math.radians(theta_from_ear_deg / theta_min * 180.0))
        w = 2 * np.pi * freqs
        return (1 + 1j * alpha * w / (2 * w0)) / (1 + 1j * w / (2 * w0))

    def _itd(self, az_rad: float) -> float:
        lat = math.asin(max(-1.0, min(1.0, math.sin(az_rad))))  # lateral angle (front/back fold)
        return (self.a / C_SOUND) * (lat + math.sin(lat))

    def get_ir(self, az_deg: float, el_deg: float = 0.0) -> np.ndarray:
        """(2, n) HRIR for azimuth (+ = right) and elevation (+ = up), quantised to 2 degrees."""
        key = (int(round(az_deg / 2.0)) * 2, int(round(el_deg / 10.0)) * 10)
        ir = self._cache.get(key)
        if ir is not None:
            return ir
        az, el = math.radians(key[0]), math.radians(key[1])
        nfft = 256
        freqs = np.fft.rfftfreq(nfft, 1.0 / self.sr)
        # direction vector: x right, y forward, z up; ears on +/- x
        d = np.array([math.cos(el) * math.sin(az), math.cos(el) * math.cos(az), math.sin(el)])
        th_r = math.degrees(math.acos(np.clip(d[0], -1, 1)))
        th_l = math.degrees(math.acos(np.clip(-d[0], -1, 1)))
        itd = self._itd(az) * math.cos(el)
        base = 0.002  # 2 ms bulk delay keeps both ears causal
        out = []
        for th, delay in ((th_l, base + max(0.0, itd)), (th_r, base + max(0.0, -itd))):
            H = self._ear(th, freqs) * np.exp(-2j * np.pi * freqs * delay)
            # weak elevation cue: a pinna-like notch moving 6 -> 10 kHz with elevation
            fn = 8000.0 + 2000.0 * math.sin(el)
            if fn < self.sr / 2:
                H *= 1 - 0.5 * np.exp(-((freqs - fn) / 900.0) ** 2)
            h = np.fft.irfft(H, nfft)
            start = int(round(0.0015 * self.sr))
            h = h[start:start + self.n] * np.hanning(2 * self.n)[self.n:] ** 0.5
            out.append(h)
        ir = np.asarray(out, dtype=np.float32)
        self._cache[key] = ir
        return ir


class SofaHRTF:
    """Nearest-neighbour lookup in a SOFA (SimpleFreeFieldHRIR) file."""

    def __init__(self, path: str, sample_rate: int = 24000):
        import h5py  # optional dependency
        with h5py.File(path, "r") as f:
            ir = np.asarray(f["Data.IR"], dtype=np.float32)          # (M, 2, N)
            pos = np.asarray(f["SourcePosition"], dtype=np.float64)  # (M, 3) az, el, r (deg)
            sr = float(np.asarray(f["Data.SamplingRate"]).ravel()[0])
        if abs(sr - sample_rate) > 1:
            from scipy.signal import resample_poly
            g = math.gcd(int(sample_rate), int(sr))
            ir = resample_poly(ir, int(sample_rate) // g, int(sr) // g, axis=-1).astype(np.float32)
        self.ir = ir
        # SOFA azimuth is counter-clockwise (+ = left); ours is + = right
        az = np.radians(-pos[:, 0]); el = np.radians(pos[:, 1])
        self.dirs = np.stack([np.cos(el) * np.sin(az), np.cos(el) * np.cos(az), np.sin(el)], axis=1)
        self.sr = sample_rate

    def get_ir(self, az_deg: float, el_deg: float = 0.0) -> np.ndarray:
        az, el = math.radians(az_deg), math.radians(el_deg)
        d = np.array([math.cos(el) * math.sin(az), math.cos(el) * math.cos(az), math.sin(el)])
        k = int(np.argmax(self.dirs @ d))
        return self.ir[k]


def make_hrtf(sample_rate: int, head_radius: float, sofa_path: str = ""):
    if sofa_path:
        return SofaHRTF(sofa_path, sample_rate)
    return ParametricHRTF(sample_rate, head_radius)
