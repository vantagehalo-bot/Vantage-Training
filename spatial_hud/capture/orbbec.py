"""Live Orbbec Gemini 335L source (pyorbbecsdk2) and .bag record / playback.

    pip install pyorbbecsdk2            # wheels for x86-64 and aarch64 (CM5)
    sudo cp 99-obsensor.rules /etc/udev/rules.d/   # or: SUBSYSTEM=="usb", ATTR{idVendor}=="2bc5", MODE="0666"

Depth 848x480 @ 30 fps (Y16) is min-pooled 4x to 212x120 for the reflex loop, which is
plenty for a 5x3 grid and keeps the CM5 well under the 50 ms budget. Colour (if enabled) is
software-aligned to depth by the SDK (D2C) and only ever goes to the whisper process.
"""

from __future__ import annotations

import time
from typing import Iterator, Optional

import numpy as np

from ..datatypes import Frame
from ..geometry.pointcloud import downsample_depth


class CameraNotFound(RuntimeError):
    pass


class OrbbecSource:
    """Live Gemini 335L (or a .bag) as Frames for the reflex loop.

    The IMU runs at ~200 Hz and the video at 30 Hz, so most framesets carry only motion data.
    read() therefore drains framesets until a depth frame arrives, keeping the newest IMU sample
    on the way. If no depth arrives for a few seconds it steps down to a simpler stream setup
    (no colour, then no IMU) - some USB ports and firmware can't run them all.

    Colour is only for the whisper model and the colour view, so it is decoded at most a few
    times a second; depth runs at the full camera rate.
    """
    COLOR_HZ = 4.0

    LADDER = (dict(color=True, align=False, imu=True),     # no D2C alignment: costly, and nothing needs it
              dict(color=False, align=False, imu=True),
              dict(color=False, align=False, imu=False))
    NO_DEPTH_S = 3.0

    def __init__(self, width: int = 848, height: int = 480, fps: int = 30, downsample: int = 4,
                 color: bool = True, playback: str = "", record: str = ""):
        try:
            import pyorbbecsdk as ob
        except ImportError as e:  # pragma: no cover - depends on hardware SDK
            raise CameraNotFound("pyorbbecsdk is not installed: pip install pyorbbecsdk2") from e
        self.ob = ob
        self.size = (width, height, fps)
        self.downsample = downsample
        self.playback = playback
        self.record = record
        self.record_dev = None
        self.pipe = None
        self.device = None
        self.intr_full = None
        self.last_accel = np.array([0.0, -9.81, 0.0])
        self.last_gyro = np.zeros(3)
        self.status = ""
        self.rgb = None
        self.rgb_t = 0.0
        self.imu_fix = None          # (axis map, scale) worked out from the first still readings
        self._imu_seen = []
        self.ladder = [c for c in self.LADDER if color or not c["color"]]
        self.step = 0
        self.t0 = time.monotonic()
        self._open()

    # ------------------------------------------------------------------ setup
    def _open(self) -> None:
        ob = self.ob
        opt = self.ladder[self.step]
        if self.playback:
            self.device = ob.PlaybackDevice(self.playback)
            self.pipe = ob.Pipeline(self.device)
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
                cfg.enable_stream(cl.get_default_video_stream_profile())
                if opt["align"]:
                    cfg.set_align_mode(ob.OBAlignMode.SW_MODE)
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
        self.status = "camera: depth" + (" + colour" if self.color else "") + \
            (" (aligned)" if self.color and opt["align"] else "") + (" + IMU" if self.imu else "")
        print(self.status, flush=True)

    def _step_down(self) -> None:
        if self.step + 1 >= len(self.ladder):
            self.last_depth_t = time.monotonic()      # nothing simpler to try; keep waiting
            return
        print(f"no depth frames for {self.NO_DEPTH_S:.0f}s with {self.status}; trying a simpler setup", flush=True)
        try:
            self.pipe.stop()
        except Exception:
            pass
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

    # ------------------------------------------------------------------ frames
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
            print(f"IMU: raw {np.round(m, 2)} -> using {np.round(fixed, 2)} "
                  f"({'flipped' if sign < 0 else 'as is'}{', g -> m/s2' if scale != 1 else ''})", flush=True)
            if abs(fixed[1]) < 0.7 * np.linalg.norm(fixed):
                print("IMU: the camera isn't upright, or its axes differ; start with the camera level "
                      "and lens facing forward", flush=True)
        sign, scale = self.imu_fix
        return raw * sign * scale

    def read(self, timeout_ms: int = 200) -> Optional[Frame]:
        deadline = time.monotonic() + timeout_ms / 1000.0
        d = c = None
        while d is None:
            left = int((deadline - time.monotonic()) * 1000)
            if left <= 0:
                break
            fs = self.pipe.wait_for_frames(max(1, min(left, 100)))
            if fs is None:
                continue
            self._take_imu(fs)
            d = fs.get_depth_frame()
            if self.color:
                c = fs.get_color_frame() or c
        t = time.monotonic() - self.t0
        if d is None:
            if time.monotonic() - self.last_depth_t > self.NO_DEPTH_S:
                self._step_down()
            return Frame(t=t, depth=None, accel=self.last_accel.copy(), gyro=self.last_gyro.copy(), intrinsics=(1, 1, 0, 0))
        self.last_depth_t = time.monotonic()
        if not self.got_depth:
            self.got_depth = True
            print(f"depth frames arriving ({self.status})", flush=True)
        w, h = d.get_width(), d.get_height()
        z = np.frombuffer(d.get_data(), dtype=np.uint16).reshape(h, w).astype(np.float32)
        z *= d.get_depth_scale() / 1000.0
        depth = downsample_depth(z, self.downsample)
        intr = self._intrinsics(w, h)
        if c is not None and time.monotonic() - self.rgb_t >= 1.0 / self.COLOR_HZ:
            self.rgb_t = time.monotonic()
            self.rgb = _color_to_rgb(self.ob, c)
        rgb = self.rgb
        return Frame(t=t, depth=depth, accel=self.last_accel.copy(), gyro=self.last_gyro.copy(), intrinsics=intr, rgb=rgb)

    def frames(self) -> Iterator[Frame]:
        while True:
            yield self.read()

    def close(self) -> None:
        if self.record_dev is not None:
            self.record_dev = None
        try:
            self.pipe.stop()
        except Exception:
            pass


