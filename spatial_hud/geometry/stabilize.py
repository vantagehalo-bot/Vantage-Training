"""IMU ego-motion compensation: keep a gravity-aligned frame while the head bobs and tilts.

Camera frame (Orbbec): x right, y down, z forward.  At rest the accelerometer
measures the specific force, which points *up*; a level Gemini 335L reads
roughly (0, -9.8, 0).

Level frame (used by everything downstream): X right, Y forward, Z up, with
yaw following the head (sound is head-relative, so that is what we want).
"""

from __future__ import annotations

import math
from typing import Tuple

import numpy as np

G = 9.80665


def level_rotation(up_cam: np.ndarray) -> np.ndarray:
    """Rotation R with p_level = R @ p_cam for a given unit up-vector in camera coordinates."""
    z = up_cam / (np.linalg.norm(up_cam) + 1e-12)
    fwd = np.array([0.0, 0.0, 1.0]) - z[2] * z
    n = np.linalg.norm(fwd)
    if n < 1e-6:  # looking straight up/down: pick camera -y projected as forward
        fwd = np.array([0.0, -1.0, 0.0]) - z[1] * z
        n = np.linalg.norm(fwd)
    y = fwd / n
    x = np.cross(y, z)
    return np.stack([x, y, z])


def pitch_roll_from_up(up_cam: np.ndarray) -> Tuple[float, float]:
    """Pitch (+ = looking down) and roll (+ = right ear down) in degrees."""
    u = up_cam / (np.linalg.norm(up_cam) + 1e-12)
    pitch = math.degrees(math.atan2(-u[2], -u[1]))
    roll = math.degrees(math.atan2(-u[0], -u[1]))
    return pitch, roll


class AttitudeEstimator:
    """Complementary filter: gyro integration for fast motion, accel for drift correction.

    During walking the accelerometer also sees step impacts, so its correction weight
    drops when |accel| strays from g.
    """

    def __init__(self, gain: float = 0.04, init_up: Tuple[float, float, float] = (0.0, -1.0, 0.0)):
        self.gain = gain
        self.up = np.asarray(init_up, dtype=float)
        self.initialised = False
        self.yaw_rate = 0.0  # rad/s about level Z, used to de-rotate tracks

    def update(self, accel: np.ndarray, gyro: np.ndarray, dt: float) -> np.ndarray:
        accel = np.asarray(accel, dtype=float)
        gyro = np.asarray(gyro, dtype=float)
        an = np.linalg.norm(accel)
        if not self.initialised:
            if an > 1e-3:
                self.up = accel / an
            self.initialised = True
        else:
            # world vectors seen from a rotating camera move as du/dt = -w x u
            u_pred = self.up - np.cross(gyro, self.up) * dt
            u_pred /= np.linalg.norm(u_pred) + 1e-12
            if an > 1e-3:
                trust = math.exp(-((an - G) / 1.5) ** 2)
                k = self.gain * trust
                u = (1.0 - k) * u_pred + k * (accel / an)
                self.up = u / (np.linalg.norm(u) + 1e-12)
            else:
                self.up = u_pred
        R = level_rotation(self.up)
        self.yaw_rate = float((R @ gyro)[2])
        return R

    @property
    def pitch_roll(self) -> Tuple[float, float]:
        return pitch_roll_from_up(self.up)


class StepSpeedEstimator:
    """Walking speed from head bob (pedestrian dead-reckoning style).

    Vertical head acceleration oscillates at the step rate with an amplitude that grows with
    walking speed. ``scale`` maps the 1 s standard deviation of |a| - g to m/s and must be
    calibrated per wearer on the real device (walk 20 m at a known pace once).
    """

    def __init__(self, window_s: float = 1.0, scale: float = 1.6, max_speed: float = 1.8):
        self.window_s = window_s
        self.scale = scale
        self.max_speed = max_speed
        self.buf: list = []

    def update(self, t: float, accel: np.ndarray) -> float:
        self.buf.append((t, float(np.linalg.norm(accel)) - G))
        while self.buf and t - self.buf[0][0] > self.window_s:
            self.buf.pop(0)
        if len(self.buf) < 5:
            return 0.0
        sd = float(np.std([a for _, a in self.buf]))
        v = sd / self.scale
        return 0.0 if v < 0.15 else float(min(v, self.max_speed))
