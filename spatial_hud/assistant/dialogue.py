"""Vantage voice assistant: a spoken conversation partner for the wearer.

The wearer talks ("what's ahead?", "is it clear?", "where's the door?", "fewer beeps") and Vantage
answers in one or two short sentences, through the same spatial audio channel as the alerts.
Answers come from the depth pipeline (instant, offline). "Describe" and "where is ..." also wake the
VLM. Anything else can optionally go to a chat model (Ollama / Gemini / OpenAI) with the current
scene as context.

Safety rules still win: the governor cuts an answer for any danger cue and repeats it afterwards.
"""

from __future__ import annotations

import math
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

from ..datatypes import HUDOutput, Tier

WAKE = re.compile(r"^\s*(?:(?:hey|ok|okay|hi)\s+)?(?:vantage|advantage|van tage)\b[\s,.!?]*", re.I)

HELP = ("Ask me: what's ahead, is it clear, which way, how busy, any stairs, or where's the door. "
        "Say quiet mode for fewer sounds, or stop.")

DENSITY_WORDS = {0: "It's quiet around you", 1: "A few people around", 2: "It's busy", 3: "It's very crowded"}


def side_words(az: float) -> str:
    a = abs(az)
    if a < 10:
        return "ahead"
    s = "right" if az > 0 else "left"
    return f"slightly {s}" if a < 30 else f"on your {s}"


def metres(d: float) -> str:
    if not math.isfinite(d):
        return "far away"
    if d < 1.0:
        return "less than a metre away"
    r = round(d * 2) / 2
    return f"about {r:g} metre{'s' if r != 1 else ''} away"


@dataclass
class Turn:
    who: str          # "user" | "vantage"
    text: str
    t: float          # wall clock
    intent: str = ""


@dataclass
class Sighting:
    label: str
    az: float
    t: float          # HUD time


