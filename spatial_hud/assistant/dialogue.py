"""Vantage voice assistant: a spoken conversation partner for the wearer.

The wearer talks ("what's ahead?", "is it clear?", "where's the door?", "fewer beeps") and Vantage
answers in one or two short sentences, through the same spatial audio channel as the alerts.
Answers come from the depth pipeline (instant, offline). "Describe" and "where is ..." also wake the
VLM. Anything else can optionally go to a chat model (Ollama / Gemini / OpenAI) with the current
scene as context.

It is also a companion (``companion.py``): it notices how the wearer feels, listens, can guide a
breathing exercise and always answers talk of self-harm with care and a crisis line.

Everything the wearer needs is a voice command (there is no keyboard on the Halo): rest / resume
guidance, quiet mode, louder / softer, slower / faster speech, repeat, stop, go to sleep, and
"Vantage" to wake up. ``hear`` applies the hands-free rules (wake word, follow-up window, barge-in).

Safety rules still win: the governor cuts an answer for any danger cue and repeats it afterwards.
"""

from __future__ import annotations

import math
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

from ..cognition.governor import speech_duration
from ..datatypes import CueKind, HUDOutput, Tier
from .companion import CRISIS, Companion

WAKE = re.compile(r"^\s*(?:(?:hey|ok|okay|hi)\s+)?(?:vantage|advantage|van tage)\b[\s,.!?]*", re.I)
WAKE_ANY = re.compile(r"(?:\b(?:hey|ok|okay|hi)\s+)?\b(?:vantage|advantage|van tage)\b[\s,.!?]*", re.I)
BARGE_IN = re.compile(r"^\s*(stop|wait|cancel|quiet|shh+|hold on|enough)\b", re.I)
FILLER = re.compile(r"^(ok|okay|hmm+|mm+|uh+|um+|ah+|oh|right|cool|alright|fine|i see|got it|nice|good)$")
FOLLOW_UP_S = 8.0          # after Vantage speaks, the wearer can answer without saying "Vantage"

HELP = ("Ask me what's ahead, which way, or where something is. Say rest mode, slower, or softer. "
        "Or just talk to me. I'm listening.")

DENSITY_WORDS = {0: "It's quiet around you", 1: "A few people around", 2: "It's busy", 3: "It's very crowded"}


def side_words(az: float) -> str:
    a = abs(az)
    if a < 10:
        return "ahead"
    s = "right" if az > 0 else "left"
    return f"slightly {s}" if a < 30 else f"on your {s}"


#: length of one walking step, in metres. Distances are spoken in steps, which a walker can feel,
#: not metres. 0.7 m is an average adult step; set VANTAGE_STEP_M / --step-length per wearer, or say
#: "my steps are short / long".
STEP_M = float(os.environ.get("VANTAGE_STEP_M", "0.7") or 0.7)
STEP_SIZES = {"short": 0.55, "normal": 0.7, "long": 0.8}


def steps(d: float, step_m: float = STEP_M, away: bool = True) -> str:
    """Distance as a walker counts it: "one step away", "about 4 steps away", "about 15 steps"."""
    if not math.isfinite(d):
        return "far away" if away else "a long way"
    n = d / max(0.2, step_m)
    if n < 0.75:
        txt = "less than a step"
    elif n < 1.5:
        txt = "one step"
    elif n <= 10:
        txt = f"about {round(n)} steps"
    else:
        txt = f"about {int(round(n / 5) * 5)} steps"
    return txt + (" away" if away else "")


