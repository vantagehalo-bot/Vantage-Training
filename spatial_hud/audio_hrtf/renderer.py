"""Block-based binaural renderer: pulse scheduling, HRTF spatialisation, masking budget, limiter."""

from __future__ import annotations

import math
import wave
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Dict, List, Optional

import os

import numpy as np
from scipy.signal import fftconvolve, lfilter

from ..config import AudioConfig
from ..datatypes import Cue, CueKind
from . import grains, tts
from .hrtf import make_hrtf

BAND_EL_DEG = (-30.0, 0.0, 30.0)
LOUDNESS_BUDGET = 1.3   # sum of voice gains allowed before lower-priority voices are ducked


class Limiter:
    """Instant-attack peak limiter: output never exceeds the ceiling; smooth release."""

    def __init__(self, ceiling_dbfs: float = -1.0, release_s: float = 0.15, sr: int = 24000):
        self.ceiling = 10 ** (ceiling_dbfs / 20.0)
        self.rel = math.exp(-1.0 / (release_s * sr))
        self.g = 1.0
        self.max_reduction_db = 0.0

    def process(self, x: np.ndarray) -> np.ndarray:
        peak = np.abs(x).max(axis=1) if x.ndim == 2 else np.abs(x)
        need = np.minimum(1.0, self.ceiling / np.maximum(peak, 1e-9))
        if need.min() >= 1.0 and self.g >= 0.999:
            self.g = 1.0
            return x
        g = np.empty_like(need)
        cur = self.g
        rel = self.rel
        for i in range(need.size):
            cur = 1.0 - (1.0 - cur) * rel        # release toward unity
            if need[i] < cur:
                cur = need[i]                     # instant attack
            g[i] = cur
        self.g = cur
        self.max_reduction_db = min(self.max_reduction_db, 20 * math.log10(max(g.min(), 1e-6)))
        y = x * (g[:, None] if x.ndim == 2 else g)
        return np.clip(y, -self.ceiling, self.ceiling)


