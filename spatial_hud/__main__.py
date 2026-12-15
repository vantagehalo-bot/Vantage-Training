"""Command line entry point.

    python -m spatial_hud --simulate                      # end-to-end demo in a crowded mall (video + audio)
    python -m spatial_hud --simulate --scenario stairs_down --out demo_out
    python -m spatial_hud --list-scenarios
    python -m spatial_hud --benchmark --seeds 3           # Ours vs Baseline A (VLM narration) vs B (beeps)
    python -m spatial_hud --realtime --source orbbec      # live Gemini 335L on the Halo (two processes)
    python -m spatial_hud --realtime --source bag:walk.bag
    python -m spatial_hud --realtime --source sim:counterflow --play   # sim through the real-time runner
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time


def _demo(args) -> int:
    import numpy as np

    from .audio_hrtf.renderer import AudioSink
    from .config import HUDConfig
    from .sim.episode import run_episode
    from .sim.scenarios import SCENARIOS
    from .sim.visualize import contact_sheet, render_video

    os.makedirs(args.out, exist_ok=True)
    cfg = HUDConfig()
    names = args.scenario.split(",")
    for name in names:
        if name not in SCENARIOS:
            print(f"unknown scenario {name!r}; try --list-scenarios")
            return 2
        scn = SCENARIOS[name]
        modes = ["ours"] + (["scalar", "vlm_only"] if args.compare else [])
        for mode in modes:
            t0 = time.time()
            res = run_episode(name, mode, seed=args.seed, cfg=cfg, fps=args.fps, duration=args.duration,
                              record=True, render_audio=(mode == "ours"), vlm_backend=args.vlm)
            base = os.path.join(args.out, f"{name}_{mode}")
            wav = None
            if res.audio is not None:
                sink = AudioSink(cfg.audio.sample_rate)
                sink.blocks = [res.audio]
                wav = base + ".wav"
                sink.save_wav(wav)
            world = scn.build(np.random.default_rng(args.seed))   # static geometry for the map
            label = {"ours": "OURS: spatial HUD", "scalar": "BASELINE B: distance beeps",
                     "vlm_only": "BASELINE A: VLM narration"}[mode]
            files = []
            if not args.no_video:
                files += render_video(res.frames, world, scn, base + ".mp4", label, fps=args.fps, audio_wav=wav,
                                      stride=args.stride, gif_path=base + ".gif" if args.gif else None)
            files.append(contact_sheet(res.frames, world, scn, base + "_sheet.png", label))
            m = {k: v for k, v in res.metrics.items() if not isinstance(v, list)}
            with open(base + "_metrics.json", "w") as fh:
                json.dump(m, fh, indent=1, default=float)
            files += [base + "_metrics.json"] + ([wav] if wav else [])
            print(f"\n== {name} [{mode}] ({time.time() - t0:.0f}s)")
            for k in ("collisions_moving", "fell", "near_misses", "progress", "busy_frac", "acoustic_duty",
                      "max_streams", "onsets_per_min", "words_per_min", "vlm_calls", "reflex_ms_p95"):
                if k in m:
                    v = m[k]
                    print(f"  {k:18s} {v:.3f}" if isinstance(v, float) else f"  {k:18s} {v}")
            if res.metrics.get("whispers"):
                print("  whispers:", "; ".join(res.metrics["whispers"][:6]))
            for f in files:
                print("  ->", f)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="spatial_hud", description="Zero-glance spatial audio HUD for the Vantage Halo")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--simulate", action="store_true", help="run a simulated scenario end to end and render a video")
    g.add_argument("--benchmark", action="store_true", help="headless benchmark: ours vs baselines over all scenarios")
    g.add_argument("--realtime", action="store_true", help="real-time two-process runner (camera, bag or sim)")
    g.add_argument("--list-scenarios", action="store_true")
    ap.add_argument("--scenario", default="mall_mix", help="scenario name(s), comma separated")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--seeds", type=int, default=3, help="benchmark: seeds per scenario")
    ap.add_argument("--duration", type=float, default=None, help="seconds (default: scenario length)")
    ap.add_argument("--fps", type=float, default=15.0)
    ap.add_argument("--out", default="hud_out")
    ap.add_argument("--vlm", default="mock", choices=["mock", "ollama", "gemini", "openai", "none"])
    ap.add_argument("--compare", action="store_true", help="--simulate: also render both baselines")
    ap.add_argument("--no-video", action="store_true")
    ap.add_argument("--gif", action="store_true")
    ap.add_argument("--stride", type=int, default=1, help="render every n-th frame")
    ap.add_argument("--source", default="sim:counterflow", help="realtime: orbbec | bag:<file> | sim:<scenario>")
    ap.add_argument("--play", action="store_true", help="realtime: play audio on the default output (Shokz)")
    ap.add_argument("--no-motors", action="store_true")
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 2)
    args = ap.parse_args(argv)

    if args.list_scenarios:
        from .sim.scenarios import SCENARIOS
        for n, s in SCENARIOS.items():
            print(f"{n:18s} {s.duration:4.0f}s  {s.description}")
        return 0
    if args.benchmark:
        from .benchmarks.run_benchmark import run as run_bench
        run_bench(scenarios=None if args.scenario == "mall_mix" else args.scenario.split(","),
                  seeds=args.seeds, out_dir=args.out, workers=args.workers)
        return 0
    if args.realtime:
        from .runtime.realtime import run_realtime
        os.makedirs(args.out, exist_ok=True)
        try:
            s = run_realtime(args.source, duration=args.duration or 30.0, vlm_backend=args.vlm, live_audio=args.play,
                             wav_path=os.path.join(args.out, "realtime.wav"), motors=not args.no_motors,
                             telemetry_csv=os.path.join(args.out, "telemetry.csv"))
        except Exception as e:
            from .capture.orbbec import CameraNotFound
            if isinstance(e, (CameraNotFound, ImportError)):
                print(f"camera unavailable: {e}\n(use --source sim:<scenario> or --simulate until the camera is attached)")
                return 3
            raise
        print(json.dumps(s, indent=1, default=float))
        return 0
    if args.simulate:
        return _demo(args)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
