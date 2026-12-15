"""Render a recorded episode: top-down map, the camera's depth view with the 5x3 grid, and
"what the user hears" (cue positions around the head, haptic motors, spoken whispers).

Writes an MP4 (with the binaural audio muxed in when available) and/or a GIF, plus a PNG
contact sheet of key moments.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import tempfile
from typing import List, Optional

import numpy as np

KIND_COLORS = {
    "SENSOR": "#888888", "DROP": "#8e44ad", "STOP": "#e74c3c", "HEAD": "#f39c12", "CAUTION": "#e67e22",
    "SOFT": "#f1c40f", "OBSTACLE": "#95a5a6", "BEACON": "#2ecc71", "SPEECH": "#3498db",
}
TIER_COLORS = {0: "#7f8c8d", 1: "#f1c40f", 2: "#e67e22", 3: "#e74c3c"}


def _setup():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def draw_frame(fig, snap: dict, world, scn, mode_label: str, trail: np.ndarray) -> None:
    from matplotlib.patches import Circle, Polygon, Rectangle, Wedge
    fig.clear()
    gs = fig.add_gridspec(2, 3, width_ratios=[1.15, 0.95, 0.95], height_ratios=[1.0, 1.0], wspace=0.12, hspace=0.28,
                          left=0.035, right=0.99, top=0.93, bottom=0.04)
    ax_map = fig.add_subplot(gs[:, 0])
    ax_depth = fig.add_subplot(gs[0, 1:])
    ax_ear = fig.add_subplot(gs[1, 1], projection="polar")
    ax_txt = fig.add_subplot(gs[1, 2])

    u = snap["user"]
    # ------------------------------------------------------------- map
    R = 7.0
    ax_map.set_xlim(u[0] - R, u[0] + R)
    ax_map.set_ylim(u[1] - 3.0, u[1] + 2 * R - 3.0)
    ax_map.set_aspect("equal")
    ax_map.set_facecolor("#1e1f26")
    for f in world.floors:
        ax_map.add_patch(Rectangle((f.x0, f.y0), f.x1 - f.x0, f.y1 - f.y0, color="#5b2c6f" if f.z < -0.05 else "#444",
                                   alpha=0.5 + min(0.4, -f.z), lw=0))
    for b in world.boxes:
        col = {"glass": "#5dade2", "overhang": "#f5b041", "wall": "#aab7b8", "obstacle": "#7dcea0"}.get(b.kind, "#aaa")
        ax_map.add_patch(Rectangle((b.lo[0], b.lo[1]), b.hi[0] - b.lo[0], b.hi[1] - b.lo[1], color=col,
                                   alpha=0.45 if b.kind == "glass" else 0.9, lw=0))
    for p, r in zip(snap["peds"], snap["ped_r"]):
        ax_map.add_patch(Circle(p, r, color="#ec7063", alpha=0.85, lw=0))
    if len(trail) > 1:
        ax_map.plot(trail[:, 0], trail[:, 1], color="#5dade2", lw=1, alpha=0.6)
    yaw = snap["cam_yaw"]
    fov = Wedge(u, 6.0, math.degrees(yaw) - 45, math.degrees(yaw) + 45, color="#ffffff", alpha=0.07)
    ax_map.add_patch(fov)
    ax_map.add_patch(Circle(u, 0.25, color="#5dade2", lw=0))
    hx, hy = math.cos(snap["yaw"]), math.sin(snap["yaw"])
    ax_map.plot([u[0], u[0] + 0.6 * hx], [u[1], u[1] + 0.6 * hy], color="white", lw=2)
    gx, gy = scn.goal
    ax_map.plot(gx, gy, marker="*", color="#2ecc71", ms=14)
    # tracks (only risky ones are coloured) and cue rays
    for nearest, vel, tier, tid, structure in snap.get("tracks", []):
        # level frame (X right, Y fwd) -> world
        wx = u[0] + nearest[1] * math.cos(yaw) + nearest[0] * math.sin(yaw)
        wy = u[1] + nearest[1] * math.sin(yaw) - nearest[0] * math.cos(yaw)
        if tier > 0:
            ax_map.plot(wx, wy, "o", ms=5, color=TIER_COLORS[tier], mec="white", mew=0.5)
    for c in snap.get("cues", []):
        a = yaw - math.radians(c.az_deg)
        L = min(6.0, c.dist_m if math.isfinite(c.dist_m) else 3.0)
        col = KIND_COLORS[c.kind.name]
        ax_map.plot([u[0], u[0] + L * math.cos(a)], [u[1], u[1] + L * math.sin(a)], color=col, lw=2.5,
                    ls="--" if c.kind.name in ("BEACON", "SPEECH") else "-", alpha=0.9)
    ax_map.set_title(f"{scn.name}  [{mode_label}]  t={snap['t']:.1f}s", color="white", fontsize=10)
    ax_map.tick_params(colors="#aaa", labelsize=7)

    # ------------------------------------------------------------- depth + grid
    d = snap.get("depth")
    if d is not None:
        ax_depth.imshow(np.where(d > 0, d, np.nan), cmap="turbo_r", vmin=0.3, vmax=8.0, interpolation="nearest")
        h, w = d.shape
        fx = (w / 2) / math.tan(math.radians(45))
        for e in (-27.0, -9.0, 9.0, 27.0):
            x = (w - 1) / 2 + fx * math.tan(math.radians(e))
            ax_depth.axvline(x, color="white", lw=0.8, alpha=0.6)
        g = snap.get("grid")
        if g is not None:
            dist, conf, ttc = g
            centres = (-36.0, -18.0, 0.0, 18.0, 36.0)
            for s, az in enumerate(centres):
                x = (w - 1) / 2 + fx * math.tan(math.radians(az))
                lines = []
                for b, name in zip((2, 1, 0), ("H", "T", "F")):
                    v = dist[b, s]
                    lines.append(f"{name} {v:.1f}" if np.isfinite(v) else f"{name}  -")
                ax_depth.text(x, -1.5, "\n".join(lines), color="white", fontsize=6.5, ha="center", va="bottom",
                              family="monospace", bbox=dict(fc="black", alpha=0.75, lw=0, pad=1), clip_on=False)
                ax_depth.text(x, h - 3, f"c{conf[s]:.2f}", color="#f7dc6f" if conf[s] < 0.8 else "#aaa",
                              fontsize=6, ha="center", va="bottom")
        ax_depth.set_title("Gemini 335L depth (sim) + 5x3 grid: nearest m per Head/Torso/Floor band, c=confidence",
                           fontsize=8, pad=34)
    ax_depth.axis("off")

    # ------------------------------------------------------------- what the user hears
    ax_ear.set_theta_zero_location("N")
    ax_ear.set_theta_direction(-1)
    ax_ear.set_thetalim(-math.pi / 2, math.pi / 2)
    ax_ear.set_rlim(0, 3.2)
    ax_ear.set_rticks([1, 2, 3])
    ax_ear.set_yticklabels(["floor", "torso", "head"], fontsize=6)
    ax_ear.tick_params(labelsize=6)
    ax_ear.set_title("What the user hears (az = HRTF, ring = pitch band)", fontsize=8)
    for c in snap.get("cues", []):
        col = KIND_COLORS[c.kind.name]
        size = 60 + 260 * min(1.0, c.gain)
        ax_ear.scatter([math.radians(c.az_deg)], [1 + c.band], s=size, color=col, alpha=0.85, edgecolors="white")
        label = c.text if c.kind.name == "SPEECH" else c.kind.name.lower()
        ax_ear.text(math.radians(c.az_deg), 1 + c.band + 0.45, label, fontsize=6.5, ha="center", color=col)

    # ------------------------------------------------------------- text panel
    ax_txt.axis("off")
    lines = [f"mode: {mode_label}", f"speed {snap['speed']:.2f} m/s", f"collisions so far: {snap['collisions']}"]
    if snap.get("fell"):
        lines.append("FELL at a drop-off")
    hp = snap.get("haptics")
    if hp:
        lines.append("motors: " + "  ".join(f"{k}:{'#' if v > 0.4 else ('+' if v > 0 else '.')}" for k, v in hp.items()))
    if snap.get("free") is not None:
        lines.append(f"crowd density level: {snap['free'][3]}  free path: {snap['free'][2]:+.0f} deg")
    tel = snap.get("tel")
    if tel is not None:
        lines.append(f"reflex {tel.t_reflex_ms:.1f} ms (pc {tel.t_pointcloud_ms:.1f}, geo {tel.t_geometry_ms:.1f}, "
                     f"render {tel.t_hrtf_render_ms:.1f})")
        if tel.vlm_trigger:
            lines.append(f"VLM trigger: {tel.vlm_trigger}")
    if snap.get("pitch") is not None:
        lines.append(f"IMU pitch {snap['pitch']:.1f}  roll {snap['roll']:.1f}")
    if snap.get("narration"):
        lines.append("narration: " + snap["narration"][:60])
    if snap.get("whispers"):
        lines.append("whisper: " + ", ".join(snap["whispers"]))
    ax_txt.text(0, 1, "\n".join(lines), va="top", fontsize=7.5, family="monospace", transform=ax_txt.transAxes)
    ys = 0.34
    ax_txt.text(0, ys + 0.06, "cue legend (priority order)", fontsize=7, color="#555", transform=ax_txt.transAxes)
    for i, (k, col) in enumerate((k, c) for k, c in KIND_COLORS.items() if k != "OBSTACLE"):
        ax_txt.text((i % 2) * 0.5, ys - (i // 2) * 0.065, "\u25cf " + k.lower(), color=col, fontsize=7.5,
                    transform=ax_txt.transAxes)


def render_video(frames: List[dict], world, scn, out_path: str, mode_label: str = "ours",
                 fps: float = 15.0, audio_wav: Optional[str] = None, stride: int = 1, gif_path: Optional[str] = None,
                 dpi: int = 90) -> List[str]:
    plt = _setup()
    fig = plt.figure(figsize=(12, 6.2), facecolor="white")
    tmp = tempfile.mkdtemp(prefix="hudviz_")
    written = []
    trail = []
    try:
        for i, snap in enumerate(frames):
            trail.append(snap["user"])
            if i % stride:
                continue
            draw_frame(fig, snap, world, scn, mode_label, np.asarray(trail))
            fig.savefig(os.path.join(tmp, f"f{i // stride:05d}.png"), dpi=dpi)
        plt.close(fig)
        ff = shutil.which("ffmpeg")
        vfps = fps / stride
        if ff and out_path:
            cmd = [ff, "-y", "-loglevel", "error", "-framerate", f"{vfps}", "-i", os.path.join(tmp, "f%05d.png")]
            if audio_wav and os.path.exists(audio_wav):
                cmd += ["-i", audio_wav, "-c:a", "aac", "-b:a", "128k", "-shortest"]
            cmd += ["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-pix_fmt", "yuv420p", out_path]
            subprocess.run(cmd, check=True)
            written.append(out_path)
        if gif_path:
            from PIL import Image
            files = sorted(os.listdir(tmp))[:: max(1, int(round(vfps / 6)))]
            ims = [Image.open(os.path.join(tmp, f)).convert("P", palette=Image.ADAPTIVE, colors=128) for f in files]
            ims = [im.resize((im.width * 2 // 3, im.height * 2 // 3)) for im in ims]
            ims[0].save(gif_path, save_all=True, append_images=ims[1:], duration=int(1000 / 6), loop=0, optimize=True)
            written.append(gif_path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return written


def contact_sheet(frames: List[dict], world, scn, out_png: str, mode_label: str = "ours", n: int = 4) -> str:
    """Pick the busiest moments (most cues) plus the start and save a 2x2 sheet of full frames."""
    plt = _setup()
    import matplotlib.image as mpimg
    scores = [len(f.get("cues", [])) + 2 * any(c.kind.name in ("STOP", "DROP", "SPEECH") for c in f.get("cues", []))
              for f in frames]
    order = np.argsort(scores)[::-1]
    picks = sorted({int(i) for i in order[: n * 6]})
    # spread them out in time
    chosen = []
    for i in picks:
        if all(abs(frames[i]["t"] - frames[j]["t"]) > 2.0 for j in chosen):
            chosen.append(i)
    chosen = sorted(chosen[:n]) or [0]
    tmp = tempfile.mkdtemp(prefix="hudsheet_")
    paths = []
    for i in chosen:
        fig = plt.figure(figsize=(12, 6.2))
        trail = np.asarray([f["user"] for f in frames[: i + 1]])
        draw_frame(fig, frames[i], world, scn, mode_label, trail)
        p = os.path.join(tmp, f"{i}.png")
        fig.savefig(p, dpi=70)
        plt.close(fig)
        paths.append(p)
    rows = int(math.ceil(len(paths) / 2))
    fig, axes = plt.subplots(rows, 2 if len(paths) > 1 else 1, figsize=(18, 4.75 * rows))
    axes = np.atleast_1d(axes).ravel()
    for ax, p in zip(axes, paths):
        ax.imshow(mpimg.imread(p)); ax.axis("off")
    for ax in axes[len(paths):]:
        ax.axis("off")
    fig.tight_layout()
    fig.savefig(out_png, dpi=80)
    plt.close(fig)
    shutil.rmtree(tmp, ignore_errors=True)
    return out_png