class SpatialRenderer:
    def __init__(self, cfg: AudioConfig, max_sounds: int = 2):
        self.cfg = cfg
        self.sr = cfg.sample_rate
        self.hrtf = make_hrtf(cfg.sample_rate, cfg.head_radius_m, cfg.sofa_path)
        self.max_sounds = max_sounds
        self.buf = np.zeros((self.sr * 3, 2), dtype=np.float32)
        self.next_pulse: Dict[str, float] = {}
        self.speech_key: Optional[str] = None
        self.speech_buf = np.zeros((0, 2), dtype=np.float32)
        self.limiter = Limiter(cfg.ceiling_dbfs, sr=cfg.sample_rate)
        self.voices_hist: List[int] = []
        # speech is synthesised off the reflex loop; the governor only starts a sentence once it is ready
        self._tts_pool: Optional[ThreadPoolExecutor] = None
        self._tts_jobs: "OrderedDict[tuple, Future]" = OrderedDict()

    # -------------------------------------------------------------- speech synthesis (background)
    def _tts_key(self, text: str) -> tuple:
        return (text, self.sr, int(self.cfg.tts_wpm), self.cfg.tts_voice)

    def _job(self, text: str) -> Future:
        k = self._tts_key(text)
        f = self._tts_jobs.get(k)
        if f is None:
            if self._tts_pool is None:
                self._tts_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tts")
            f = self._tts_jobs[k] = self._tts_pool.submit(tts.synth, *k)
            while len(self._tts_jobs) > 48:
                self._tts_jobs.popitem(last=False)
        return f

    def speech_ready(self, text: str) -> bool:
        """Start synthesising ``text`` if needed; True once its audio is ready."""
        return self._job(text).done()

    def speech_len(self, text: str) -> Optional[float]:
        f = self._job(text)
        if not f.done() or f.exception() is not None:
            return None
        return f.result().shape[0] / self.sr

    # -------------------------------------------------------------- helpers
    def _pitch(self, cue: Cue) -> float:
        base = self.cfg.band_pitch_hz[max(0, min(2, cue.band))]
        return {"ping": 2.0 * base, "sweep": 2.0 * self.cfg.band_pitch_hz[0], "beacon": 520.0,
                "bell": 1.25 * base}.get(cue.timbre, base)

    def _spatial_grain(self, cue: Cue) -> np.ndarray:
        g = grains.grain(cue.timbre, round(self._pitch(cue), 1), self.sr)
        if math.isfinite(cue.dist_m):
            # farther = darker (air absorption + a learnable "distance" cue)
            fc = 1200.0 + 7000.0 * float(np.clip(1.0 - cue.dist_m / 6.0, 0.0, 1.0))
            a = math.exp(-2 * math.pi * fc / self.sr)
            g = lfilter([1 - a], [1, -a], g).astype(np.float32) * 1.3
        ir = self.hrtf.get_ir(cue.az_deg, BAND_EL_DEG[max(0, min(2, cue.band))])
        return np.stack([fftconvolve(g, ir[0]), fftconvolve(g, ir[1])], axis=1).astype(np.float32)

    def _add(self, sig: np.ndarray, offset: int, gain: float) -> None:
        end = min(self.buf.shape[0], offset + sig.shape[0])
        self.buf[offset:end] += gain * sig[: end - offset]

    # -------------------------------------------------------------- main
    def render(self, cues: List[Cue], n: int) -> np.ndarray:
        cfg = self.cfg
        tonal = sorted([c for c in cues if c.kind != CueKind.SPEECH], key=lambda c: c.priority)
        speech = next((c for c in cues if c.kind == CueKind.SPEECH), None)
        # hard cap on concurrent voices (the governor should already respect it)
        cap = self.max_sounds - (1 if speech is not None else 0)
        tonal = tonal[:max(0, cap)]
        # masking budget: duck lower-priority voices if the sum of gains is too high
        total = 0.0
        gains = []
        for c in tonal:
            g = c.gain
            if total + g > LOUDNESS_BUDGET:
                g = max(0.0, LOUDNESS_BUDGET - total) * 0.5
            total += g
            gains.append(g)

        keys = set()
        for c, g in zip(tonal, gains):
            keys.add(c.key)
            nxt = self.next_pulse.get(c.key, 0.0)
            period = self.sr / max(c.pulse_hz, 0.1)
            if nxt < n and g > 0:
                sg = self._spatial_grain(c)
                while nxt < n:
                    self._add(sg, int(nxt), g * cfg.master_gain)
                    nxt += period
            self.next_pulse[c.key] = nxt - n
        for k in list(self.next_pulse):
            if k not in keys:
                del self.next_pulse[k]

        # speech: start, continue, or cut (fade 10 ms) when the governor drops it
        if speech is not None and speech.key != self.speech_key:
            f = self._tts_jobs.get(self._tts_key(speech.text))
            mono = f.result() if f is not None and f.done() and f.exception() is None else tts.synth(*self._tts_key(speech.text))
            ir = self.hrtf.get_ir(speech.az_deg, BAND_EL_DEG[max(0, min(2, speech.band))])
            self.speech_buf = np.stack([fftconvolve(mono, ir[0]), fftconvolve(mono, ir[1])], axis=1).astype(np.float32)
            self.speech_buf *= speech.gain * cfg.master_gain
            self.speech_key = speech.key
        elif speech is None and self.speech_key is not None:
            m = min(self.speech_buf.shape[0], int(0.04 * self.sr))
            self.speech_buf = self.speech_buf[:m] * np.linspace(1, 0, m, dtype=np.float32)[:, None]
            self.speech_key = None
        if self.speech_buf.shape[0]:
            m = min(n, self.speech_buf.shape[0])
            self.buf[:m] += self.speech_buf[:m]
            self.speech_buf = self.speech_buf[m:]

        out = self.limiter.process(self.buf[:n].copy())
        self.buf = np.roll(self.buf, -n, axis=0)
        self.buf[-n:] = 0.0
        self.voices_hist.append(len(tonal) + (1 if speech is not None else 0))
        return out.astype(np.float32)


HOST_PREF = ("windows directsound", "mme", "windows wasapi", "core audio", "alsa", "pulseaudio")


def output_candidates(name: str = ""):
    """Output devices to try, best first: those whose name contains `name` (e.g. "shokz"), else the
    default. Windows lists each device once per host API and a Bluetooth headset twice
    ('Headphones' stereo and 'Hands-Free'); prefer stereo, then DirectSound / MME."""
    import sounddevice as sd
    want = (name or os.environ.get("VANTAGE_AUDIO_DEVICE", "")).lower()
    apis = [a["name"].lower() for a in sd.query_hostapis()] if hasattr(sd, "query_hostapis") else []
    devs = [(i, d) for i, d in enumerate(sd.query_devices()) if d["max_output_channels"] >= 2]

    def rank(x):
        d = x[1]
        n = d["name"].lower()
        api = apis[d["hostapi"]] if apis and "hostapi" in d else ""
        return ("hands-free" in n or "headset" in n, HOST_PREF.index(api) if api in HOST_PREF else 9)

    if want:
        hits = sorted([x for x in devs if want in x[1]["name"].lower()], key=rank)
        if hits:
            return [(i, d["name"], d.get("default_samplerate")) for i, d in hits]
        print(f"[audio] no output device matching {want!r}; using the default. Outputs:")
        for n in dict.fromkeys(d["name"] for _, d in devs):
            print(f"    {n}")
    return [(None, "default output", None)]


