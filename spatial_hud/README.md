# spatial_hud: crowd navigation without sensory overload

A "zero-glance" spatial audio HUD for the Vantage Halo. It is built for a blind user walking
through a crowd: it stays silent unless something is actually on a collision course, says
*where* that something is (3D audio plus vibration), and never plays more than two sounds at once.

Hardware target:
- Orbbec Gemini 335L (depth + IMU)
- Raspberry Pi CM5
- Shokz bone-conduction headset (Bluetooth)
- 4 vibration motors

Until the camera is mounted, everything runs in a built-in simulator that renders Gemini-335L-like
depth and IMU data for 18 test scenarios.

![demo](docs/demo_mall_mix.png)

*Each frame of the demo video shows four panels:*
- *top-down map with the cue rays;*
- *the simulated 335L depth image with the 5×3 grid (nearest metres per head/torso/floor band and sector);*
- *"what the user hears": each sound's position around the head, with pitch rings for floor/torso/head;*
- *motors, crowd level, latency and the current VLM whisper.*

## Quick start

```bash
pip install -r requirements.txt          # numpy scipy matplotlib pillow pytest (+ ffmpeg, espeak-ng from apt)

python -m spatial_hud --list-scenarios
python -m spatial_hud --simulate                         # mall_mix demo -> hud_out/*.mp4 (with binaural audio), sheet.png, wav
python -m spatial_hud --simulate --scenario dense_crowd,stairs_down --compare --gif   # also render both baselines
python -m spatial_hud --benchmark --seeds 3 --out bench_out   # ours vs baselines, every scenario (~4 min on 4 cores)
pytest -q tests/                                         # all tests incl. the full scenario matrix (~4 min)
pytest -q -m "not slow"                                  # 53 fast unit tests (~8 s)
```

Listen to the `.mp4` / `.wav` **with headphones**: the audio is binaural, so left/right is real.

### On the Halo, once the camera is plugged in

```bash
pip install pyorbbecsdk2 sounddevice gpiozero
python -m spatial_hud --realtime --source orbbec --play                  # live: camera -> Shokz + motors
python -m spatial_hud --realtime --source orbbec --vlm gemini --play     # + whispers (export GEMINI_API_KEY first)
python -m spatial_hud --realtime --source bag:walk1.bag                  # replay a recording from Orbbec Viewer
python -m spatial_hud --realtime --source sim:counterflow --no-motors    # same runner, simulated camera
```

Each run also writes `telemetry.csv`, with per-frame timings `t_capture`, `t_pointcloud`, `t_geometry`,
`t_governor`, `t_hrtf_render`, `t_reflex`, `vlm_trigger` and `t_vlm_roundtrip`.

Motor pins match `vantage_motors_test.py`: left GPIO17, right GPIO27, ahead GPIO22, drop GPIO23.

## The Vantage app: wearer mode and test mode

```bash
python -m spatial_hud --app                     # open http://127.0.0.1:8765 and choose a mode
python -m spatial_hud --app --mode wearer       # start straight in one mode (or --mode test)
python -m spatial_hud --app --source orbbec     # same app on the live Gemini 335L
python -m spatial_hud --app --host 0.0.0.0      # reach it from a phone on the same Wi-Fi
python -m spatial_hud --app --vosk-model ~/vosk-model-small-en-us-0.15   # hands-free mic on the device itself
python -m spatial_hud --wearer                  # no screen at all: speak (Vosk) or type, hear the answers
```

