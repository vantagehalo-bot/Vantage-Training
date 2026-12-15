"""Run one simulated walk with one of the three audio policies and score it."""

from __future__ import annotations

import copy
import math
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np

from ..config import HUDConfig
from ..datatypes import CueKind, Frame
from ..runtime.hud import SpatialHUD
from ..vlm_gate.worker import InlineVLM
from .agent import Percept, UserAgent, cues_to_percepts, wrap
from .scenarios import SCENARIOS, Scenario
from .sensor import SyntheticDepthCamera, camera_rotation
from .world import World

CAM_ABOVE_FLOOR = 1.65
BASE_PITCH_DEG = 20.0   # recommended Halo mount: camera tilted ~20 deg down (see README)
MODES = ("ours", "vlm_only", "scalar")
# audible length of one grain per timbre (s), for the acoustic-duty estimate
GRAIN_S = {"marimba": 0.12, "bell": 0.18, "ping": 0.07, "sweep": 0.22, "stop": 0.1, "beacon": 0.25, "lost": 0.45}


def visible_labels(world: World, C: np.ndarray, yaw: float, people: bool = False, max_d: float = 8.0) -> List[dict]:
    """Ground-truth objects in front of the camera (what a perfect VLM could name)."""
    out = []
    def add(px, py, pz, text, kind):
        dx, dy = px - C[0], py - C[1]
        d = math.hypot(dx, dy)
        az = -math.degrees(wrap(math.atan2(dy, dx) - yaw))
        if d <= max_d and abs(az) <= 50:
            out.append(dict(vlm=text, az=az, el=math.degrees(math.atan2(pz - C[2], max(d, 0.1))), dist=d, kind=kind))
    for b in world.boxes:
        if b.vlm:
            px = min(max(C[0], b.lo[0]), b.hi[0]); py = min(max(C[1], b.lo[1]), b.hi[1])
            add(px, py, 0.5 * (b.lo[2] + b.hi[2]), b.vlm, b.kind)
    for f in world.floors:
        if f.vlm:
            px = min(max(C[0], f.x0), f.x1); py = min(max(C[1], f.y0), f.y1)
            add(px, py, f.z, f.vlm, "drop")
    if people:
        P = world.peds
        for j in range(len(P)):
            add(P.pos[j, 0], P.pos[j, 1], 1.0, "person", "person")
    # de-duplicate stair treads etc. (keep the nearest per text)
    best: Dict[str, dict] = {}
    for o in out:
        if o["vlm"] not in best or o["dist"] < best[o["vlm"]]["dist"]:
            best[o["vlm"]] = o
    return sorted(best.values(), key=lambda o: o["dist"])


class Narrator:
    """Baseline A: a VLM describing the scene non-stop (next request as soon as an answer arrives)."""

    TOKENS = 700

    def __init__(self, rng: np.random.Generator):
        self.rng = rng
        self.pending: Optional[dict] = None
        self.speaking_until = -1.0
        self.calls = 0
        self.words = 0
        self.current_text = ""
        self.current: List[Percept] = []

    def step(self, t: float, world: World, C: np.ndarray, yaw: float) -> List[Percept]:
        if self.pending is None:
            labs = visible_labels(world, C, yaw, people=True, max_d=6.0)[:3]
            self.pending = dict(t_req=t, t_ready=t + float(self.rng.uniform(1.5, 3.0)), labs=labs)
            self.calls += 1
        if self.pending["t_ready"] <= t and t >= self.speaking_until:
            labs = self.pending["labs"]
            parts = []
            percepts = []
            for o in labs:
                side = "ahead" if abs(o["az"]) < 15 else ("right" if o["az"] > 0 else "left")
                parts.append(f"{o['vlm']} {side}, {o['dist']:.0f} meters")
                kind = {"drop": "drop", "glass": "speech"}.get(o["kind"], "caution" if o["dist"] < 2.5 and abs(o["az"]) < 30 else "soft")
                percepts.append(Percept(kind=kind, az_deg=o["az"], dist=o["dist"], text=o["vlm"]))
            text = ". ".join(parts) if parts else "Path clear"
            n_words = len(text.split())
            self.words += n_words
            self.speaking_until = t + 0.25 + 0.34 * n_words
            self.current_text = text
            self.current = percepts + [Percept(kind="speech", az_deg=0.0, text=text)]
            self.pending = None
        if t >= self.speaking_until:
            self.current = []
            self.current_text = ""
        return self.current


