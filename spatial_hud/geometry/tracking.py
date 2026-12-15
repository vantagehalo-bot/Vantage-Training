"""Top-down obstacle clustering + tracking + closest-point-of-approach risk.

This is what keeps a crowd from turning into noise: a person walking *past* you
has a large miss distance (CPA) and raises no cue at all, no matter how close they
are. Only objects whose predicted path enters the collision radius are ranked by TTC.
"""

from __future__ import annotations

import math
from typing import List, Optional, Tuple

import numpy as np
from scipy import ndimage

from ..config import TTCConfig
from ..datatypes import Tier, Track

CELL = 0.1
XMAX = 6.0
YMAX = 6.0


def cluster_points(pts: np.ndarray, H: np.ndarray, min_points: int = 6) -> Tuple[List[dict], np.ndarray]:
    """Group obstacle points (already filtered to obstacle heights) into blobs on a 10 cm grid.

    Returns the clusters and a per-point label array (0 = not in any kept cluster).
    """
    point_label = np.zeros(pts.shape[0], dtype=np.int32)
    if pts.shape[0] == 0:
        return [], point_label
    X, Y = pts[:, 0], pts[:, 1]
    ix = np.floor((X + XMAX) / CELL).astype(np.int32)
    iy = np.floor(Y / CELL).astype(np.int32)
    nx, ny = int(2 * XMAX / CELL), int(YMAX / CELL)
    ok = (ix >= 0) & (ix < nx) & (iy >= 0) & (iy < ny)
    src = np.flatnonzero(ok)
    X, Y, H, ix, iy = X[ok], Y[ok], H[ok], ix[ok], iy[ok]
    if X.size == 0:
        return [], point_label
    occ = np.zeros((ny, nx), dtype=np.int32)
    np.add.at(occ, (iy, ix), 1)
    mask = occ >= 2
    mask = ndimage.binary_dilation(mask, iterations=1)
    lab, n = ndimage.label(mask, structure=np.ones((3, 3), dtype=bool))
    if n == 0:
        return [], point_label
    pl = lab[iy, ix]
    keep = pl > 0
    X, Y, H, pl, src = X[keep], Y[keep], H[keep], pl[keep], src[keep]
    # Long structures (walls, counters, overhangs merged with walls) are cut into 15-degree
    # azimuth slices, so "the part of the wall straight ahead" gets its own distance and TTC
    # instead of being represented by whichever end happens to be nearest.
    spanx = np.zeros(n + 1); spany = np.zeros(n + 1)
    mnx = np.full(n + 1, np.inf); mxx = np.full(n + 1, -np.inf)
    mny = np.full(n + 1, np.inf); mxy = np.full(n + 1, -np.inf)
    np.minimum.at(mnx, pl, X); np.maximum.at(mxx, pl, X)
    np.minimum.at(mny, pl, Y); np.maximum.at(mxy, pl, Y)
    big = np.hypot(mxx - mnx, mxy - mny) > 1.2
    if big[1:].any():
        azb = np.floor((np.degrees(np.arctan2(X, Y)) + 90.0) / 15.0).astype(np.int64)
        isbig = big[pl]
        newl = np.where(isbig, (n + 1) + pl.astype(np.int64) * 13 + azb, pl)
        _, pl = np.unique(newl, return_inverse=True)
        pl = (pl + 1).astype(np.int64)
        n = int(pl.max())
        struct = np.zeros(n + 1, bool)
        struct[pl[isbig]] = True
    else:
        struct = np.zeros(n + 1, bool)
    r = np.hypot(X, Y)
    counts = np.bincount(pl, minlength=n + 1)
    sx = np.bincount(pl, weights=X, minlength=n + 1)
    sy = np.bincount(pl, weights=Y, minlength=n + 1)
    minh = np.full(n + 1, np.inf)
    maxh = np.full(n + 1, -np.inf)
    np.minimum.at(minh, pl, H)
    np.maximum.at(maxh, pl, H)
    minx = np.full(n + 1, np.inf); maxx = np.full(n + 1, -np.inf)
    miny = np.full(n + 1, np.inf); maxy = np.full(n + 1, -np.inf)
    np.minimum.at(minx, pl, X); np.maximum.at(maxx, pl, X)
    np.minimum.at(miny, pl, Y); np.maximum.at(maxy, pl, Y)
    order = np.lexsort((r, pl))
    first = np.unique(pl[order], return_index=True)[1]
    nearest_idx = order[first]
    out = []
    for k, idx in zip(np.unique(pl[order]), nearest_idx):
        if counts[k] < min_points:
            continue
        point_label[src[pl == k]] = k
        extent = math.hypot(maxx[k] - minx[k], maxy[k] - miny[k])
        out.append(dict(
            centroid=np.array([sx[k] / counts[k], sy[k] / counts[k]]),
            nearest=np.array([X[idx], Y[idx]]),
            extent=extent, min_h=float(minh[k]), max_h=float(maxh[k]), n=int(counts[k]), label=int(k),
            structure=bool(struct[k] or extent > 1.2),
        ))
    return out, point_label


