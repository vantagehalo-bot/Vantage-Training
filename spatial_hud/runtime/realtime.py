"""Real-time two-process runner.

Process 1 (this one): capture -> reflex HUD -> audio out (+ vibration motors), paced by the camera.
Process 2 (spawned): VLM whisper worker, fed through a non-blocking queue + shared-memory RGB.

Works with the live Gemini 335L (``source="orbbec"``), an Orbbec ``.bag`` recording
(``source="bag:/path/file.bag"``) or the simulator (``source="sim:<scenario>"``).
"""

from __future__ import annotations

import math
import time
from typing import Optional

import numpy as np

from ..audio_hrtf.renderer import AudioSink
from ..config import HUDConfig
from ..datatypes import Frame
from ..vlm_gate.worker import ProcessVLM
from .hud import SpatialHUD
from .telemetry import TelemetryLog

MOTOR_PINS = {"left": 17, "right": 27, "ahead": 22, "drop": 23}   # same as vantage_motors_test.py


class Haptics:
    """Four PWM vibration motors via gpiozero; silently does nothing off the Pi."""

    def __init__(self, enable: bool = True, pwm_hz: int = 200, min_duty: float = 0.35):
        self.devs = {}
        self.min_duty = min_duty
        if not enable:
            return
        try:
            from gpiozero import PWMOutputDevice
            self.devs = {k: PWMOutputDevice(p, frequency=pwm_hz) for k, p in MOTOR_PINS.items()}
        except Exception:
            self.devs = {}

    def set(self, levels: dict, t: float) -> None:
        for k, dev in self.devs.items():
            v = levels.get(k, 0.0)
            if k == "drop" and v > 0:   # drop motor pulses at 4 Hz so it is not confused with STOP
                v = v if int(t * 8) % 2 == 0 else 0.0
            dev.value = 0.0 if v <= 0 else self.min_duty + (1 - self.min_duty) * v

    def close(self) -> None:
        for d in self.devs.values():
            d.value = 0.0
            d.close()


class SimSource:
    """Serves simulator frames in real time; an autonomous 'user' walks the scenario using the HUD cues."""

    def __init__(self, scenario: str, cfg: HUDConfig, seed: int = 0):
        from ..sim.agent import UserAgent
        from ..sim.scenarios import SCENARIOS
        from ..sim.sensor import SyntheticDepthCamera
        self.scn = SCENARIOS[scenario]
        self.rng = np.random.default_rng(seed)
        self.world = self.scn.build(self.rng)
        self.cam = SyntheticDepthCamera(cfg.camera, self.scn.noise)
        self.agent = UserAgent("ours", self.scn.goal, np.random.default_rng(seed + 17))
        self.t = 0.0
        self.dt = 1.0 / cfg.camera.fps

    def read(self) -> Frame:
        from ..sim.episode import BASE_PITCH_DEG, CAM_ABOVE_FLOOR, visible_labels
        from ..sim.sensor import camera_rotation
        t = self.t
        self.world.step_peds(t, self.dt, self.agent.pos, self.agent.vel, self.rng)
        sp = self.agent.speed / 1.1
        bob = 0.02 * sp * math.sin(2 * math.pi * 1.8 * t)
        C = np.array([*self.agent.pos, self.world.floor_height(*self.agent.pos) + CAM_ABOVE_FLOOR + bob])
        R = camera_rotation(self.agent.yaw, math.radians(BASE_PITCH_DEG + 2 * sp * math.sin(2 * math.pi * 1.8 * t + 0.5)), 0.0)
        depth, lab = self.cam.raycast(self.world, C, R, self.rng)
        accel, gyro = self.cam.imu(t, C, R, self.rng)
        rgb = self.cam.colorize(self.world, depth, lab)
        self._C, self._yaw = C, self.agent.yaw
        return Frame(t=t, depth=depth, accel=accel, gyro=gyro, intrinsics=self.cam.intrinsics, rgb=rgb,
                     truth={"labels": visible_labels(self.world, C, self.agent.yaw)})

    def goal_deg(self) -> float:
        from ..sim.agent import wrap
        g = np.asarray(self.scn.goal) - self.agent.pos
        return -math.degrees(wrap(math.atan2(g[1], g[0]) - self.agent.yaw))

    def feedback(self, out) -> None:
        from ..sim.agent import cues_to_percepts
        self.agent.hear(self.t, cues_to_percepts(out.cues), len(out.cues), False)
        sd, hd = self.agent.decide(self.t)
        self.agent.move(self.t, self.dt, self.world, sd, hd)
        self.t += self.dt

    def close(self) -> None:
        pass


def run_realtime(source: str = "sim:counterflow", duration: float = 20.0, cfg: Optional[HUDConfig] = None,
                 vlm_backend: str = "mock", live_audio: bool = False, wav_path: str = "", motors: bool = True,
                 pace: bool = True, telemetry_csv: str = "", verbose: bool = True) -> dict:
    cfg = cfg or HUDConfig()
    cfg.vlm.backend = vlm_backend
    if source.startswith("sim:"):
        src = SimSource(source[4:], cfg)
    else:
        from ..capture.orbbec import OrbbecSource
        src = OrbbecSource(playback=source[4:] if source.startswith("bag:") else "")
    vlm: Optional[ProcessVLM] = None   # started on the first frame, once the colour size is known
    hud = SpatialHUD(cfg, vlm=None)
    sink = AudioSink(cfg.audio.sample_rate, live=live_audio)
    hap = Haptics(enable=motors)
    log = TelemetryLog()
    t_start = time.monotonic()
    n = 0
    try:
        while time.monotonic() - t_start < duration:
            t0 = time.perf_counter()
            frame = src.read()
            if frame is None:      # camera timeout: feed the HUD an empty frame so it says "sensor lost"
                continue
            t_cap = (time.perf_counter() - t0) * 1e3
            if vlm is None and vlm_backend != "none":
                vlm = ProcessVLM(cfg.vlm, None if frame.rgb is None else frame.rgb.shape)
                hud.vlm = vlm
            if vlm is not None and frame.rgb is not None:
                vlm.publish_rgb(frame.rgb, frame.t)
            if hasattr(src, "goal_deg"):
                hud.goal_deg = src.goal_deg()
            out = hud.process(frame, t_capture_ms=t_cap)
            log.add(out.telemetry)
            if out.audio is not None:
                sink.write(out.audio)
            hap.set(out.haptics, frame.t)
            if hasattr(src, "feedback"):
                src.feedback(out)
            n += 1
            if verbose and n % 15 == 0:
                cues = ", ".join(f"{c.kind.name.lower()}@{c.az_deg:+.0f}" + (f" '{c.text}'" if c.text else "") for c in out.cues)
                print(f"t={frame.t:5.1f}s reflex={out.telemetry.t_reflex_ms:5.1f}ms cues: {cues or '(silence)'}")
            if pace:
                spare = 1.0 / cfg.camera.fps - (time.perf_counter() - t0)
                if spare > 0:
                    time.sleep(spare)
    finally:
        if vlm is not None:
            vlm.close()
        hap.close()
        sink.close()
        src.close()
    if wav_path:
        sink.save_wav(wav_path)
    if telemetry_csv:
        log.to_csv(telemetry_csv)
    s = log.summary()
    if vlm is not None:
        s.update(vlm_calls=vlm.calls, vlm_errors=vlm.errors, vlm_dropped=vlm.dropped)
    return s
