# Crowd navigation without overload: products, research, design rules for Vantage

Compiled 2026-12-15 for Vantage (head-worn Orbbec Gemini 335L RGB-D + IMU, bone-conduction headphones, 4 vibration motors, HRTF audio).

Labels used below:
- **[V]** checked this session against the cited page (search excerpt or scrape).
- **[U]** background knowledge that was NOT re-checked this session. Treat as a lead and confirm before citing.

---

## 1. Products and research systems: what they present, how often, in which modality

| System | Modality | What it presents / how it avoids overload | Source |
|---|---|---|---|
| **BBeep** (Kayukawa et al., CHI 2019; IBM/CMU/Waseda), suitcase | Speaker (heard by the user and by bystanders) | Tracks pedestrians, predicts their future position, and **sounds only when a collision is predicted**. 3 sounds: a low-urgency beep (collision predicted within **5 s**), an intermediate beep (within **2.5 s**), and a **stop** sound (any obstacle within **70 cm**). A separate **bell** marks static obstacles so they can't be confused with people. The 5 s value comes from the ~10 m detection range at a 4 km/h closing speed. 5 s alerts moved oncoming pedestrians aside more than 2.5 s alerts. Alarm urgency level did **not** change pedestrian paths, but more urgent sounds were rated **more annoying**, so the two low-urgency beeps were kept. **[V]** | https://dl.acm.org/doi/fullHtml/10.1145/3290605.3300282 ; preprint https://wotipati.github.io/projects/BBeep/paper/CHI'19_BBeep_preprint.pdf |
| BBeep, "Headset" condition | Bone-conduction headset, user only | Same sounds. **Significantly more imminent-collision pedestrians than the speaker version**, because bystanders could not hear it. Users still benefited: one participant began saying "Excuse me!" when the risk persisted. **[V]** | same |
| **Kayukawa et al. 2020** (IMWUT), "Guiding blind pedestrians in public spaces…" | Tactile directional lever + bone-conduction audio | Predicts nearby pedestrians' behavior. **On-path mode**: keep the route and adjust walking speed (slow behind people heading the same way). **Off-path mode**: on a button press, plans a path around people who block the way. Both modalities worked in studies with blind users. **[V]** (summary level). Exact speed and threshold values not extracted. | https://wotipati.github.io/projects/IMWUT2020/IMWUT2020.html ; https://dl.acm.org/doi/10.1145/3411825 |
| **CaBot** (CMU / IBM, ASSETS 2019) | Vibro-tactile handle on a suitcase robot | The robot steers and avoids obstacles, and the handle vibrates to signal direction. The user does **not** get an obstacle stream. 10 blind users compared it to a guide dog or sighted guide. **[V]** | https://publications.ri.cmu.edu/cabot-designing-and-evaluating-an-autonomous-navigation-robot-for-blind-people |
| **biped NOA** (biped.ai, "powered by Honda Research Institute"), shoulder harness | **Spatial audio over bone conduction** | "Filters obstacles based on trajectories, to **never overload the user**." A short musical "bip", spatialized left/right. **High pitch = head-level**, **low pitch = ground / drop-off** ("feel like the sound is coming from the floor"). New users start with **only one sound**. Range about 15 m. **[V]** | https://biped-001.webflow.io/ ; https://www.applevis.com/forum/assistive-technology/bipedai-smart-copilot-blind-visually-impaired |
| **.lumen glasses** | **Haptic on the forehead** (the head is "pulled" like a guide dog pulls a hand) | Gives one direction to go, not a list of obstacles. Positioned as keeping the user's ears free ("avoids cluttering the user's auditory space"). 9,999 EUR. **[V]** | https://www.dotlumen.com/glasses ; https://www.youtube.com/watch?v=LfbBIId6NFU |
| **Glidance Glide** | Wheeled handle that steers and brakes, plus tactile, haptic and audio cues | Physically steers around obstacles and brakes for drop-offs and stairs. Stereo depth cameras see about 50 ft, including overhead obstacles. "Tactile, haptic and audio cues keep you informed **without the noise**." **[V]** | https://www.glidance.io/ ; https://www.glidance.io/news/new-technology-for-blind-and-low-vision-people |
| **Microsoft Soundscape** (discontinued 2023; open-sourced **[U]**) | 3D audio TTS and a **beacon** | Gives no turn-by-turn directions. The user places a spatial audio beacon on the destination and hears callouts of nearby points of interest, all rendered in 3D. Designed to work "without getting in the way of what you're doing or who you're with." **[V]** User-configurable automatic callouts and beacon settings **[V]**. **[U]**: the beacon tone changes when the user faces it, and callouts are throttled by distance and time. | https://www.microsoft.com/en-us/research/product/soundscape/features/ ; https://afb.org/aw/19/8/15067 ; http://www.scottreitherman.com/soundscape |
| **WeWALK Smart Cane 2** | Haptic on the cane (or audio cues) | Ultrasonic detection of **head- and chest-height** obstacles only. The cane itself covers the ground. **[V]** | https://www.guidedogs.org.uk/getting-support/information-and-advice/how-can-technology-help-me/smart-canes/ |
| **Sunu Band** (wrist) | Haptic intensity / rate | Sonar. Vibration gets stronger as the user gets closer. About 4 m (13 ft) range; an "outdoor sonar mode" reaches about 14 ft. **[V]** | https://techxplore.com/news/2017-08-mobility-gap-sunu-band-visually.html ; https://www.applevis.com/reviews/sunu-band |
| **UltraCane / Miniguide** | Vibration (UltraCane: 2 tactile buttons for forward and head-height; Miniguide: vibration rate rises as distance falls) | **[U]** Not re-verified this session. A classic sonar-style ETA: one channel, distance coded as pulse rate. | (verify: https://www.ultracane.com/ ) |
| **Sound of Vision** (EU H2020) | Continuous audio **and** haptic belt encoding of the 3D scene | Rich, continuous encoding. 6 participants trained **8 h**. They reached white-cane-level performance after about 4 h, and **training was critical**. This is the "rich" end of the design space; its own team warns about overload. **[V]** | https://pmc.ncbi.nlm.nih.gov/articles/PMC6133230/ ; https://www.mdpi.com/2076-3425/6/3/20 ; https://www.frontiersin.org/journals/ict/articles/10.3389/fict.2017.00023/full |
| **NaviLens** | Speech, triggered by a marker | Speaks only when a coded sign is detected: exits, platforms. Codes read at **100+ ft**, at angles up to **160°**, without framing. That is a sparse, event-driven pattern. **[V]** | https://www.navilens.com/en/technology |
| **Be My Eyes / Aira** | Human (or AI) describer by voice, on demand | Pull-based: the user asks. Not a continuous stream. **[V]** (existence); details **[U]** | https://www.bemyeyes.com/ |
| **Seeing AI, Envision** | Speech (OCR, scene description) | Mostly on demand or on mode change. **[U]** for detailed behavior. | not re-verified |
| **vOICe** | Continuous soundscape. Image columns are scanned left to right (~1 s per frame), **pitch = elevation**, loudness = brightness | **[U]** Well-known mapping, not re-verified here. High information rate, needs long training. | (verify: https://www.seeingwithsound.com/ ) |
| **EyeMusic** | Like vOICe, plus musical instruments for color | **[U]** | not re-verified |
| **Ara by Strap, OKO, NavCog, MIT belt (Katzschmann et al. ALVU), Toyota Project BLAID** | (haptic chest unit / crossing-signal app / BLE-beacon turn-by-turn speech / haptic belt / shoulder wearable) | **[U]** Not re-verified within the 20-call budget. | — |
| **RGB-D wearable (MDPI Electronics 2025)** | Vibration | "To avoid information overload… selects **only the closest obstacle within a 3 m radius** that presents a risk of contact" per interaction. **[V]** | https://www.mdpi.com/2079-9292/14/11/2168 |

**Common pattern across the systems that reached users:**
1. They show one thing at a time: the one predicted collision, the one closest risky obstacle, or the single direction to walk.
2. Alerts are **event-triggered by risk, not continuous**.
3. Static and dynamic hazards get distinct sounds.
4. Elevation is coded by **pitch**, not by HRTF elevation (biped).
5. Some systems hand the hard part to steering (Glide, CaBot, .lumen) instead of explaining the scene.

---

## 2. Sensory and cognitive overload in auditory displays

- **Masking and environmental awareness.** May & Walker (2017): distractor sounds over **bone-conduction** headphones still **reduced awareness of the environment**. So open-ear is better than occluding, but it is not free. Keep the duty cycle low. **[V]** https://pubmed.ncbi.nlm.nih.gov/28237013/
- **How many simultaneous sources.** Listeners can identify or localize only about **4 simultaneous spatially separated speech sources, or about 3 tonal ones**. Several studies agree on a limit of 3–4 (Yost et al. 1996; Santala & Pulkki 2011; Kawashima & Sato 2015; Weller et al. 2016). **[V]** https://pmc.ncbi.nlm.nih.gov/articles/PMC6909977/
  - Change detection in scenes of 4, 6 or 8 simultaneous sounds is badly impaired unless attention is cued to the target (Eramudugolla et al.). **[V]** https://www.sciencedirect.com/science/article/abs/pii/S0378595507002456
- **User requirements for ETAs** (van Erp et al. 2017, Frontiers, summarizing Miao et al.). **[V]** https://www.frontiersin.org/journals/ict/articles/10.3389/fict.2017.00023/full
  - Users are reluctant to rely heavily on audio and want **audio for vital information only**.
  - They worry about tactile overload and **dislike continuous tactile signals** ("a filter is needed").
  - They want **direction, distance and preferably height**, especially for hanging objects the cane misses.
  - The study concluded that "the threat of information overload is clear and present."
- **Only signal the unexpected.** One user requirement: "The types of obstacles that are communicated to the user should be restricted to those that are **unexpected**… to limit information overload." **[V]** https://link.springer.com/article/10.1007/s10209-022-00868-w
- **"Less is more", measured.** Augmented white cane study (ACM TACCESS, "The Cost of Knowing"). **[V]** https://vbn.aau.dk/files/497212137/The_Cost_of_Knowing_How_Obstacle_Alerts_Reduce_Walking_Speeds_of_Augmented_White_Cane_Users.pdf
  - Alerts **reduced walking speed**.
  - Alerts for stationary obstacles **outside the path were unnecessary**.
  - Users ignored the more complex parts of the feedback.
  - Earlier aids were abandoned for detecting too many obstacles, such as walls the user could already sense.
  - Recommendation: don't alert to off-path obstacles "unless they are moving and soon to enter the path."
- **Earcons vs auditory icons vs spearcons.** Walker, Nance & Lindsay (ICAD 2006): spearcons (sped-up speech) were faster and more accurate than earcons or auditory icons. Dingler et al. (ICAD 2008) measured mean training cycles to learn environmental-feature sounds: **earcons 8.5, auditory icons 3.3, spearcons 1.1**. **[V]** https://sonify.psych.gatech.edu/publications/pdfs/2006ICAD-WalkerNanceLindsay.pdf ; https://www.icad.org/Proceedings/2008/DinglerLindsay2008.pdf
- **Pitch for elevation.** biped uses high pitch for head level and low pitch for ground and drop-offs **[V]** (above). vOICe uses pitch for elevation **[U]**. This matches the weak elevation cues over bone conduction (section 3).
- **Pulse rate for distance.** Sunu codes distance as intensity **[V]**. Miniguide codes it as pulse rate **[U]**. BBeep instead codes **time-to-collision bands** with discrete sounds **[V]**, which is arguably better for moving people.
- **Update rates and habituation.** No primary source was found this session giving a numeric "max cue rate". **[U]** BBeep's discrete 5 s / 2.5 s / 70 cm tiers and biped's "start with one sound" are the best-evidenced proxies.

---

## 3. Bone conduction and spatial (HRTF) audio

All from Spagnol et al. 2018 review **[V]** https://onlinelibrary.wiley.com/doi/10.1155/2018/3918284, unless noted:
- **Walker & Stanley**: some spatial separation is possible over bone conduction, **mainly through ILD** (level differences).
- **MacDonald et al.**: **horizontal-plane** localization was similar for bone conduction and air conduction, using **individual** HRTFs and frequency-response compensation.
- **Stanley**: individual bone-conduction adjustment functions restored spectral cues and **reduced up/down reversals**. Without compensation, elevation is unreliable.
- **Lindeman et al.**: for **moving** sounds, bone conduction was as accurate as a speaker array and beat standard headphones. For static sounds the speaker array was best. **[V]** https://web.cs.wpi.edu/~gogo/papers/Lindeman_vr2008.pdf
- **Barde et al. (ICAD 2016)**: with **non-individual** HRTFs over a bone-conduction headset, the minimum discernible azimuth difference was about **10°**, and most participants externalized the sound. A separate Barde study examined elevation; results not extracted here. **[V]** https://repository.gatech.edu/bitstreams/3e8dca4d-104f-4a55-9478-8d4309921ee8/download ; https://www.researchgate.net/publication/317125285_Binaural_Spatialisation_Over_a_Bone_Conduction_Headset_Elevation_Perception
- **Head tracking** (dynamic cues) cut front/back confusions by up to **40%** in ETA spatial audio. **[V]** (same review, section 5.2)

**Implication for Vantage:**
- Use HRTF for **azimuth only**, at a resolution of about **15–30° sectors**. Do not rely on finer than 10°.
- Use the IMU to **head-track** the rendering so that front/back is resolved by small head movements.
- Code **elevation with pitch** (head-height high, ground/drop-off low).
- Code **urgency / time-to-collision with pulse rate and tier**.
- Code **object class with timbre** (person vs static vs drop-off).
- Moving sources localize better than static ones, so briefly "sweeping" a cue can help.

---

## 4. Crowd navigation specifically

- **Predict, then alert.** BBeep: alert only when the predicted trajectory collides. Tiers at TTC ≤ 5 s, TTC ≤ 2.5 s, and STOP at < 0.7 m. Detection range ~10 m at a 4 km/h closing speed. **[V]**
- **Let bystanders hear it.** Warning nearby people clears paths. An audio warning only the user hears is significantly worse at preventing imminent collisions **[V]**. Vantage only has bone conduction (user-only), so it gets the weaker "Headset" result. Options: an optional small outward speaker or chirp, or prompting the user to say "excuse me" **[V]** (participant behavior).
- **Go with the flow.** Kayukawa 2020 on-path mode: keep the route, adjust speed to the people ahead moving the same way. Off-path mode: route around blockers only on user request. **[V]**
- **Hand off direction, don't describe the crowd.** CaBot, Glide and .lumen give a single direction and don't enumerate people. **[V]**
- **Cap the obstacle set.** Pick the closest risky obstacle (3 m radius) **[V]**. biped filters by trajectory **[V]**.
- **Social force model, gap-seeking, "PathFinder".** No specific blind-user primary source was retrieved this session **[U]**.

---

## 5. O&M priorities and what users find annoying

- **What the cane misses.** It does not detect elevated obstacles (above about knee or waist level). **30–40% of ground obstacles taller than 18 cm go undetected**. Drop-offs are a primary cane job. **[V]** https://vbn.aau.dk/files/497212137/... ; https://pmc.ncbi.nlm.nih.gov/articles/PMC12909938/ ; https://tech.aph.org/omwc/xhtml/chapter-05.xhtml
- **What users want**: direction, distance and height, with **hanging and head-height objects** the top priority. **[V]** (Frontiers 2017)
- **What users find annoying:**
  - continuous tactile signals **[V]**
  - alerts for things they already sense, such as walls **[V]**
  - off-path static obstacles **[V]**
  - more urgent, louder alarms **[V]** (BBeep annoyance ratings)
  - audio that crowds the auditory channel **[V]** (.lumen positioning, ETA user requirements)
- **Implication:** in crowd mode the white cane or guide dog remains primary. Vantage should add **head-height**, **drop-off** and **moving-person** risk, not ground clutter the cane already handles.

---

## 6. Speech in navigation

- Spearcons and very short speech learn fastest (1.1 training cycles vs 8.5 for earcons) **[V]**. Prefer a **1–3 word** label ("person left", "stairs down") over long sentences, and earcons only for the **2–3 highest-frequency events** that will be learned by repetition.
- Soundscape spatializes **all TTS** at the location of the thing named **[V]**. Spatialized speech therefore doubles as a direction cue.
- Speak vs tone:
  - **Tone** for time-critical, repeated, spatial events (collision tiers, stop).
  - **Speech** for rare, semantic, non-urgent information: exits, signage (NaviLens model), and an on-demand crowd summary.
- Speech and spatial-tracking limits: about 4 speech sources at most can be identified at once **[V]**. In practice, **never overlap two speech messages**.

---

## Design rules for Vantage crowd mode

1. **At most 2 simultaneous spatial audio cues, plus 1 haptic channel.** Humans identify only about 3 tonal or 4 speech sources at once (PMC6909977), and the cane or dog plus ambient sound already take capacity. Budget below that ceiling.
2. **Alert by predicted risk, not by presence.** Track people with RGB-D, extrapolate trajectories, and cue only those on a collision course (BBeep; biped "filters obstacles based on trajectories").
3. **Use three TTC tiers, taken from BBeep.**
   - Tier 1 "heads-up": TTC ≤ 5 s, soft, slow pulse.
   - Tier 2 "caution": TTC ≤ 2.5 s, faster pulse.
   - Tier 3 "STOP": any obstacle < 0.7 m, a distinct sound plus all 4 motors.
   - Keep urgency sounds **low-annoyance**. Louder or harsher sounds did not improve outcomes and were rated more annoying.
4. **One target per tier.** Present only the single highest-risk person (lowest TTC, then nearest; the MDPI 2025 device uses the closest risky obstacle within 3 m). Suppress the rest.
5. **Priority order:**
   1. drop-off / stairs down
   2. head-height obstacle
   3. imminent person collision (Tier 3/2)
   4. Tier 1 person
   5. path or beacon guidance
   6. semantic speech

   Basis: cane coverage gaps (Frontiers 2017; Cost of Knowing). A higher-priority cue preempts and ducks lower ones.
6. **HRTF for azimuth only.** Quantize azimuth to 15–30° sectors (bone-conduction resolution is about 10° at best; Barde 2016). Head-track with the IMU to fix front/back. Do **not** rely on HRTF elevation (Stanley; Spagnol 2018).
7. **Pitch for elevation, timbre for class.** High pitch for head height, mid for torso or person, low for ground and drop-off (biped). Use different timbres for people vs static objects vs drop-offs (BBeep's bell vs beep).
8. **No alerts for static off-path objects or walls.** Stay silent for anything not in the predicted walking corridor unless it is moving into it ("Cost of Knowing"; Springer 2022: only unexpected obstacles).
9. **Silence is the default; no continuous tones in crowds.** Users dislike continuous signals and audio blocks hazard hearing even over bone conduction (Frontiers 2017; May & Walker 2017). Any optional "flow" or "beacon" cue must duck while a hazard cue plays.
10. **Crowd density is a summary, not a stream.** Do not sonify each person. Report crowd state only on change or on request, for example one short spoken phrase ("busy, flow ahead moving your way"), at most about once per 10–15 s **[design choice, U]**. Same pull-based pattern as Be My Eyes and NaviLens.
11. **Follow the flow.** When people ahead move the same way, cue speed (slow down) rather than lateral avoidance. Offer an explicit "find a way around" gesture for re-routing (Kayukawa 2020 on-path vs off-path).
12. **Speech at most about 3 words, never overlapping, and spatialized at the referent.** Spearcons and short speech learn fastest (Dingler 2008: 1.1 vs 8.5 cycles for earcons). Soundscape spatializes all TTS. Reserve speech for rare semantic events; use tones for repeated spatial events.
13. **Use haptics for direction or stop, not for distance streams.** Four motors give coarse direction (L/R/front/stop) like .lumen's "pull" and CaBot's handle. Avoid continuous vibration (Frontiers 2017).
14. **Help bystanders hear.** BBeep's user-only headset version was significantly worse at preventing imminent collisions than the bystander-audible speaker. Consider an optional outward chirp at Tier 2/3, or prompt "say excuse me" when TTC stays under 2.5 s.
15. **Progressive disclosure and training.** Ship with one sound (biped's onboarding) and add classes over time. Rich encodings need hours of training (Sound of Vision: 8 h total, cane-level performance after about 4 h).

**Update-rate note [U]:**
- Track internally at camera rate (30 Hz or more).
- Do not retrigger audio for the same target faster than its tier pulse rate, about 1–2 Hz at Tier 1 and 4–6 Hz at Tier 2. These numbers are a design proposal, not sourced.
- Add hysteresis, for example 0.5 s, before escalating or de-escalating a tier, to avoid flicker.
