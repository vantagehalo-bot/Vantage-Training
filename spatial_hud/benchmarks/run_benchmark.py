"""Headless benchmark: Ours vs Baseline A (VLM-only narration) vs Baseline B (depth-only scalar beeps).

Runs every scenario x mode x seed in a process pool and writes
  results.json      every episode's metrics
  results.md        per-scenario table (mean over seeds) + totals
  *.png             small-multiple bar charts (collisions, falls, saturation, progress, tokens)

Metrics
  collisions_moving   contacts while the user was walking (> 0.3 m/s) - the ones the HUD should prevent
  falls               stepped off a stair / curb edge
  busy_frac           fraction of time ANY sound is playing (channel saturation)
  acoustic_duty       fraction of time the ear is actually occupied (pulse duty, speech = 1)
  overload_frac       fraction of time > 2 simultaneous streams (the attention limit) - must be 0
  words_per_min       spoken words
  tokens_per_min      VLM tokens (Baseline A narrates continuously; ours wakes the VLM only when depth is unsure)
  energy_J_per_min    rough power model (constants below; an estimate, not a measurement)
"""

from __future__ import annotations

import json
import math
import os
import time
from multiprocessing import get_context
from typing import Dict, List, Optional

import numpy as np

MODES = ("ours", "scalar", "vlm_only")
MODE_LABEL = {"ours": "Ours (spatial HUD)", "scalar": "B: distance beeps", "vlm_only": "A: VLM narration"}
MODE_COLOR = {"ours": "#257de0", "scalar": "#f47230", "vlm_only": "#00b894"}

# ---- rough power model (documented estimates for a CM5 + Gemini 335L + Shokz) ----------------------------
P_CAMERA_W = 2.2            # Gemini 335L streaming depth+colour over USB (datasheet typical < 2.5 W)
P_CM5_ACTIVE_W = 4.5        # one CM5 core busy at full clock, incl. memory
CM5_SLOWDOWN = 2.5          # this container's x86 core is ~2-3x faster than a Cortex-A76 for numpy
E_VLM_CLOUD_J_PER_CALL = 1.5  # Wi-Fi upload of a ~60 kB JPEG + response
E_TTS_J_PER_WORD = 0.05
E_AUDIO_J_PER_S = 0.06      # Bluetooth A2DP streaming while a sound plays (Shokz side not counted)
FPS = 15.0


def energy_per_min(m: Dict, mode: str) -> float:
    e = P_CAMERA_W * 60.0 if mode in ("ours", "scalar") else P_CAMERA_W * 60.0 * 0.5  # A grabs ~1 fps colour
    if mode == "ours":
        e += P_CM5_ACTIVE_W * (m.get("reflex_ms_p50", 8.0) * CM5_SLOWDOWN / 1000.0) * FPS * 60.0
    elif mode == "scalar":
        e += P_CM5_ACTIVE_W * 0.002 * CM5_SLOWDOWN * FPS * 60.0
    e += E_VLM_CLOUD_J_PER_CALL * m.get("vlm_calls_per_min", 0.0)
    e += E_TTS_J_PER_WORD * m.get("words_per_min", 0.0)
    e += E_AUDIO_J_PER_S * 60.0 * m.get("busy_frac", 0.0)
    return float(e)


def _job(a):
    name, mode, seed = a
    from ..sim.episode import run_episode
    t0 = time.time()
    r = run_episode(name, mode, seed=seed)
    m = {k: v for k, v in r.metrics.items() if not isinstance(v, (list, dict))}
    m["falls"] = int(bool(m.get("fell")))
    m["energy_J_per_min"] = energy_per_min(m, mode)
    m["wall_s"] = time.time() - t0
    return name, mode, seed, m


AGG_KEYS = ("collisions_moving", "collisions", "falls", "near_misses", "progress", "busy_frac", "acoustic_duty",
            "overload_frac", "max_streams", "onsets_per_min", "words_per_min", "vlm_calls_per_min",
            "tokens_per_min", "energy_J_per_min", "reflex_ms_p95")