class LivePlayer:
    """Non-blocking live output: the reflex loop pushes blocks, a sounddevice callback plays them.
    (A blocking write would stall the loop whenever a Bluetooth device's buffer is full.)
    Blocks are resampled to whatever rate the device accepts (Bluetooth on Windows refuses 24 kHz)."""

    def __init__(self, sample_rate: int, device: str = "", max_s: float = 0.6):
        import collections
        import threading
        import sounddevice as sd
        self.sr_in = sample_rate
        self.buf = collections.deque()
        self.have = 0
        self.lock = threading.Lock()
        self.stream = None
        errors = []
        for idx, name, dev_sr in output_candidates(device):
            for sr in dict.fromkeys(r for r in (dev_sr and int(dev_sr), 48000, 44100, 32000, 22050, 16000, sample_rate) if r):
                for latency in ("high", None):
                    try:
                        kw = dict(samplerate=sr, channels=2, dtype="float32", device=idx, callback=self._cb)
                        if latency:
                            kw["latency"] = latency
                        st = sd.OutputStream(**kw)
                        st.start()
                    except Exception as e:  # noqa: BLE001 - try the next combination
                        errors.append(f"{name} [{idx}] @ {sr} Hz: {str(e).split('[')[0].strip()}")
                        continue
                    self.stream, self.name, self.sr_out = st, name, sr
                    break
                if self.stream:
                    break
            if self.stream:
                break
        if self.stream is None:
            raise RuntimeError("no output worked:\n    " + "\n    ".join(dict.fromkeys(errors)))
        self.max = int(max_s * self.sr_out)
        self._phase = 0.0
        self._prev = np.zeros(2, np.float32)
        print(f"[audio] playing on: {self.name} ({self.sr_out} Hz)", flush=True)

    def _resample(self, x: np.ndarray) -> np.ndarray:
        if self.sr_out == self.sr_in or len(x) == 0:
            return x
        step = self.sr_in / self.sr_out                     # input samples per output sample
        src = np.vstack([self._prev[None, :], x])           # carry one sample so blocks join smoothly
        pos = np.arange(self._phase, len(x), step)
        out = np.empty((len(pos), 2), np.float32)
        for ch in range(2):
            out[:, ch] = np.interp(pos, np.arange(len(src)), src[:, ch])
        self._phase = pos[-1] + step - len(x) if len(pos) else self._phase - len(x)
        self._prev = x[-1].astype(np.float32)
        return out

    def _cb(self, out, frames, _time, _status) -> None:
        out.fill(0)
        n = 0
        with self.lock:
            while n < frames and self.buf:
                b = self.buf[0]
                k = min(frames - n, len(b))
                out[n:n + k] = b[:k]
                n += k
                if k < len(b):
                    self.buf[0] = b[k:]
                else:
                    self.buf.popleft()
            self.have -= n

    def write(self, block: np.ndarray) -> None:
        b = self._resample(np.asarray(block, np.float32))
        with self.lock:
            self.buf.append(b)
            self.have += len(b)
            while self.have > self.max and len(self.buf) > 1:     # fell behind: drop the oldest, stay live
                self.have -= len(self.buf.popleft())

    def close(self) -> None:
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:
            pass


class AudioSink:
    """Collects blocks for a WAV file and optionally plays them live (sounddevice)."""

    def __init__(self, sample_rate: int, live: bool = False):
        self.sr = sample_rate
        self.blocks: List[np.ndarray] = []
        self.stream = None
        if live:
            try:
                import sounddevice as sd
                self.stream = sd.OutputStream(samplerate=sample_rate, channels=2, dtype="float32")
                self.stream.start()
            except Exception as e:  # no audio device in CI / containers
                print(f"[audio] live playback unavailable ({e}); writing WAV only")

    def write(self, block: np.ndarray) -> None:
        self.blocks.append(block)
        if self.stream is not None:
            self.stream.write(block)

    def save_wav(self, path: str) -> None:
        x = np.concatenate(self.blocks) if self.blocks else np.zeros((1, 2), np.float32)
        pcm = (np.clip(x, -1, 1) * 32767).astype(np.int16)
        with wave.open(path, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(self.sr)
            w.writeframes(pcm.tobytes())

    def close(self) -> None:
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()