def _color_to_rgb(ob, c) -> Optional[np.ndarray]:
    w, h = c.get_width(), c.get_height()
    data = np.asarray(c.get_data())
    fmt = c.get_format()
    try:
        if fmt == ob.OBFormat.RGB:
            return data.reshape(h, w, 3)
        if fmt == ob.OBFormat.MJPG:
            import io
            from PIL import Image
            return np.asarray(Image.open(io.BytesIO(data.tobytes())).convert("RGB"))
    except Exception:
        return None
    return None


def diagnose(seconds: float = 3.0) -> None:
    """python -m spatial_hud.capture.orbbec : which stream setups deliver depth on this machine."""
    import pyorbbecsdk as ob
    for opt in OrbbecSource.LADDER:
        name = "depth" + (" + colour" if opt["color"] else "") + (" (aligned)" if opt["align"] else "") + \
            (" + IMU" if opt["imu"] else "")
        try:
            src = OrbbecSource.__new__(OrbbecSource)
            src.ob, src.size, src.downsample, src.playback, src.record = ob, (848, 480, 30), 4, "", ""
            src.record_dev, src.intr_full, src.ladder, src.step = None, None, [opt], 0
            src.last_accel, src.last_gyro, src.t0 = np.array([0.0, -9.81, 0.0]), np.zeros(3), time.monotonic()
            src.NO_DEPTH_S = 1e9
            src._open()
            n = nd = nc = 0
            t = time.monotonic()
            while time.monotonic() - t < seconds:
                f = src.read()
                n += 1
                nd += f.depth is not None
                nc += f.rgb is not None
            src.close()
            print(f"  {name:32s} depth {nd}/{n}  colour {nc}/{n}   accel {np.round(src.last_accel, 1)}")
        except Exception as e:  # noqa: BLE001
            print(f"  {name:32s} ERROR {type(e).__name__}: {e}")
        time.sleep(1.0)


if __name__ == "__main__":
    diagnose()
