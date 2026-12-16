"""Fast camera overlay for the test GUI (PIL only, ~5 ms per frame).

Draws on the depth image (or the colour image): the 5 azimuth sectors projected through the IMU
attitude, nearest distance per band, the IMU horizon, tracked objects coloured by risk tier,
drop-off edges, the free-path arrow and a banner for STOP / drop-off.
"""

from __future__ import annotations

import io
import math
import os
from functools import lru_cache
from typing import Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ..datatypes import CueKind, HUDOutput, Tier
from ..geometry.stabilize import level_rotation

TIER_RGB = {Tier.NONE: (190, 196, 204), Tier.SOFT: (242, 201, 76), Tier.CAUTION: (240, 138, 36), Tier.STOP: (229, 57, 53)}
DROP_RGB = (156, 39, 176)
FREE_RGB = (46, 204, 113)


@lru_cache(maxsize=8)
def font(size: int, bold: bool = False):
    try:
        import matplotlib
        name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
        return ImageFont.truetype(os.path.join(matplotlib.get_data_path(), "fonts", "ttf", name), size)
    except Exception:  # noqa: BLE001
        return ImageFont.load_default()


@lru_cache(maxsize=1)
def depth_lut() -> np.ndarray:
    try:
        import matplotlib
        cm = matplotlib.colormaps["turbo"]
        lut = (np.array([cm(1.0 - i / 255.0)[:3] for i in range(256)]) * 255).astype(np.uint8)
    except Exception:  # noqa: BLE001
        x = np.linspace(0, 1, 256)
        lut = (np.stack([1 - x, 0.5 + 0.5 * np.sin(np.pi * x), x], 1) * 255).astype(np.uint8)
    # soften towards the far end so near things pop
    return lut


def colorize_depth(depth: np.ndarray, max_m: float = 8.0) -> np.ndarray:
    idx = np.clip(depth / max_m * 255, 0, 255).astype(np.uint8)
    rgb = depth_lut()[idx]
    rgb[depth <= 0] = (28, 30, 36)
    return rgb


class Projector:
    """Level-frame point (X right, Y forward, Z up, metres; origin = camera) -> image pixel."""

    def __init__(self, up_cam: np.ndarray, intr: Tuple[float, float, float, float], scale: float):
        self.R = level_rotation(up_cam)       # p_level = R @ p_cam
        self.fx, self.fy, self.cx, self.cy = intr
        self.s = scale

    def __call__(self, X: float, Y: float, Z: float) -> Optional[Tuple[float, float]]:
        p = self.R.T @ np.array([X, Y, Z])
        if p[2] < 0.2:
            return None
        return ((self.fx * p[0] / p[2] + self.cx + 0.5) * self.s, (self.fy * p[1] / p[2] + self.cy + 0.5) * self.s)


def _label(d: ImageDraw.ImageDraw, xy, text, fill, size=13, bg=(17, 20, 24, 190), anchor="mm"):
    f = font(size, True)
    box = d.textbbox(xy, text, font=f, anchor=anchor)
    d.rounded_rectangle((box[0] - 5, box[1] - 3, box[2] + 5, box[3] + 3), radius=6, fill=bg)
    d.text(xy, text, font=f, fill=fill, anchor=anchor)