@dataclass
class EpisodeResult:
    scenario: str
    mode: str
    seed: int
    metrics: Dict[str, Any]
    frames: List[dict] = field(default_factory=list)
    audio: Optional[np.ndarray] = None


def run_episode(name: str, mode: str = "ours", seed: int = 0, cfg: Optional[HUDConfig] = None,
                fps: float = 15.0, duration: Optional[float] = None, record: bool = False,
                render_audio: bool = False, vlm_backend: str = "mock") -> EpisodeResult:
    scn: Scenario = SCENARIOS[name]
    rng = np.random.default_rng(seed)
    world = scn.build(rng)
    cfg = copy.deepcopy(cfg) if cfg is not None else HUDConfig()
    cfg.camera.fps = fps
    cfg.vlm.backend = vlm_backend
    cam = SyntheticDepthCamera(cfg.camera, scn.noise)
    agent = UserAgent(mode, scn.goal, np.random.default_rng(seed + 17))
    hud = SpatialHUD(cfg, vlm=InlineVLM(cfg.vlm, seed), render_audio=render_audio) if mode == "ours" else None
    narrator = Narrator(np.random.default_rng(seed + 5)) if mode == "vlm_only" else None
    dt = 1.0 / fps
    T = duration or scn.duration
    n_steps = int(round(T * fps))
    step_hz = 1.8
    phase = rng.uniform(0, 2 * math.pi)

    busy = overload = speech_overlap = 0
    duty_sum = 0.0
    n_streams_hist: List[int] = []
    onsets = 0
    prev_keys: set = set()
    reflex_ms: List[float] = []
    render_ms: List[float] = []
    frames: List[dict] = []
    audio_blocks: List[np.ndarray] = []
    whispers: List[str] = []
    scalar_on = False
    t_cam = 0.0

    for k in range(n_steps):
        t = k * dt
        world.step_peds(t, dt, agent.pos, agent.vel, rng)
        # head pose: bob, sway, scanning
        sp = agent.speed / 1.1
        hm = scn.head_motion
        bob_z = 0.02 * hm * sp * math.sin(2 * math.pi * step_hz * t + phase)
        pitch = math.radians(BASE_PITCH_DEG + 2.0 * hm * sp * math.sin(2 * math.pi * step_hz * t + phase + 0.5))
        roll = math.radians(1.5 * hm * sp * math.sin(math.pi * step_hz * t + phase))
        head_yaw = math.radians(scn.head_scan_deg) * math.sin(2 * math.pi * 0.12 * t + phase)
        floor_z = world.floor_height(*agent.pos)
        C = np.array([agent.pos[0], agent.pos[1], floor_z + CAM_ABOVE_FLOOR + bob_z])
        yaw_c = agent.yaw + head_yaw
        R = camera_rotation(yaw_c, pitch, roll)

        percepts: List[Percept] = []
        n_streams = 0
        speech_with_tones = False
        depth = None
        lab = None
        out = None
        need_depth = mode in ("ours", "scalar") or record
        if need_depth:
            t0 = time.perf_counter()
            depth, lab = cam.raycast(world, C, R, rng)
            t_cam = (time.perf_counter() - t0) * 1e3
            accel, gyro = cam.imu(t, C, R, rng, noise_scale=hm)
            if any(a <= t < b for a, b in scn.dropouts):
                depth_in = None
            else:
                depth_in = depth
        if mode == "ours":
            rgb = cam.colorize(world, depth, lab) if (depth is not None and (record or cfg.vlm.backend != "mock")) else None
            truth = {"labels": visible_labels(world, C, yaw_c)}
            frame = Frame(t=t, depth=depth_in, accel=accel, gyro=gyro, intrinsics=cam.intrinsics, rgb=rgb, truth=truth)
            to_goal = np.asarray(scn.goal) - agent.pos
            hud.goal_deg = -math.degrees(wrap(math.atan2(to_goal[1], to_goal[0]) - yaw_c))
            if any(abs(t - q) < dt / 2 for q in scn.query_at):
                hud.query()
            out = hud.process(frame, t_capture_ms=t_cam)
            reflex_ms.append(out.telemetry.t_reflex_ms)
            render_ms.append(out.telemetry.t_hrtf_render_ms)
            if out.audio is not None:
                audio_blocks.append(out.audio)
            percepts = cues_to_percepts(out.cues)
            n_streams = len(out.cues)
            has_speech = any(c.kind == CueKind.SPEECH for c in out.cues)
            speech_with_tones = has_speech and n_streams > 1
            whispers += [f"{t:.1f}s {w.label} ({w.reason})" for w in out.whispers]
            keys = {c.key for c in out.cues}
            duty = 1.0
            for c in out.cues:
                d_i = 1.0 if c.kind == CueKind.SPEECH else min(1.0, c.pulse_hz * GRAIN_S.get(c.timbre, 0.15))
                duty *= (1.0 - d_i)
            duty_sum += 1.0 - duty
        elif mode == "scalar":
            # Baseline B gets every advantage except direction: perfect levelling (true pose),
            # floor removed, nearest obstacle point within +/-20 deg, one beep rate.
            near = math.inf
            if depth_in is not None:
                from ..geometry.pointcloud import depth_to_cloud
                from ..geometry.stabilize import level_rotation
                up_cam = R.T @ np.array([0.0, 0.0, 1.0])
                cl = depth_to_cloud(depth_in, cam.intrinsics, level_rotation(up_cam), max_range=6.0)
                P = cl.pts
                Hh = P[:, 2] + (C[2] - floor_z)
                az = np.degrees(np.arctan2(P[:, 0], P[:, 1]))
                m = (Hh > 0.15) & (Hh < 1.9) & (np.abs(az) < 20)
                if m.sum() > 8:
                    near = float(np.percentile(np.hypot(P[m, 0], P[m, 1]), 3))
            scalar_on = near < 3.0
            if scalar_on:
                rate = float(np.interp(near, [0.5, 3.0], [8.0, 1.0]))
                duty_sum += min(1.0, rate * 0.08)
                percepts = [Percept(kind="scalar", az_deg=0.0, dist=near)]
                n_streams = 1
            keys = {"beep"} if scalar_on else set()
        else:
            percepts = narrator.step(t, world, C, yaw_c)
            n_streams = 1 if narrator.current_text else 0
            duty_sum += n_streams
            keys = {f"narr{narrator.calls}"} if narrator.current_text else set()

        onsets += len(keys - prev_keys)
        prev_keys = keys
        busy += n_streams > 0
        overload += n_streams > 2
        speech_overlap += speech_with_tones
        n_streams_hist.append(n_streams)

        # agent hears + acts
        if mode == "scalar":
            agent.hist.append((t + 0.35, percepts))
            sd, hd = _scalar_policy(agent, t)
        else:
            agent.hear(t, percepts, n_streams, speech_with_tones)
            sd, hd = agent.decide(t)
        agent.move(t, dt, world, sd, hd)

        if record:
            frames.append(_snapshot(t, world, agent, C, yaw_c, depth, out, narrator, percepts, scn, mode, cam))

    ev = agent.events
    start = np.zeros(2)
    total = float(np.hypot(*(np.asarray(scn.goal) - start)))
    progress = float(np.clip(1 - np.hypot(*(agent.goal - agent.pos)) / total, 0, 1))
    minutes = T / 60.0
    m: Dict[str, Any] = dict(
        collisions=len(ev.collisions),
        # collisions while the user was walking (> 0.3 m/s): the ones the HUD is responsible for
        collisions_moving=sum(1 for c in ev.collisions if c[2] > 0.3), collision_list=[f"{c[1]}@t{c[0]:.1f}/user{c[2]}m/s/rel{c[3]}/bearing{c[4]}" for c in ev.collisions], fell=bool(ev.fell),
        near_misses=ev.near_misses, contacts=ev.contacts, reached=not math.isnan(agent.reached_t),
        t_goal=agent.reached_t, progress=progress,
        busy_frac=busy / n_steps, acoustic_duty=duty_sum / n_steps, overload_frac=overload / n_steps, speech_overlap_frac=speech_overlap / n_steps,
        max_streams=int(max(n_streams_hist) if n_streams_hist else 0),
        onsets_per_min=onsets / minutes,
    )
    if scn.stop_before:
        m["stopped_before_edge"] = (not ev.fell)
        m["edge_margin_m"] = float(scn.stop_before - agent.pos[1])
    if mode == "ours":
        m.update(vlm_calls=hud.vlm.calls, vlm_calls_per_min=hud.vlm.calls / minutes,
                 tokens_per_min=hud.vlm.tokens / minutes, whispers=whispers,
                 words_per_min=sum(len(s.split()) for _, s in hud.gov.speech_log) / minutes,
                 reflex_ms_p50=float(np.percentile(reflex_ms, 50)), reflex_ms_p95=float(np.percentile(reflex_ms, 95)),
                 reflex_ms_max=float(np.max(reflex_ms)),
                 render_ms_p95=float(np.percentile(render_ms, 95)) if render_audio else float("nan"))
    elif mode == "vlm_only":
        m.update(vlm_calls=narrator.calls, vlm_calls_per_min=narrator.calls / minutes,
                 tokens_per_min=narrator.calls * Narrator.TOKENS / minutes, words_per_min=narrator.words / minutes)
    else:
        m.update(vlm_calls=0, vlm_calls_per_min=0.0, tokens_per_min=0.0, words_per_min=0.0)
    audio = np.concatenate(audio_blocks) if audio_blocks else None
    return EpisodeResult(name, mode, seed, m, frames, audio)


