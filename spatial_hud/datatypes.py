"""Plain data types passed between the HUD stages."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Dict, List, Optional, Tuple

import numpy as np


@dataclass
class Frame:
    """One aligned capture: depth (metres, 0 = invalid), optional RGB, and the latest IMU sample.

    Coordinates follow the Orbbec convention: x right, y down, z forward (camera frame).
    """

    t: float
    depth: Optional[np.ndarray]                 # (H, W) float32 metres; None = camera dropout
    accel: np.ndarray                           # (3,) m/s^2, camera frame (level camera ~ (0, -9.8, 0))
    gyro: np.ndarray                            # (3,) rad/s, camera frame
    intrinsics: Tuple[float, float, float, float]  # fx, fy, cx, cy for the depth image
    rgb: Optional[np.ndarray] = None            # (H, W, 3) uint8, aligned to depth
    truth: Optional[Dict[str, Any]] = None      # simulator ground truth (never used by the reflex loop)


class Tier(IntEnum):
    """Collision-risk tier for a tracked object (BBeep-style)."""

    NONE = 0
    SOFT = 1      # TTC < 5 s
    CAUTION = 2   # TTC < 2.5 s
    STOP = 3      # surface closer than 0.7 m


@dataclass
class Track:
    """A tracked obstacle cluster in the level (gravity-aligned, head-yaw) frame: X right, Y forward."""

    id: int
    pos: np.ndarray            # (2,) reference point used for velocity
    vel: np.ndarray            # (2,) relative velocity (object minus user), m/s
    nearest: np.ndarray        # (2,) closest surface point
    radius: float
    band: int                  # 0 floor, 1 torso, 2 head (dominant band, for pitch coding)
    min_h: float               # lowest point above floor
    max_h: float               # highest point above floor
    hits: int = 1
    misses: int = 0
    ttc: float = float("inf")
    d_cpa: float = float("inf")
    tier: Tier = Tier.NONE
    structure: bool = False    # wide cluster (wall, counter) rather than a person/object

    @property
    def dist(self) -> float:
        return float(np.hypot(*self.nearest))

    @property
    def az_deg(self) -> float:
        return float(np.degrees(np.arctan2(self.nearest[0], self.nearest[1])))


@dataclass
class DropOff:
    az_deg: float
    dist_m: float       # estimated horizontal distance to the edge
    depth_m: float      # how far the surface drops
    kind: str = "drop"  # drop | hole


@dataclass
class FreeSpace:
    headings_deg: np.ndarray   # candidate headings
    clearance_m: np.ndarray    # free distance along each heading (body-width corridor)
    best_deg: float            # chosen free-path heading (with hysteresis)
    best_clear_m: float
    ahead_clear_m: float       # clearance straight along the goal heading
    density: float             # people-ish clusters per m^2 in the frontal 4 m half-disc
    density_level: int         # 0 empty, 1 some, 2 busy, 3 packed


@dataclass
class SectorGrid:
    dist: np.ndarray    # (3, 5) nearest horizontal range per band x sector (inf = empty)
    conf: np.ndarray    # (5,) valid-depth fraction per azimuth sector (torso/head rays)
    frag: np.ndarray    # (5,) valid/invalid fragmentation per sector (glass signature)
    ttc: np.ndarray     # (3, 5) per-cell time to collision d / v_rel (inf = not closing)


class CueKind(IntEnum):
    SENSOR = 0     # camera lost / recovered earcon
    DROP = 1       # drop-off: low downward sweep
    STOP = 2       # something within 0.7 m: rapid double beep + all motors
    HEAD = 3       # head-height obstacle: high bright ping
    CAUTION = 4    # TTC < 2.5 s: marimba pulse, fast
    SOFT = 5       # TTC < 5 s: marimba pulse, slow and quiet
    OBSTACLE = 6   # static thing in the corridor (bell-like tick)
    BEACON = 7     # free-path guidance tone
    SPEECH = 8     # spatialised 2-4 word whisper


@dataclass
class Cue:
    kind: CueKind
    key: str                 # identity across frames (for hysteresis and habituation)
    az_deg: float
    band: int = 1            # elevation band -> pitch
    dist_m: float = float("inf")
    ttc_s: float = float("inf")
    urgency: float = 0.5     # 0..1
    pulse_hz: float = 2.0
    gain: float = 1.0
    text: str = ""
    onset_t: float = 0.0
    timbre: str = "marimba"   # marimba = person/moving, bell = static/structure, plus kind-specific sounds
    track_id: int = -1

    @property
    def priority(self) -> int:
        return int(self.kind)


@dataclass
class VLMTag:
    label: str
    az_deg: float
    el_deg: float = 0.0
    t_request: float = 0.0
    t_result: float = 0.0
    reason: str = ""
    tokens: int = 0


@dataclass
class FrameTelemetry:
    t: float
    t_capture_ms: float = 0.0
    t_pointcloud_ms: float = 0.0
    t_geometry_ms: float = 0.0
    t_governor_ms: float = 0.0
    t_hrtf_render_ms: float = 0.0
    t_reflex_ms: float = 0.0      # pointcloud + geometry + governor + render
    vlm_trigger: str = ""         # reason when the gate fired this frame
    t_vlm_roundtrip_ms: float = float("nan")
    n_sounds: int = 0
    n_points: int = 0


@dataclass
class HUDOutput:
    t: float
    grid: Optional[SectorGrid]
    tracks: List[Track]
    drops: List[DropOff]
    free: Optional[FreeSpace]
    cues: List[Cue]
    haptics: Dict[str, float]
    audio: Optional[np.ndarray]           # (n, 2) float32 block
    telemetry: FrameTelemetry
    pitch_deg: float = 0.0
    roll_deg: float = 0.0
    floor_h: float = 1.65
    whispers: List[VLMTag] = field(default_factory=list)
