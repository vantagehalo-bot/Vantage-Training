"""Synthetic Gemini 335L: ray-cast depth, label image, cheap RGB, and a 6-DoF IMU.

Noise model (stereo): sigma_z = z^2 * sigma_d / (f * b), with f and b of the real camera,
plus invalid pixels below min-Z / beyond max-Z, random dropouts, and glass that either
returns nothing or shows what is behind it (stereo matchers see through clean glass).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np

from ..config import CameraConfig
from ..datatypes import Frame
from ..geometry.pointcloud import camera_rays
from .world import World

G = 9.80665

LABEL_FLOOR, LABEL_LOWFLOOR, LABEL_BOX0, LABEL_PED0 = 1, 2, 10, 1000


def camera_rotation(yaw: float, pitch_down: float, roll: float) -> np.ndarray:
    """R_world_from_cam (columns = camera x right, y down, z forward in world coords).

    yaw: heading angle CCW from +x (rad); pitch_down: + looks down; roll: + = right ear down.
    """
    cy, sy = math.cos(yaw), math.sin(yaw)
    x = np.array([sy, -cy, 0.0])
    y = np.array([0.0, 0.0, -1.0])
    z = np.array([cy, sy, 0.0])
    cp, sp = math.cos(pitch_down), math.sin(pitch_down)
    z1 = cp * z + sp * y
    y1 = cp * y - sp * z
    cr, sr = math.cos(roll), math.sin(roll)
    x2 = cr * x + sr * y1
    y2 = cr * y1 - sr * x
    return np.stack([x2, y2, z1], axis=1)


@dataclass
class NoiseSpec:
    scale: float = 1.0          # multiplies the stereo noise
    dropout: float = 0.01       # random invalid pixel fraction
    glass_invalid: float = 0.5  # fraction of glass pixels returning 0 (rest see through)


class SyntheticDepthCamera:
    def __init__(self, cam: CameraConfig, noise: Optional[NoiseSpec] = None):
        self.cam = cam
        self.noise = noise or NoiseSpec()
        self.rays_cam = camera_rays((cam.height, cam.width), (cam.fx, cam.fy, cam.cx, cam.cy)).reshape(-1, 3)
        self.prev_R: Optional[np.ndarray] = None
        self.prev_t: Optional[float] = None
        self.prev_vel = np.zeros(3)
        self.prev_pos: Optional[np.ndarray] = None
        self.gyro_bias = None

    @property
    def intrinsics(self):
        c = self.cam
        return (c.fx, c.fy, c.cx, c.cy)

    # ------------------------------------------------------------------ ray casting
    def raycast(self, world: World, C: np.ndarray, R: np.ndarray, rng: np.random.Generator
                ) -> Tuple[np.ndarray, np.ndarray]:
        D = self.rays_cam @ R.T            # world direction per pixel with camera-z component 1
        N = D.shape[0]
        t_best = np.full(N, np.inf)
        lab = np.zeros(N, dtype=np.int32)
        with np.errstate(divide="ignore", invalid="ignore"):
            # floor: base plane z=0 except where a patch overrides it
            down = D[:, 2] < -1e-6
            t0 = np.where(down, (0.0 - C[2]) / D[:, 2], np.inf)
            hx, hy = C[0] + t0 * D[:, 0], C[1] + t0 * D[:, 1]
            covered = np.zeros(N, bool)
            for f in world.floors:
                covered |= (hx >= f.x0) & (hx <= f.x1) & (hy >= f.y0) & (hy <= f.y1)
            tb = np.where(covered, np.inf, t0)
            better = tb < t_best
            t_best[better] = tb[better]; lab[better] = LABEL_FLOOR
            for f in world.floors:
                tp = np.where(down, (f.z - C[2]) / D[:, 2], np.inf)
                px, py = C[0] + tp * D[:, 0], C[1] + tp * D[:, 1]
                inside = (px >= f.x0) & (px <= f.x1) & (py >= f.y0) & (py <= f.y1) & (tp > 0)
                # only counts if this patch is the floor at that xy (later patches override earlier)
                better = inside & (tp < t_best)
                t_best[better] = tp[better]
                lab[better] = LABEL_LOWFLOOR if f.z < -0.05 else LABEL_FLOOR

            # boxes (slab test)
            t_glass = np.full(N, np.inf)
            for i, b in enumerate(world.boxes):
                lo, hi = np.asarray(b.lo), np.asarray(b.hi)
                # cull boxes far away
                t1 = (lo[None, :] - C[None, :]) / D
                t2 = (hi[None, :] - C[None, :]) / D
                tmin = np.nanmax(np.minimum(t1, t2), axis=1)
                tmax = np.nanmin(np.maximum(t1, t2), axis=1)
                hit = (tmax >= np.maximum(tmin, 0)) & (tmin > 0)
                th = np.where(hit, tmin, np.inf)
                if b.kind == "glass":
                    t_glass = np.minimum(t_glass, th)
                    continue
                better = th < t_best
                t_best[better] = th[better]; lab[better] = LABEL_BOX0 + i

            # pedestrians: vertical cylinders with a flat top
            P = world.peds
            if len(P):
                rel = P.pos - C[None, :2]
                dist = np.hypot(rel[:, 0], rel[:, 1])
                fwd = np.array([R[0, 2], R[1, 2]])
                vis = (dist < self.cam.max_z + 1.0) & ((rel @ fwd) > -1.0)
                for j in np.flatnonzero(vis):
                    px, py = P.pos[j]
                    r, h = P.radius[j], P.height[j]
                    ox, oy = C[0] - px, C[1] - py
                    a = D[:, 0] ** 2 + D[:, 1] ** 2
                    bq = 2 * (ox * D[:, 0] + oy * D[:, 1])
                    cq = ox * ox + oy * oy - r * r
                    disc = bq * bq - 4 * a * cq
                    ok = disc >= 0
                    tc = np.where(ok, (-bq - np.sqrt(np.where(ok, disc, 0))) / (2 * a), np.inf)
                    z = C[2] + tc * D[:, 2]
                    tc = np.where((tc > 0) & (z >= 0) & (z <= h), tc, np.inf)
                    if C[2] > h:
                        tt = (h - C[2]) / D[:, 2]
                        qx, qy = C[0] + tt * D[:, 0] - px, C[1] + tt * D[:, 1] - py
                        tt = np.where((tt > 0) & (qx * qx + qy * qy <= r * r), tt, np.inf)
                        tc = np.minimum(tc, tt)
                    better = tc < t_best
                    t_best[better] = tc[better]; lab[better] = LABEL_PED0 + j

        z = t_best.copy()   # rays have camera-z = 1, so t is the Orbbec z-depth
        c = self.cam
        finite = np.isfinite(z)
        sigma = z[finite] ** 2 * c.disparity_noise_px / (c.full_res_fx * c.baseline_m) * self.noise.scale
        z[finite] += rng.normal(0, 1, finite.sum()) * sigma
        invalid = ~finite | (z < c.min_z) | (z > c.max_z)
        invalid |= rng.random(N) < self.noise.dropout
        # glass in front of the hit: some pixels drop out, the rest see through
        through_glass = t_glass < t_best
        invalid |= through_glass & (rng.random(N) < self.noise.glass_invalid)
        lab = np.where(through_glass & (lab == 0), -1, lab)
        z[invalid] = 0.0
        shape = (c.height, c.width)
        return z.reshape(shape).astype(np.float32), lab.reshape(shape)

    # ------------------------------------------------------------------ RGB
    @staticmethod
    def colorize(world: World, depth: np.ndarray, lab: np.ndarray) -> np.ndarray:
        h, w = lab.shape
        img = np.zeros((h, w, 3), np.float32)
        img[:] = (40, 44, 52)
        img[lab == LABEL_FLOOR] = (120, 110, 95)
        img[lab == LABEL_LOWFLOOR] = (70, 60, 50)
        for i, b in enumerate(world.boxes):
            img[lab == LABEL_BOX0 + i] = b.color
        ped = lab >= LABEL_PED0
        img[ped] = (200, 90, 70)
        shade = np.clip(1.15 - depth / 12.0, 0.4, 1.0)
        img *= shade[..., None]
        return img.astype(np.uint8)

    # ------------------------------------------------------------------ IMU
    def imu(self, t: float, C: np.ndarray, R: np.ndarray, rng: np.random.Generator, noise_scale: float = 1.0
            ) -> Tuple[np.ndarray, np.ndarray]:
        if self.gyro_bias is None:
            self.gyro_bias = rng.normal(0, 0.003, 3)
        if self.prev_R is None:
            gyro = np.zeros(3)
            lin = np.zeros(3)
        else:
            dt = max(1e-3, t - self.prev_t)
            M = self.prev_R.T @ R
            S = (M - M.T) / (2 * dt)
            gyro = np.array([S[2, 1], S[0, 2], S[1, 0]])
            vel = (C - self.prev_pos) / dt
            lin = (vel - self.prev_vel) / dt
            lin = np.clip(lin, -6, 6)
            self.prev_vel = vel
        self.prev_R, self.prev_t, self.prev_pos = R.copy(), t, C.copy()
        f_world = np.array([0.0, 0.0, G]) + lin
        accel = R.T @ f_world + rng.normal(0, 0.05 * noise_scale, 3)
        gyro = gyro + self.gyro_bias + rng.normal(0, 0.01 * noise_scale, 3)
        return accel, gyro
