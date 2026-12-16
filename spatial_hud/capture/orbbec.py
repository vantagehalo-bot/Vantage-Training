"""Live Orbbec Gemini 335L source (pyorbbecsdk2) and .bag record / playback.

    pip install pyorbbecsdk2            # wheels for x86-64 and aarch64 (CM5)
    sudo cp 99-obsensor.rules /etc/udev/rules.d/   # or: SUBSYSTEM=="usb", ATTR{idVendor}=="2bc5", MODE="0666"

A capture thread reads the camera at its full rate (30 fps) and keeps only the newest depth
and colour frames, so a slow consumer never makes the camera fall behind. Depth 848x480 (Y16)
is min-pooled 4x to 212x120 for the reflex loop. Colour is kept as it arrives (usually MJPG)
and decoded only when someone asks for it: the live video view, or the whisper model.

    python -m spatial_hud.capture.orbbec      # which stream setups deliver depth on this machine
"""

from __future__ import annotations

import threading
import time
from typing import Iterator, Optional

import numpy as np

from ..datatypes import Frame
from ..geometry.pointcloud import downsample_depth


class CameraNotFound(RuntimeError):
    pass


class OrbbecSource:
    """Live Gemini 335L (or a .bag) as Frames for the reflex loop.

    The IMU runs at ~200 Hz and the video at 30 Hz, so most framesets carry only motion data;
    the capture thread drains them all. If no depth arrives for a few seconds it steps down to
    a simpler stream setup (no colour, then no IMU): some USB ports and firmware can't run them all.
    """

    LADDER = (dict(color=True, imu=True), dict(color=False, imu=True), dict(color=False, imu=False))
    NO_DEPTH_S = 3.0

    def __init__(self, width: int = 848, height: int = 480, fps: int = 30, downsample: int = 4,
                 color: bool = True, playback: str = "", record: str = "", ladder=None, verbose: bool = True):
        try:
            import pyorbbecsdk as ob
        except ImportError as e:  # pragma: no cover - depends on hardware SDK
            raise CameraNotFound("pyorbbecsdk is not installed: pip install pyorbbecsdk2") from e
        self.ob = ob
        self.size = (width, height, fps)
        self.downsample = downsample
        self.playback = playback
        self.record = record
        self.verbose = verbose
        self.record_dev = None
        self.pipe = None
        self.intr_full = None
        self.ladder = list(ladder or [c for c in self.LADDER if color or not c["color"]])
        self.step = 0
        self.t0 = time.monotonic()
        self.status = ""
        # shared with the capture thread
        self.cv = threading.Condition()
        self.last_accel = np.array([0.0, -9.81, 0.0])
        self.last_gyro = np.zeros(3)
        self.imu_fix = None
        self._imu_seen = []
        self._depth = None            # (seq, t, z_raw uint16 HxW, scale)
        self._color = None            # (seq, fmt, w, h, bytes)
        self._seq_d = self._seq_c = 0
        self._used_d = 0
        self._rgb_cache = (-1, None)
        self.thread = None
        self.running = False
        self._open()

    def _log(self, msg: str) -> None:
        if self.verbose:
            print(msg, flush=True)

    # ------------------------------------------------------------------ setup
    def _open(self) -> None:
        ob = self.ob
        opt = self.ladder[self.step]
        if self.playback:
            self.pipe = ob.Pipeline(ob.PlaybackDevice(self.playback))
        else:
            try:
                self.pipe = ob.Pipeline()
            except Exception as e:  # pragma: no cover
                raise CameraNotFound(f"No Orbbec camera found ({e}). Check the USB3 cable and udev rule, "
                                     "and close Orbbec Viewer or any other program using the camera.") from e
        cfg = ob.Config()
        w, h, fps = self.size
        dl = self.pipe.get_stream_profile_list(ob.OBSensorType.DEPTH_SENSOR)
        try:
            dprof = dl.get_video_stream_profile(w, h, ob.OBFormat.Y16, fps)
        except Exception:
            dprof = dl.get_default_video_stream_profile()
        cfg.enable_stream(dprof)
        self.color = False
        if opt["color"]:
            try:
                cl = self.pipe.get_stream_profile_list(ob.OBSensorType.COLOR_SENSOR)
                try:                                     # small MJPG decodes fastest
                    cprof = cl.get_video_stream_profile(1280, 720, ob.OBFormat.MJPG, fps)
                except Exception:
                    cprof = cl.get_default_video_stream_profile()
                cfg.enable_stream(cprof)
                self.color = True
            except Exception:
                self.color = False
        self.imu = False
        if opt["imu"]:
            try:
                cfg.enable_accel_stream()
                cfg.enable_gyro_stream()
                self.imu = True
            except Exception:
                self.imu = False
        try:
            cfg.set_frame_aggregate_output_mode(ob.OBFrameAggregateOutputMode.ANY_SITUATION)
        except Exception:
            pass
        self.pipe.start(cfg)
        if self.record and not self.playback and self.record_dev is None:
            self.record_dev = ob.RecordDevice(self.pipe.get_device(), self.record)
        self.last_depth_t = time.monotonic()
        self.got_depth = False
        self.status = "camera: depth" + (" + colour" if self.color else "") + (" + IMU" if self.imu else "")
        self._log(self.status)
        self.running = True
        self.thread = threading.Thread(target=self._capture, daemon=True, name="orbbec-capture")
        self.thread.start()

    def _close_pipe(self) -> None:
        self.running = False
        if self.thread is not None:
            self.thread.join(timeout=1.0)
        try:
            self.pipe.stop()
        except Exception:
            pass

    def _step_down(self) -> None:
        if self.step + 1 >= len(self.ladder):
            self.last_depth_t = time.monotonic()      # nothing simpler to try; keep waiting
            return
        self._log(f"no depth frames for {self.NO_DEPTH_S:.0f}s with {self.status}; trying a simpler setup")
        self._close_pipe()
        self.step += 1
        time.sleep(0.3)
        self._open()

    def _intrinsics(self, w: int, h: int):
        if self.intr_full is None:
            try:
                p = self.pipe.get_camera_param().depth_intrinsic
                self.intr_full = (p.fx, p.fy, p.cx, p.cy, p.width, p.height)
            except Exception:
                import math
                fx = (w / 2) / math.tan(math.radians(45))
                fy = (h / 2) / math.tan(math.radians(32.5))
                self.intr_full = (fx, fy, (w - 1) / 2, (h - 1) / 2, w, h)
        fx, fy, cx, cy, W, H = self.intr_full
        s = self.downsample
        return (fx * w / W / s, fy * h / H / s, (cx + 0.5) * w / W / s - 0.5, (cy + 0.5) * h / H / s - 0.5)

    # ------------------------------------------------------------------ capture thread
    def _capture(self) -> None:
        while self.running:
            try:
                fs = self.pipe.wait_for_frames(100)
            except Exception:
                time.sleep(0.02)
                continue
            if fs is None:
                continue
            self._take_imu(fs)
            try:
                d = fs.get_depth_frame()
                c = fs.get_color_frame() if self.color else None
            except Exception:
                continue
            if c is not None:
                try:
                    item = (c.get_format(), c.get_width(), c.get_height(), np.array(c.get_data(), copy=True))
                except Exception:
                    item = None
                if item is not None:
                    with self.cv:
                        self._seq_c += 1
                        self._color = (self._seq_c,) + item
            if d is not None:
                try:
                    w, h = d.get_width(), d.get_height()
                    z = np.frombuffer(d.get_data(), dtype=np.uint16).reshape(h, w).copy()
                    scale = d.get_depth_scale()
                except Exception:
                    continue
                with self.cv:
                    self._seq_d += 1
                    self._depth = (self._seq_d, time.monotonic() - self.t0, z, scale)
                    self.cv.notify_all()

    def _take_imu(self, fs) -> None:
        if not self.imu:
            return
        try:
            a = fs.get_accel_frame()
            g = fs.get_gyro_frame()
        except Exception:
            return
        if a is not None:
            self.last_accel = self._fix_accel(np.array([a.get_x(), a.get_y(), a.get_z()], float))
        if g is not None:
            self.last_gyro = np.array([g.get_x(), g.get_y(), g.get_z()], float)

    def _fix_accel(self, raw: np.ndarray) -> np.ndarray:
        """The reflex loop expects the camera frame (x right, y down, z forward) with the
        accelerometer reading about (0, -9.8, 0) when level. Firmware differs in sign (gravity vs
        reaction) and units (g vs m/s^2), so learn both from the first readings: the Halo starts
        roughly upright, so 'up' must be closest to -y."""
        if self.imu_fix is None:
            self._imu_seen.append(raw)
            if len(self._imu_seen) < 20:
                return np.array([0.0, -9.81, 0.0])
            m = np.mean(self._imu_seen, axis=0)
            n = float(np.linalg.norm(m))
            scale = 9.80665 if 0.5 < n < 2.0 else 1.0           # reported in g
            sign = -1.0 if m[1] > 0 else 1.0                     # reported gravity, not reaction
            self.imu_fix = (sign, scale)
            fixed = m * sign * scale
            self._log(f"IMU: raw {np.round(m, 2)} -> using {np.round(fixed, 2)} "
                      f"({'flipped' if sign < 0 else 'as is'}{', g -> m/s2' if scale != 1 else ''})")
            if abs(fixed[1]) < 0.7 * np.linalg.norm(fixed):
                self._log("IMU: the camera isn't upright, or its axes differ; start with the camera level "
                          "and lens facing forward")
        sign, scale = self.imu_fix
        return raw * sign * scale

    # ------------------------------------------------------------------ consumers
    def latest_rgb(self) -> Optional[np.ndarray]:
        """Newest colour picture as RGB, decoded once per camera frame however often it's asked for."""
        with self.cv:
            c = self._color
        if c is None:
            return None
        if self._rgb_cache[0] != c[0]:
            self._rgb_cache = (c[0], _decode(self.ob, *c[1:]))
        return self._rgb_cache[1]

    def read(self, timeout_ms: int = 200) -> Optional[Frame]:
        """The newest depth frame the loop hasn't seen yet (older ones are skipped, never queued)."""
        deadline = time.monotonic() + timeout_ms / 1000.0
        with self.cv:
            while (self._depth is None or self._depth[0] == self._used_d) and time.monotonic() < deadline:
                self.cv.wait(max(0.001, deadline - time.monotonic()))
            dep = self._depth if self._depth is not None and self._depth[0] != self._used_d else None
            if dep is not None:
                self._used_d = dep[0]
        accel, gyro = self.last_accel.copy(), self.last_gyro.copy()
        if dep is None:
            if time.monotonic() - self.last_depth_t > self.NO_DEPTH_S:
                self._step_down()
            return Frame(t=time.monotonic() - self.t0, depth=None, accel=accel, gyro=gyro, intrinsics=(1, 1, 0, 0))
        self.last_depth_t = time.monotonic()
        if not self.got_depth:
            self.got_depth = True
            self._log(f"depth frames arriving ({self.status})")
        _, t, z_raw, scale = dep
        h, w = z_raw.shape
        z = z_raw.astype(np.float32) * (scale / 1000.0)
        depth = downsample_depth(z, self.downsample)
        rgb = self.latest_rgb() if self.color else None
        return Frame(t=t, depth=depth, accel=accel, gyro=gyro, intrinsics=self._intrinsics(w, h), rgb=rgb)

    def frames(self) -> Iterator[Frame]:
        while True:
            yield self.read()

    def close(self) -> None:
        self._close_pipe()
        self.record_dev = None


