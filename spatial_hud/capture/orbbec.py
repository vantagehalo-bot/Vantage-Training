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
    def __init__(self, width: int = 848, height: int = 480, fps: int = 30, downsample: int = 4,
                 color: bool = True, playback: str = "", record: str = ""):
        try:
            import pyorbbecsdk as ob
        except ImportError as e:  # pragma: no cover - depends on hardware SDK
            raise CameraNotFound("pyorbbecsdk is not installed: pip install pyorbbecsdk2") from e
        self.ob = ob
        self.downsample = downsample
        self.record_dev = None
        if playback:
            self.device = ob.PlaybackDevice(playback)
            self.pipe = ob.Pipeline(self.device)
        else:
            try:
                self.pipe = ob.Pipeline()
            except Exception as e:  # pragma: no cover
                raise CameraNotFound(f"No Orbbec camera found ({e}). Check the USB3 cable and udev rule.") from e
        cfg = ob.Config()
        dl = self.pipe.get_stream_profile_list(ob.OBSensorType.DEPTH_SENSOR)
        try:
            dprof = dl.get_video_stream_profile(width, height, ob.OBFormat.Y16, fps)
        except Exception:
            dprof = dl.get_default_video_stream_profile()
        cfg.enable_stream(dprof)
        self.color = False
        if color:
            try:
                cl = self.pipe.get_stream_profile_list(ob.OBSensorType.COLOR_SENSOR)
                cprof = cl.get_default_video_stream_profile()
                cfg.enable_stream(cprof)
                cfg.set_align_mode(ob.OBAlignMode.SW_MODE)
                self.color = True
            except Exception:
                self.color = False
        try:
            cfg.enable_accel_stream()
            cfg.enable_gyro_stream()
            self.imu = True
        except Exception:
            self.imu = False
        cfg.set_frame_aggregate_output_mode(ob.OBFrameAggregateOutputMode.ANY_SITUATION)
        self.pipe.start(cfg)
        if record and not playback:
            self.record_dev = ob.RecordDevice(self.pipe.get_device(), record)
        self.intr_full = None
        self.last_accel = np.array([0.0, -9.81, 0.0])
        self.last_gyro = np.zeros(3)
        self.t0 = time.monotonic()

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

    def read(self, timeout_ms: int = 200) -> Optional[Frame]:
        fs = self.pipe.wait_for_frames(timeout_ms)
        t = time.monotonic() - self.t0
        if fs is None:
            return Frame(t=t, depth=None, accel=self.last_accel, gyro=self.last_gyro, intrinsics=(1, 1, 0, 0))
        if self.imu:
            a = fs.get_accel_frame()
            g = fs.get_gyro_frame()
            if a is not None:
                self.last_accel = np.array([a.get_x(), a.get_y(), a.get_z()], float)
            if g is not None:
                self.last_gyro = np.array([g.get_x(), g.get_y(), g.get_z()], float)
        d = fs.get_depth_frame()
        depth = None
        intr = (1.0, 1.0, 0.0, 0.0)
        if d is not None:
            w, h = d.get_width(), d.get_height()
            z = np.frombuffer(d.get_data(), dtype=np.uint16).reshape(h, w).astype(np.float32)
            z *= d.get_depth_scale() / 1000.0
            depth = downsample_depth(z, self.downsample)
            intr = self._intrinsics(w, h)
        rgb = None
        if self.color:
            c = fs.get_color_frame()
            if c is not None:
                rgb = _color_to_rgb(self.ob, c)
        return Frame(t=t, depth=depth, accel=self.last_accel.copy(), gyro=self.last_gyro.copy(), intrinsics=intr, rgb=rgb)

    def frames(self) -> Iterator[Frame]:
        while True:
            yield self.read()

    def close(self) -> None:
        if self.record_dev is not None:
            del self.record_dev
        self.pipe.stop()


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
