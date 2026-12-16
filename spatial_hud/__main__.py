"""Command line entry point.

    python -m spatial_hud --app                           # web app: choose Wearer (voice only) or Test (overlay)
    python -m spatial_hud --app --mode wearer --source orbbec --play --host 0.0.0.0   # on the Halo
    python -m spatial_hud --wearer --source orbbec --play # Halo with no screen: talk to it (wake word "Vantage")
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
            res = run_episode(name, mode, seed=args.seed, cfg=cfg, fps=args.fps or 15.0, duration=args.duration,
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
                files += render_video(res.frames, world, scn, base + ".mp4", label, fps=args.fps or 15.0, audio_wav=wav,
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


def _fps(args, source: str) -> float:
    return args.fps or (15.0 if source.startswith("sim:") else 30.0)


def _app(args) -> int:
    from .app.engine import Engine
    from .app.server import serve
    source = args.source if args.source_set else "sim:" + (args.scenario if args.scenario_set else "mall_mix")
    try:
        eng = Engine(source=source, mode=args.mode or "test", vlm=args.vlm, chat=args.chat, chat_model=args.chat_model,
                     play_audio=args.play, motors=not args.no_motors, fps=_fps(args, source), region=args.region,
                     listen=args.vosk_model or os.environ.get("VOSK_MODEL", ""), step_m=args.step_length,
                     audio_device=args.audio_device).start()
    except Exception as e:  # noqa: BLE001
        print(f"cannot start source {source!r}: {e}\n(use --source sim:<scenario> until the camera is attached)")
        return 3
    try:
        serve(eng, args.host, args.port, fixed_mode=args.mode or "")
    finally:
        eng.stop()
    return 0


def _wearer_headless(args) -> int:
    """The Halo with no screen: spatial alerts + spoken conversation (mic via Vosk, or typed over SSH)."""
    import time as _t
    from .app.engine import Engine
    from .assistant.voice_in import KeyboardListener, VoskListener
    source = args.source if args.source_set else "sim:" + (args.scenario if args.scenario_set else "mall_mix")
    eng = Engine(source=source, mode="wearer", vlm=args.vlm, chat=args.chat, chat_model=args.chat_model,
                 play_audio=args.play, motors=not args.no_motors, fps=_fps(args, source), region=args.region,
                 step_m=args.step_length, audio_device=args.audio_device).start()

    printed = set()

    def on_text(text: str, voice: bool = False) -> None:
        n0 = len(eng.assistant.log)
        if voice:
            if eng.hear(text) is None:
                return                     # not for Vantage (no wake word, nearby conversation, own voice)
        else:
            eng.say(text)
        print(f"you> {text}")
        for turn in eng.assistant.log[n0:]:
            printed.add(id(turn))
            if turn.who == "vantage" and not turn.text.startswith("("):
                print(f"vantage> {turn.text}")

    listener = None
    if args.vosk_model or os.environ.get("VOSK_MODEL"):
        try:
            listener = VoskListener(lambda t: on_text(t, voice=True), args.vosk_model, wake_word=False).start()
            print('Listening. Say "Vantage, what\'s ahead?" (Ctrl+C to quit)')
        except Exception as e:  # noqa: BLE001
            print(f"microphone unavailable ({e}); type questions instead")
    if listener is None:
        KeyboardListener(on_text).start()
        print("Type a question and press Enter (Ctrl+C to quit). Try: what's ahead / is it clear / which way / help")
    if args.web:
        from .app.server import serve
        serve(eng, args.host, args.port, fixed_mode="wearer", block=False)
    try:
        while True:
            _t.sleep(0.2)
            for turn in list(eng.assistant.log):     # answers that arrive later (search results, chat model)
                if id(turn) not in printed:
                    printed.add(id(turn))
                    if turn.who == "vantage" and not turn.text.startswith("("):
                        print(f"vantage> {turn.text}")
    except KeyboardInterrupt:
        pass
    finally:
        eng.stop()
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="spatial_hud", description="Zero-glance spatial audio HUD for the Vantage Halo")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--simulate", action="store_true", help="run a simulated scenario end to end and render a video")
    g.add_argument("--benchmark", action="store_true", help="headless benchmark: ours vs baselines over all scenarios")
    g.add_argument("--realtime", action="store_true", help="real-time two-process runner (camera, bag or sim)")
    g.add_argument("--list-scenarios", action="store_true")
    g.add_argument("--app", action="store_true", help="web app with two modes: wearer (voice only) and test (overlay)")
    g.add_argument("--wearer", action="store_true", help="headless wearer mode: alerts + spoken conversation, no screen")
    ap.add_argument("--scenario", default="mall_mix", help="scenario name(s), comma separated")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--seeds", type=int, default=3, help="benchmark: seeds per scenario")
    ap.add_argument("--duration", type=float, default=None, help="seconds (default: scenario length)")
    ap.add_argument("--fps", type=float, default=None, help="loop rate (default 15 in the simulator, 30 on the camera)")
    ap.add_argument("--out", default="hud_out")
    ap.add_argument("--vlm", default="mock", choices=["mock", "ollama", "gemini", "openai", "none"])
    ap.add_argument("--compare", action="store_true", help="--simulate: also render both baselines")
    ap.add_argument("--no-video", action="store_true")
    ap.add_argument("--gif", action="store_true")
    ap.add_argument("--stride", type=int, default=1, help="render every n-th frame")
    ap.add_argument("--source", default="sim:counterflow", help="realtime: orbbec | bag:<file> | sim:<scenario>")
    ap.add_argument("--play", action="store_true", help="play audio on this computer (default output, or --audio-device)")
    ap.add_argument("--audio-device", default=os.environ.get("VANTAGE_AUDIO_DEVICE", ""),
                    help="part of the output device's name, e.g. shokz or openrun (see --list-audio)")
    ap.add_argument("--list-audio", action="store_true", help="list audio output devices and exit")
    ap.add_argument("--no-motors", action="store_true")
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 2)
    ap.add_argument("--mode", choices=["test", "wearer"], default=None, help="--app: open straight into one mode")
    ap.add_argument("--host", default="127.0.0.1", help="--app: 0.0.0.0 to open it from a phone on the same Wi-Fi")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--chat", default="none", choices=["none", "ollama", "gemini", "openai"],
                    help="optional chat model for open questions (built-in answers work offline)")
    ap.add_argument("--chat-model", default="")
    ap.add_argument("--vosk-model", default="",
                    help="offline speech-recognition model folder: hands-free microphone for --wearer and --app")
    ap.add_argument("--step-length", type=float, default=None,
                    help="the wearer's step in metres (default 0.7, an average adult step); distances are spoken in steps")
    ap.add_argument("--region", default=os.environ.get("VANTAGE_REGION", ""),
                    help="country code for the crisis line the companion offers (in, us, uk, ie, ca, au)")
    ap.add_argument("--web", action="store_true", help="--wearer: also serve the minimal wearer page")
    argv_list = sys.argv[1:] if argv is None else list(argv)
    args = ap.parse_args(argv_list)
    args.source_set = any(a == "--source" or a.startswith("--source=") for a in argv_list)
    args.scenario_set = any(a == "--scenario" or a.startswith("--scenario=") for a in argv_list)

    if args.list_audio:
        import sounddevice as sd
        names = [d["name"] for d in sd.query_devices() if d["max_output_channels"] >= 2]
        for n in dict.fromkeys(names):
            print(f"  {n}")
        print('use a word from the name: --audio-device shokz')
        return 0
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
    if args.app:
        return _app(args)
    if args.wearer:
        return _wearer_headless(args)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