def _band_of(min_h: float, max_h: float) -> int:
    if max_h < 0.6:
        return 0
    if min_h > 1.3:
        return 2
    return 1


def ttc_to_radius(p: np.ndarray, v: np.ndarray, R: float) -> Tuple[float, float, float]:
    """Time until |p + v t| = R, plus miss distance and time of closest approach."""
    vv = float(v @ v)
    pp = float(p @ p)
    if pp <= R * R:
        return 0.0, math.sqrt(pp), 0.0
    if vv < 1e-6:
        return math.inf, math.sqrt(pp), math.inf
    t_cpa = max(0.0, -float(p @ v) / vv)
    cpa = p + v * t_cpa
    d_cpa = float(np.hypot(*cpa))
    b = float(p @ v)
    disc = b * b - vv * (pp - R * R)
    if disc < 0 or b >= 0:
        return math.inf, d_cpa, t_cpa
    t = (-b - math.sqrt(disc)) / vv
    return (t if t >= 0 else math.inf), d_cpa, t_cpa


class Tracker:
    def __init__(self, cfg: TTCConfig):
        self.cfg = cfg
        self.tracks: List[Track] = []
        self._next = 1

    def reset(self) -> None:
        self.tracks = []

    def update(self, clusters: List[dict], dt: float, yaw_rate: float, head_h: float,
               ego_speed: Optional[float] = None) -> List[Track]:
        """``ego_speed`` (m/s, from the step estimator) lets static structure use the user's own
        motion as its relative velocity: the visible end of a wall slides along with you, so its
        frame-to-frame motion is not a velocity."""
        cfg = self.cfg
        dpsi = -yaw_rate * dt
        c, s = math.cos(dpsi), math.sin(dpsi)
        Rz = np.array([[c, -s], [s, c]])
        # predict (de-rotate for head yaw, then constant velocity)
        pred = []
        for tr in self.tracks:
            tr.pos = Rz @ tr.pos
            tr.nearest = Rz @ tr.nearest
            tr.vel = Rz @ tr.vel
            pred.append(tr.pos + tr.vel * dt)
        refs = [cl["nearest"] if cl["structure"] else cl["centroid"] for cl in clusters]
        used_c = set()
        used_t = set()
        if self.tracks and clusters:
            D = np.array([[np.hypot(*(rf - p)) for rf in refs] for p in pred])
            for _ in range(min(D.shape)):
                i, j = np.unravel_index(np.argmin(D), D.shape)
                if D[i, j] > cfg.track_gate_m:
                    break
                used_t.add(i); used_c.add(j)
                tr, cl = self.tracks[i], clusters[j]
                if dt > 1e-3:
                    vm = (refs[j] - tr.pos) / dt
                    sp = np.hypot(*vm)
                    if sp > 4.0:
                        vm *= 4.0 / sp
                    a = cfg.vel_alpha if tr.hits > 1 else 1.0
                    tr.vel = (1 - a) * tr.vel + a * vm
                self._fill(tr, cl, refs[j])
                cl["track"] = tr
                tr.hits += 1
                tr.misses = 0
                D[i, :] = np.inf
                D[:, j] = np.inf
        alive = []
        for i, tr in enumerate(self.tracks):
            if i not in used_t:
                tr.misses += 1
                if tr.structure and ego_speed is not None:
                    tr.vel = np.array([0.0, -ego_speed])
                tr.pos = pred[i]
                tr.nearest = tr.nearest + tr.vel * dt
                # Low obstacles drop out of the bottom of the view (~1.3 m ahead with a 20 deg
                # tilt) right when they matter most: coast them on dead reckoning for a while.
                coast = (tr.band == 0 or tr.max_h < 1.3) and tr.hits >= 3 and tr.dist < 2.5 \
                    and abs(tr.az_deg) < 40 and tr.misses * max(dt, 1e-3) < 2.5
                if tr.misses > 2 and not coast:
                    continue
            alive.append(tr)
        for j, cl in enumerate(clusters):
            if j in used_c:
                continue
            tr = Track(id=self._next, pos=refs[j].copy(), vel=np.zeros(2), nearest=cl["nearest"].copy(),
                       radius=0.25, band=1, min_h=0.0, max_h=0.0)
            self._next += 1
            self._fill(tr, cl, refs[j])
            cl["track"] = tr
            alive.append(tr)
        self.tracks = alive
        for tr in self.tracks:
            if tr.structure and ego_speed is not None:
                tr.vel = np.array([0.0, -ego_speed])
            self._risk(tr, head_h)
        return self.tracks

    @staticmethod
    def _fill(tr: Track, cl: dict, ref: np.ndarray) -> None:
        tr.pos = ref.copy()
        tr.nearest = cl["nearest"].copy()
        tr.radius = float(min(0.6, max(0.1, cl["extent"] / 2)))
        tr.min_h, tr.max_h = cl["min_h"], cl["max_h"]
        tr.band = _band_of(cl["min_h"], cl["max_h"])
        tr.structure = bool(cl["structure"])

    def _risk(self, tr: Track, head_h: float) -> None:
        cfg = self.cfg
        if tr.min_h > head_h + 0.15 or (tr.misses > 0 and tr.hits < cfg.track_min_hits):
            tr.tier, tr.ttc, tr.d_cpa = Tier.NONE, math.inf, math.inf
            return
        p = tr.nearest
        ttc, d_cpa, _ = ttc_to_radius(p, tr.vel, cfg.collision_radius_m)
        tr.ttc, tr.d_cpa = ttc, d_cpa
        d = tr.dist
        closing = -float(p @ tr.vel) / max(d, 1e-3)
        hyst = cfg.hysteresis_s if tr.tier != Tier.NONE else 0.0
        new = Tier.NONE
        on_course = closing > 0.1 and d_cpa < cfg.collision_radius_m
        if tr.hits >= 2 and d < cfg.stop_dist_m and (abs(tr.az_deg) < 25 or on_course):
            # people brushing past at the side are NOT a stop (that was the main source of noise)
            new = Tier.STOP
        elif tr.hits >= cfg.track_min_hits and closing > cfg.min_closing_mps and \
                abs(tr.az_deg) < (35.0 if tr.structure else 50.0):
            # walls seen at the edge of the field of view are beside us, not in front
            if ttc < cfg.caution_s + (hyst if tr.tier >= Tier.CAUTION else 0.0):
                new = Tier.CAUTION
            elif ttc < cfg.soft_s + (hyst if tr.tier >= Tier.SOFT else 0.0):
                new = Tier.SOFT
        tr.tier = new
