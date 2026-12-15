"""Depth-gated trigger for the slow "Whisper" loop.

The VLM is expensive (tokens, watts, seconds) and speech is the scarcest channel, so it only
runs when depth alone cannot say what something is:

a) ``suspicious_surface`` - a close surface with low depth confidence and a fragmented
   valid/invalid pattern (glass, mirrors, wet or shiny floors confuse stereo depth);
b) ``new_space`` - the 5x3 geometry was stable and then changed a lot (new room, junction);
c) ``query`` - the user pressed the button / asked.

Crowds keep the geometry permanently "unsettled", so (b) does not fire in a crowd: the VLM
stays quiet exactly when the user has least attention to spare.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Deque, Optional

import numpy as np

from ..config import VLMConfig
from ..datatypes import SectorGrid


@dataclass
class Trigger:
    reason: str
    az_deg: float
    t: float


class VLMGate:
    def __init__(self, cfg: VLMConfig, az_edges=(-45.0, -27.0, -9.0, 9.0, 27.0, 45.0)):
        self.cfg = cfg
        self.az_centres = 0.5 * (np.asarray(az_edges[:-1]) + np.asarray(az_edges[1:]))
        self.ema: Optional[np.ndarray] = None
        self.stable_frames = 0
        self.suspicious_run = np.zeros(len(self.az_centres), dtype=int)
        self.suspicious_latched = np.zeros(len(self.az_centres), dtype=bool)
        self.last_fire = -1e9
        self.fires: Deque[float] = deque()
        self.query_pending = False

    def request_query(self) -> None:
        self.query_pending = True

    def _allowed(self, t: float, manual: bool) -> bool:
        while self.fires and t - self.fires[0] > 60.0:
            self.fires.popleft()
        if manual:
            return t - self.last_fire > 1.0
        return t - self.last_fire > self.cfg.cooldown_s and len(self.fires) < self.cfg.max_calls_per_min

    def _fire(self, t: float, reason: str, az: float) -> Trigger:
        self.last_fire = t
        self.fires.append(t)
        return Trigger(reason=reason, az_deg=float(az), t=t)

    def update(self, t: float, grid: Optional[SectorGrid]) -> Optional[Trigger]:
        cfg = self.cfg
        if self.query_pending and self._allowed(t, manual=True):
            self.query_pending = False
            return self._fire(t, "query", 0.0)
        if grid is None:
            return None

        # (a) suspicious surface: low confidence + fragmented pattern + something valid and close-ish
        near = np.minimum(grid.dist[1], grid.dist[2])
        susp = (grid.conf < max(cfg.low_conf_thresh + 0.25, 0.8)) & (grid.frag > 0.12) & \
               ((near < cfg.novel_close_m + 3.0) | (grid.conf < cfg.low_conf_thresh))
        self.suspicious_run = np.where(susp, self.suspicious_run + 1, 0)
        rising = (self.suspicious_run >= 3) & ~self.suspicious_latched
        self.suspicious_latched = np.where(self.suspicious_run == 0, False, self.suspicious_latched | rising)
        trig: Optional[Trigger] = None
        if rising.any() and self._allowed(t, manual=False):
            s = int(np.argmax(np.where(rising, 1.0 - grid.conf + grid.frag, -1)))
            trig = self._fire(t, "suspicious_surface", self.az_centres[s])

        # (b) rapid geometry change after a stable period
        g = np.minimum(grid.dist, 6.0) / 6.0
        g = np.where(np.isfinite(g), g, 1.0)
        if self.ema is None:
            self.ema = g.copy()
            return trig
        change = float(np.abs(g - self.ema).mean())
        self.ema = 0.9 * self.ema + 0.1 * g
        if change < 0.06:
            self.stable_frames += 1
        elif change > cfg.change_thresh * 0.5:
            if trig is None and self.stable_frames >= cfg.settle_frames and change > cfg.change_thresh * 0.5 \
                    and self._allowed(t, manual=False):
                col = np.abs(g - self.ema).mean(axis=0)
                trig = self._fire(t, "new_space", self.az_centres[int(np.argmax(col))])
            self.stable_frames = 0
        return trig
