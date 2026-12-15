"""Simulated blind pedestrian who only knows what the audio tells them.

The agent knows the goal direction (as from a navigation app) but nothing about obstacles
except the cues. A small listener model makes overload costly, using the research numbers:
listeners keep up with about 2 concurrent sound streams. Each stream beyond that adds reaction
delay and a chance of missing a cue entirely. Speech playing over tones masks them as well.

Three policies are supported:
  ours     - the governed spatial HUD (tiered TTC cues, beacon, drop sweep, whispers)
  vlm_only - Baseline A: continuous VLM narration (stale, slow, but describes everything)
  scalar   - Baseline B: one beep whose rate follows the nearest depth in the centre (no direction)
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional, Set, Tuple

import numpy as np

from ..datatypes import Cue, CueKind
from .world import World

USER_R = 0.25
USER_HEIGHT = 1.75


def wrap(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi


@dataclass
class Percept:
    kind: str
    az_deg: float
    dist: float = math.inf
    ttc: float = math.inf
    text: str = ""
    urgency: float = 0.0


@dataclass
class Events:
    collisions: List[Tuple[float, str]] = field(default_factory=list)
    contacts: int = 0               # slow touches (cane/hand probing speed), not counted as collisions
    near_misses: int = 0
    fell: bool = False
    fall_t: float = math.nan
    min_clearance: float = math.inf


class UserAgent:
    def __init__(self, mode: str, goal, rng: np.random.Generator, v_pref: float = 1.1):
        self.mode = mode
        self.pos = np.zeros(2)
        self.yaw = math.pi / 2
        self.speed = 0.0
        self.vel = np.zeros(2)
        self.v_pref = v_pref
        self.goal = np.asarray(goal, float)
        self.rng = rng
        self.events = Events()
        self.hist: Deque[Tuple[float, List[Percept]]] = deque()
        self.missed: Set[str] = set()
        self.prev_keys: Set[str] = set()
        self.memory: Dict[str, Tuple[float, Percept]] = {}   # sticky knowledge (e.g. "glass ahead")
        self.stop_until = -1.0
        self.turn_dir = 0.0
        self.turn_until = -1.0
        self.last_hit: Dict[str, float] = {}
        self.near_flag: Dict[int, bool] = {}
        self.reached_t = math.nan
        self.drop_stop = False

    # ------------------------------------------------------------------ hearing
    def hear(self, t: float, percepts: List[Percept], n_streams: int, speech_with_tones: bool) -> None:
        """Feed what is audible now; the agent acts on it after a load-dependent delay."""
        over = max(0, n_streams - 2)
        delay = 0.35 + 0.25 * over + (0.3 if speech_with_tones else 0.0)
        p_miss = min(0.6, 0.15 * over + (0.2 if speech_with_tones else 0.0))
        key_list = [f"speech:{p.text}" if p.kind == "speech" else f"{p.kind}:{round(p.az_deg / 20)}" for p in percepts]
        keys = set(key_list)
        kept = []
        for p, key in zip(percepts, key_list):
            if key not in self.prev_keys and key not in self.missed and p_miss > 0 and self.rng.random() < p_miss:
                self.missed.add(key)
            if key in self.missed:
                continue
            kept.append(p)
        self.missed &= keys
        self.prev_keys = keys
        self.hist.append((t + delay, kept))

    def _current(self, t: float) -> List[Percept]:
        cur: List[Percept] = []
        while self.hist and self.hist[0][0] <= t:
            _, cur_list = self.hist.popleft()
            self._last = cur_list
        return getattr(self, "_last", [])

    # ------------------------------------------------------------------ deciding
    def decide(self, t: float) -> Tuple[float, float]:
        """Returns (desired speed, desired heading in world radians)."""
        to_goal = self.goal - self.pos
        goal_yaw = math.atan2(to_goal[1], to_goal[0])
        if np.hypot(*to_goal) < 0.6:
            if math.isnan(self.reached_t):
                self.reached_t = t
            return 0.0, self.yaw
        ps = self._current(t)
        for p in ps:
            if p.kind == "speech" or p.kind == "glass":
                self.memory[p.text or p.kind] = (t, p)
        # forget old spoken facts
        self.memory = {k: v for k, v in self.memory.items() if t - v[0] < 20.0}

        speed = self.v_pref
        heading = goal_yaw
        # head yaw ~ body yaw, so cue azimuths are relative to the current heading
        def world_az(az_deg: float) -> float:
            return wrap(self.yaw - math.radians(az_deg))

        if self.drop_stop:
            return 0.0, self.yaw
        if t < self.stop_until:
            return 0.0, self.yaw
        if t < self.turn_until:
            return 0.15, wrap(self.yaw + self.turn_dir * 0.6)   # turn almost on the spot

        by_kind: Dict[str, List[Percept]] = {}
        for p in ps:
            by_kind.setdefault(p.kind, []).append(p)

        if "sensor" in by_kind:
            return 0.0, self.yaw
        drop_veer = 0.0
        for p in by_kind.get("drop", []):
            if p.dist < 1.6 and abs(p.az_deg) < 30:
                self.drop_stop = True          # edge in front: stop and probe with the cane
                return 0.0, self.yaw
            speed = min(speed, 0.5)
            if abs(p.az_deg) < 70:             # edge to the side: keep walking, edge away from it
                drop_veer += (1.0 if p.az_deg >= 0 else -1.0) * 25.0
        if "stop" in by_kind:
            p = by_kind["stop"][0]
            self.stop_until = t + 0.8
            self.turn_dir = 1.0 if p.az_deg > 0 else -1.0      # + az = right -> turn left (CCW)
            self.turn_until = self.stop_until + 0.7
            return 0.0, self.yaw
        for p in by_kind.get("caution", []) + by_kind.get("head", []):
            if ((p.ttc < 1.3 and p.dist < 1.8) or p.dist < 0.9) and abs(p.az_deg) < 25:
                # imminent and in front: stop and let it pass (yield). After yielding a few times in a
                # row people start edging forward slowly anyway (otherwise nobody gets anywhere).
                self.yields = [y for y in getattr(self, "yields", []) if t - y < 10.0]
                if len(self.yields) < 3:
                    self.yields.append(t)
                    self.stop_until = t + 0.6
                    return 0.0, self.yaw
                speed = min(speed, 0.35)
        veer = 0.0
        for kind, slow, ang in (("head", 0.5, 35.0), ("caution", 0.55, 20.0), ("soft", 0.9, 8.0)):
            for p in by_kind.get(kind, []):
                speed = min(speed, slow * self.v_pref if kind != "caution" else max(0.35, slow * self.v_pref))
                if abs(p.az_deg) < 30:
                    veer += (1.0 if p.az_deg >= 0 else -1.0) * ang   # obstacle right -> veer left (CCW)
        if "beacon" in by_kind and abs(wrap(world_az(by_kind["beacon"][0].az_deg) - goal_yaw)) < math.radians(70):
            heading = world_az(by_kind["beacon"][0].az_deg)
            self.commit = (t + 1.5, heading)
        elif getattr(self, "commit", (0, 0))[0] > t:
            heading = self.commit[1]          # keep going through the gap for a moment
        heading = wrap(heading + math.radians(veer + drop_veer))
        for key, (_, p) in self.memory.items():
            txt = (p.text or "").lower()
            if any(w in txt for w in ("glass", "stairs", "curb", "sign", "door")):
                speed = min(speed, 0.3)      # walk on carefully, probing with the cane
            if "crowd" in txt:
                speed = min(speed, 0.8)
        return speed, heading

    # ------------------------------------------------------------------ moving + contacts
    def move(self, t: float, dt: float, world: World, speed_des: float, heading_des: float) -> None:
        if self.events.fell:
            self.vel[:] = 0
            return
        dyaw = wrap(heading_des - self.yaw)
        self.yaw = wrap(self.yaw + float(np.clip(dyaw, -math.radians(90) * dt, math.radians(90) * dt)))
        acc = 1.5 if speed_des > self.speed else 3.0
        self.speed += float(np.clip(speed_des - self.speed, -acc * dt, acc * dt))
        self.vel = self.speed * np.array([math.cos(self.yaw), math.sin(self.yaw)])
        self.pos = self.pos + self.vel * dt
        self._resolve(t, world)
        if world.floor_height(*self.pos) < -0.08:
            self.events.fell = True
            self.events.fall_t = t
            self.speed = 0.0

    def _hit(self, t: float, key: str, v_in: float, other: Optional[np.ndarray] = None) -> None:
        if v_in > 0.3:
            if t - self.last_hit.get(key, -9) > 1.5:
                bearing = float("nan")
                if other is not None:
                    d = other - self.pos
                    bearing = -math.degrees(wrap(math.atan2(d[1], d[0]) - self.yaw))   # + = right
                self.events.collisions.append((t, key, round(self.speed, 2), round(v_in, 2), bearing if math.isnan(bearing) else round(bearing)))
            self.last_hit[key] = t
        else:
            self.events.contacts += 1

    def _resolve(self, t: float, world: World) -> None:
        for i, b in enumerate(world.boxes):
            if b.kind == "overhang" and b.lo[2] > USER_HEIGHT:
                continue
            cx = min(max(self.pos[0], b.lo[0]), b.hi[0])
            cy = min(max(self.pos[1], b.lo[1]), b.hi[1])
            d = np.array([self.pos[0] - cx, self.pos[1] - cy])
            dist = float(np.hypot(*d))
            gap = dist - USER_R
            self.events.min_clearance = min(self.events.min_clearance, gap)
            if gap < 0:
                n = d / dist if dist > 1e-6 else np.array([0.0, -1.0])
                v_in = -float(self.vel @ n)
                self._hit(t, f"{b.kind}{i}", v_in)
                self.pos = self.pos + n * (-gap)
                if v_in > 0:
                    self.vel = self.vel + n * v_in
                    self.speed = float(np.hypot(*self.vel))
        P = world.peds
        for j in range(len(P)):
            d = self.pos - P.pos[j]
            dist = float(np.hypot(*d))
            gap = dist - USER_R - P.radius[j]
            self.events.min_clearance = min(self.events.min_clearance, gap)
            near = gap < 0.15
            if near and not self.near_flag.get(j, False):
                self.events.near_misses += 1
            self.near_flag[j] = near
            if gap < 0:
                n = d / max(dist, 1e-6)
                v_in = -float((self.vel - P.vel[j]) @ n)
                self._hit(t, f"ped{j}", v_in, P.pos[j].copy())
                self.pos = self.pos + n * (-gap)


def cues_to_percepts(cues: List[Cue]) -> List[Percept]:
    names = {CueKind.SENSOR: "sensor", CueKind.DROP: "drop", CueKind.STOP: "stop", CueKind.HEAD: "head",
             CueKind.CAUTION: "caution", CueKind.SOFT: "soft", CueKind.OBSTACLE: "caution",
             CueKind.BEACON: "beacon", CueKind.SPEECH: "speech"}
    return [Percept(kind=names[c.kind], az_deg=c.az_deg, dist=c.dist_m, ttc=c.ttc_s, text=c.text,
                    urgency=c.urgency) for c in cues]