def step_count(d: float, step_m: float = STEP_M) -> Optional[int]:
    return None if not math.isfinite(d) else max(0, int(round(d / max(0.2, step_m))))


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

    def __init__(self, hud, chat=None, speak: bool = True, clock: Callable[[], float] = time.time,
                 region: str = "", hooks: Optional[Dict[str, Callable]] = None, step_m: Optional[float] = None):
        self.hud = hud
        self.step_m = float(step_m or STEP_M)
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
        self.companion = Companion(self._say, region=region, clock=clock)
        self.asleep = False                 # "go to sleep": only the wake word is heard
        self.listen_until = 0.0             # wall time until which a follow-up needs no wake word
        self.last_user_t = clock()
        self.hooks: Dict[str, Callable] = hooks or {}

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
            gov = self.hud.gov
            busy = gov.is_speaking or gov.reply_pending
            self.companion.tick(busy)
            calm = all(c.kind >= CueKind.SOFT for c in out.cues)
            if calm and not busy and not self.asleep:
                self.companion.check_in(self.last_user_t)

    # ------------------------------------------------------------------ utterances
    def hear(self, text: str) -> Optional[str]:
        """Hands-free speech. Returns the reply, or None when the utterance was not meant for Vantage.

        Rules: the wake word ("Vantage ...") always works and wakes Vantage from sleep; right after
        Vantage has spoken (and during an emotional conversation) the wearer can answer without it;
        while Vantage is talking only the wake word or "stop / wait" gets through (barge-in), so its
        own voice and nearby conversations are ignored."""
        raw = (text or "").strip()
        if not raw:
            return None
        m = WAKE_ANY.search(raw)
        if CRISIS.search(raw.lower().replace("’", "'")):
            return self.handle(raw)          # always heard, whatever Vantage is doing
        if self.hud.gov.is_speaking and not m and not BARGE_IN.match(raw):
            return None
        if m:
            self.asleep = False
            return self.handle(raw[m.start():])
        if self.conversation_open() or BARGE_IN.match(raw):
            return self.handle(raw)
        return None

    def conversation_open(self) -> bool:
        if self.asleep:
            return False
        return self.clock() < self.listen_until or self.companion.in_conversation()

    def handle(self, text: str) -> str:
        """Process one utterance. Returns the reply text ('' = nothing to say)."""
        with self.lock:
            raw = (text or "").strip()
            if not raw:
                return ""
            self.log.append(Turn("user", raw, self.clock()))
            self.last_user_t = self.clock()
            q = WAKE.sub("", raw).strip().lower()
            q = q.replace("’", "'")
            q = re.sub(r"[^a-z0-9' ]+", " ", q)
            q = re.sub(r"\s+", " ", q).strip()
            if not q:
                self.asleep = False
                self.companion.cancel()
                return self._say("Yes?", intent="wake")
            if CRISIS.search(q):
                self.hud.gov.stop_speaking(self.t)      # answer straight away
            r = self.companion.crisis(q)
            if r is not None:
                return r
            for pattern, fn in self._commands():
                m = re.search(pattern, q)
                if m:
                    return fn(q, m)
            r = self.companion.reply(q)
            if r is not None:
                return r
            for pattern, fn in self._intents():
                m = re.search(pattern, q)
                if m:
                    return fn(q, m)
            if FILLER.match(q) and not self.companion.offer_open():
                self.listen_until = 0.0
                return ""
            if self.chat is None or self.companion.s.crisis:
                r = self.companion.follow_up(q)
                if r is not None:
                    return r
            return self._fallback(raw)

    def _commands(self):
        """Device control by voice: the wearer has no keyboard or screen."""
        return [
            (r"^(stop|cancel|shh+|quiet please|shut up|be quiet|stop talking|that's enough|enough|wait|hold on)$", self._stop),
            (r"\b(go to sleep|stop listening|good ?bye|bye|good night|that's all( for now)?|see you( later)?)\b", self._sleep),
            (r"^(help|what can (i|you) (say|do)|commands|options|what do i say)$|\bwhat can you do\b", self._help),
            (r"\b(i need help|help me|can you help)\b(?!.*\b(breathe|relax|calm)\b)", self._need_help),
            (r"\b(repeat|say (that|it) again|what did you say|pardon|come again)\b", self._repeat),
            (r"\b(rest mode|pause (the )?(guidance|navigation|guiding)|stop guiding|i'?m (sitting|resting|stopping|"
             r"taking a break|having a break)|sitting down|taking a break)\b", self._rest),
            (r"\b(resume|start guiding|guidance on|guide me|let'?s go|i'?m walking( again)?|back to normal|"
             r"(normal|full) mode|more (sounds|detail|beeps)|unmute)\b", self._resume),
            (r"\b(quiet|silent|calm) mode\b|\b(fewer|less) (sounds|beeps|noise)\b|too (many|much) (sounds|beeps|noise)|\bmute\b",
             self._quiet_on),
            (r"\b(speak|talk|say it|go)? ?(slower|more slowly|slowly)\b(?!.*walk)|\bslow down (your|the) (voice|speech)\b",
             lambda q, m: self._rate(-20)),
            (r"\b(speak|talk) (faster|quicker|more quickly)\b|\bspeed up\b|^faster$", lambda q, m: self._rate(20)),
            (r"\b(louder|volume up|speak up|turn it up|can'?t hear)\b", lambda q, m: self._volume(1.35)),
            (r"\b(softer|volume down|turn it down|too loud|quieter|lower (the )?volume)\b", lambda q, m: self._volume(1 / 1.35)),
            (r"\b(test|team|developer|debug|overlay) (mode|view|screen)\b", lambda q, m: self._mode("test")),
            (r"\bwearer (mode|view|screen)\b", lambda q, m: self._mode("wearer")),
            (r"\b(my steps are|my stride is|i take|i walk with|count) (quite |very |really )?"
             r"(short|shorter|small|smaller|little|tiny|long|longer|big|bigger|large|normal|average)( steps| strides)?\b|"
             r"\b(use|count) (normal|average) steps\b", self._set_steps),
            (r"\bwhat time\b|\bthe time\b", self._time),
            (r"\bwhat day\b|\b(what'?s|what is) the date\b|\btoday'?s date\b", self._date),
        ]

    def _intents(self):
        return [
            (r"\b(which way|where (should|do|can) i go|find (a |me a )?(gap|way|path)|way (around|through)|go around|best way)\b",
             self._which_way),
            (r"\b(is it|is the (way|path)|am i) (clear|safe|ok|okay)\b|\bcan i (go|walk|keep going)\b|\b(clear|safe) ahead\b|\banything (ahead|in front)\b",
             self._is_clear),
            (r"\b(how (many|busy|crowded)|crowd|crowded|busy|people)\b", self._crowd),
            (r"\b(stairs?|steps?|curb|kerb|drop|edge|hole)\b", self._drops),
            (r"\bwhere(?:'s| is| are)(?: the| a| my)? (?P<obj>[a-z ]{2,30})$|\b(?:find|look for)(?: the| a| my)? (?P<obj2>[a-z ]{2,30})$",
             self._where_is),
            (r"\b(what('s| is) (around|ahead|in front|there|here|this)|describe|what (do|can) you see|look around|where am i|"
             r"tell me what|i'?m lost)",
             self._describe),
            (r"^(hi|hello|hey|good (morning|afternoon|evening)|hiya|yo)\b", self._greet),
            (r"\b(thanks|thank you|cheers)\b", lambda q, m: self._say(
                self.companion._pick("thanks", ["You're welcome.", "Any time.", "Happy to help."]), intent="thanks")),
        ]

    # ------------------------------------------------------------------ intents
    def _stop(self, q, m) -> str:
        self.hud.gov.stop_speaking(self.t)
        self.looking_for = None
        self.companion.cancel()
        self.listen_until = self.clock() + FOLLOW_UP_S
        self.log.append(Turn("vantage", "(stopped talking)", self.clock(), "stop"))
        return ""

    def _sleep(self, q, m) -> str:
        self.companion.cancel()
        txt = self._say("Okay. I'll be quiet, and still warn you about anything close. Say Vantage when you need me.",
                        intent="sleep")
        self.asleep = True
        self.listen_until = 0.0
        return txt

    def _help(self, q, m) -> str:
        return self._say(HELP, intent="help")

    def _need_help(self, q, m) -> str:
        self.companion._offer("talk")
        return self._say("I'm here. Do you need help finding your way, or would you like to talk?", intent="help")

    def _greet(self, q, m) -> str:
        name = f", {self.companion.s.name}" if self.companion.s.name else ""
        hour = time.localtime(self.clock()).tm_hour
        part = "Good morning" if hour < 12 else "Good afternoon" if hour < 18 else "Good evening"
        return self._say(f"{part}{name}. I'm here. How can I help?", intent="greet")

    def _rest(self, q, m) -> str:
        self.hud.gov.quiet = True
        self.hud.gov.whispers = False
        return self._say("Okay, resting. I'll stay quiet, and only speak up if something is very close.", intent="rest")

    def _resume(self, q, m) -> str:
        self.hud.gov.quiet = False
        self.hud.gov.whispers = True
        return self._say("Okay, I'm guiding you again.", intent="resume")

    def _rate(self, d: int) -> str:
        a = self.hud.cfg.audio
        a.tts_wpm = int(np.clip(a.tts_wpm + d, 115, 215))
        self.hud.gov.tts_wpm = a.tts_wpm
        at_limit = a.tts_wpm in (115, 215)
        word = "That's as slow as I go." if at_limit and d < 0 else "That's as fast as I go." if at_limit \
            else "Is this better?" if d < 0 else "Okay, a little quicker."
        return self._say(word, intent="rate")

    def _mode(self, mode: str) -> str:
        hook = self.hooks.get("mode")
        if hook is None:
            return self._say("There's no screen to switch right now.", intent="mode")
        hook(mode)
        return self._say("Showing the team view." if mode == "test" else "Back to the wearer view.", intent="mode")

    def _date(self, q, m) -> str:
        return self._say(time.strftime("It's %A, the %-d of %B.", time.localtime(self.clock())), intent="time")

    def _repeat(self, q, m) -> str:
        return self._say(self.last_reply or "I haven't said anything yet.", intent="repeat")

    def _quiet_on(self, q, m) -> str:
        self.hud.gov.quiet = True
        return self._say("Quiet mode. I'll only let you know about close obstacles and drops.", intent="quiet")

    def _volume(self, k: float) -> str:
        a = self.hud.cfg.audio
        a.master_gain = float(np.clip(a.master_gain * k, 0.15, 1.6))
        word = "Is this better?" if k > 1 else "Is this softer?"
        if a.master_gain in (0.15, 1.6):
            word = "That's the limit."
        return self._say(word, intent="volume")

    def _time(self, q, m) -> str:
        return self._say(time.strftime("It's %-I:%M %p.", time.localtime(self.clock())), intent="time")

    def _which_way(self, q, m) -> str:
        if not self._sensor_ok():
            return self._say(self._blind_msg(), intent="way")
        f = self.out.free if self.out else None
        if f is None:
            return self._say("I can't judge the path yet. Give me a second.", intent="way")
        straight = self._straight_clear()
        drop = self._nearest_drop()
        warn = f"Gently, there's a drop-off {side_words(drop[0])}, {self._steps(drop[1])}. " \
            if drop is not None and drop[1] < 3.0 else ""
        if straight >= 3.0 and abs(f.best_deg) < 10:
            return self._say(f"{warn}Straight on is clear for {self._steps(straight, away=False)}.", intent="way")
        if f.best_clear_m < 1.0:
            return self._say(f"{warn}It's blocked close by. Let's pause a moment, or turn around.", intent="way")
        a = abs(f.best_deg)
        side = "right" if f.best_deg > 0 else "left"
        # walking words, not degrees: under 7 straight, under 20 bear, under 40 a little, else turn
        turn = "Keep straight" if a < 7 else f"Bear slightly {side}" if a < 20 else \
            f"Turn {side} a little" if a < 40 else f"Turn {side}"
        return self._say(f"{warn}{turn}. There's room for {self._steps(f.best_clear_m, away=False)}.",
                         az=f.best_deg, intent="way")

    def _is_clear(self, q, m) -> str:
        if not self._sensor_ok():
            return self._say(self._blind_msg(), intent="clear")
        parts = []
        danger = self._danger_tracks()
        drop = self._nearest_drop()
        if drop is not None and drop[1] < 3.0:
            parts.append(f"Gently, there's a drop-off {side_words(drop[0])}, {self._steps(drop[1])}.")
        if danger:
            tr = danger[0]
            what = "a wall" if tr.structure else "someone" if tr.max_h > 1.2 else "something low"
            parts.append(f"Not quite. There's {what} {side_words(tr.az_deg)}, {self._steps(tr.dist)}.")
        straight = self._straight_clear()
        if not parts:
            if straight >= 2.0:
                parts.append(f"Yes, clear ahead for {self._steps(straight, away=False)}.")
            else:
                parts.append(f"Something is ahead, {self._steps(straight)}.")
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
            s += f". I can see {n} {'person' if n == 1 else 'people'} within {self._steps(6.0, away=False)}"
            s += f", {coming} coming toward you." if coming else "."
        else:
            s += "."
        if lvl >= 2:
            s += " Take it slowly and go with the flow."
        return self._say(s, intent="crowd")

    def _drops(self, q, m) -> str:
        if not self._sensor_ok():
            return self._say(self._blind_msg(), intent="drops")
        drop = self._nearest_drop()
        named = [s for s in self.seen.values() if re.search(r"stair|step|curb|kerb|edge", s.label, re.I)]
        if drop is not None:
            extra = f" It looked like {named[-1].label.lower()}." if named else ""
            return self._say(f"Yes, a drop-off {side_words(drop[0])}, {self._steps(drop[1])}.{extra}", az=drop[0], intent="drops")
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
        parts.append(f"clear ahead for {self._steps(straight, away=False)}" if straight >= 2
                     else f"something ahead, {self._steps(straight)}")
        drop = self._nearest_drop()
        if drop is not None and drop[1] < 3.5:
            parts.append(f"a drop-off {side_words(drop[0])}")
        recent = [s for s in self.seen.values() if self.t - s.t < 15]
        if recent:
            s = max(recent, key=lambda s: s.t)
            parts.append(f"{s.label.lower()} {side_words(s.az)}")
        txt = ", ".join(p for p in parts if p) + ". I'll take a closer look."
        return self._say(txt[0].upper() + txt[1:], intent="describe")

    def _fallback(self, raw: str) -> str:
        if self.chat is not None:
            ctx = self.scene_summary()
            self.log.append(Turn("vantage", "(thinking…)", self.clock(), "chat-wait"))

            def work():
                try:
                    ans = self.chat.ask(raw, ctx)
                except Exception:  # noqa: BLE001 - network errors are spoken, not raised
                    ans = "Sorry, I couldn't think of an answer just now. I'm still here, and still guiding you."
                with self.lock:
                    self._pending_chat.append(ans or "Sorry, I don't know.")
            threading.Thread(target=work, daemon=True).start()
            return "…"
        return self._say(self.companion._pick("unknown", [
            "Sorry, I didn't quite catch that. You can ask about the way ahead, or just talk to me.",
            "I'm not sure I understood. Could you say it another way?",
        ]), intent="unknown")

    # ------------------------------------------------------------------ helpers
    def _steps(self, d: float, away: bool = True) -> str:
        return steps(d, self.step_m, away)

    def _set_steps(self, q, m) -> str:
        size = "short" if re.search(r"short|small|little|tiny", q) else "long" if re.search(r"long|big|large", q) else "normal"
        self.step_m = STEP_SIZES[size]
        return self._say({"short": "Okay, I'll count shorter steps.", "long": "Okay, I'll count longer steps.",
                          "normal": "Okay, I'll count average steps."}[size], intent="steps")

    def _say(self, text: str, az: float = 0.0, intent: str = "") -> str:
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            return ""
        self.last_reply = text
        self.listen_until = self.clock() + speech_duration(text, self.hud.gov.tts_wpm) + FOLLOW_UP_S
        self.log.append(Turn("vantage", text, self.clock(), intent))
        del self.log[:-200]
        if self.speak:
            self.hud.gov.push_reply(self.t, text, az)
        return text

    def _sensor_ok(self) -> bool:
        return self.out is not None and self.out.grid is not None

    @staticmethod
    def _blind_msg() -> str:
        return "I can't see right now, the camera isn't sending depth. Please use your cane, and pause if unsure."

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
        sc = lambda d: step_count(d, self.step_m)  # noqa: E731
        drop = self._nearest_drop()
        return {
            "distances_in": f"walking steps (one step is about {self.step_m:.2f} m)",
            "clear_ahead_steps": sc(self._straight_clear()),
            "best_gap_deg": round(f.best_deg) if f else None,
            "crowd": DENSITY_WORDS.get(f.density_level if f else 0),
            "people_within_6m": len(people),
            "nearest_obstacles": [{"where": side_words(t.az_deg), "steps": sc(t.dist),
                                   "kind": "wall" if t.structure else "person" if t.max_h > 1.2 else "low object"}
                                  for t in sorted(out.tracks, key=lambda t: t.dist)[:4]],
            "drop_off": None if drop is None else {"where": side_words(drop[0]), "steps": sc(drop[1])},
            "recently_seen": [f"{s.label} ({side_words(s.az)})" for s in self.seen.values() if self.t - s.t < 60],
            "quiet_mode": self.hud.gov.quiet,
        }

    def transcript(self, n: int = 40) -> List[dict]:
        with self.lock:
            return [dict(who=x.who, text=x.text, t=x.t, intent=x.intent) for x in self.log[-n:]]
