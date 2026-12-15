"""Depth image -> level-frame point cloud, plus per-pixel ray geometry."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np


@dataclass
class Cloud:
    pts: np.ndarray        # (N, 3) level frame (X right, Y forward, Z up, origin at the camera)
    valid: np.ndarray      # (H, W) bool
    ray_az: np.ndarray     # (H, W) ray azimuth in degrees (level frame)
    ray_el: np.ndarray     # (H, W) ray elevation in degrees (level frame, + = up)
    pix_idx: np.ndarray    # (N,) flat pixel index of each point


_RAY_CACHE: dict = {}


def camera_rays(shape: Tuple[int, int], intr: Tuple[float, float, float, float]) -> np.ndarray:
    """Unit-depth rays (z = 1) in the camera frame, cached per (shape, intrinsics)."""
    key = (shape, tuple(round(v, 4) for v in intr))
    r = _RAY_CACHE.get(key)
    if r is None:
        h, w = shape
        fx, fy, cx, cy = intr
        u, v = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
        r = np.stack([(u - cx) / fx, (v - cy) / fy, np.ones_like(u)], axis=-1).astype(np.float32)
        _RAY_CACHE[key] = r
    return r


def downsample_depth(depth: np.ndarray, factor: int) -> np.ndarray:
    """Nearest-valid-ish min-pooling: keeps the closest valid return in each block (safe side)."""
    if factor <= 1:
        return depth
    h, w = depth.shape
    h2, w2 = h // factor, w // factor
    d = depth[: h2 * factor, : w2 * factor].reshape(h2, factor, w2, factor).astype(np.float32)
    d = np.where(d > 0, d, np.inf)
    m = d.min(axis=(1, 3))
    m[~np.isfinite(m)] = 0.0
    return m


def depth_to_cloud(
    depth: np.ndarray,
    intr: Tuple[float, float, float, float],
    R_level_from_cam: np.ndarray,
    max_range: float = 8.0,
) -> Cloud:
    rays = camera_rays(depth.shape, intr)
    R = R_level_from_cam.astype(np.float32)
    dirs = rays @ R.T                                  # (H, W, 3) level-frame direction per unit z
    valid = (depth > 0) & (depth < max_range)
    flat = np.flatnonzero(valid)
    pts = dirs.reshape(-1, 3)[flat] * depth.reshape(-1)[flat, None]
    dn = dirs / np.linalg.norm(dirs, axis=-1, keepdims=True)
    ray_az = np.degrees(np.arctan2(dn[..., 0], dn[..., 1]))
    ray_el = np.degrees(np.arcsin(np.clip(dn[..., 2], -1, 1)))
    return Cloud(pts=pts.astype(np.float32), valid=valid, ray_az=ray_az, ray_el=ray_el, pix_idx=flat)
