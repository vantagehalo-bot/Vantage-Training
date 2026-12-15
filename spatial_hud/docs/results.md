Mean over 3 seed(s). coll. = collisions while walking; busy = share of time any sound plays; duty = share of time the ear is occupied; >2 str = share of time over the 2-stream limit.

| scenario | mode | coll. | falls | progress | busy | duty | >2 str | words/min | tokens/min | J/min |
|---|---|---|---|---|---|---|---|---|---|---|
| empty_corridor | Ours (spatial HUD) | 0.0 | 0.00 | 0.98 | 0.01 | 0.00 | 0.00 | 0 | 0 | 256 |
| empty_corridor | B: distance beeps | 0.0 | 0.00 | 0.98 | 0.00 | 0.00 | 0.00 | 0 | 0 | 152 |
| empty_corridor | A: VLM narration | 0.0 | 0.00 | 0.98 | 0.39 | 0.39 | 0.00 | 51 | 19133 | 111 |
| static_obstacles | Ours (spatial HUD) | 1.0 | 0.00 | 0.70 | 0.83 | 0.40 | 0.00 | 5 | 1067 | 278 |
| static_obstacles | B: distance beeps | 1.0 | 0.00 | 0.49 | 0.48 | 0.14 | 0.00 | 0 | 0 | 154 |
| static_obstacles | A: VLM narration | 1.0 | 0.00 | 0.27 | 0.39 | 0.39 | 0.00 | 51 | 19133 | 111 |
| dense_crowd | Ours (spatial HUD) | 0.7 | 0.00 | 0.72 | 0.71 | 0.39 | 0.00 | 21 | 366 | 213 |
| dense_crowd | B: distance beeps | 2.7 | 0.00 | 0.98 | 0.70 | 0.28 | 0.00 | 0 | 0 | 155 |
| dense_crowd | A: VLM narration | 5.3 | 0.00 | 0.98 | 0.66 | 0.66 | 0.00 | 95 | 18000 | 112 |
| counterflow | Ours (spatial HUD) | 1.7 | 0.00 | 0.38 | 0.81 | 0.47 | 0.00 | 21 | 731 | 265 |
| counterflow | B: distance beeps | 6.0 | 0.00 | 0.74 | 0.76 | 0.32 | 0.00 | 0 | 0 | 155 |
| counterflow | A: VLM narration | 8.0 | 0.00 | 0.98 | 0.64 | 0.64 | 0.00 | 91 | 18000 | 111 |
| same_direction | Ours (spatial HUD) | 1.0 | 0.00 | 0.83 | 0.44 | 0.21 | 0.00 | 13 | 853 | 245 |
| same_direction | B: distance beeps | 0.3 | 0.00 | 0.92 | 0.96 | 0.37 | 0.00 | 0 | 0 | 156 |
| same_direction | A: VLM narration | 0.7 | 0.00 | 0.97 | 0.68 | 0.68 | 0.00 | 101 | 19133 | 114 |
| crossing | Ours (spatial HUD) | 1.0 | 0.00 | 0.70 | 0.56 | 0.33 | 0.00 | 13 | 640 | 238 |
| crossing | B: distance beeps | 0.3 | 0.00 | 0.98 | 0.14 | 0.04 | 0.00 | 0 | 0 | 153 |
| crossing | A: VLM narration | 0.7 | 0.00 | 0.98 | 0.44 | 0.44 | 0.00 | 60 | 19133 | 112 |
| queue | Ours (spatial HUD) | 0.3 | 0.00 | 0.66 | 0.66 | 0.43 | 0.00 | 13 | 640 | 275 |
| queue | B: distance beeps | 5.3 | 0.00 | 0.53 | 0.74 | 0.38 | 0.00 | 0 | 0 | 155 |
| queue | A: VLM narration | 5.0 | 0.00 | 0.86 | 0.54 | 0.54 | 0.00 | 76 | 19133 | 113 |
| stairs_down | Ours (spatial HUD) | 0.0 | 0.00 | 0.47 | 0.75 | 0.31 | 0.00 | 0 | 960 | 266 |
| stairs_down | B: distance beeps | 0.0 | 1.00 | 0.58 | 0.00 | 0.00 | 0.00 | 0 | 0 | 152 |
| stairs_down | A: VLM narration | 0.0 | 0.00 | 0.55 | 0.75 | 0.75 | 0.00 | 126 | 18200 | 114 |
| curb | Ours (spatial HUD) | 0.0 | 0.00 | 0.47 | 0.53 | 0.19 | 0.00 | 0 | 0 | 163 |
| curb | B: distance beeps | 0.0 | 1.00 | 0.59 | 0.00 | 0.00 | 0.00 | 0 | 0 | 152 |
| curb | A: VLM narration | 0.0 | 0.00 | 0.56 | 0.72 | 0.72 | 0.00 | 120 | 17889 | 113 |
| glass_door | Ours (spatial HUD) | 0.3 | 0.00 | 0.55 | 0.18 | 0.18 | 0.00 | 26 | 2048 | 226 |
| glass_door | B: distance beeps | 1.0 | 0.00 | 0.55 | 0.01 | 0.00 | 0.00 | 0 | 0 | 152 |
| glass_door | A: VLM narration | 0.0 | 0.00 | 0.55 | 0.82 | 0.82 | 0.00 | 139 | 16800 | 112 |
| head_height | Ours (spatial HUD) | 0.0 | 0.00 | 0.46 | 0.65 | 0.32 | 0.00 | 16 | 1600 | 290 |
| head_height | B: distance beeps | 0.7 | 0.00 | 0.45 | 0.77 | 0.40 | 0.00 | 0 | 0 | 155 |
| head_height | A: VLM narration | 0.0 | 0.00 | 0.48 | 0.75 | 0.75 | 0.00 | 126 | 18200 | 114 |
| narrow_door | Ours (spatial HUD) | 0.3 | 0.00 | 0.76 | 0.55 | 0.33 | 0.00 | 14 | 768 | 257 |
| narrow_door | B: distance beeps | 2.0 | 0.00 | 0.70 | 0.67 | 0.34 | 0.00 | 0 | 0 | 155 |
| narrow_door | A: VLM narration | 0.0 | 0.00 | 0.66 | 0.67 | 0.67 | 0.00 | 99 | 17920 | 112 |
| sudden_appearance | Ours (spatial HUD) | 0.0 | 0.00 | 0.97 | 0.11 | 0.09 | 0.00 | 13 | 0 | 222 |
| sudden_appearance | B: distance beeps | 0.0 | 0.00 | 0.97 | 0.08 | 0.02 | 0.00 | 0 | 0 | 153 |
| sudden_appearance | A: VLM narration | 0.0 | 0.00 | 0.97 | 0.45 | 0.45 | 0.00 | 62 | 19444 | 112 |
| noisy_sensor | Ours (spatial HUD) | 1.0 | 0.00 | 0.42 | 0.77 | 0.42 | 0.00 | 16 | 3291 | 224 |
| noisy_sensor | B: distance beeps | 2.0 | 0.00 | 0.98 | 0.72 | 0.27 | 0.00 | 0 | 0 | 155 |
| noisy_sensor | A: VLM narration | 5.3 | 0.00 | 0.98 | 0.66 | 0.66 | 0.00 | 95 | 18000 | 112 |
| head_bob_strong | Ours (spatial HUD) | 1.7 | 0.00 | 0.18 | 0.76 | 0.45 | 0.00 | 16 | 914 | 269 |
| head_bob_strong | B: distance beeps | 7.0 | 0.00 | 0.62 | 0.82 | 0.35 | 0.00 | 0 | 0 | 155 |
| head_bob_strong | A: VLM narration | 10.0 | 0.00 | 0.98 | 0.62 | 0.62 | 0.00 | 89 | 18000 | 111 |
| camera_dropout | Ours (spatial HUD) | 1.7 | 0.00 | 0.38 | 0.80 | 0.44 | 0.00 | 16 | 427 | 254 |
| camera_dropout | B: distance beeps | 6.0 | 0.00 | 0.56 | 0.71 | 0.31 | 0.00 | 0 | 0 | 155 |
| camera_dropout | A: VLM narration | 7.7 | 0.00 | 0.96 | 0.64 | 0.64 | 0.00 | 96 | 19133 | 114 |
| mall_mix | Ours (spatial HUD) | 0.3 | 0.00 | 0.45 | 0.74 | 0.43 | 0.00 | 38 | 2377 | 215 |
| mall_mix | B: distance beeps | 5.0 | 0.00 | 0.59 | 0.65 | 0.27 | 0.00 | 0 | 0 | 155 |
| mall_mix | A: VLM narration | 0.0 | 0.00 | 0.59 | 0.90 | 0.90 | 0.00 | 161 | 13200 | 106 |
| new_room | Ours (spatial HUD) | 0.0 | 0.00 | 0.98 | 0.13 | 0.11 | 0.00 | 14 | 1536 | 173 |
| new_room | B: distance beeps | 0.0 | 0.00 | 0.98 | 0.13 | 0.02 | 0.00 | 0 | 0 | 153 |
| new_room | A: VLM narration | 0.0 | 0.00 | 0.98 | 0.42 | 0.42 | 0.00 | 58 | 18480 | 110 |

**Totals over all scenarios** (sum of per-scenario means for counts, mean for fractions)

| mode | collisions | falls | mean busy | mean duty | max >2 streams | tokens/min | J/min |
|---|---|---|---|---|---|---|---|
| Ours (spatial HUD) | 11.0 | 0.0 | 0.56 | 0.31 | 0.00 | 1012 | 240 |
| B: distance beeps | 39.3 | 2.0 | 0.46 | 0.19 | 0.00 | 0 | 154 |
| A: VLM narration | 43.7 | 0.0 | 0.62 | 0.62 | 0.00 | 18163 | 112 |
