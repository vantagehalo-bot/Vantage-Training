"""Floor estimation, negative-discontinuity (drop-off) detection and the 5x3 sector grid."""

from __future__ import annotations

from typing import List, Optional

import numpy as np

from ..config import DropConfig, GridConfig
from ..datatypes import DropOff, SectorGrid
from .pointcloud import Cloud


class GroundEstimator:
    """Camera height above the walking surface.

    On a head-worn camera this is nearly constant for a given wearer, so the estimate is
    anchored to a calibrated prior (+/- 15 cm) and only updated when the near floor is clearly
    visible as a sharp histogram peak. This keeps a table face, a person's legs or a staircase
    from dragging the floor reference around (a drifting floor = phantom drop-offs).
    """

    def __init__(self, prior_h: float = 1.65, alpha: float = 0.05, max_dev: float = 0.15):
        self.prior = float(prior_h)
        self.h = float(prior_h)
        self.alpha = alpha
        self.max_dev = max_dev
        self.n_floor = 0

    def update(self, pts: np.ndarray) -> float:
        X, Y, Z = pts[:, 0], pts[:, 1], pts[:, 2]
        sel = (Y > 0.6) & (Y < 2.5) & (np.abs(X) < 1.0) & (np.abs(Z + self.h) < 0.25)
        z = Z[sel]
        self.n_floor = int(z.size)
        if z.size < 150:
            return self.h
        hist, edges = np.histogram(z, bins=np.arange(-self.h - 0.25, -self.h + 0.26, 0.02))
        k = int(np.argmax(hist))
        if hist[k] < 0.2 * z.size:      # no sharp horizontal surface: do not update
            return self.h
        zc = 0.5 * (edges[k] + edges[k + 1])
        near = z[np.abs(z - zc) < 0.04]
        h_meas = -float(np.median(near))
        self.h += self.alpha * float(np.clip(h_meas - self.h, -0.05, 0.05))
        self.h = float(np.clip(self.h, self.prior - self.max_dev, self.prior + self.max_dev))
        return self.h


def heights(pts: np.ndarray, floor_h: float) -> np.ndarray:
    return pts[:, 2] + floor_h


def detect_drops(
    pts: np.ndarray, H: np.ndarray, floor_h: float, cfg: DropConfig, grid: GridConfig,
    headings_deg=(-36.0, -18.0, 0.0, 18.0, 36.0),
) -> List[DropOff]:
    """Find surfaces lower than the floor ahead (stairs down, curbs, platform edges).

    A ray that lands on a surface ``delta`` below the floor at forward distance ``f`` crossed the
    floor level at ``f * h / (h + delta)``; the edge is at or before that point.
    """
    X, Y = pts[:, 0], pts[:, 1]
    r = np.hypot(X, Y)
    thr = cfg.step_m + 0.025 * r
    below = (H < -thr) & (r > cfg.look_min_m) & (r < cfg.look_max_m + 1.5)
    if not np.any(below):
        return []
    Xb, Yb, Hb = X[below], Y[below], H[below]
    out: List[DropOff] = []
    for th in headings_deg:
        s, c = np.sin(np.radians(th)), np.cos(np.radians(th))
        f = Xb * s + Yb * c
        lat = Xb * c - Yb * s
        m = (np.abs(lat) < grid.corridor_half_width_m + 0.1) & (f > 0)
        if int(m.sum()) < cfg.min_bin_points:
            continue
        delta = -Hb[m]
        edge = f[m] * floor_h / np.maximum(floor_h + delta, 1e-3)
        d_edge = float(np.percentile(edge, 5))
        if d_edge > cfg.look_max_m:
            continue
        out.append(DropOff(az_deg=float(th), dist_m=d_edge, depth_m=float(np.median(delta))))
    return out


def compute_grid(cloud: Cloud, H: np.ndarray, cfg: GridConfig) -> SectorGrid:
    pts = cloud.pts
    X, Y = pts[:, 0], pts[:, 1]
    r = np.hypot(X, Y)
    az = np.degrees(np.arctan2(X, Y))
    edges = np.asarray(cfg.az_edges_deg)
    ns = len(edges) - 1
    sec = np.digitize(az, edges) - 1
    band = np.digitize(H, np.asarray(cfg.band_edges_m)) - 1
    ok = (sec >= 0) & (sec < ns) & (band >= 0) & (band < 3) & (r < cfg.max_range_m)
    dist = np.full((3, ns), np.inf)
    if np.any(ok):
        cell = band[ok] * ns + sec[ok]
        rr = r[ok]
        order = np.argsort(cell, kind="stable")
        cell, rr = cell[order], rr[order]
        uniq, start, counts = np.unique(cell, return_index=True, return_counts=True)
        for u, s0, n in zip(uniq, start, counts):
            if n >= cfg.min_points:
                dist[u // ns, u % ns] = np.percentile(rr[s0:s0 + n], cfg.range_percentile)

    # confidence + fragmentation from rays near the horizon (torso/head region)
    el_ok = (cloud.ray_el > -15.0) & (cloud.ray_el < 20.0)
    v = cloud.valid
    trans = v[:, 1:] != v[:, :-1]
    conf = np.ones(ns)
    frag = np.zeros(ns)
    sec_pix = np.digitize(cloud.ray_az, edges) - 1
    for s in range(ns):
        m = el_ok & (sec_pix == s)
        n = int(m.sum())
        if n > 20:
            conf[s] = float(v[m].mean())
            mp = m[:, 1:] & m[:, :-1]
            frag[s] = float(trans[mp].mean()) if mp.any() else 0.0
    return SectorGrid(dist=dist, conf=conf, frag=frag, ttc=np.full((3, ns), np.inf))


class SectorTTC:
    """Per-cell TTC = d / v_rel with an EMA on the closing speed (the spec's per-sector TTC)."""

    def __init__(self, shape=(3, 5), alpha: float = 0.3, min_closing: float = 0.15):
        self.prev = np.full(shape, np.inf)
        self.v = np.zeros(shape)
        self.alpha = alpha
        self.min_closing = min_closing

    def update(self, dist: np.ndarray, dt: float) -> np.ndarray:
        both = np.isfinite(dist) & np.isfinite(self.prev)
        vm = np.zeros_like(self.v)
        if dt > 0:
            vm[both] = (self.prev[both] - dist[both]) / dt
        vm = np.clip(vm, -3.0, 3.0)
        self.v = np.where(both, (1 - self.alpha) * self.v + self.alpha * vm, 0.0)
        self.prev = dist.copy()
        ttc = np.full_like(dist, np.inf)
        closing = both & (self.v > self.min_closing)
        ttc[closing] = dist[closing] / self.v[closing]
        return ttc
