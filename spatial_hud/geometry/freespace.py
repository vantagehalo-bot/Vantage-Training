"""Free-path finder ("where is the gap?") and crowd density summary.

In a crowd we do not describe people one by one. We give one quiet beacon that
points at the best gap, and only when walking straight on would not work.
Moving people are projected 1 s ahead so we prefer gaps that will stay open, and
people walking away from us in our direction (the "flow") do not block a heading.
"""

from __future__ import annotations

from typing import List, Optional

import numpy as np

from ..datatypes import DropOff, FreeSpace, Track

HEADINGS = np.arange(-35.0, 35.1, 5.0)


class FreeSpaceFinder:
    def __init__(self, body_half_width: float = 0.35, max_clear: float = 6.0, switch_margin: float = 0.08):
        self.hw = body_half_width
        self.max_clear = max_clear
        self.switch_margin = switch_margin
        self.best: Optional[float] = None

    def update(self, obs_pts: np.ndarray, tracks: List[Track], drops: List[DropOff],
               goal_deg: float = 0.0, dyaw_rad: float = 0.0) -> FreeSpace:
        if self.best is not None:
            # keep the remembered gap fixed in the world while the head turns (+yaw = left turn)
            self.best = float(np.clip(self.best + np.degrees(dyaw_rad), HEADINGS[0], HEADINGS[-1]))
        P = obs_pts[:, :2]
        if P.shape[0] > 4000:
            P = P[:: int(np.ceil(P.shape[0] / 4000))]
        extra = []
        for tr in tracks:
            if tr.hits >= 2 and not tr.structure and np.hypot(*tr.vel) > 0.2:
                extra.append(tr.nearest + tr.vel * 1.0)
        for d in drops:
            a = np.radians(d.az_deg)
            for off in (-0.3, 0.0, 0.3):
                extra.append(np.array([d.dist_m * np.sin(a) + off * np.cos(a), d.dist_m * np.cos(a) - off * np.sin(a)]))
        if extra:
            P = np.vstack([P, np.asarray(extra)])
        th = np.radians(HEADINGS)[:, None]
        if P.shape[0]:
            f = P[None, :, 0] * np.sin(th) + P[None, :, 1] * np.cos(th)
            lat = P[None, :, 0] * np.cos(th) - P[None, :, 1] * np.sin(th)
            blocked = (np.abs(lat) < self.hw) & (f > 0)
            clear = np.where(blocked, f, np.inf).min(axis=1)
        else:
            clear = np.full(HEADINGS.shape, np.inf)
        clear = np.minimum(clear, self.max_clear)
        score = np.minimum(clear, 4.0) / 4.0 - 0.35 * np.abs(HEADINGS - goal_deg) / 35.0
        k = int(np.argmax(score))
        if self.best is not None:
            kp = int(np.argmin(np.abs(HEADINGS - self.best)))
            if score[k] < score[kp] + self.switch_margin:
                k = kp
        self.best = float(HEADINGS[k])
        k0 = int(np.argmin(np.abs(HEADINGS - goal_deg)))
        people = [t for t in tracks if not t.structure and t.dist < 4.0 and abs(t.az_deg) < 45 and t.band >= 1]
        density = len(people) / (np.pi * 16.0 / 4.0)
        level = 0 if density < 0.05 else 1 if density < 0.15 else 2 if density < 0.35 else 3
        return FreeSpace(headings_deg=HEADINGS, clearance_m=clear, best_deg=self.best,
                         best_clear_m=float(clear[k]), ahead_clear_m=float(clear[k0]),
                         density=float(density), density_level=level)