def _scalar_policy(agent: UserAgent, t: float):
    """Baseline B listener: beep rate says 'how close', never 'where'."""
    ps = agent._current(t)
    to_goal = agent.goal - agent.pos
    if np.hypot(*to_goal) < 0.6:
        if math.isnan(agent.reached_t):
            agent.reached_t = t
        return 0.0, agent.yaw
    goal_yaw = math.atan2(to_goal[1], to_goal[0])
    near = min((p.dist for p in ps), default=math.inf)
    if t < agent.turn_until:
        return 0.4, wrap(agent.yaw + agent.turn_dir * 0.6)
    if near < 0.8:
        agent.turn_dir = float(agent.rng.choice([-1.0, 1.0]))
        agent.turn_until = t + 1.2
        return 0.0, agent.yaw
    if near < 1.6:
        return 0.5, goal_yaw
    return agent.v_pref, goal_yaw


def _snapshot(t, world, agent, C, yaw_c, depth, out, narrator, percepts, scn, mode, cam) -> dict:
    snap = dict(t=t, mode=mode, user=agent.pos.copy(), yaw=agent.yaw, cam_yaw=yaw_c, speed=agent.speed,
                peds=world.peds.pos.copy(), ped_r=world.peds.radius.copy(), depth=None if depth is None else depth.copy(),
                collisions=len(agent.events.collisions), fell=agent.events.fell, percepts=list(percepts),
                narration=narrator.current_text if narrator else "")
    if out is not None:
        snap.update(cues=[copy.copy(c) for c in out.cues], haptics=dict(out.haptics),
                    tracks=[(tr.nearest.copy(), tr.vel.copy(), int(tr.tier), tr.id, tr.structure) for tr in out.tracks],
                    grid=None if out.grid is None else (out.grid.dist.copy(), out.grid.conf.copy(), out.grid.ttc.copy()),
                    free=None if out.free is None else (out.free.headings_deg.copy(), out.free.clearance_m.copy(),
                                                       out.free.best_deg, out.free.density_level),
                    drops=[(d.az_deg, d.dist_m) for d in out.drops],
                    whispers=[w.label for w in out.whispers], tel=out.telemetry,
                    pitch=out.pitch_deg, roll=out.roll_deg)
    return snap