def _decode(ob, fmt, w: int, h: int, data: np.ndarray) -> Optional[np.ndarray]:
    try:
        if fmt == ob.OBFormat.RGB:
            return data.reshape(h, w, 3)
        if fmt == ob.OBFormat.BGR:
            return data.reshape(h, w, 3)[:, :, ::-1]
        if fmt == ob.OBFormat.MJPG:
            try:
                import cv2                                     # several times faster than PIL
                bgr = cv2.imdecode(data.reshape(-1).view(np.uint8), cv2.IMREAD_COLOR)
                return None if bgr is None else bgr[:, :, ::-1]
            except ImportError:
                import io
                from PIL import Image
                return np.asarray(Image.open(io.BytesIO(data.tobytes())).convert("RGB"))
        if fmt == ob.OBFormat.YUYV:
            import cv2
            return cv2.cvtColor(data.reshape(h, w, 2), cv2.COLOR_YUV2RGB_YUY2)
    except Exception:
        return None
    return None


def diagnose(seconds: float = 3.0) -> None:
    """Which stream setups deliver depth (and colour) on this machine, and at what rate."""
    for opt in OrbbecSource.LADDER:
        name = "depth" + (" + colour" if opt["color"] else "") + (" + IMU" if opt["imu"] else "")
        try:
            src = OrbbecSource(ladder=[opt], verbose=False)
            src.NO_DEPTH_S = 1e9
            n = nd = 0
            t = time.monotonic()
            while time.monotonic() - t < seconds:
                f = src.read()
                n += 1
                nd += f.depth is not None
            rgb = src.latest_rgb()
            src.close()
            print(f"  {name:24s} depth {nd / seconds:5.1f} fps   colour {'yes ' + str(rgb.shape) if rgb is not None else 'no'}"
                  f"   accel {np.round(src.last_accel, 1)}")
        except Exception as e:  # noqa: BLE001
            print(f"  {name:24s} ERROR {type(e).__name__}: {e}")
        time.sleep(1.0)


if __name__ == "__main__":
    diagnose()
