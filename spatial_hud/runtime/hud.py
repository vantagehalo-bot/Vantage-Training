"""Process 1: the sub-50 ms reflex loop.

frame -> IMU stabilisation -> level point cloud -> floor / drop-offs / 5x3 grid / clusters+TTC
      -> free path -> governor (attention budget) -> HRTF render (+ haptics)
and, on the side, the depth gate that decides whether to wake the VLM (process 2).
"""

from __future__ import annotations

import time
from typing import Dict, List, Optional

import numpy as np

from ..audio_hrtf.renderer import SpatialRenderer
from ..cognition.governor import Governor
from ..config import HUDConfig
from ..datatypes import Frame, FrameTelemetry, HUDOutput, Tier, VLMTag
from ..geometry.freespace import FreeSpaceFinder
from ..geometry.pointcloud import depth_to_cloud
from ..geometry.scene import GroundEstimator, SectorTTC, compute_grid, detect_drops, heights
from ..geometry.stabilize import AttitudeEstimator, StepSpeedEstimator
from ..geometry.tracking import Tracker, cluster_points
from ..vlm_gate.clients import VLMRequest
from ..vlm_gate.gate import VLMGate


class SpatialHUD:
    def __init__(self, cfg: Optional[HUDConfig] = None, vlm=None, render_audio: bool = True):
        self.cfg = cfg or HUDConfig()
        c = self.cfg
        self.att = AttitudeEstimator()
        self.step_speed = StepSpeedEstimator()
        self.ego_speed = 0.0
        self.ground = GroundEstimator(c.camera_height_prior_m)
        self.sector_ttc = SectorTTC(min_closing=c.ttc.min_closing_mps)
        self.tracker = Tracker(c.ttc)
        self.free = FreeSpaceFinder()
        self.gov = Governor(c.governor, c.ttc)
        self.gov.tts_wpm = c.audio.tts_wpm
        self.gate = VLMGate(c.vlm, c.grid.az_edges_deg)
        self.renderer = SpatialRenderer(c.audio, c.governor.max_concurrent_sounds) if render_audio else None
        self.gov.voice = self.renderer       # speech starts once its audio is synthesised
        self.vlm = vlm
        #: heading of the user's destination relative to the head (deg, + = right), e.g. from a
        #: navigation app. 0 = "keep going the way I'm facing".
        self.goal_deg: float = 0.0
        self.last_t: Optional[float] = None
        self.last_depth_t: Optional[float] = None
        self.n_frames = 0

    def query(self) -> None:
        """User pressed the 'what is this?' button."""
        self.gate.request_query()

    def process(self, frame: Frame, t_capture_ms: float = 0.0) -> HUDOutput:
        c = self.cfg
        tel = FrameTelemetry(t=frame.t, t_capture_ms=t_capture_ms)
        dt = 1.0 / c.camera.fps if self.last_t is None else max(1e-3, frame.t - self.last_t)
        self.last_t = frame.t
        t0 = time.perf_counter()

        R = self.att.update(frame.accel, frame.gyro, dt)
        self.ego_speed = self.step_speed.update(frame.t, frame.accel)
        pitch, roll = self.att.pitch_roll
        grid = None
        drops = []
        tracks = []
        free = None
        sensor_ok = frame.depth is not None and bool(np.any(frame.depth > 0))
        if sensor_ok:
            gap = 0.0 if self.last_depth_t is None else frame.t - self.last_depth_t
            if gap > 0.5:
                self.tracker.reset()  # stale tracks after a dropout are worse than none
            self.last_depth_t = frame.t
            cloud = depth_to_cloud(frame.depth, frame.intrinsics, R, max_range=c.grid.max_range_m + 2.0)
            tel.n_points = int(cloud.pts.shape[0])
            t1 = time.perf_counter()
            tel.t_pointcloud_ms = (t1 - t0) * 1e3

            h = self.ground.update(cloud.pts)
            H = heights(cloud.pts, h)
            grid = compute_grid(cloud, H, c.grid)
            grid.ttc = self.sector_ttc.update(grid.dist, dt)
            drops = detect_drops(cloud.pts, H, h, c.drop, c.grid)

            # obstacle points: above the floor band (threshold grows with range: stereo noise and
            # residual tilt make far floor look higher) and below head clearance
            r_all = np.hypot(cloud.pts[:, 0], cloud.pts[:, 1])
            obs = (H > c.grid.band_edges_m[0] + 0.03 * r_all) & (H < min(c.grid.band_edges_m[3], h + 0.25))
            obs_pts = cloud.pts[obs]
            near = r_all[obs] < 6.0
            clusters, labels = cluster_points(obs_pts[near], H[obs][near], c.grid.min_points)
            tracks = self.tracker.update(clusters, dt, self.att.yaw_rate, h, ego_speed=self.ego_speed)
            # people walking away in our direction are the "flow" to follow, not blockers
            receding = [cl["label"] for cl in clusters if "track" in cl and not cl["track"].structure
                        and cl["track"].hits >= 2 and float(cl["track"].nearest @ cl["track"].vel) > 0.25 * cl["track"].dist]
            # only clustered points (>= min_points) block a heading: single noisy points do not
            keep = (labels > 0) & (~np.isin(labels, receding) if receding else True)
            free = self.free.update(obs_pts[near][keep], tracks, drops, goal_deg=float(np.clip(self.goal_deg, -35, 35)),
                                    dyaw_rad=self.att.yaw_rate * dt)
            tel.t_geometry_ms = (time.perf_counter() - t1) * 1e3
        else:
            tel.t_pointcloud_ms = (time.perf_counter() - t0) * 1e3

        # ---- whisper loop interface (non-blocking)
        whispers: List[VLMTag] = []
        if self.vlm is not None and self.vlm.enabled:
            trig = self.gate.update(frame.t, grid)
            if trig is not None:
                tel.vlm_trigger = trig.reason
                summary = {} if grid is None else {
                    "bands": list(c.grid.band_names),
                    "dist_m": np.where(np.isfinite(grid.dist), np.round(grid.dist, 1), -1).tolist(),
                    "confidence": np.round(grid.conf, 2).tolist()}
                self.vlm.submit(VLMRequest(t=frame.t, reason=trig.reason, az_hint=trig.az_deg, rgb=frame.rgb,
                                           depth_summary=summary, truth=frame.truth))
            whispers = self.vlm.poll(frame.t)
            if whispers:
                rts = [w.t_result - w.t_request for w in whispers]
                tel.t_vlm_roundtrip_ms = float(np.mean(rts) * 1e3)
                self.gov.push_whispers(frame.t, whispers)

        t2 = time.perf_counter()
        cues, haptics = self.gov.step(frame.t, tracks, drops, free, sensor_ok)
        t3 = time.perf_counter()
        tel.t_governor_ms = (t3 - t2) * 1e3
        audio = None
        if self.renderer is not None:
            n = max(1, int(round(dt * c.audio.sample_rate)))
            audio = self.renderer.render(cues, n)
        tel.t_hrtf_render_ms = (time.perf_counter() - t3) * 1e3
        tel.t_reflex_ms = (time.perf_counter() - t0) * 1e3
        tel.n_sounds = len(cues)
        self.n_frames += 1
        return HUDOutput(t=frame.t, grid=grid, tracks=list(tracks), drops=drops, free=free, cues=cues,
                         haptics=haptics, audio=audio, telemetry=tel, pitch_deg=pitch, roll_deg=roll,
                         floor_h=self.ground.h, whispers=whispers)