def render(depth: Optional[np.ndarray], rgb: Optional[np.ndarray], out: Optional[HUDOutput], up_cam: Optional[np.ndarray],
           intr, floor_h: float, view: str = "depth", width: int = 720) -> bytes:
    """Returns a JPEG."""
    if depth is None and rgb is None:
        img = Image.new("RGB", (width, width * 9 // 16), (28, 30, 36))
        d = ImageDraw.Draw(img)
        _label(d, (img.width / 2, img.height / 2), "NO CAMERA SIGNAL", (255, 255, 255), 22, bg=(229, 57, 53, 255))
        return _jpeg(img)
    base_shape = depth.shape if depth is not None else rgb.shape[:2]
    if view == "rgb" and rgb is not None:
        src = rgb
    elif depth is not None:
        src = colorize_depth(depth)
    else:
        src = rgb
    h0, w0 = base_shape
    s = width / w0
    img = Image.fromarray(src).resize((width, int(round(h0 * s))), Image.NEAREST if view != "rgb" else Image.BILINEAR)
    d = ImageDraw.Draw(img, "RGBA")
    W, H = img.size
    if out is None or up_cam is None or intr is None:
        return _jpeg(img)
    try:
        _draw_overlay(d, out, Projector(up_cam, intr, s), -floor_h, W, H)
    except Exception as e:  # noqa: BLE001 - the picture matters more than one bad box
        _label(d, (W / 2, 20), f"overlay error: {type(e).__name__}", (255, 255, 255), 12, bg=(229, 57, 53, 220))
    return _jpeg(img)


def _draw_overlay(d, out: HUDOutput, proj: "Projector", zf: float, W: int, H: int) -> None:

    # IMU horizon (dashed)
    pts = [proj(4.0 * math.sin(math.radians(a)), 4.0 * math.cos(math.radians(a)), 0.0) for a in range(-50, 51, 5)]
    pts = [p for p in pts if p is not None]
    for a, b in zip(pts[::2], pts[1::2]):
        d.line([a, b], fill=(255, 255, 255, 110), width=2)

    # sector boundaries projected from floor to head height at 3 m
    edges = (-27.0, -9.0, 9.0, 27.0)
    for e in edges:
        X, Y = 3.0 * math.sin(math.radians(e)), 3.0 * math.cos(math.radians(e))
        a, b = proj(X, Y, zf), proj(X, Y, zf + 2.1)
        if a and b:
            d.line([a, b], fill=(255, 255, 255, 120), width=1)

    # grid chips: nearest metres per band (H / T / F) for each sector
    if out.grid is not None:
        centres = (-36.0, -18.0, 0.0, 18.0, 36.0)
        for k, az in enumerate(centres):
            p = proj(3.0 * math.sin(math.radians(az)), 3.0 * math.cos(math.radians(az)), zf + 2.1)
            x = p[0] if p else (k + 0.5) * W / 5
            vals = []
            for b, nm in ((2, "H"), (1, "T"), (0, "F")):
                v = out.grid.dist[b, k]
                vals.append(f"{nm} {v:3.1f}" if np.isfinite(v) else f"{nm}  –")
            conf = out.grid.conf[k]
            col = (255, 214, 102) if conf < 0.8 else (235, 238, 242)
            f = font(11, True)
            txt = "\n".join(vals)
            box = d.multiline_textbbox((x, 8), txt, font=f, anchor="ma", spacing=1)
            d.rounded_rectangle((box[0] - 5, box[1] - 4, box[2] + 5, box[3] + 4), radius=6, fill=(17, 20, 24, 170))
            d.multiline_text((x, 8), txt, font=f, fill=col, anchor="ma", spacing=1)

    # drop-off edges
    for dr in out.drops:
        X, Y = dr.dist_m * math.sin(math.radians(dr.az_deg)), dr.dist_m * math.cos(math.radians(dr.az_deg))
        a = proj(X - 0.35 * math.cos(math.radians(dr.az_deg)), Y + 0.35 * math.sin(math.radians(dr.az_deg)), zf)
        b = proj(X + 0.35 * math.cos(math.radians(dr.az_deg)), Y - 0.35 * math.sin(math.radians(dr.az_deg)), zf)
        if a and b:
            d.line([a, b], fill=DROP_RGB + (255,), width=5)
            _label(d, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2 + 16), f"drop {dr.dist_m:.1f} m", (255, 255, 255), 12,
                   bg=DROP_RGB + (230,))

    # tracked objects
    for tr in out.tracks:
        if tr.structure and tr.tier == Tier.NONE:
            continue
        zc = zf + 0.5 * (tr.min_h + tr.max_h)
        p = proj(float(tr.nearest[0]), float(tr.nearest[1]), zc)
        if p is None or not (-20 < p[0] < W + 20 and -20 < p[1] < H + 20):
            continue
        top = proj(float(tr.nearest[0]), float(tr.nearest[1]), zf + tr.max_h)
        bot = proj(float(tr.nearest[0]), float(tr.nearest[1]), zf + max(0.0, tr.min_h))
        col = TIER_RGB[tr.tier]
        risky = tr.tier >= Tier.SOFT
        alpha = 255 if risky else 120          # people who are not a risk stay in the background
        if top and bot:
            hh = abs(bot[1] - top[1])
            ww = max(14.0, 0.45 * hh)
            y0, y1 = sorted((top[1], bot[1]))
            if y1 - y0 < 4:
                y0, y1 = p[1] - 8, p[1] + 8
            top = (top[0], y0)
            d.rounded_rectangle((p[0] - ww / 2, y0, p[0] + ww / 2, y1), radius=6, outline=col + (alpha,),
                                width=3 if tr.tier >= Tier.CAUTION else 2 if risky else 1)
            ly = top[1] - 12
        else:
            d.ellipse((p[0] - 8, p[1] - 8, p[0] + 8, p[1] + 8), outline=col + (alpha,), width=3 if risky else 1)
            ly = p[1] - 20
        if not risky and tr.dist > 2.5:
            continue
        txt = f"{tr.dist:.1f} m"
        if risky and math.isfinite(tr.ttc):
            txt += f" · {tr.ttc:.1f} s"
        _label(d, (p[0], max(70, ly)), txt, col if risky else (235, 238, 242), 12)

    # free-path arrow (bottom centre)
    if out.free is not None:
        bx, by = W / 2, H - 26
        a = math.radians(out.free.best_deg)
        L = 46
        tip = (bx + L * math.sin(a), by - L * math.cos(a))
        d.line([(bx, by), tip], fill=FREE_RGB + (255,), width=5)
        for da in (-0.5, 0.5):
            d.line([tip, (tip[0] - 13 * math.sin(a + da), tip[1] + 13 * math.cos(a + da))], fill=FREE_RGB + (255,), width=5)

    # banner
    kinds = {c.kind for c in out.cues}
    banner = None
    if CueKind.SENSOR in kinds:
        banner = ("CAMERA LOST", (120, 120, 120))
    elif CueKind.DROP in kinds:
        banner = ("DROP-OFF", DROP_RGB)
    elif CueKind.STOP in kinds:
        banner = ("STOP", TIER_RGB[Tier.STOP])
    if banner:
        _label(d, (W / 2, H - 70), banner[0], (255, 255, 255), 22, bg=banner[1] + (235,))


def _jpeg(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return buf.getvalue()
