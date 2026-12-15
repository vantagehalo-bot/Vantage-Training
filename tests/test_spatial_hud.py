"""Unit + integration tests for the spatial audio HUD.

Fast tests (default):   pytest -q tests/test_spatial_hud.py
Full scenario matrix:   pytest -q -m slow tests/test_spatial_hud.py   (also run by default; ~2-4 min)
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from spatial_hud.audio_hrtf.hrtf import ParametricHRTF
from spatial_hud.audio_hrtf.renderer import Limiter, SpatialRenderer
from spatial_hud.cognition.governor import Governor
from spatial_hud.config import AudioConfig, GovernorConfig, GridConfig, HUDConfig, TTCConfig, VLMConfig
from spatial_hud.datatypes import Cue, CueKind, DropOff, Frame, SectorGrid, Tier, Track, VLMTag
from spatial_hud.geometry.pointcloud import depth_to_cloud
from spatial_hud.geometry.scene import GroundEstimator, SectorTTC, compute_grid, detect_drops, heights
from spatial_hud.geometry.stabilize import AttitudeEstimator, level_rotation, pitch_roll_from_up
from spatial_hud.geometry.tracking import ttc_to_radius
from spatial_hud.runtime.hud import SpatialHUD
from spatial_hud.sim.episode import BASE_PITCH_DEG, CAM_ABOVE_FLOOR, run_episode
from spatial_hud.sim.scenarios import SCENARIOS
from spatial_hud.sim.sensor import NoiseSpec, SyntheticDepthCamera, camera_rotation
from spatial_hud.sim.world import Box, FloorPatch, World
from spatial_hud.vlm_gate.clients import parse_tags
from spatial_hud.vlm_gate.gate import VLMGate

G = 9.80665


# ----------------------------------------------------------------------------- helpers

def snap(world: World, pitch_deg: float = BASE_PITCH_DEG, roll_deg: float = 0.0, yaw: float = math.pi / 2,
         pos=(0.0, 0.0), noise: float = 0.0, seed: int = 0):
    """Render one synthetic Gemini 335L frame of ``world`` from a head pose (default: facing +y)."""
    cfg = HUDConfig()
    cam = SyntheticDepthCamera(cfg.camera, NoiseSpec(scale=noise) if noise else NoiseSpec(scale=0.0, dropout=0.0))
    C = np.array([pos[0], pos[1], world.floor_height(*pos) + CAM_ABOVE_FLOOR])
    R = camera_rotation(yaw, math.radians(pitch_deg), math.radians(roll_deg))
    rng = np.random.default_rng(seed)
    depth, lab = cam.raycast(world, C, R, rng)
    accel, gyro = cam.imu(0.0, C, R, rng, noise_scale=0.0)
    return depth, accel, cam.intrinsics, R


def level_cloud(world, **kw):
    depth, accel, intr, _ = snap(world, **kw)
    up_cam = accel / np.linalg.norm(accel)   # specific force points up
    return depth_to_cloud(depth, intr, level_rotation(up_cam), max_range=10.0)


def run_frames(world: World, n: int = 20, **kw):
    hud = SpatialHUD(HUDConfig(), vlm=None, render_audio=False)
    depth, accel, intr, _ = snap(world, **kw)
    out = None
    for k in range(n):
        out = hud.process(Frame(t=k / 15.0, depth=depth, accel=accel, gyro=np.zeros(3), intrinsics=intr))
    return hud, out


def floor_only() -> World:
    return World()


# ----------------------------------------------------------------------------- geometry

class TestStabilisation:
    @pytest.mark.parametrize("pitch,roll", [(0, 0), (20, 0), (35, 5), (10, -12)])
    def test_pitch_roll_recovered_from_gravity(self, pitch, roll):
        _, accel, _, _ = snap(floor_only(), pitch_deg=pitch, roll_deg=roll)
        p, r = pitch_roll_from_up(accel / np.linalg.norm(accel))   # degrees
        assert abs(p - pitch) < 1.0
        assert abs(abs(r) - abs(roll)) < 1.0

    @pytest.mark.parametrize("pitch,roll", [(0, 0), (20, 0), (30, 8)])
    def test_levelled_floor_is_flat(self, pitch, roll):
        cl = level_cloud(floor_only(), pitch_deg=pitch, roll_deg=roll)
        z = cl.pts[:, 2]
        assert np.all(np.abs(z + CAM_ABOVE_FLOOR) < 0.03), "floor must be at -camera height after levelling"

    def test_attitude_filter_converges_and_ignores_gyro_bias(self):
        _, accel, _, _ = snap(floor_only(), pitch_deg=25.0)
        att = AttitudeEstimator()
        for _ in range(300):
            att.update(accel, np.array([0.002, 0.0, 0.0]), 1 / 15)
        p, r = att.pitch_roll
        assert abs(p - 25.0) < 2.0 and abs(r) < 2.0

    def test_ground_estimator_finds_floor(self):
        cl = level_cloud(floor_only())
        g = GroundEstimator(prior_h=1.60)
        for _ in range(60):
            h = g.update(cl.pts)
        assert abs(h - CAM_ABOVE_FLOOR) < 0.03


class TestGrid:
    def _box_world(self, x, y, h_lo, h_hi, half=0.25):
        w = World()
        w.boxes.append(Box((x - half, y, h_lo), (x + half, y + 0.3, h_hi), "obstacle"))
        return w

    @pytest.mark.parametrize("x,sector", [(-1.82, 0), (-0.81, 1), (0.0, 2), (0.81, 3), (1.82, 4)])
    def test_obstacle_lands_in_correct_sector(self, x, sector):
        cl = level_cloud(self._box_world(x, 2.5, 0.0, 1.7, half=0.15))
        H = heights(cl.pts, CAM_ABOVE_FLOOR)
        grid = compute_grid(cl, H, GridConfig())
        torso = grid.dist[1]
        assert np.isfinite(torso[sector])
        assert abs(torso[sector] - math.hypot(x, 2.5)) < 0.35
        others = [s for s in range(5) if s != sector and np.isfinite(torso[s])]
        assert all(torso[s] > torso[sector] - 0.05 for s in others)

    def test_bands_floor_torso_head(self):
        g = GridConfig()
        low = level_cloud(self._box_world(0, 2.0, 0.0, 0.4))      # trip hazard
        head = level_cloud(self._box_world(0, 2.0, 1.55, 1.95))   # sign at head height
        for cl, band in ((low, 0), (head, 2)):
            H = heights(cl.pts, CAM_ABOVE_FLOOR)
            grid = compute_grid(cl, H, g)
            assert np.isfinite(grid.dist[band, 2]), f"band {band} should see it"
        H = heights(low.pts, CAM_ABOVE_FLOOR)
        assert not np.isfinite(compute_grid(low, H, g).dist[2, 2]), "a 40 cm box must not show in the head band"

    def test_glass_has_low_confidence(self):
        w = World()
        w.boxes.append(Box((-1.5, 2.5, 0), (1.5, 2.55, 2.5), "glass"))
        depth, _, intr, _ = snap(w, noise=1.0, seed=3)
        cl = level_cloud(w, noise=1.0, seed=3)
        H = heights(cl.pts, CAM_ABOVE_FLOOR)
        grid = compute_grid(cl, H, GridConfig())
        solid = World()
        solid.boxes.append(Box((-1.5, 2.5, 0), (1.5, 2.55, 2.5), "wall"))
        cl2 = level_cloud(solid, noise=1.0, seed=3)
        grid2 = compute_grid(cl2, heights(cl2.pts, CAM_ABOVE_FLOOR), GridConfig())
        assert grid.conf[2] < 0.8 and grid.conf[2] < grid2.conf[2] - 0.2

    def test_sector_ttc(self):
        st = SectorTTC()
        d = np.full((3, 5), np.inf)
        ttc = None
        for k in range(30):                  # approaching at 1 m/s from 5 m
            d[1, 2] = 5.0 - k / 15.0
            ttc = st.update(d, 1 / 15)
        assert abs(ttc[1, 2] - d[1, 2] / 1.0) < 0.6
        assert np.isinf(ttc[0, 0])


class TestDrops:
    # detection threshold = 8 cm + 2.5 cm per metre (stereo noise): a 15 cm curb is found inside
    # ~2.8 m, a full stair flight much further out
    @pytest.mark.parametrize("edge_y,step", [(2.0, 0.17), (2.5, 0.15), (3.0, 0.3), (2.5, 0.5)])
    def test_drop_distance(self, edge_y, step):
        w = World()
        w.floors.append(FloorPatch(-3, edge_y, 3, edge_y + 6, -step))
        cl = level_cloud(w)
        H = heights(cl.pts, CAM_ABOVE_FLOOR)
        hud_cfg = HUDConfig()
        drops = detect_drops(cl.pts, H, CAM_ABOVE_FLOOR, hud_cfg.drop, hud_cfg.grid)
        ahead = [d for d in drops if d.az_deg == 0.0]
        assert ahead, "drop straight ahead not detected"
        assert abs(ahead[0].dist_m - edge_y) < 0.4
        assert abs(ahead[0].depth_m - step) < 0.08

    def test_flat_floor_has_no_drops(self):
        cl = level_cloud(floor_only(), noise=1.0)
        H = heights(cl.pts, CAM_ABOVE_FLOOR)
        c = HUDConfig()
        assert detect_drops(cl.pts, H, CAM_ABOVE_FLOOR, c.drop, c.grid) == []

    def test_tilted_head_does_not_create_phantom_drops(self):
        hud, out = run_frames(floor_only(), n=30, pitch_deg=35.0, roll_deg=6.0, noise=1.0)
        assert out.drops == []
        assert not any(c.kind == CueKind.DROP for c in out.cues)


class TestTTC:
    def test_head_on_collision(self):
        ttc, d_cpa, _ = ttc_to_radius(np.array([0.0, 4.0]), np.array([0.0, -1.0]), 0.45)
        assert abs(ttc - 3.55) < 0.05 and d_cpa < 0.01

    def test_passing_person_never_collides(self):
        ttc, d_cpa, _ = ttc_to_radius(np.array([1.5, 4.0]), np.array([0.0, -1.0]), 0.45)
        assert math.isinf(ttc) and d_cpa > 1.0

    def test_receding_is_safe(self):
        ttc, _, _ = ttc_to_radius(np.array([0.0, 2.0]), np.array([0.0, 0.5]), 0.45)
        assert math.isinf(ttc)


# ----------------------------------------------------------------------------- audio

class TestAudio:
    def test_itd_sign(self):
        h = ParametricHRTF(24000)
        ir = h.get_ir(60.0)       # source on the RIGHT
        onset = [int(np.argmax(np.abs(ch) > 0.2 * np.abs(ch).max())) for ch in ir]
        assert onset[1] < onset[0], "right ear must lead for a source on the right"
        assert np.sum(ir[1] ** 2) > np.sum(ir[0] ** 2), "right ear must be louder (head shadow)"

    def test_front_is_symmetric(self):
        ir = ParametricHRTF(24000).get_ir(0.0)
        assert np.allclose(ir[0], ir[1], atol=1e-4)

    def test_limiter_ceiling(self):
        lim = Limiter(-1.0)
        x = np.random.default_rng(0).normal(0, 3.0, (24000, 2)).astype(np.float32)
        y = lim.process(x)
        assert np.abs(y).max() <= 10 ** (-1 / 20) + 1e-6

    def test_silence_when_no_cues(self):
        r = SpatialRenderer(AudioConfig())
        assert np.abs(r.render([], 1600)).max() == 0.0

    def test_renderer_never_exceeds_ceiling_or_budget(self):
        r = SpatialRenderer(AudioConfig(), max_sounds=2)
        cues = [Cue(CueKind.STOP, "a", 0, gain=1.0, pulse_hz=6, timbre="stop"),
                Cue(CueKind.DROP, "b", 30, gain=1.0, pulse_hz=2, timbre="sweep"),
                Cue(CueKind.CAUTION, "c", -30, gain=1.0, pulse_hz=4)]
        peak = 0.0
        for _ in range(30):
            peak = max(peak, float(np.abs(r.render(cues, 1600)).max()))
        assert peak <= 10 ** (-1 / 20) + 1e-6
        assert max(r.voices_hist) <= 2 if hasattr(r, "voices_hist") and r.voices_hist else True

    def test_spatial_cue_is_louder_in_correct_ear(self):
        r = SpatialRenderer(AudioConfig())
        x = np.concatenate([r.render([Cue(CueKind.CAUTION, "k", -60.0, pulse_hz=4)], 1600) for _ in range(15)])
        assert np.sum(x[:, 0] ** 2) > 1.5 * np.sum(x[:, 1] ** 2), "cue on the left must be louder in the left ear"


# ----------------------------------------------------------------------------- governor

def _track(tid, x, y, vx=0.0, vy=-1.0, tier=Tier.CAUTION, band=1, structure=False):
    tr = Track(id=tid, pos=np.array([x, y]), vel=np.array([vx, vy]), nearest=np.array([x, y]), radius=0.25,
               band=band, min_h=0.0, max_h=1.7, hits=5, structure=structure)
    tr.tier = tier
    tr.ttc = math.hypot(x, y) / 1.0
    return tr


class TestGovernor:
    def gov(self):
        return Governor(GovernorConfig(), TTCConfig())

    def test_silence_by_default(self):
        g = self.gov()
        for k in range(30):
            cues, hap = g.step(k / 15, [], [], None, True)
            assert cues == []
        assert all(v == 0 for v in hap.values())

    def test_never_more_than_two_sounds(self):
        g = self.gov()
        tracks = [_track(i, -1.5 + 0.5 * i, 1.5 + 0.3 * i, tier=Tier(1 + i % 3)) for i in range(8)]
        drops = [DropOff(az_deg=20.0, dist_m=1.2, depth_m=0.17)]
        g.push_speech(0.0, "Glass door ahead", 0.0)
        for k in range(60):
            cues, _ = g.step(k / 15, tracks, drops, None, True)
            assert len(cues) <= 2

    def test_priority_drop_and_stop_win(self):
        g = self.gov()
        tracks = [_track(1, 0.0, 0.5, tier=Tier.STOP), _track(2, 1.0, 2.0, tier=Tier.CAUTION),
                  _track(3, -1.0, 3.0, tier=Tier.SOFT)]
        drops = [DropOff(az_deg=0.0, dist_m=1.0, depth_m=0.5)]
        cues, hap = [], {}
        for k in range(10):
            cues, hap = g.step(k / 15, tracks, drops, None, True)
        kinds = {c.kind for c in cues}
        assert kinds == {CueKind.DROP, CueKind.STOP}
        assert hap.get("drop", 0) > 0

    def test_sensor_loss_is_announced(self):
        g = self.gov()
        cues = []
        for k in range(5):                  # < 0.5 s: a single dropped frame is not announced
            cues, _ = g.step(k / 15, [], [], None, False)
        assert not cues
        for k in range(5, 15):
            cues, _ = g.step(k / 15, [], [], None, False)
        assert any(c.kind == CueKind.SENSOR for c in cues)

    def test_min_on_time_no_flicker(self):
        g = self.gov()
        tr = [_track(1, 0.3, 2.0)]
        g.step(0.0, tr, [], None, True)
        on = g.step(1 / 15, tr, [], None, True)[0]
        assert on
        # the object vanishes for one frame: cue must hold (min on-time 0.8 s)
        held = g.step(2 / 15, [], [], None, True)[0]
        assert held and held[0].key == on[0].key

    def test_habituation_lowers_gain(self):
        g = self.gov()
        tr = [_track(1, 0.3, 2.0, tier=Tier.SOFT)]
        first = None
        last = None
        for k in range(120):
            cues, _ = g.step(k / 15, tr, [], None, True)
            if cues:
                first = first or cues[0]
                last = cues[0]
        assert last.gain < first.gain * 0.75

    def test_speech_is_short_and_ducked_by_danger(self):
        g = self.gov()
        g.push_whispers(0.0, [VLMTag(label="Wet floor sign ahead now please", az_deg=0.0)])
        said = []
        for k in range(8):
            cues, _ = g.step(k / 15, [], [], None, True)
            said += [c for c in cues if c.kind == CueKind.SPEECH]
        assert said and len(said[0].text.split()) <= GovernorConfig().speech_max_words
        cues, _ = g.step(9 / 15, [_track(1, 0.0, 0.5, tier=Tier.STOP)], [], None, True)
        assert not any(c.kind == CueKind.SPEECH for c in cues), "danger must cut speech"


# ----------------------------------------------------------------------------- VLM gate

def _grid(dist=3.0, conf=1.0, frag=0.0):
    return SectorGrid(dist=np.full((3, 5), dist), conf=np.full(5, conf), frag=np.full(5, frag),
                      ttc=np.full((3, 5), np.inf))


class TestVLMGate:
    def test_quiet_on_stable_scene(self):
        gate = VLMGate(VLMConfig())
        assert all(gate.update(k / 15, _grid()) is None for k in range(300))

    def test_glass_trigger_fires_once(self):
        gate = VLMGate(VLMConfig())
        fires = [gate.update(k / 15, _grid(2.0, conf=0.5, frag=0.3)) for k in range(60)]
        fired = [f for f in fires if f is not None]
        assert len(fired) == 1 and fired[0].reason == "suspicious_surface"

    def test_new_space_after_settling(self):
        gate = VLMGate(VLMConfig())
        for k in range(40):
            gate.update(k / 15, _grid(1.5))
        t = None
        for k in range(40, 50):
            t = t or gate.update(k / 15, _grid(np.inf))
        assert t is not None and t.reason == "new_space"

    def test_query_and_rate_limit(self):
        cfg = VLMConfig()
        gate = VLMGate(cfg)
        n = 0
        for k in range(15 * 60):
            if k % 15 == 0:
                gate.request_query()
            n += gate.update(k / 15, _grid()) is not None
        assert n <= 60 and n >= 20     # manual queries: at most ~1/s
        gate = VLMGate(cfg)
        n_auto = 0
        for k in range(15 * 60):        # flickering glass all minute long
            g = _grid(2.0, conf=0.5, frag=0.3) if (k // 5) % 2 else _grid()
            n_auto += gate.update(k / 15, g) is not None
        assert n_auto <= cfg.max_calls_per_min

    @pytest.mark.parametrize("text,expect", [
        ('{"tags":[{"label":"Glass door ahead","az":5,"el":0}]}', ["Glass door ahead"]),
        ('Sure! [{"label":"Wet floor sign on your left side now","az":-40}]', ["Wet floor sign on"]),
        ('```json\n{"tags":[{"label":"Stairs down","az":"bad"}]}\n```', ["Stairs down"]),
        ("no json here", []),
        ('{"tags":[{"label":"a"},{"label":"b"},{"label":"c"}]}', ["a", "b"]),
    ])
    def test_parse_tags(self, text, expect):
        assert [t.label for t in parse_tags(text)] == expect


# ----------------------------------------------------------------------------- integration

def test_hud_reports_person_ahead_and_silence_on_empty_floor():
    _, out = run_frames(floor_only(), n=30, noise=1.0)
    assert out.cues == []
    w = World()
    w.boxes.append(Box((-0.25, 1.6, 0), (0.25, 1.9, 1.75), "obstacle"))
    _, out = run_frames(w, n=30)
    assert out.tracks and min(t.dist for t in out.tracks) < 2.0


def test_reflex_latency_budget():
    w = SCENARIOS["dense_crowd"].build(np.random.default_rng(0))
    hud = SpatialHUD(HUDConfig(), vlm=None, render_audio=True)
    depth, accel, intr, _ = snap(w, noise=1.0)
    ms = [hud.process(Frame(t=k / 15, depth=depth, accel=accel, gyro=np.zeros(3), intrinsics=intr)).telemetry.t_reflex_ms
          for k in range(40)]
    assert np.percentile(ms[5:], 95) < 50.0


def test_determinism():
    a = run_episode("crossing", "ours", seed=4, duration=8.0).metrics
    b = run_episode("crossing", "ours", seed=4, duration=8.0).metrics
    for k in ("collisions", "progress", "busy_frac", "onsets_per_min"):
        assert a[k] == b[k]


def test_process_vlm_shared_memory_roundtrip():
    from spatial_hud.vlm_gate.clients import VLMRequest
    from spatial_hud.vlm_gate.worker import ProcessVLM
    cfg = VLMConfig()
    cfg.backend = "mock"
    cfg.sim_latency_s = (0.05, 0.1)
    vlm = ProcessVLM(cfg, (24, 32, 3))
    try:
        vlm.publish_rgb(np.full((24, 32, 3), 7, np.uint8), 0.0)
        vlm.submit(VLMRequest(t=0.0, reason="query", az_hint=0.0, rgb=None, depth_summary={},
                              truth={"labels": [{"vlm": "Glass door", "az": 3.0, "el": 0.0, "dist": 2.0}]}))
        import time
        tags = []
        t0 = time.time()
        while time.time() - t0 < 20 and vlm.calls == 0:
            tags += vlm.poll(0.0)
            time.sleep(0.05)
        assert vlm.calls == 1 and vlm.errors == 0
    finally:
        vlm.close()


def test_orbbec_missing_sdk_is_a_clean_error(monkeypatch):
    import builtins
    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "pyorbbecsdk":
            raise ImportError("no sdk")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", fake)
    from spatial_hud.capture.orbbec import CameraNotFound, OrbbecSource
    with pytest.raises(CameraNotFound):
        OrbbecSource()


# ----------------------------------------------------------------------------- scenario matrix (slow)

SEEDS = (0, 1)


@pytest.fixture(scope="module")
def matrix():
    from multiprocessing import get_context

    from spatial_hud.benchmarks.run_benchmark import _job
    jobs = [(n, m, s) for n in SCENARIOS for m in ("ours", "scalar", "vlm_only") for s in SEEDS]
    with get_context("spawn").Pool(4) as p:
        res = p.map(_job, jobs)
    return {(n, m, s): met for n, m, s, met in res}


def _mean(matrix, scen, mode, key):
    return float(np.mean([matrix[(scen, mode, s)][key] for s in SEEDS]))


@pytest.mark.slow
class TestScenarioMatrix:
    def test_never_more_than_two_streams(self, matrix):
        for (n, m, s), met in matrix.items():
            if m == "ours":
                assert met["max_streams"] <= 2 and met["overload_frac"] == 0.0, (n, s)

    @pytest.mark.parametrize("scen", ["stairs_down", "curb", "mall_mix"])
    def test_no_falls(self, matrix, scen):
        for s in SEEDS:
            assert not matrix[(scen, "ours", s)]["fell"], (scen, s)

    def test_baselines_do_fall(self, matrix):
        """Sanity check that the drop scenarios are actually dangerous."""
        assert any(matrix[("stairs_down", m, s)]["fell"] for m in ("scalar", "vlm_only") for s in SEEDS)

    def test_reflex_under_50ms(self, matrix):
        for (n, m, s), met in matrix.items():
            if m == "ours":
                assert met["reflex_ms_p95"] < 50.0, (n, s, met["reflex_ms_p95"])

    def test_empty_corridor_is_quiet(self, matrix):
        for s in SEEDS:
            met = matrix[("empty_corridor", "ours", s)]
            assert met["busy_frac"] < 0.1 and met["words_per_min"] < 3 and met["collisions"] == 0

    def test_vlm_is_not_continuous(self, matrix):
        cap = VLMConfig().max_calls_per_min
        for (n, m, s), met in matrix.items():
            if m == "ours":
                # the gate enforces <= cap calls in any rolling 60 s window; user button presses always go through
                scn = SCENARIOS[n]
                assert met["vlm_calls"] <= cap * math.ceil(scn.duration / 60.0) + len(scn.query_at), (n, s)
        ours = np.mean([met["tokens_per_min"] for (n, m, s), met in matrix.items() if m == "ours"])
        narr = np.mean([met["tokens_per_min"] for (n, m, s), met in matrix.items() if m == "vlm_only"])
        assert ours < 0.25 * narr

    @pytest.mark.parametrize("scen", ["dense_crowd", "counterflow", "queue", "crossing", "noisy_sensor",
                                      "head_bob_strong", "camera_dropout"])
    def test_crowd_collisions_not_worse_than_baselines(self, matrix, scen):
        ours = _mean(matrix, scen, "ours", "collisions_moving")
        best_base = min(_mean(matrix, scen, m, "collisions_moving") for m in ("scalar", "vlm_only"))
        assert ours <= best_base + 0.5, (scen, ours, best_base)

    def test_total_collisions_lower_than_baselines(self, matrix):
        tot = {m: sum(_mean(matrix, n, m, "collisions_moving") for n in SCENARIOS) for m in ("ours", "scalar", "vlm_only")}
        assert tot["ours"] < 0.5 * min(tot["scalar"], tot["vlm_only"]), tot