Both modes run the same system and can be switched with the tabs at the top, or by voice ("show the
test view" / "wearer view").

### Wearer mode: hands-free, voice only

The wearer has no keyboard and no screen, so everything works by voice. The page is only a companion
display for whoever is helping: a calm voice orb, one status sentence and live captions.

- **Talking to Vantage.** Say "Vantage" and then the question. After Vantage answers, you have 8 s to
  follow up without the wake word. During a personal conversation it keeps listening without the
  wake word.
- **Interrupting.** While Vantage is talking, only "stop / wait" or the wake word interrupt it. Its
  own voice and people talking nearby are ignored.
- **Navigation answers** come from the depth data, offline:
  - "what's ahead"
  - "is it clear"
  - "which way"
  - "how busy is it"
  - "any stairs"
  - "where's the door": it keeps looking and says "Found it"
  - "I'm lost"
- **Distances in steps, not metres.** Every distance said to the wearer is in walking steps: "one
  step away", "about 4 steps away", "clear for about 9 steps". The default step is 0.7 m, an
  average adult step. Change it with `--step-length 0.6` or `VANTAGE_STEP_M`, or by voice ("my steps
  are short / long", "count average steps"). Test mode shows both steps and metres.
- **Voice commands:**
  - "rest mode" / "pause guidance" and "let's go" / "resume";
  - "quiet mode";
  - "louder" / "softer";
  - "speak slower" / "speak faster";
  - "repeat";
  - "stop";
  - "go to sleep" (then "Vantage" wakes it);
  - "what time is it" / "what's the date";
  - "help".
- **A companion, not just a tool** (`assistant/companion.py`, works offline):
  - It notices how the wearer feels: lonely or left out, low, anxious, tired, angry, bored or happy.
  - It answers with empathy first, then offers something gentle: to talk, a guided breathing exercise or a fun fact.
  - It listens to follow-ups and, after a few turns, gently suggests calling someone they trust.
  - It remembers their name and is honest that it is not a person.
- **Safety.** Any mention of suicide or self-harm is always heard, even mid-sentence. Vantage stops
  what it is saying and answers with care and a crisis line for `--region` / `VANTAGE_REGION`:
  - `in`: Tele-MANAS 14416
  - `us` / `ca`: 988
  - `uk` / `ie`: Samaritans 116 123
  - `au`: Lifeline 13 11 14
  - otherwise: "your local emergency number"
- **Soft by design.**
  - Answers are spoken at a calm 150 wpm, below the level of the alerts, and danger cuts them off (they are repeated afterwards).
  - The STOP tone is a rounded double tone, not a beep.
  - Scene whispers are never repeated within 25 s.
  - The crowd summary ("Busy ahead, go gently") plays at most every 30 s.
- **Voice.** Speech is synthesised off the safety loop and starts once it is ready.
  - The default is espeak-ng, softened.
  - For a natural voice that runs offline on the CM5, use Piper:
    ```bash
    pip install piper-tts
    export PIPER_MODEL=/path/en_US-lessac-medium.onnx   # rhasspy/piper-voices on Hugging Face
    ```
- **Open-ended chat.** Anything else can go to `--chat ollama|gemini|openai`, with keys taken from the
  environment. The chat model gets a warm companion prompt; the crisis path always stays local.

### Test mode: for the team

- the depth or colour camera with the grid, tracks, drop-offs and free-path overlay;
- a radar of the sounds around the head;
- the simulator map, which you can drive yourself with the arrow keys or WASD;
- the cue log ("what the wearer hears"), the motors and latency;
- the conversation, with hands-free listening and push-to-talk (hold <kbd>T</kbd>);
- pills showing whether Vantage is listening or speaking, which voice it uses and its speaking rate.

Scenarios can be switched live, and the sound plays in the browser.

### Microphones

- **In the browser.** Hands-free listening and push-to-talk use the Web Speech API. That needs
  Chrome or Edge on `localhost` or https; otherwise type.
- **On the Halo.** Use offline Vosk: `pip install vosk sounddevice`, plus a small English model passed
  with `--vosk-model` or `VOSK_MODEL`. It works with both `--app` and `--wearer`.
- **Without a microphone,** `--wearer` reads typed lines.

## How it works

```
Process 1: reflex loop (15-30 fps, 9 ms p50 / 13 ms p95 measured here; budget 50 ms)
  335L depth + IMU ─► attitude filter (pitch/roll from gravity) ─► levelled point cloud
     ├─► floor height (anchored to wearer prior) ─► drop-off detector (stairs, curbs, edges)
     ├─► 5 azimuth sectors × 3 bands (floor / torso / head) grid + per-sector TTC = d / v_rel
     ├─► obstacle clusters ─► tracker (yaw-compensated) ─► closest point of approach + TTC
     ├─► free-path finder (gap in the crowd, toward the goal) + crowd density level
     └─► GOVERNOR (attention budget) ─► HRTF renderer + limiter ─► Shokz      └─► 4 motors
                     ▲
Process 2: "whisper" VLM loop (separate process, shared-memory RGB frame, non-blocking queue)
  gate: only wakes on (a) low-confidence/fragmented close surface = glass, mirror, wet floor,
        (b) big geometry change after a stable period = new room, (c) user button/query
  ─► Ollama | Gemini | OpenAI | mock ─► strict 2-4 word tags with azimuth ─► spoken at that azimuth
```

### Design rules

The rules come from the research in `research_notes/Crowd navigation HUD/`.

| Rule | Where in code |
|---|---|
| **Silence by default.** Alert on *predicted collision*, not on presence. People passing by are never voiced (BBeep, biped NOA). | `geometry/tracking.py::_risk` |
| **BBeep TTC tiers:** soft < 5 s, caution < 2.5 s, STOP < 0.7 m. | `config.TTCConfig` |
| **At most 2 sounds at once**, one per tier. Priority: sensor lost > drop-off > STOP > head height > caution > soft > free-path beacon > speech. | `cognition/governor.py` |
| **Azimuth through HRTF, height through pitch** (bone conduction carries left/right well and up/down badly). Timbre gives the type: marimba = person, bell = structure, sweep = drop-off. | `audio_hrtf/` |
| **Crowd mode:** at "busy" density, soft cues are muted and one gentle 4-word summary is spoken ("Busy ahead, go gently"), at most every 30 s. | `governor.step` |
| **Follow the flow:** people walking away in your direction don't block the free path. The beacon points to the gap only when the way ahead is actually blocked. | `runtime/hud.py`, `geometry/freespace.py` |
| **No flicker or nagging:** 0.8 s minimum on-time, rate-limited onsets, habituation (−6 dB and slower pulses after 4 s unless the cue gets more urgent). | `governor._select` |
| **Speech:** at most 4 words, never overlapping, dropped when stale, cut by any danger cue. | `governor` |
| **Haptics** only for STOP, drop-off and the direction of an imminent threat; no distance streams. | `governor._haptics` |
| **Limiter + loudness budget:** output never exceeds −1 dBFS. | `audio_hrtf/renderer.py` |

## Results (simulator, 18 scenarios × 3 seeds, `docs/results.md`)

| | Ours (spatial HUD) | B: distance beeps | A: VLM narration |
|---|---|---|---|
| Collisions while walking (sum of per-scenario means) | **11.0** | 39.3 | 43.7 |
| Falls at stairs / curb | **0** | 2 (both scenarios, every seed) | 0 |
| Time with > 2 sounds at once | **0 %** | 0 % | 0 % |
| Share of time the ear is occupied (mean duty) | 31 % | 19 % | 62 % |
| Share of time any sound plays | 56 % | 46 % | 62 % |
| VLM tokens per minute | **~1,000** | 0 | ~18,000 |
| Estimated energy (J/min, rough model) | 240 | 154 | 112 + cloud |
| Reflex loop p95 (this machine) | 8–25 ms | — | — |

![benchmark](docs/benchmark_safety_overload.png)

The two baselines:
- **Baseline A** narrates the scene continuously with a VLM.
- **Baseline B** beeps faster as the nearest obstacle within ±20° gets closer. It gets perfect head levelling for free, but carries no direction.

### What the numbers say, honestly

- **Safety:** the biggest wins are in crowds:
  - counterflow: 1.7 vs 6.0 / 8.0 collisions;
  - queue: 0.3 vs 5.3 / 5.0;
  - strong head bob: 1.7 vs 7 / 10;
  - camera dropout: 1.7 vs 6 / 7.7;
  - mall_mix: 0.3 vs 5 / 0.

  Ours had zero falls at the stairs and curb, where the beep baseline falls every time.
- **Ours is not better everywhere.**
  - In `same_direction` and `crossing`, ours has slightly *more* collisions than the beeps (1.0 vs 0.3). People cutting across from the side get a cue late.
  - `static_obstacles` is a tie: a low box in the near-field blind zone is hit by everyone.
- **Ours is slower in dense crowds.** Progress is 0.38 vs 0.74 in counterflow, and 0.18 in `head_bob_strong`. The simulated user stops and yields when told to. That is a deliberate safety trade, and in the simulation the yielding user is the main reason the collisions drop. On real hardware, the stopping rules (`sim/agent.py`) are what to tune with users.
- **Overload:** ours never exceeds 2 streams and occupies the ear about half as much as narration. It does use more of the ear than plain beeps (31 % vs 19 %), because it also tells you *where* and *what*. In an empty corridor it is silent (1 % busy), while narration talks 39 % of the time.
- **Tokens and power:** the depth gate cuts VLM tokens about 18× compared with narration (≤ 6 calls/min by design). The energy model in `benchmarks/run_benchmark.py` is a set of stated estimates, not measurements. Our reflex loop costs about 1–1.5 W of CM5 CPU on top of the camera, which is more than the beeps.
- **The listener is simulated.** The user model (`sim/agent.py`) reacts to cues with fixed delays, a miss probability that grows with each extra stream, and simple stop/turn/veer rules. These results show the pipeline behaves as designed under every condition. They do **not** replace trials with blind users.

### Known limitations and what to do about them

1. **Near-field blind zone.** With the camera at 1.65 m tilted 20° down, the floor is visible only beyond about 1.3 m. Low objects that are already close are kept as "coasted" tracks, but a box first seen at 1 m is missed.
   - Fuse the VL53L3CX ToF sensors (waist or chest) for 0–1.5 m, or tilt the camera more (25–30°).
2. **Drop-off range.** The threshold grows with distance to reject stereo noise, so a 15 cm curb is detected inside about 2.8 m and a stair flight further out. At walking speed that still leaves more than 2 s.
3. **Step-speed estimate** (from IMU bounce) needs a per-wearer scale calibration.
4. **Glass:** detected through the depth signature (low confidence, fragmented valid pixels), then named by the VLM. Real glass is harder than the simulated kind; test against real glass doors early.
5. **HRTF:** the parametric (spherical-head) model is used unless a `.sofa` file is given (`AudioConfig.sofa_path`).
   - SADIE II (Apache-2.0) is the recommended measured set.
   - No public HRTF dataset exists for bone conduction, so plan a short left/right calibration with each wearer.

## Mounting and next hardware steps

- Mount the 335L at brow height, **tilted about 20° down** (`sim/episode.py::BASE_PITCH_DEG`). Pitch and roll are removed using the IMU, so exact angles don't matter.
- Record a few walks with Orbbec Viewer (`.bag`): a corridor, a busy hallway, stairs, a glass door. Replay them with `--source bag:file.bag` and compare against what you heard.
- Calibrate `HUDConfig.camera_height_prior_m` to the wearer's camera height.

## Layout

| Path | What it holds |
|---|---|
| `capture/orbbec.py` | Gemini 335L live, `.bag` playback and recording (pyorbbecsdk2) |
| `geometry/` | IMU stabilisation, point cloud, floor, drop-offs, 5×3 grid, clustering, tracking/TTC, free space |
| `cognition/governor.py` | the attention budget: what the user hears and feels |
| `audio_hrtf/` | parametric/SOFA HRTF, sound grains, espeak-ng TTS, renderer + limiter |
| `vlm_gate/` | trigger gate, Ollama/Gemini/OpenAI/mock clients, worker process |
| `assistant/` | the spoken assistant: navigation answers, voice commands, hands-free rules, companion (feelings, breathing, crisis line), optional chat model, Vosk/keyboard input |
| `app/` | the two-mode web app: engine, stdlib HTTP server, overlay renderer, `static/` pages |
| `runtime/` | reflex-loop HUD, real-time runner, shared memory IPC, telemetry |
| `sim/` | world, social-force pedestrians, synthetic depth+IMU camera, 18 scenarios, user model, episodes, visualiser |
| `benchmarks/run_benchmark.py` | headless benchmark: ours vs baselines |
| `tests/test_spatial_hud.py`, `tests/test_app.py` (repo root) | unit tests, scenario matrix, assistant and app tests |

API keys come only from the environment (`GEMINI_API_KEY`, `OPENAI_API_KEY`); none are stored in code. Ollama
defaults to `http://localhost:11434`.
