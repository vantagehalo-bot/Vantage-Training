"""Procedural 3-D world for the synthetic Gemini 335L: floor (with drops), boxes, glass, pedestrians.

World frame: x east, y north, z up (metres). Pedestrians follow the Helbing-Molnar social
force model, and they react to the (blind) user less than to each other: sighted people do
move aside, but a quiet bone-conduction user gives them no audible warning.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import numpy as np


@dataclass
class Box:
    lo: Tuple[float, float, float]
    hi: Tuple[float, float, float]
    kind: str = "wall"        # wall | obstacle | glass | overhang
    vlm: str = ""             # what a VLM would say about it ("" = nothing depth can't tell)
    color: Tuple[int, int, int] = (150, 150, 160)


@dataclass
class FloorPatch:
    """Axis-aligned floor region at height z (negative = lower than the walking surface)."""

    x0: float
    y0: float
    x1: float
    y1: float
    z: float
    vlm: str = ""


@dataclass
class Peds:
    pos: np.ndarray                 # (N, 2)
    vel: np.ndarray                 # (N, 2)
    goal: np.ndarray                # (N, 2)
    v0: np.ndarray                  # (N,) preferred speed (0 = standing)
    radius: np.ndarray              # (N,)
    height: np.ndarray              # (N,)
    spawn: np.ndarray               # (N, 4) x0, y0, x1, y1 respawn rectangle
    goal_rect: np.ndarray           # (N, 4) goal rectangle
    roam: np.ndarray                # (N,) bool: pick a new goal instead of respawning

    @staticmethod
    def empty() -> "Peds":
        z2 = np.zeros((0, 2)); z1 = np.zeros(0); z4 = np.zeros((0, 4))
        return Peds(z2, z2.copy(), z2.copy(), z1, z1.copy(), z1.copy(), z4, z4.copy(), np.zeros(0, bool))

    def __len__(self) -> int:
        return self.pos.shape[0]


@dataclass
class World:
    boxes: List[Box] = field(default_factory=list)
    floors: List[FloorPatch] = field(default_factory=list)
    peds: Peds = field(default_factory=Peds.empty)
    user_awareness: float = 0.8     # how strongly pedestrians avoid the user (0..1)
    scripted: list = field(default_factory=list)   # (t_start, idx, vel) scripted pedestrian moves

    # ------------------------------------------------------------------ helpers
    def box_arrays(self, kinds=None):
        bs = [b for b in self.boxes if kinds is None or b.kind in kinds]
        if not bs:
            return np.zeros((0, 3)), np.zeros((0, 3)), []
        return np.array([b.lo for b in bs], float), np.array([b.hi for b in bs], float), bs

    def floor_height(self, x: float, y: float) -> float:
        z = 0.0
        for f in self.floors:
            if f.x0 <= x <= f.x1 and f.y0 <= y <= f.y1:
                z = f.z
        return z

    # ------------------------------------------------------------------ pedestrians
    def step_peds(self, t: float, dt: float, user_pos: np.ndarray, user_vel: np.ndarray,
                  rng: np.random.Generator) -> None:
        P = self.peds
        n = len(P)
        if n == 0:
            return
        for (ts, idx, vel) in self.scripted:
            if t >= ts and P.v0[idx] == 0.0 and np.allclose(P.vel[idx], 0):
                P.v0[idx] = float(np.hypot(*vel))
                P.goal[idx] = P.pos[idx] + np.asarray(vel) * 20.0
        tau, A, B, lam = 0.5, 2.1, 0.3, 0.35
        to_goal = P.goal - P.pos
        dist_goal = np.linalg.norm(to_goal, axis=1, keepdims=True) + 1e-9
        e = to_goal / dist_goal
        F = (P.v0[:, None] * e - P.vel) / tau
        # pedestrian-pedestrian repulsion (+ the user as a weaker source)
        others = np.vstack([P.pos, user_pos[None, :]])
        orad = np.concatenate([P.radius, [0.25]])
        ostr = np.concatenate([np.full(n, A), [A * self.user_awareness]])
        d = P.pos[:, None, :] - others[None, :, :]                  # (n, n+1, 2)
        dn = np.linalg.norm(d, axis=2) + 1e-9
        nij = d / dn[..., None]
        rij = P.radius[:, None] + orad[None, :]
        cosphi = -np.einsum("ijk,ik->ij", nij, e)
        aniso = lam + (1 - lam) * (1 + cosphi) / 2
        Bj = np.concatenate([np.full(n, B), [0.5]])     # people give a cane user a wider berth
        mag = ostr[None, :] * np.exp((rij - dn) / Bj[None, :]) * aniso
        mag[np.arange(n), np.arange(n)] = 0.0
        F += (mag[..., None] * nij).sum(axis=1)
        # walls / obstacles (2-D footprint of boxes that reach body height)
        lo, hi, _ = self.box_arrays(("wall", "obstacle", "glass"))
        if lo.shape[0]:
            cx = np.clip(P.pos[:, None, 0], lo[None, :, 0], hi[None, :, 0])
            cy = np.clip(P.pos[:, None, 1], lo[None, :, 1], hi[None, :, 1])
            dx = P.pos[:, None, 0] - cx
            dy = P.pos[:, None, 1] - cy
            dw = np.hypot(dx, dy) + 1e-9
            mw = 10.0 * np.exp((P.radius[:, None] - dw) / 0.2)
            F[:, 0] += (mw * dx / dw).sum(axis=1)
            F[:, 1] += (mw * dy / dw).sum(axis=1)
        F += rng.normal(0, 0.15, F.shape)
        P.vel += F * dt
        sp = np.linalg.norm(P.vel, axis=1, keepdims=True)
        vmax = np.maximum(1.3 * P.v0[:, None], 0.05)
        P.vel = np.where(sp > vmax, P.vel * vmax / (sp + 1e-9), P.vel)
        P.vel[P.v0 == 0] *= 0.5
        P.pos += P.vel * dt
        # arrivals: respawn (streams) or pick a new goal (roaming)
        arrived = np.linalg.norm(P.goal - P.pos, axis=1) < 0.6
        for i in np.flatnonzero(arrived & (P.v0 > 0)):
            gr = P.goal_rect[i]
            if P.roam[i]:
                P.goal[i] = [rng.uniform(gr[0], gr[2]), rng.uniform(gr[1], gr[3])]
            else:
                sr = P.spawn[i]
                P.pos[i] = [rng.uniform(sr[0], sr[2]), rng.uniform(sr[1], sr[3])]
                P.goal[i] = [rng.uniform(gr[0], gr[2]), rng.uniform(gr[1], gr[3])]
                P.vel[i] = 0.0


def add_peds(world: World, rng: np.random.Generator, n: int, spawn, goal, v_mean=1.25, v_sd=0.2,
             roam=False, standing=False, start_rect=None) -> None:
    """Append ``n`` pedestrians. ``start_rect`` (default: spawn) is where they are at t=0."""
    start_rect = start_rect or spawn
    pos = np.c_[rng.uniform(start_rect[0], start_rect[2], n), rng.uniform(start_rect[1], start_rect[3], n)]
    g = np.c_[rng.uniform(goal[0], goal[2], n), rng.uniform(goal[1], goal[3], n)]
    v0 = np.zeros(n) if standing else np.clip(rng.normal(v_mean, v_sd, n), 0.5, 2.0)
    P = world.peds
    world.peds = Peds(
        pos=np.vstack([P.pos, pos]), vel=np.vstack([P.vel, np.zeros((n, 2))]), goal=np.vstack([P.goal, g]),
        v0=np.concatenate([P.v0, v0]), radius=np.concatenate([P.radius, rng.uniform(0.2, 0.27, n)]),
        height=np.concatenate([P.height, rng.uniform(1.55, 1.9, n)]),
        spawn=np.vstack([P.spawn, np.tile(spawn, (n, 1))]), goal_rect=np.vstack([P.goal_rect, np.tile(goal, (n, 1))]),
        roam=np.concatenate([P.roam, np.full(n, roam)]),
    )
