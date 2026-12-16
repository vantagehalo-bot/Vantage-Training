"""Attention governor: decides what (little) the user hears.

Rules (see research_notes/Crowd navigation HUD/products_and_overload.md):

1. Silence by default. Nothing plays when the path is clear.
2. At most ``max_concurrent_sounds`` (2) sounds at once, speech included.
3. Priority: sensor lost > drop-off > STOP (< 0.7 m) > head-height > caution (TTC < 2.5 s)
   > soft (TTC < 5 s) > free-path beacon > speech. Higher ones duck lower ones.
4. One cue per tier: only the single most urgent object in each tier is voiced.
5. People passing by (large miss distance) never raise a cue (handled by the tracker).
6. Onsets are rate-limited; cues hold for a minimum time (no flicker); a cue that stays the
   same for a while gets quieter and slower (habituation) unless it becomes more urgent.
7. Speech is 2-4 words, never overlaps, is dropped when stale, and is cut by danger cues.
8. Vibration only for STOP, drop-off and direction of an imminent threat.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import replace
from typing import Deque, Dict, List, Optional, Tuple

import numpy as np

from ..config import GovernorConfig, TTCConfig
from ..datatypes import Cue, CueKind, DropOff, FreeSpace, Tier, Track, VLMTag

BASE_GAIN = {
    CueKind.SENSOR: 0.6, CueKind.DROP: 0.9, CueKind.STOP: 1.0, CueKind.HEAD: 0.8,
    CueKind.CAUTION: 0.7, CueKind.SOFT: 0.35, CueKind.OBSTACLE: 0.5, CueKind.BEACON: 0.25,
    CueKind.SPEECH: 0.7,
}
REPLY_GAIN = 0.6        # answers and conversation: a calm, conversational level, below the alerts
WHISPER_REPEAT_S = 25.0  # the same scene words are not said again within this time


def speech_duration(text: str, wpm: float = 150.0) -> float:
    """Approximate spoken duration at ``wpm`` words per minute, plus short pauses at punctuation."""
    pauses = sum(text.count(c) for c in ",.?!:;")
    return 0.25 + 60.0 / max(60.0, wpm) * max(1, len(text.split())) + 0.12 * pauses


def clamp_words(text: str, n: int) -> str:
    words = [w for w in str(text).replace("\n", " ").split(" ") if w]
    return " ".join(words[:n])


class Governor:
    def __init__(self, cfg: GovernorConfig, ttc_cfg: TTCConfig):
        self.cfg = cfg
        self.ttc_cfg = ttc_cfg
        self.active: Dict[str, Cue] = {}
        self.last_seen: Dict[str, float] = {}
        self.habit_ref: Dict[str, Tuple[float, float]] = {}   # key -> (t_ref, urgency_ref)
        self.onsets: Deque[float] = deque()
        self.speech_q: Deque[Tuple[float, Cue]] = deque()
        self.speaking: Optional[Cue] = None
        self.speaking_until = -1.0
        self.drop_mem: Dict[float, dict] = {}
        self.last_t: Optional[float] = None
        self.last_crowd_t = -1e9
        self.prev_density = 0
        self.sensor_bad_since: Optional[float] = None
        self.speech_log: List[Tuple[float, str]] = []
        #: quiet mode (wearer asked for fewer sounds): only drop-offs, STOP, head height and caution
        self.quiet = False
        #: scene whispers from the VLM ("Glass door right"); off in rest mode
        self.whispers = True
        self.tts_wpm = 150.0
        self.n_replies = 0
        self.said_at: Dict[str, float] = {}
        #: the audio renderer (speech_ready / speech_len); None = no audio, speech is timed by estimate
        self.voice = None

    # ------------------------------------------------------------------ inputs
    def push_speech(self, t: float, text: str, az_deg: float, band: int = 1) -> None:
        text = clamp_words(text, self.cfg.speech_max_words)
        if not text:
            return
        # do not queue the same words twice, nor repeat them soon after they were said
        if any(c.text == text for _, c in self.speech_q) or (self.speaking and self.speaking.text == text):
            return
        if t - self.said_at.get(text, -1e9) < WHISPER_REPEAT_S:
            return
        cue = Cue(kind=CueKind.SPEECH, key=f"speech:{text}", az_deg=float(np.clip(az_deg, -90, 90)),
                  band=band, text=text, urgency=0.3, pulse_hz=0.0)
        self.speech_q.append((t, cue))

    def push_reply(self, t: float, text: str, az_deg: float = 0.0) -> None:
        """An answer to something the wearer asked. Longer than a whisper, queued ahead of
        whispers, still cut by any danger cue (and then said again once it is safe)."""
        text = clamp_words(text, self.cfg.reply_max_words)
        if not text:
            return
        self.n_replies += 1
        cue = Cue(kind=CueKind.SPEECH, key=f"reply:{self.n_replies}", az_deg=float(np.clip(az_deg, -90, 90)),
                  band=1, text=text, urgency=0.5, pulse_hz=0.0, timbre="reply")
        # a new answer replaces any older answer still waiting
        self.speech_q = deque((tq, c) for tq, c in self.speech_q if c.timbre != "reply")
        self.speech_q.appendleft((t, cue))

    def stop_speaking(self, t: float) -> None:
        """Wearer said "stop": drop everything queued and cut what is playing."""
        self.speech_q.clear()
        if self.speaking is not None:
            self.speaking = None
            self.speaking_until = t

    @property
    def is_speaking(self) -> bool:
        return self.speaking is not None

    @property
    def reply_pending(self) -> bool:
        """An answer is queued (e.g. still being synthesised) or being spoken."""
        return (self.speaking is not None and self.speaking.timbre == "reply") or \
            any(c.timbre == "reply" for _, c in self.speech_q)

    def push_whispers(self, t: float, tags: List[VLMTag]) -> None:
        if not self.whispers:
            return
        for tag in tags:
            band = 2 if tag.el_deg > 15 else 0 if tag.el_deg < -15 else 1
            self.push_speech(t, tag.label, tag.az_deg, band)

    # ------------------------------------------------------------------ main step
    def step(self, t: float, tracks: List[Track], drops: List[DropOff], free: Optional[FreeSpace],
             sensor_ok: bool) -> Tuple[List[Cue], Dict[str, float]]:
        cfg = self.cfg
        cands: List[Cue] = []

        # sensor health
        if not sensor_ok:
            if self.sensor_bad_since is None:
                self.sensor_bad_since = t
        else:
            self.sensor_bad_since = None
        if self.sensor_bad_since is not None and t - self.sensor_bad_since > 0.5:
            cands.append(Cue(CueKind.SENSOR, "sensor", 0.0, band=1, urgency=1.0, pulse_hz=0.7, timbre="lost"))

        # drop-offs: need 2 sightings; once the edge leaves the field of view (the camera cannot see
        # the floor closer than ~1.3 m) keep it alive for a few seconds, extrapolating the distance
        # with the closing speed measured while it was visible.
        dt = 0.0 if self.last_t is None else max(0.0, t - self.last_t)
        self.last_t = t
        seen = {d.az_deg: d for d in drops}
        for az, d in seen.items():
            m = self.drop_mem.get(az)
            if m is None:
                self.drop_mem[az] = dict(d=d.dist_m, v=0.0, t=t, hits=1, depth=d.depth_m)
            else:
                if dt > 0:
                    vm = float(np.clip((m["d"] - d.dist_m) / dt, -1.0, 1.8))
                    m["v"] = 0.7 * m["v"] + 0.3 * vm
                m.update(d=d.dist_m, t=t, hits=m["hits"] + 1, depth=d.depth_m)
        for az in list(self.drop_mem):
            m = self.drop_mem[az]
            if az not in seen:
                if t - m["t"] > 4.0 or (m["hits"] < 2 and t - m["t"] > 0.2):
                    del self.drop_mem[az]
                    continue
                m["d"] = max(0.0, m["d"] - max(0.0, m["v"]) * dt)
        live = [(az, m) for az, m in self.drop_mem.items() if m["hits"] >= 2 and m["d"] < 3.0
                and (abs(az) <= 18 or m["d"] < 1.5)]
        if live:
            az, m = min(live, key=lambda x: (abs(x[0]) > 0, x[1]["d"]))
            u = float(np.clip(1.0 - (m["d"] - 0.5) / 2.5, 0.05, 1.0))
            cands.append(Cue(CueKind.DROP, "drop", az, band=0, dist_m=m["d"], urgency=u,
                             pulse_hz=0.6 + 1.9 * u, timbre="sweep"))

        # tracked objects: one cue per tier, the most urgent
        best: Dict[int, Track] = {}
        head_best: Optional[Track] = None
        for tr in tracks:
            if tr.tier == Tier.NONE:
                continue
            if tr.band == 2 and tr.tier >= Tier.SOFT and tr.tier != Tier.STOP:
                if head_best is None or tr.ttc < head_best.ttc:
                    head_best = tr
                continue
            cur = best.get(int(tr.tier))
            key_new = (tr.dist if tr.tier == Tier.STOP else tr.ttc)
            key_cur = None if cur is None else (cur.dist if cur.tier == Tier.STOP else cur.ttc)
            if cur is None or key_new < key_cur:
                best[int(tr.tier)] = tr
        if head_best is not None:
            u = float(np.clip(1.0 - head_best.ttc / self.ttc_cfg.soft_s, 0.1, 1.0))
            cands.append(Cue(CueKind.HEAD, "head", head_best.az_deg, band=2, dist_m=head_best.dist,
                             ttc_s=head_best.ttc, urgency=u, pulse_hz=1.5 + 3.0 * u, timbre="ping",
                             track_id=head_best.id))
        crowded = free is not None and free.density_level >= 2
        for tier, kind, key in ((Tier.STOP, CueKind.STOP, "stop"), (Tier.CAUTION, CueKind.CAUTION, "caution"),
                                (Tier.SOFT, CueKind.SOFT, "soft")):
            tr = best.get(int(tier))
            if tr is None:
                continue
            if tier == Tier.SOFT and (crowded or self.quiet):
                continue   # crowd mode: in a busy space the 5 s tier is noise; keep only caution + stop
            if tier == Tier.STOP:
                u, rate = 1.0, 6.0
            else:
                u = float(np.clip(1.0 - tr.ttc / self.ttc_cfg.soft_s, 0.05, 1.0))
                rate = (1.5 + 2.5 * u) if tier == Tier.CAUTION else (0.6 + 0.8 * u)
            cands.append(Cue(kind, key, tr.az_deg, band=tr.band, dist_m=tr.dist, ttc_s=tr.ttc, urgency=u,
                             pulse_hz=rate, timbre="bell" if (tr.structure or tr.band == 0) else "marimba",
                             track_id=tr.id))

        # free-path beacon (only when going straight on would not work)
        danger = any(c.kind <= CueKind.STOP for c in cands)
        if cfg.beacon_enable and free is not None and not danger and not self.quiet:
            # only when walking straight on is blocked and a clearly better gap exists
            k0 = int(np.argmin(np.abs(free.headings_deg)))
            straight = float(free.clearance_m[k0])
            if straight < cfg.beacon_clear_m and free.best_clear_m > straight + 1.0 \
                    and abs(free.best_deg) >= cfg.beacon_dev_deg:
                cands.append(Cue(CueKind.BEACON, "beacon", free.best_deg, band=1, dist_m=free.best_clear_m,
                                 urgency=0.2, pulse_hz=0.7, timbre="beacon"))

        # crowd summary (speech, rate limited, on rising density only)
        if free is not None:
            if free.density_level >= 2 and self.prev_density < 2 and not self.quiet \
                    and t - self.last_crowd_t > cfg.crowd_summary_min_interval_s:
                self.push_speech(t, "Busy ahead, go gently", 0.0)
                self.last_crowd_t = t
            self.prev_density = free.density_level

        return self._select(t, cands, danger)

    # ------------------------------------------------------------------ selection
    def _select(self, t: float, cands: List[Cue], danger: bool) -> Tuple[List[Cue], Dict[str, float]]:
        cfg = self.cfg
        while self.onsets and t - self.onsets[0] > 1.0:
            self.onsets.popleft()

        # hold recently active cues for a minimum on-time (anti-flicker)
        cand_keys = {c.key for c in cands}
        for key, cue in list(self.active.items()):
            if key not in cand_keys and cue.kind != CueKind.SPEECH and t - cue.onset_t < cfg.min_cue_on_s:
                cands.append(replace(cue))

        cands.sort(key=lambda c: (c.priority, -c.urgency))

        # speech bookkeeping
        if self.speaking is not None and t >= self.speaking_until:
            self.speaking = None
        if self.speaking is not None and danger:
            cut = self.speaking
            self.speaking = None          # danger cuts speech
            self.speaking_until = t
            if cut.timbre == "reply" and not getattr(cut, "_retried", False):
                again = replace(cut, key=cut.key + ":again")
                again._retried = True     # an interrupted answer is repeated once, when it is safe
                self.speech_q.appendleft((t, again))
        self.speech_q = deque((tq, c) for tq, c in self.speech_q
                              if t - tq <= (cfg.reply_stale_s if c.timbre == "reply" else cfg.speech_stale_s))

        # speech may start if nothing dangerous is playing and at most (budget-1) important
        # cues (caution or above) want the channel; it pre-empts soft cues and the beacon.
        n_important = sum(1 for c in cands if c.priority < CueKind.SOFT)
        ready_i = None
        if self.speaking is None and self.speech_q and not danger and n_important < cfg.max_concurrent_sounds:
            for i, (_, c) in enumerate(self.speech_q):
                if self.voice is None or self.voice.speech_ready(c.text):
                    ready_i = i
                    break
        if ready_i is not None:
            t_enq, sp = self.speech_q[ready_i]
            del self.speech_q[ready_i]
            self.speaking = sp
            dur = self.voice.speech_len(sp.text) if self.voice is not None else None
            self.speaking_until = t + (dur + 0.1 if dur else speech_duration(sp.text, self.tts_wpm))
            sp.onset_t = t
            self.speech_log.append((t, sp.text))
            if sp.timbre != "reply":
                self.said_at[sp.text] = t
                self.said_at = {k: v for k, v in self.said_at.items() if t - v < WHISPER_REPEAT_S}
            self.onsets.append(t)

        budget = cfg.max_concurrent_sounds - (1 if self.speaking is not None else 0)
        chosen: List[Cue] = []
        for c in cands:
            if len(chosen) >= budget:
                break
            if any(x.key == c.key for x in chosen):
                continue
            is_new = c.key not in self.active
            if is_new and c.priority >= CueKind.SOFT and len(self.onsets) >= cfg.max_onsets_per_s:
                continue
            chosen.append(c)

        out: List[Cue] = []
        new_active: Dict[str, Cue] = {}
        for c in chosen:
            prev = self.active.get(c.key)
            if prev is None:
                c.onset_t = t
                self.onsets.append(t)
                self.habit_ref[c.key] = (t, c.urgency)
            else:
                c.onset_t = prev.onset_t
                t_ref, u_ref = self.habit_ref.get(c.key, (t, c.urgency))
                if c.urgency > u_ref + 0.15:
                    self.habit_ref[c.key] = (t, c.urgency)
                elif t - t_ref > cfg.habituation_s and c.kind > CueKind.HEAD:
                    c.gain *= 10 ** (cfg.habituation_db / 20.0)
                    c.pulse_hz *= 0.6
            c.gain *= BASE_GAIN[c.kind]
            if danger and c.kind > CueKind.STOP:
                c.gain *= 0.5
            new_active[c.key] = c
            out.append(c)
        if self.speaking is not None:
            sp = self.speaking
            sp.gain = REPLY_GAIN if sp.timbre == "reply" else BASE_GAIN[CueKind.SPEECH]
            new_active[sp.key] = sp
            out.append(sp)
        for k in list(self.habit_ref):
            if k not in new_active:
                del self.habit_ref[k]
        self.active = new_active
        return out, self._haptics(out)

    @staticmethod
    def _haptics(cues: List[Cue]) -> Dict[str, float]:
        h = {"left": 0.0, "right": 0.0, "ahead": 0.0, "drop": 0.0}
        for c in cues:
            if c.kind == CueKind.STOP:
                for k in h:
                    h[k] = 1.0
            elif c.kind == CueKind.DROP and c.dist_m < 1.8:
                h["drop"] = max(h["drop"], 0.8)
            elif c.kind in (CueKind.CAUTION, CueKind.HEAD) and c.urgency > 0.4:
                side = "left" if c.az_deg < -9 else "right" if c.az_deg > 9 else "ahead"
                h[side] = max(h[side], 0.5)
        return h
