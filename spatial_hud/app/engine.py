"""The running system behind both app modes.

One thread runs the reflex loop at camera rate (sim, live Gemini 335L, or a .bag recording) and keeps:
the latest HUD output, a rolling buffer of the binaural audio (so a browser can listen in), the
voice assistant, and optional local audio + vibration motors. The web server only reads from it.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Deque, Dict, Optional, Tuple

import numpy as np

from ..assistant.chat import make_chat
from ..assistant.dialogue import Assistant
from ..audio_hrtf import tts
from ..config import HUDConfig
from ..datatypes import CueKind, Frame, HUDOutput
from ..runtime.hud import SpatialHUD
from ..runtime.realtime import Haptics, SimSource
from . import overlay

CUE_NAMES = {CueKind.SENSOR: "camera lost", CueKind.DROP: "drop-off", CueKind.STOP: "stop",
             CueKind.HEAD: "head height", CueKind.CAUTION: "caution", CueKind.SOFT: "early warning",
             CueKind.OBSTACLE: "obstacle", CueKind.BEACON: "path guide", CueKind.SPEECH: "speech"}


class AppSim(SimSource):
    """Simulator source that can be driven by hand (arrow keys in the test GUI) or walk by itself."""

    def __init__(self, scenario: str, cfg: HUDConfig, seed: int = 0):
        super().__init__(scenario, cfg, seed)
        self.name = scenario
        self.autopilot = True
        self.drive = (0.0, 0.0)        # (forward m/s, turn rad/s) when autopilot is off
        self.finished_at: Optional[float] = None

    def feedback(self, out) -> None:
        from ..sim.agent import cues_to_percepts
        self.agent.hear(self.t, cues_to_percepts(out.cues), len(out.cues), False)
        if self.autopilot:
            sd, hd = self.agent.decide(self.t)
        else:
            v, w = self.drive
            sd, hd = v, self.agent.yaw + w * 0.5
        self.agent.move(self.t, self.dt, self.world, sd, hd)
        self.t += self.dt
        done = (not math.isnan(self.agent.reached_t)) or self.agent.events.fell or self.t > self.scn.duration + 20
        if done and self.finished_at is None:
            self.finished_at = self.t

    def world_json(self) -> dict:
        w = self.world
        return {"boxes": [dict(lo=list(b.lo), hi=list(b.hi), kind=b.kind) for b in w.boxes],
                "floors": [dict(x0=f.x0, y0=f.y0, x1=f.x1, y1=f.y1, z=f.z) for f in w.floors],
                "goal": list(self.scn.goal), "name": self.name, "description": self.scn.description}

    def pose_json(self) -> dict:
        a, w = self.agent, self.world
        return {"x": float(a.pos[0]), "y": float(a.pos[1]), "yaw": float(a.yaw), "speed": float(a.speed),
                "peds": np.round(w.peds.pos, 2).tolist(), "ped_r": np.round(w.peds.radius, 2).tolist(),
                "collisions": len(a.events.collisions), "fell": bool(a.events.fell),
                "reached": not math.isnan(a.reached_t), "autopilot": self.autopilot}


class AudioRing:
    """Rolling int16 stereo buffer with absolute sample positions, for browser listeners."""

    def __init__(self, sr: int, seconds: float = 8.0):
        self.sr = sr
        self.max = int(sr * seconds)
        self.chunks: Deque[Tuple[int, np.ndarray]] = deque()
        self.end = 0
        self.lock = threading.Lock()

    def push(self, block: np.ndarray) -> None:
        pcm = (np.clip(block, -1, 1) * 32767).astype("<i2")
        with self.lock:
            self.chunks.append((self.end, pcm))
            self.end += pcm.shape[0]
            while self.chunks and self.end - self.chunks[0][0] > self.max:
                self.chunks.popleft()

    def read(self, start: int, max_s: float = 1.0) -> Tuple[int, int, bytes]:
        with self.lock:
            if start < 0 or not self.chunks:
                return self.end, self.end, b""
            start = max(start, self.chunks[0][0])
            parts = [c[max(0, start - p0):] for p0, c in self.chunks if p0 + c.shape[0] > start]
            data = np.concatenate(parts) if parts else np.zeros((0, 2), "<i2")
            data = data[: int(max_s * self.sr)]
            return start, start + data.shape[0], data.tobytes()


class Engine:
    def __init__(self, source: str = "sim:mall_mix", mode: str = "test", vlm: str = "mock", chat: str = "none",
                 chat_model: str = "", play_audio: bool = False, motors: bool = False, fps: float = 15.0, seed: int = 0,
                 region: str = "", listen: str = "", step_m: Optional[float] = None, audio_device: str = ""):
        self.source_spec = source
        self.audio_device = audio_device
        self.mode = mode
        self.vlm_backend = vlm
        self.chat_backend = chat
        self.chat_model = chat_model
        self.play_audio = play_audio
        self.fps = fps
        self.seed = seed
        self.lock = threading.RLock()
        self.paused = False
        self.loop_sim = True
        self.view = "depth"
        self.running = False
        self.thread: Optional[threading.Thread] = None
        self.haptics = Haptics(enable=motors)
        self.player = None
        self.frame: Optional[Frame] = None
        self.out: Optional[HUDOutput] = None
        self.fps_meas = 0.0
        self.cue_log: Deque[dict] = deque(maxlen=60)
        self._prev_keys: set = set()
        self.error = ""
        self.region = region
        self.step_m = step_m
        self.listen_model = listen          # Vosk model folder: hands-free microphone on this machine
        self.listener = None
        self.listen_error = ""
        self._build(source)

    # ------------------------------------------------------------------ setup
    def _build(self, source: str) -> None:
        cfg = HUDConfig()
        cfg.camera.fps = self.fps
        cfg.vlm.backend = self.vlm_backend
        self.cfg = cfg
        old_vlm = getattr(getattr(self, "hud", None), "vlm", None)
        if old_vlm is not None:
            old_vlm.close()
        if source.startswith("sim:"):
            self.src = AppSim(source[4:], cfg, self.seed)
            self.kind = "sim"
            from ..vlm_gate.worker import InlineVLM
            vlm = InlineVLM(cfg.vlm, self.seed) if self.vlm_backend != "none" else None
        else:
            from ..capture.orbbec import OrbbecSource
            self.src = OrbbecSource(playback=source[4:] if source.startswith("bag:") else "")
            self.kind = "bag" if source.startswith("bag:") else "camera"
            if self.src.color:
                self.view = "rgb"          # the real picture, with the overlay drawn on it
            vlm = None   # ProcessVLM is created on the first frame, once the colour size is known
        self.source_spec = source
        self.hud = SpatialHUD(cfg, vlm=vlm, render_audio=True)
        prev = getattr(self, "assistant", None)
        self.assistant = Assistant(self.hud, chat=make_chat(self.chat_backend, self.chat_model), region=self.region,
                                   hooks={"mode": self._set_mode}, step_m=self.step_m)
        if prev is not None:          # the conversation (and how the wearer feels) survives a scenario switch
            self.assistant.log = prev.log[-40:]
            self.assistant.companion = prev.companion
            self.assistant.companion.say = self.assistant._say
            self.assistant.asleep = prev.asleep
            self.assistant.step_m = prev.step_m
            self.hud.gov.quiet, self.hud.gov.whispers = prev.hud.gov.quiet, prev.hud.gov.whispers
            self.cfg.audio.tts_wpm = self.hud.gov.tts_wpm = prev.hud.cfg.audio.tts_wpm
            self.cfg.audio.master_gain = prev.hud.cfg.audio.master_gain
        self.audio = getattr(self, "audio", None) or AudioRing(cfg.audio.sample_rate)
        self.t0 = time.monotonic()
        self.cue_log.clear()

    def _set_mode(self, mode: str) -> None:
        self.mode = "wearer" if mode == "wearer" else "test"

    def start(self) -> "Engine":
        if self.listen_model:
            from ..assistant.voice_in import VoskListener
            try:
                self.listener = VoskListener(self.hear, self.listen_model, wake_word=False).start()
            except Exception as e:  # noqa: BLE001 - the app still works with the browser mic / typing
                self.listen_error = f"{type(e).__name__}: {e}"
                print(f"[voice] microphone unavailable: {self.listen_error}")
        if self.play_audio:
            from ..audio_hrtf.renderer import LivePlayer
            try:
                self.player = LivePlayer(self.cfg.audio.sample_rate, self.audio_device)
            except Exception as e:  # noqa: BLE001 - no sound card: the browser can still play it
                print(f"[audio] live playback unavailable ({e})")
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True, name="reflex-loop")
        self.thread.start()
        return self

    def stop(self) -> None:
        self.running = False
        if self.listener is not None:
            self.listener.stop()
        if self.thread:
            self.thread.join(timeout=2)
        if self.hud.vlm is not None:
            self.hud.vlm.close()
        self.haptics.close()
        if self.player is not None:
            self.player.close()
        if hasattr(self.src, "close"):
            self.src.close()

    # ------------------------------------------------------------------ loop
    def _loop(self) -> None:
        period = 1.0 / self.fps
        last = time.perf_counter()
        while self.running:
            t_start = time.perf_counter()
            if self.paused:
                time.sleep(0.05)
                last = time.perf_counter()
                continue
            try:
                self._step()
            except Exception as e:  # noqa: BLE001 - keep the GUI alive, show the error
                self.error = f"{type(e).__name__}: {e}"
                time.sleep(0.5)
            now = time.perf_counter()
            self.fps_meas = 0.9 * self.fps_meas + 0.1 / max(1e-3, now - last)
            last = now
            spare = period - (time.perf_counter() - t_start)
            if spare > 0:
                time.sleep(spare)

    def _step(self) -> None:
        src = self.src
        t0 = time.perf_counter()
        if self.kind == "sim":
            with self.lock:
                frame = src.read()
        else:
            frame = src.read()          # waits for the camera: never while holding the lock
        if frame is None:
            return
        t_cap = (time.perf_counter() - t0) * 1e3
        with self.lock:
            if src is not self.src:     # the source was switched while we waited
                return
            if self.kind != "sim" and self.hud.vlm is None and self.vlm_backend != "none":
                from ..vlm_gate.worker import ProcessVLM
                self.hud.vlm = ProcessVLM(self.cfg.vlm, None if frame.rgb is None else frame.rgb.shape)
            if self.kind != "sim" and self.hud.vlm is not None and frame.rgb is not None:
                self.hud.vlm.publish_rgb(frame.rgb, frame.t)
            if self.kind == "sim":
                self.hud.goal_deg = self.src.goal_deg()
            out = self.hud.process(frame, t_capture_ms=t_cap)
            self.assistant.observe(out)
            self.frame, self.out = frame, out
            if out.audio is not None:
                self.audio.push(out.audio)
                if self.player is not None:
                    self.player.write(out.audio)
            self.haptics.set(out.haptics, frame.t)
            keys = {c.key for c in out.cues}
            for c in out.cues:
                if c.key not in self._prev_keys:
                    self.cue_log.append(dict(t=round(out.t, 1), kind=c.kind.name.lower(), name=CUE_NAMES[c.kind],
                                             az=round(c.az_deg), dist=None if not math.isfinite(c.dist_m) else round(c.dist_m, 1),
                                             text=c.text))
            self._prev_keys = keys
            if self.kind == "sim":
                self.src.feedback(out)
                if self.src.finished_at is not None and self.loop_sim and self.src.t - self.src.finished_at > 4.0:
                    self._build(self.source_spec)
            self.error = ""

    # ------------------------------------------------------------------ controls
    def say(self, text: str) -> str:
        """Typed text: always answered."""
        return self.assistant.handle(text)

    def hear(self, text: str):
        """Hands-free speech: wake word / follow-up / barge-in rules. None = not meant for Vantage."""
        return self.assistant.hear(text)

    def control(self, action: str, value=None) -> dict:
        with self.lock:
            if action == "pause":
                self.paused = bool(value) if value is not None else not self.paused
            elif action == "restart":
                self._build(self.source_spec)
            elif action == "scenario" and value:
                self._build(f"sim:{value}")
            elif action == "source" and value:
                try:
                    self._build(str(value))
                except Exception as e:  # noqa: BLE001
                    self.error = f"{type(e).__name__}: {e}"
                    self._build("sim:mall_mix")
            elif action == "autopilot" and self.kind == "sim":
                self.src.autopilot = bool(value)
                self.src.drive = (0.0, 0.0)
            elif action == "drive" and self.kind == "sim":
                v, w = value or (0.0, 0.0)
                self.src.autopilot = False
                self.src.drive = (float(np.clip(v, -0.6, 1.6)), float(np.clip(w, -1.6, 1.6)))
            elif action == "quiet":
                self.hud.gov.quiet = bool(value)
            elif action == "volume":
                self.cfg.audio.master_gain = float(np.clip(float(value), 0.1, 1.6))
            elif action == "view":
                self.view = "rgb" if value == "rgb" else "depth"
            elif action == "query":
                self.hud.query()
            elif action == "mode":
                self.mode = "wearer" if value == "wearer" else "test"
            return {"ok": True, "paused": self.paused}

    # ------------------------------------------------------------------ outputs
    def jpeg(self, view: Optional[str] = None, width: int = 720) -> bytes:
        with self.lock:
            f, out = self.frame, self.out
            up = self.hud.att.up.copy()
            floor_h = self.hud.ground.h
        if f is None:
            return overlay.render(None, None, None, None, None, 1.65, width=width)
        v = view or self.view
        rgb = f.rgb
        if v == "rgb" and hasattr(self.src, "latest_rgb"):
            rgb = self.src.latest_rgb()     # the newest camera picture, not the one the loop last used
        return overlay.render(f.depth, rgb, out, up, f.intrinsics, floor_h, v, width)

    def world(self) -> Optional[dict]:
        return self.src.world_json() if self.kind == "sim" else None

    def state(self) -> dict:
        with self.lock:
            out = self.out
            a = self.assistant
            s: Dict = {"mode": self.mode, "source": self.source_spec, "kind": self.kind, "paused": self.paused,
                       "fps": round(self.fps_meas, 1), "error": self.error, "quiet": self.hud.gov.quiet,
                       "volume": round(self.cfg.audio.master_gain, 2), "audio_end": self.audio.end,
                       "speaking": self.hud.gov.is_speaking or self.hud.gov.reply_pending, "view": self.view,
                       "chat": a.transcript(30), "chat_backend": self.chat_backend,
                       "asleep": a.asleep, "listening": a.conversation_open(), "rest": not self.hud.gov.whispers,
                       "wpm": int(self.cfg.audio.tts_wpm), "voice": tts.backend(),
                       "mic": "vosk" if self.listener is not None else "", "mic_error": self.listen_error,
                       "breathing": bool(a.companion.script), "support": a.companion.line_display,
                       "step_m": a.step_m}
            if out is not None:
                tel = out.telemetry
                s.update(
                    t=round(out.t, 2),
                    sensor_ok=out.grid is not None,
                    cues=[dict(kind=c.kind.name.lower(), name=CUE_NAMES[c.kind], az=round(c.az_deg, 1), band=c.band,
                               dist=None if not math.isfinite(c.dist_m) else round(c.dist_m, 2),
                               ttc=None if not math.isfinite(c.ttc_s) else round(c.ttc_s, 2),
                               gain=round(c.gain, 2), rate=round(c.pulse_hz, 2), text=c.text) for c in out.cues],
                    tracks=[dict(x=round(float(t.nearest[0]), 2), y=round(float(t.nearest[1]), 2),
                                 vx=round(float(t.vel[0]), 2), vy=round(float(t.vel[1]), 2), tier=int(t.tier),
                                 structure=t.structure, h=round(t.max_h, 2), dist=round(t.dist, 2),
                                 ttc=None if not math.isfinite(t.ttc) else round(t.ttc, 2)) for t in out.tracks],
                    drops=[dict(az=d.az_deg, dist=round(d.dist_m, 2), depth=round(d.depth_m, 2)) for d in out.drops],
                    free=None if out.free is None else dict(best=round(out.free.best_deg, 1), clear=round(out.free.best_clear_m, 2),
                                                           ahead=round(out.free.ahead_clear_m, 2), density=out.free.density_level,
                                                           headings=out.free.headings_deg.tolist(),
                                                           clearance=np.round(out.free.clearance_m, 2).tolist()),
                    grid=None if out.grid is None else dict(
                        dist=np.where(np.isfinite(out.grid.dist), np.round(out.grid.dist, 2), -1).tolist(),
                        conf=np.round(out.grid.conf, 2).tolist()),
                    haptics={k: round(v, 2) for k, v in out.haptics.items()},
                    pitch=round(out.pitch_deg, 1), roll=round(out.roll_deg, 1), floor_h=round(out.floor_h, 2),
                    telemetry=dict(reflex=round(tel.t_reflex_ms, 1), pointcloud=round(tel.t_pointcloud_ms, 1),
                                   geometry=round(tel.t_geometry_ms, 1), governor=round(tel.t_governor_ms, 2),
                                   render=round(tel.t_hrtf_render_ms, 1), capture=round(tel.t_capture_ms, 1),
                                   vlm_trigger=tel.vlm_trigger or ""),
                    vlm_calls=getattr(self.hud.vlm, "calls", 0),
                    cue_log=list(self.cue_log)[-14:],
                    summary=a.scene_summary(),
                    alert=next((n for n in ("stop", "drop", "head", "caution") for c in out.cues
                                if c.kind.name.lower() == n), ""),
                )
            if self.kind == "sim":
                s["sim"] = self.src.pose_json()
                s["scenario"] = self.src.name
            return s
