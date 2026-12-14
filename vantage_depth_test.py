#!/usr/bin/env python3
"""
vantage_depth_test.py - check the Orbbec Gemini 335L on its own (works over SSH, no screen needed).

Prints a few times a second:
  * the nearest thing on the LEFT / AHEAD / RIGHT, in metres
  * anything at HEAD height
  * a DROP-OFF warning when the floor ahead suddenly falls away (stairs down, a curb, a table edge)
  * head tilt from the camera's built-in IMU
  * frames per second

Optional: --motors buzzes the left/right vibration motors (GPIO17 / GPIO27) harder as things get closer.

Setup on the CM5 (once):
    echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="2bc5", MODE="0666"' | sudo tee /etc/udev/rules.d/99-obsensor.rules
    sudo udevadm control --reload-rules && sudo udevadm trigger      # then unplug/replug the camera
    python3 -m venv --system-site-packages ~/venv-vantage
    ~/venv-vantage/bin/pip install pyorbbecsdk2 numpy

Run:
    ~/venv-vantage/bin/python vantage_depth_test.py
    ~/venv-vantage/bin/python vantage_depth_test.py --motors
    ~/venv-vantage/bin/python vantage_depth_test.py --width 424 --height 240   # sees closer (~0.2 m), less detail
"""

from __future__ import annotations

import argparse
import math
import sys
import time

import numpy as np


def nearest_m(region: np.ndarray) -> float | None:
    """Robust 'closest thing' in a depth patch (mm): 5th percentile of valid pixels, in metres."""
    valid = region[region > 0]
    if valid.size < 0.02 * region.size:        # almost no depth here (glass, black, too close): unknown
        return None
    return float(np.percentile(valid, 5)) / 1000.0


def fmt(m: float | None) -> str:
    return "  ?  " if m is None else f"{m:4.2f}m"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--width", type=int, default=848)
    ap.add_argument("--height", type=int, default=480)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--near", type=float, default=0.4, help="metres: full-strength buzz at or below this")
    ap.add_argument("--far", type=float, default=2.0, help="metres: motors off beyond this")
    ap.add_argument("--drop", type=float, default=0.35,
                    help="drop-off if the floor ahead reads this much farther (fraction) than normal")
    ap.add_argument("--motors", action="store_true", help="drive left/right motors on GPIO17/GPIO27")
    ap.add_argument("--min-duty", type=float, default=0.35)
    ap.add_argument("--no-imu", action="store_true")
    args = ap.parse_args()

    try:
        from pyorbbecsdk import (Config, OBFormat, OBFrameAggregateOutputMode, OBSensorType, Pipeline)
    except ImportError:
        print("Orbbec SDK missing. Run:  ~/venv-vantage/bin/pip install pyorbbecsdk2 numpy", file=sys.stderr)
        return 2

    motors = {}
    if args.motors:
        from gpiozero import PWMOutputDevice
        motors = {"left": PWMOutputDevice(17, frequency=200), "right": PWMOutputDevice(27, frequency=200)}

    try:
        pipeline = Pipeline()
    except Exception as e:  # no camera / no permission
        print(f"Camera not found ({e}).\n"
              "  * is it plugged into a blue USB 3 port?   lsusb | grep -i 2bc5\n"
              "  * did you add the udev rule and replug it? (see the top of this file)", file=sys.stderr)
        return 1

    config = Config()
    profiles = pipeline.get_stream_profile_list(OBSensorType.DEPTH_SENSOR)
    try:
        depth_profile = profiles.get_video_stream_profile(args.width, args.height, OBFormat.Y16, args.fps)
    except Exception:
        depth_profile = profiles.get_default_video_stream_profile()
        print(f"{args.width}x{args.height}@{args.fps} not available, using the camera default", file=sys.stderr)
    config.enable_stream(depth_profile)

    imu = not args.no_imu
    if imu:
        try:
            config.enable_accel_stream()
            config.set_frame_aggregate_output_mode(OBFrameAggregateOutputMode.ANY_SITUATION)
        except Exception as e:
            print(f"IMU not enabled ({e}); continuing without tilt", file=sys.stderr)
            imu = False

    pipeline.start(config)
    print(f"Depth {depth_profile.get_width()}x{depth_profile.get_height()} @ {depth_profile.get_fps()} fps. "
          "Ctrl+C to stop.\n")

    floor_ref = None          # normal distance to the floor ahead, learnt while walking
    tilt = None
    frames, t0, last_print = 0, time.time(), 0.0

    def set_motor(name: str, dist: float | None) -> None:
        if name not in motors:
            return
        if dist is None or dist >= args.far:
            motors[name].value = 0.0
            return
        k = min(1.0, max(0.0, (args.far - dist) / (args.far - args.near)))
        motors[name].value = args.min_duty + (1 - args.min_duty) * k

    try:
        while True:
            fs = pipeline.wait_for_frames(200)
            if fs is None:
                continue
            if imu:
                a = fs.get_accel_frame()
                if a is not None:
                    # camera axes: x right, y down, z forward. Level camera -> gravity on y.
                    ax, ay, az = a.get_x(), a.get_y(), a.get_z()
                    tilt = math.degrees(math.atan2(az, -ay)) if (ax or ay or az) else None
            d = fs.get_depth_frame()
            if d is None:
                continue
            w, h = d.get_width(), d.get_height()
            raw = np.frombuffer(d.get_data(), dtype=np.uint16)
            if raw.size != w * h:
                continue
            mm = raw.reshape(h, w).astype(np.float32) * d.get_depth_scale()
            frames += 1

            band = mm[int(h * 0.25):int(h * 0.70)]               # body height
            left = nearest_m(band[:, : w // 3])
            ahead = nearest_m(band[:, w // 3: 2 * w // 3])
            right = nearest_m(band[:, 2 * w // 3:])
            head = nearest_m(mm[: int(h * 0.25), w // 4: 3 * w // 4])
            floor_patch = mm[int(h * 0.80): int(h * 0.95), 2 * w // 5: 3 * w // 5]
            fv = floor_patch[floor_patch > 0]
            floor = float(np.median(fv)) / 1000.0 if fv.size > 0.2 * floor_patch.size else None

            drop = False
            if floor is not None:
                if floor_ref is None:
                    floor_ref = floor
                elif floor > floor_ref * (1 + args.drop):
                    drop = True                                  # floor suddenly much farther away
                else:
                    floor_ref = 0.95 * floor_ref + 0.05 * floor  # slowly track normal walking
            elif floor_ref is not None:
                drop = True                                      # floor vanished (big drop or too dark/shiny)

            set_motor("left", min(filter(None, [left, ahead]), default=None) if left or ahead else None)
            set_motor("right", min(filter(None, [right, ahead]), default=None) if right or ahead else None)

            now = time.time()
            if now - last_print >= 0.25:
                fps = frames / (now - t0)
                frames, t0, last_print = 0, now, now
                warn = []
                if head is not None and head < 1.2:
                    warn.append(f"HEAD-HEIGHT obstacle {head:.2f}m")
                if drop:
                    warn.append("DROP-OFF AHEAD")
                tilt_s = f"{tilt:+5.1f}deg" if tilt is not None else "  n/a "
                print(f"L {fmt(left)} | AHEAD {fmt(ahead)} | R {fmt(right)} | head {fmt(head)} | "
                      f"floor {fmt(floor)} | tilt {tilt_s} | {fps:4.1f} fps  {'  '.join(warn)}", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        pipeline.stop()
        for m in motors.values():
            m.value = 0.0
            m.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