def aggregate(rows: List[dict]) -> Dict[str, Dict[str, Dict[str, float]]]:
    out: Dict[str, Dict[str, Dict[str, float]]] = {}
    for r in rows:
        out.setdefault(r["scenario"], {}).setdefault(r["mode"], {}).setdefault("_n", 0)
    for scen in out:
        for mode in out[scen]:
            sel = [r["metrics"] for r in rows if r["scenario"] == scen and r["mode"] == mode]
            agg = {"_n": len(sel)}
            for k in AGG_KEYS:
                v = [float(s[k]) for s in sel if k in s and s[k] is not None and not
                     (isinstance(s[k], float) and math.isnan(s[k]))]
                if v:
                    agg[k] = float(np.mean(v))
                    agg[k + "_max"] = float(np.max(v))
            out[scen][mode] = agg
    return out


def to_markdown(agg, seeds: int) -> str:
    cols = [("collisions_moving", "coll.", 1), ("falls", "falls", 2), ("progress", "progress", 2),
            ("busy_frac", "busy", 2), ("acoustic_duty", "duty", 2), ("overload_frac", ">2 str", 2),
            ("words_per_min", "words/min", 0), ("tokens_per_min", "tokens/min", 0), ("energy_J_per_min", "J/min", 0)]
    lines = [f"Mean over {seeds} seed(s). coll. = collisions while walking; busy = share of time any sound plays; "
             "duty = share of time the ear is occupied; >2 str = share of time over the 2-stream limit.", "",
             "| scenario | mode | " + " | ".join(c[1] for c in cols) + " |",
             "|---|---|" + "---|" * len(cols)]
    for scen, modes in agg.items():
        for mode in MODES:
            if mode not in modes:
                continue
            a = modes[mode]
            cells = [f"{a.get(k, float('nan')):.{p}f}" for k, _, p in cols]
            lines.append(f"| {scen} | {MODE_LABEL[mode]} | " + " | ".join(cells) + " |")
    lines += ["", "**Totals over all scenarios** (sum of per-scenario means for counts, mean for fractions)", "",
              "| mode | collisions | falls | mean busy | mean duty | max >2 streams | tokens/min | J/min |",
              "|---|---|---|---|---|---|---|---|"]
    for mode in MODES:
        vals = [m[mode] for m in agg.values() if mode in m]
        if not vals:
            continue
        lines.append(f"| {MODE_LABEL[mode]} | {sum(v.get('collisions_moving', 0) for v in vals):.1f} | "
                     f"{sum(v.get('falls', 0) for v in vals):.1f} | {np.mean([v.get('busy_frac', 0) for v in vals]):.2f} | "
                     f"{np.mean([v.get('acoustic_duty', 0) for v in vals]):.2f} | "
                     f"{max(v.get('overload_frac', 0) for v in vals):.2f} | "
                     f"{np.mean([v.get('tokens_per_min', 0) for v in vals]):.0f} | "
                     f"{np.mean([v.get('energy_J_per_min', 0) for v in vals]):.0f} |")
    return "\n".join(lines) + "\n"


