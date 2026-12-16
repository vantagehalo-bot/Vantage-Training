"""All tunable numbers for the Spatial Audio HUD in one place.

The defaults follow the crowd-mode design rules in
``research_notes/Crowd navigation HUD/products_and_overload.md``:

* alert on *predicted collision*, not on presence (BBeep, Kayukawa et al. CHI 2019);
* three TTC tiers: 5 s soft, 2.5 s caution, < 0.7 m STOP;
* at most 2 concurrent sounds (listeners segregate ~3 tonal sources at best);
* azimuth by HRTF, elevation by pitch band, object type by timbre (bone conduction
  carries left/right well but elevation poorly);
* silence is the default state; speech is 2-4 words, never overlapping.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Tuple


@dataclass
class CameraConfig:
    """Depth camera model (defaults: Orbbec Gemini 335L, 848x480 profile, downsampled x4)."""

    width: int = 212
    height: int = 120
    hfov_deg: float = 90.0
    vfov_deg: float = 65.0
    min_z: float = 0.30          # below this the stereo matcher returns 0
    max_z: float = 10.0          # beyond this we treat depth as invalid
    baseline_m: float = 0.095
    disparity_noise_px: float = 0.08   # sigma of sub-pixel disparity noise at full res
    full_res_fx: float = 424.0         # fx at 848 px wide, used for the noise model
    fps: float = 30.0

    @property
    def fx(self) -> float:
        import math
        return (self.width / 2.0) / math.tan(math.radians(self.hfov_deg / 2.0))

    @property
    def fy(self) -> float:
        import math
        return (self.height / 2.0) / math.tan(math.radians(self.vfov_deg / 2.0))

    @property
    def cx(self) -> float:
        return (self.width - 1) / 2.0

    @property
    def cy(self) -> float:
        return (self.height - 1) / 2.0


@dataclass
class GridConfig:
    """5 azimuth sectors x 3 elevation bands (heights are relative to the floor)."""

    az_edges_deg: Tuple[float, ...] = (-45.0, -27.0, -9.0, 9.0, 27.0, 45.0)
    band_names: Tuple[str, str, str] = ("floor", "torso", "head")
    # floor band = trip hazards, torso = body, head = overhangs the cane misses
    band_edges_m: Tuple[float, float, float, float] = (0.12, 0.60, 1.45, 2.10)
    max_range_m: float = 6.0
    min_points: int = 6             # fewer points than this in a cell = empty (speckle reject)
    range_percentile: float = 3.0   # robust "nearest" distance
    corridor_half_width_m: float = 0.45  # walking corridor used for drop-off / head checks


@dataclass
class TTCConfig:
    """Time-to-collision tiers (BBeep: 5 s / 2.5 s / 0.7 m STOP)."""

    soft_s: float = 5.0
    caution_s: float = 2.5
    stop_dist_m: float = 0.7
    collision_radius_m: float = 0.45   # shoulder half-width (0.23) + safety margin, from the head centre
    min_closing_mps: float = 0.15
    hysteresis_s: float = 0.6          # exit threshold = enter + hysteresis
    track_gate_m: float = 0.8          # max association distance between frames
    track_min_hits: int = 3            # frames before a cluster can raise an alert
    vel_alpha: float = 0.35            # EMA weight for velocity


@dataclass
class DropConfig:
    """Negative ground-plane discontinuity (stairs down, curbs, holes)."""

    step_m: float = 0.08            # floor lower than reference by this -> drop
    min_bin_points: int = 4
    look_min_m: float = 0.5
    look_max_m: float = 4.0
    bin_m: float = 0.15
    alert_dist_m: float = 3.0
    missing_floor_frac: float = 0.7  # floor expected but invalid in this fraction -> hole


@dataclass
class GovernorConfig:
    """The anti-overload attention budget."""

    max_concurrent_sounds: int = 2
    max_onsets_per_s: float = 2.0
    habituation_s: float = 4.0       # unchanged cue for this long gets quieter
    habituation_db: float = -6.0
    min_cue_on_s: float = 0.8
    beacon_enable: bool = True
    beacon_dev_deg: float = 10.0     # beacon only when the free path deviates this much
    beacon_clear_m: float = 2.2      # ... or when straight ahead is blocked within this
    crowd_summary_min_interval_s: float = 30.0
    speech_max_words: int = 4
    speech_stale_s: float = 3.0
    reply_max_words: int = 40        # spoken answers and conversation with the wearer
    reply_stale_s: float = 15.0
    head_alert_m: float = 2.0
    obstacle_alert_m: float = 1.2    # static obstacle directly in corridor


@dataclass
class AudioConfig:
    sample_rate: int = 24000
    block_s: float = 1.0 / 30.0
    ceiling_dbfs: float = -1.0
    head_radius_m: float = 0.0875
    sofa_path: str = ""              # optional KEMAR/CIPIC .sofa file; empty = parametric model
    master_gain: float = 0.6
    tts_wpm: int = 150               # speaking rate: unhurried ("speak slower / faster" changes it)
    tts_voice: str = ""              # espeak-ng voice, e.g. "en-gb" or "en-us+f2"; empty = en-us
    # elevation -> pitch band (Hz) for floor / torso / head (pitch-for-height rule)
    band_pitch_hz: Tuple[float, float, float] = (320.0, 640.0, 1280.0)


@dataclass
class VLMConfig:
    backend: str = "mock"            # mock | ollama | gemini | openai | none
    model: str = ""
    endpoint: str = ""
    timeout_s: float = 6.0
    cooldown_s: float = 4.0          # min time between automatic triggers
    max_calls_per_min: float = 6.0
    low_conf_thresh: float = 0.55    # valid-depth fraction below which a close surface is "suspicious"
    novel_close_m: float = 3.0
    change_thresh: float = 0.45      # normalised grid change that counts as "new geometry"
    settle_frames: int = 20
    sim_latency_s: Tuple[float, float] = (0.6, 1.4)


@dataclass
class HUDConfig:
    camera: CameraConfig = field(default_factory=CameraConfig)
    grid: GridConfig = field(default_factory=GridConfig)
    ttc: TTCConfig = field(default_factory=TTCConfig)
    drop: DropConfig = field(default_factory=DropConfig)
    governor: GovernorConfig = field(default_factory=GovernorConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    vlm: VLMConfig = field(default_factory=VLMConfig)
    camera_height_prior_m: float = 1.65