class Assistant:
    """Turns an utterance into an answer. Call ``observe`` every frame, ``handle`` per utterance."""

    def __init__(self, hud, chat=None, speak: bool = True, clock: Callable[[], float] = time.time):
        self.hud = hud
        self.chat = chat                    # optional ChatClient (assistant/chat.py)
        self.speak = speak
        self.clock = clock
        self.out: Optional[HUDOutput] = None
        self.t = 0.0
        self.seen: Dict[str, Sighting] = {}
        self.log: List[Turn] = []
        self.last_reply = ""
        self.looking_for: Optional[Tuple[str, float]] = None    # (thing, hud time asked)
        self.describe_until = -1.0
        self.lock = threading.RLock()
        self._pending_chat: List[str] = []

    # ------------------------------------------------------------------ per frame
    def observe(self, out: HUDOutput) -> None:
        with self.lock:
            self.out = out
            self.t = out.t
            for w in out.whispers:
                self.seen[w.label.lower()] = Sighting(w.label, w.az_deg, out.t)
                if self.looking_for and self.looking_for[0] in w.label.lower():
                    self._say(f"Found it. {w.label}, {side_words(w.az_deg)}.", az=w.az_deg, intent="find")
                    self.looking_for = None
            if self.looking_for and out.t - self.looking_for[1] > 6.0:
                self._say(f"I couldn't see the {self.looking_for[0]}. Try turning slowly and ask again.", intent="find")
                self.looking_for = None
            self.seen = {k: v for k, v in self.seen.items() if out.t - v.t < 120.0}
            while self._pending_chat:
                self._say(self._pending_chat.pop(0), intent="chat")

    # ------------------------------------------------------------------ utterances
    def handle(self, text: str) -> str:
        """Process one utterance. Returns the reply text ('' = nothing to say)."""
        with self.lock:
            raw = (text or "").strip()
            if not raw:
                return ""
            self.log.append(Turn("user", raw, self.clock()))
            q = WAKE.sub("", raw).strip().lower()
            q = re.sub(r"[^a-z0-9' ]+", " ", q)
            q = re.sub(r"\s+", " ", q).strip()
            if not q:
                return self._say("Yes?", intent="wake")
            for pattern, fn in self._intents():
                m = re.search(pattern, q)
                if m:
                    return fn(q, m)
            return self._fallback(raw)

    def _intents(self):
        return [
            (r"^(stop|cancel|shh+|quiet please|shut up|be quiet|stop talking|that's enough|enough)$", self._stop),
            (r"\b(help|what can (i|you) (say|do)|commands|options)\b", self._help),
            (r"\b(repeat|say (that|it) again|what did you say|pardon|come again)\b", self._repeat),
            (r"\b(quiet|silent) mode\b|\b(fewer|less) (sounds|beeps|noise)\b|too (many|much) (sounds|beeps|noise)|\bmute\b",
             self._quiet_on),
            (r"\b(normal|full) mode\b|\bmore (sounds|detail|beeps)\b|\bunmute\b", self._quiet_off),
            (r"\b(louder|volume up|speak up|turn it up)\b", lambda q, m: self._volume(1.4)),
            (r"\b(softer|volume down|turn it down|too loud|lower)\b", lambda q, m: self._volume(1 / 1.4)),
            (r"\bwhat time\b|\bthe time\b", self._time),
            (r"\b(which way|where (should|do|can) i go|find (a |me a )?(gap|way|path)|way (around|through)|go around|best way)\b",
             self._which_way),
            (r"\b(is it|is the (way|path)|am i) (clear|safe|ok|okay)\b|\bcan i (go|walk|keep going)\b|\b(clear|safe) ahead\b|\banything (ahead|in front)\b",
             self._is_clear),
            (r"\b(how (many|busy|crowded)|crowd|crowded|busy|people)\b", self._crowd),
            (r"\b(stairs?|steps?|curb|kerb|drop|edge|hole)\b", self._drops),
            (r"\bwhere(?:'s| is| are)(?: the| a| my)? (?P<obj>[a-z ]{2,30})$|\b(?:find|look for)(?: the| a| my)? (?P<obj2>[a-z ]{2,30})$",
             self._where_is),
            (r"\b(what('s| is) (around|ahead|in front|there|here|this)|describe|what (do|can) you see|look around|where am i|tell me what)",
             self._describe),
            (r"^(hi|hello|hey|good (morning|afternoon|evening))\b", lambda q, m: self._say(
                "Hi, I'm Vantage. Ask me what's ahead, or say help.", intent="greet")),
            (r"\b(thanks|thank you|cheers)\b", lambda q, m: self._say("You're welcome.", intent="thanks")),
        ]

    # ------------------------------------------------------------------ intents
    def _stop(self, q, m) -> str:
        self.hud.gov.stop_speaking(self.t)
        self.looking_for = None
        self.log.append(Turn("vantage", "(stopped talking)", self.clock(), "stop"))
        return ""

    def _help(self, q, m) -> str:
        return self._say(HELP, intent="help")

    def _repeat(self, q, m) -> str:
        return self._say(self.last_reply or "I haven't said anything yet.", intent="repeat")

    def _quiet_on(self, q, m) -> str:
        self.hud.gov.quiet = True
        return self._say("Quiet mode. I'll only warn you about close obstacles and drops.", intent="quiet")

    def _quiet_off(self, q, m) -> str:
        self.hud.gov.quiet = False
        return self._say("Normal mode. You'll hear early warnings and the path guide again.", intent="normal")

    def _volume(self, k: float) -> str:
        a = self.hud.cfg.audio
        a.master_gain = float(np.clip(a.master_gain * k, 0.15, 1.6))
        word = "Louder" if k > 1 else "Softer"
        if a.master_gain in (0.15, 1.6):
            word = "That's the limit"
        return self._say(f"{word}.", intent="volume")

    def _time(self, q, m) -> str:
        return self._say(time.strftime("It's %-I:%M %p."), intent="time")

    def _which_way(self, q, m) -> str:
        if not self._sensor_ok():
            return self._say(self._blind_msg(), intent="way")
        f = self.out.free if self.out else None
        if f is None:
            return self._say("I can't judge the path yet. Give me a second.", intent="way")
        straight = self._straight_clear()
        if straight >= 3.0 and abs(f.best_deg) < 10:
            return self._say(f"Straight on is clear for {metres(straight).replace(' away', '')}.", intent="way")
        if f.best_clear_m < 1.0:
            return self._say("Everything is blocked close by. Stop and wait a moment, or turn around.", intent="way")
        turn = "a little" if abs(f.best_deg) < 20 else ""
        side = "right" if f.best_deg > 0 else "left"
        return self._say(f"Go {turn} {side}, about {abs(round(f.best_deg / 5) * 5):.0f} degrees. "
                         f"There's room for {metres(f.best_clear_m).replace(' away', '')}.".replace("  ", " "),
                         az=f.best_deg, intent="way")

    def _is_clear(self, q, m) -> str:
        if not self._sensor_ok():
            return self._say(self._blind_msg(), intent="clear")
        parts = []
        danger = self._danger_tracks()
        drop = self._nearest_drop()
        if drop is not None and drop[1] < 3.0:
            parts.append(f"Careful, a drop-off {side_words(drop[0])}, {metres(drop[1])}.")
        if danger:
            tr = danger[0]
            what = "a wall" if tr.structure else "someone" if tr.max_h > 1.2 else "something low"
            parts.append(f"Not quite. There's {what} {side_words(tr.az_deg)}, {metres(tr.dist)}.")
        straight = self._straight_clear()
        if not parts:
            if straight >= 2.0:
                parts.append(f"Yes, clear ahead for {metres(straight).replace(' away', '')}.")
            else:
                parts.append(f"Something is ahead, {metres(straight)}.")
        return self._say(" ".join(parts), intent="clear")

    def _crowd(self, q, m) -> str:
        if not self._sensor_ok():
            return self._say(self._blind_msg(), intent="crowd")
        f = self.out.free if self.out else None
        people = [tr for tr in (self.out.tracks if self.out else []) if not tr.structure and tr.max_h > 1.2 and tr.dist < 6]
        lvl = f.density_level if f is not None else 0
        n = len(people)
        s = DENSITY_WORDS.get(lvl, "It's busy")
        if n:
            coming = sum(1 for tr in people if float(tr.nearest @ tr.vel) < -0.3 * tr.dist)
            s += f". I can see {n} {'person' if n == 1 else 'people'} within 6 metres"
            s += f", {coming} coming toward you." if coming else "."
        else:
            s += "."
        if lvl >= 2:
            s += " Slow down and keep with the flow."
        return self._say(s, intent="crowd")

    def _drops(self, q, m) -> str:
        if not self._sensor_ok():
            return self._say(self._blind_msg(), intent="drops")
        drop = self._nearest_drop()
        named = [s for s in self.seen.values() if re.search(r"stair|step|curb|kerb|edge", s.label, re.I)]
        if drop is not None:
            extra = f" It looked like {named[-1].label.lower()}." if named else ""
            return self._say(f"Yes, a drop-off {side_words(drop[0])}, {metres(drop[1])}.{extra}", az=drop[0], intent="drops")
        if named and self.t - named[-1].t < 20:
            return self._say(f"Earlier I saw {named[-1].label.lower()}, {side_words(named[-1].az)}. "
                             "None right in front of you now.", intent="drops")
        return self._say("No stairs or drop-offs in front of you.", intent="drops")

    def _where_is(self, q, m) -> str:
        obj = (m.group("obj") or m.group("obj2") or "").strip()
        obj = re.sub(r"\b(please|now|for me)\b", "", obj).strip()
        if not obj:
            return self._describe(q, m)
        key = obj.split()[-1].rstrip("s")
        hits = [s for s in self.seen.values() if key in s.label.lower()]
        if hits:
            s = max(hits, key=lambda s: s.t)
            age = self.t - s.t
            if age < 5:
                text = f"{s.label}, {side_words(s.az)}."
            else:
                text = f"I saw it {'a moment ago' if age < 30 else 'earlier'}: {s.label[:1].lower() + s.label[1:]}, it was {side_words(s.az)}."
            return self._say(text, az=s.az, intent="find")
        self.looking_for = (key, self.t)
        self.hud.query()
        return self._say(f"Looking for the {obj}.", intent="find")

    def _describe(self, q, m) -> str:
        if not self._sensor_ok():
            return self._say(self._blind_msg(), intent="describe")
        self.hud.query()        # wakes the VLM; its 2-4 word tags follow as whispers
        f = self.out.free if self.out else None
        parts = [DENSITY_WORDS.get(f.density_level if f else 0, "")]
        straight = self._straight_clear()
        parts.append(f"clear ahead for {metres(straight).replace(' away', '')}" if straight >= 2
                     else f"something ahead, {metres(straight)}")
        drop = self._nearest_drop()
        if drop is not None and drop[1] < 3.5:
            parts.append(f"a drop-off {side_words(drop[0])}")
        recent = [s for s in self.seen.values() if self.t - s.t < 15]
        if recent:
            s = max(recent, key=lambda s: s.t)
            parts.append(f"{s.label.lower()} {side_words(s.az)}")
        txt = ", ".join(p for p in parts if p) + ". Let me take a closer look."
        return self._say(txt[0].upper() + txt[1:], intent="describe")

    def _fallback(self, raw: str) -> str:
        if self.chat is not None:
            ctx = self.scene_summary()
            self.log.append(Turn("vantage", "(thinking…)", self.clock(), "chat-wait"))

            def work():
                try:
                    ans = self.chat.ask(raw, ctx)
                except Exception as e:  # noqa: BLE001 - network errors are spoken, not raised
                    ans = f"Sorry, I couldn't reach the assistant ({type(e).__name__})."
                with self.lock:
                    self._pending_chat.append(ans or "Sorry, I don't know.")
            threading.Thread(target=work, daemon=True).start()
            return "…"
        return self._say("I can tell you what's ahead, find a way through, or look for something. Say help to hear more.",
                         intent="unknown")

    # ------------------------------------------------------------------ helpers
    def _say(self, text: str, az: float = 0.0, intent: str = "") -> str:
        text = re.sub(r"\s+", " ", text).strip()
        self.last_reply = text
        self.log.append(Turn("vantage", text, self.clock(), intent))
        del self.log[:-200]
        if self.speak:
            self.hud.gov.push_reply(self.t, text, az)
        return text

    def _sensor_ok(self) -> bool:
        return self.out is not None and self.out.grid is not None

    @staticmethod
    def _blind_msg() -> str:
        return "I can't see right now. The camera isn't sending depth. Use your cane and stop if unsure."

    def _straight_clear(self) -> float:
        f = self.out.free if self.out else None
        if f is None:
            return float("inf")
        k0 = int(np.argmin(np.abs(f.headings_deg)))
        return float(f.clearance_m[k0])

    def _danger_tracks(self):
        tr = [t for t in (self.out.tracks if self.out else []) if t.tier >= Tier.CAUTION or (t.dist < 1.2 and abs(t.az_deg) < 30)]
        return sorted(tr, key=lambda t: t.dist)

    def _nearest_drop(self) -> Optional[Tuple[float, float]]:
        """A drop-off seen right now (or in the last second, while it slips under the camera's view)."""
        seen = [(d.az_deg, d.dist_m) for d in (self.out.drops if self.out else [])]
        recent = [(az, m["d"]) for az, m in self.hud.gov.drop_mem.items()
                  if m["hits"] >= 2 and self.t - m["t"] < 1.0 and abs(az) <= 20]
        live = seen + recent
        return min(live, key=lambda x: x[1]) if live else None

    def scene_summary(self) -> dict:
        """Compact scene description for the chat model (and the GUI)."""
        out = self.out
        if out is None or out.grid is None:
            return {"sensor": "no depth"}
        f = out.free
        people = [t for t in out.tracks if not t.structure and t.max_h > 1.2 and t.dist < 6]
        return {
            "clear_ahead_m": round(self._straight_clear(), 1) if math.isfinite(self._straight_clear()) else None,
            "best_gap_deg": round(f.best_deg) if f else None,
            "crowd": DENSITY_WORDS.get(f.density_level if f else 0),
            "people_within_6m": len(people),
            "nearest_obstacles": [{"where": side_words(t.az_deg), "m": round(t.dist, 1),
                                   "kind": "wall" if t.structure else "person" if t.max_h > 1.2 else "low object"}
                                  for t in sorted(out.tracks, key=lambda t: t.dist)[:4]],
            "drop_off": (lambda d: None if d is None else {"where": side_words(d[0]), "m": round(d[1], 1)})(self._nearest_drop()),
            "recently_seen": [f"{s.label} ({side_words(s.az)})" for s in self.seen.values() if self.t - s.t < 60],
            "quiet_mode": self.hud.gov.quiet,
        }

    def transcript(self, n: int = 40) -> List[dict]:
        with self.lock:
            return [dict(who=x.who, text=x.text, t=x.t, intent=x.intent) for x in self.log[-n:]]