def plot(agg, out_dir: str) -> List[str]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    panels = [("collisions_moving", "Collisions while walking (lower is better)"),
              ("falls", "Falls at drop-offs (lower is better)"),
              ("busy_frac", "Share of time a sound is playing (lower = less overload)"),
              ("progress", "Progress to goal (higher is better)")]
    scen = list(agg.keys())
    y = np.arange(len(scen))
    h = 0.26
    fig, axes = plt.subplots(1, len(panels), figsize=(4.2 * len(panels), 0.42 * len(scen) + 1.6), sharey=True)
    for ax, (k, title) in zip(axes, panels):
        for i, mode in enumerate(MODES):
            v = [agg[s].get(mode, {}).get(k, 0.0) for s in scen]
            ax.barh(y + (i - 1) * h, v, height=h - 0.04, color=MODE_COLOR[mode], label=MODE_LABEL[mode])
        ax.set_title(title, fontsize=9, color="#191919", loc="left")
        ax.grid(axis="x", color="#e5e5e5", lw=0.6)
        ax.set_axisbelow(True)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        ax.tick_params(labelsize=8, colors="#666666")
    axes[0].set_yticks(y)
    axes[0].set_yticklabels(scen)
    axes[0].invert_yaxis()
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=3, frameon=False, fontsize=9)
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    p1 = os.path.join(out_dir, "benchmark_safety_overload.png")
    fig.savefig(p1, dpi=110)
    plt.close(fig)

    # efficiency: tokens/min and energy per mode (mean over scenarios) - two separate panels, no dual axis
    fig, axes = plt.subplots(1, 2, figsize=(9, 2.6))
    for ax, (k, title) in zip(axes, [("tokens_per_min", "VLM tokens per minute"),
                                     ("energy_J_per_min", "Estimated energy, J per minute")]):
        vals = [np.mean([agg[s][m].get(k, 0.0) for s in scen if m in agg[s]]) for m in MODES]
        ax.barh(range(3), vals, color=[MODE_COLOR[m] for m in MODES], height=0.6)
        ax.set_yticks(range(3))
        ax.set_yticklabels([MODE_LABEL[m] for m in MODES], fontsize=8)
        ax.invert_yaxis()
        for i, v in enumerate(vals):
            ax.text(v, i, f" {v:.0f}", va="center", fontsize=8, color="#191919")
        ax.set_title(title, fontsize=9, loc="left")
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        ax.tick_params(labelsize=8, colors="#666666")
        ax.margins(x=0.18)
    fig.tight_layout()
    p2 = os.path.join(out_dir, "benchmark_efficiency.png")
    fig.savefig(p2, dpi=110)
    plt.close(fig)
    return [p1, p2]


def run(scenarios: Optional[List[str]] = None, seeds: int = 3, out_dir: str = "bench_out", workers: int = 4,
        modes=MODES, verbose: bool = True) -> dict:
    from ..sim.scenarios import SCENARIOS
    names = scenarios or list(SCENARIOS)
    os.makedirs(out_dir, exist_ok=True)
    jobs = [(n, m, s) for n in names for m in modes for s in range(seeds)]
    rows = []
    t0 = time.time()
    with get_context("spawn").Pool(max(1, workers)) as pool:
        for name, mode, seed, m in pool.imap_unordered(_job, jobs):
            rows.append(dict(scenario=name, mode=mode, seed=seed, metrics=m))
            if verbose:
                print(f"[{len(rows):3d}/{len(jobs)}] {name:18s} {mode:8s} s{seed} coll={m['collisions_moving']} "
                      f"fell={m['falls']} busy={m['busy_frac']:.2f} progress={m['progress']:.2f}", flush=True)
    rows.sort(key=lambda r: (names.index(r["scenario"]), MODES.index(r["mode"]), r["seed"]))
    agg = aggregate(rows)
    agg = {n: agg[n] for n in names if n in agg}
    with open(os.path.join(out_dir, "results.json"), "w") as fh:
        json.dump(dict(rows=rows, aggregate=agg, seeds=seeds, wall_s=time.time() - t0), fh, indent=1, default=float)
    md = to_markdown(agg, seeds)
    with open(os.path.join(out_dir, "results.md"), "w") as fh:
        fh.write(md)
    pngs = plot(agg, out_dir)
    if verbose:
        print(md)
        print("wrote", out_dir, *pngs)
    return agg


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenarios", default="")
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--out", default="bench_out")
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 2)
    a = ap.parse_args()
    run(a.scenarios.split(",") if a.scenarios else None, a.seeds, a.out, a.workers)
