"""Vantage as a companion: warm, calm conversation, offline.

Navigation is what Vantage is *for*, but a person walking alone may also feel left out, low,
anxious or just want someone to talk to. This module gives the assistant a gentle, honest voice
for that:

* it notices feelings (lonely / left out, low / depressed, anxious / overwhelmed, tired, angry,
  bored, happy) and answers with validation first, then one soft, optional next step;
* it listens: follow-up sentences in an emotional conversation get reflective answers, and after a
  few turns it gently suggests a person they trust, without pushing;
* it can guide a short breathing exercise, paced by the audio channel;
* it remembers the wearer's name, does small talk, jokes and fun facts;
* it is honest that it is not a person or a therapist;
* **safety first**: any mention of suicide or self-harm gets an immediate, caring answer with a
  crisis line (``VANTAGE_REGION`` = in / us / uk / ...), before any other intent and without
  waiting for a chat model.

Everything here is plain rules and short scripted lines, so it works on the CM5 with no internet.
With ``--chat`` the open-ended follow-ups go to the chat model instead (with a companion prompt),
while the crisis path stays local.
"""

from __future__ import annotations

import os
import random
import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Deque, Dict, List, Optional, Tuple

CRISIS_LINES = {
    "in": "Tele-MANAS on 1 4 4 1 6",
    "us": "the 9 8 8 crisis line",
    "uk": "Samaritans on 1 1 6, 1 2 3",
    "ie": "Samaritans on 1 1 6, 1 2 3",
    "ca": "the 9 8 8 crisis line",
    "au": "Lifeline on 13 11 14",
}
CRISIS_DISPLAY = {"in": "Tele-MANAS 14416", "us": "988", "uk": "Samaritans 116 123", "ie": "Samaritans 116 123",
                  "ca": "988", "au": "Lifeline 13 11 14"}

FIRST = r"(?:\bi'?m\b|\bi am\b|\bim\b|\bi feel\b|\bfeeling\b|\bi'?ve been\b|\bi get\b|\bi got\b|\bmakes me\b|\bi'?m so\b|\bfeel so\b)"

CRISIS = re.compile(
    r"\b(kill(ing)? myself|suicid\w*|end (it all|my life|everything)|want(ed)? to die|wanna die|"
    r"don'?t want to (live|be alive|be here|wake up)|no reason to live|better off (dead|without me)|"
    r"(hurt|harm|cut)(ing)? myself|self harm|can'?t go on|give up on (life|everything))\b")

FEELINGS: List[Tuple[str, str]] = [
    ("lonely", r"\b(lonely|left out|all alone|so alone|on my own|isolated|ignored|invisible|excluded|no friends|"
               r"no ?one (cares|talks|listens|likes|loves|wants)|nobody (cares|talks|listens|likes|loves|wants)|"
               r"don'?t belong|feel alone)\b"),
    ("low", r"\b(depressed|depression|hopeless|heartbroken|worthless|i want to cry|been crying|feel empty)\b|"
            + FIRST + r".{0,20}\b(sad|down|low|unhappy|miserable|empty|upset|hurt|hurting|awful|terrible|"
                      r"crying|broken|lost|rubbish|horrible|not okay|not ok|not good|not great)\b|\bbad day\b"),
    ("anxious", r"\b(panic attack|panicking|anxiety|overwhelmed|too much for me)\b|"
                + FIRST + r".{0,20}\b(anxious|nervous|scared|afraid|frightened|panicky|stressed|worried|"
                          r"tense|on edge|freaking out)\b"),
    ("tired", FIRST + r".{0,20}\b(tired|exhausted|sleepy|worn out|drained|knackered)\b"),
    ("angry", FIRST + r".{0,20}\b(angry|frustrated|annoyed|fed up|mad|furious|irritated)\b|\bi hate (this|it|everything)\b"),
    ("bored", r"\b(i'?m bored|so bored|bored|nothing to do)\b"),
    ("better", FIRST + r".{0,20}\b(better|a bit better|calmer|okay now|ok now)\b|"
               r"^(a (bit|little|lot) |much |a bit |bit )?(better|calmer)\b"),
    ("happy", FIRST + r".{0,20}\b(happy|great|good|wonderful|excited|fine|alright|amazing|fantastic|glad)\b"),
]

REPLIES: Dict[str, List[str]] = {
    "lonely": [
        "{name}I'm sorry you're feeling left out. That really hurts. I'm here with you. Do you want to tell me what happened?",
        "{name}Feeling alone is so hard. You're not alone right now, I'm right here. Would you like to talk about it?",
        "{name}That sounds lonely, and it matters. Thank you for telling me. I'm listening, whenever you're ready.",
    ],
    "low": [
        "{name}I'm sorry you're feeling low. There's no rush. Do you want to talk about what's weighing on you?",
        "{name}That sounds really heavy. You don't have to carry it on your own. I'm listening.",
        "{name}Thank you for telling me how you feel. We can talk, or take a few slow breaths together. Whatever helps.",
    ],
    "anxious": [
        "{name}That sounds like a lot. You're safe right now, and I'm here. Would you like to take a few slow breaths with me?",
        "{name}It's okay to feel this way. Let's slow down together. Shall I guide a short breathing exercise?",
        "{name}I'm right here. If it helps, we can stop for a moment at the side, and breathe slowly together.",
    ],
    "tired": [
        "It's okay to rest. You've done a lot. If you stop, say rest mode, and I'll keep things quiet.",
        "Sounds like a long day. Take it gently. I'll keep watch while you take a break.",
    ],
    "angry": [
        "That sounds really frustrating. It's okay to feel that way. Do you want to tell me what happened?",
        "I hear you. That would annoy anyone. I'm here if you want to talk it through.",
    ],
    "bored": [
        "Want to hear a fun fact, or shall we just chat? I'm happy either way.",
    ],
    "better": [
        "I'm really glad you're feeling a bit better. I'm here if you need me.",
        "That's good to hear. Take your time, there's no hurry.",
    ],
    "happy": [
        "That's lovely to hear. I'm glad you're feeling good.",
        "Good to hear. I'm here if you need anything.",
    ],
}
OFFERS = {"lonely": "talk", "low": "talk", "anxious": "breathe", "angry": "talk", "bored": "fact"}
NEGATIVE = {"lonely", "low", "anxious", "angry"}

REFLECT = [
    "I hear you. That sounds really hard.",
    "Thank you for sharing that with me. Tell me more, if you'd like.",
    "That makes sense. Anyone would feel that way.",
    "I'm still here, listening.",
    "That's a lot to hold. You're doing well just by talking about it.",
]
NUDGE = ("You're doing well by talking about it. Is there someone you trust you could call later? "
         "I'll keep you company until then.")

BREATHING = [
    ("Let's breathe together. Breathe in slowly through your nose.", 3.5),
    ("And breathe out, slowly.", 4.5),
    ("Again. Breathe in.", 3.5),
    ("And gently out.", 4.5),
    ("One more time. In.", 3.5),
    ("And slowly out.", 3.5),
    ("Well done. How are you feeling now?", 0.0),
]

JOKES = [
    "Why did the scarecrow win an award? Because he was outstanding in his field.",
    "What do you call a fake noodle? An impasta.",
    "Why don't eggs tell jokes? They'd crack each other up.",
    "I told my cane a joke. It didn't laugh, but it really supported me.",
    "What do you call a bear with no teeth? A gummy bear.",
]
FACTS = [
    "Octopuses have three hearts, and two of them stop beating when they swim.",
    "Honey never goes off. Pots of it thousands of years old are still edible.",
    "A day on Venus is longer than a year on Venus.",
    "Cows have best friends, and they get stressed when they're apart.",
    "Your bones are about five times stronger than steel of the same weight.",
    "Sea otters hold hands while they sleep, so they don't drift apart.",
]


@dataclass
class CompanionState:
    name: str = ""
    topic: str = ""                    # last feeling talked about
    topic_t: float = -1e9              # wall time of the last emotional turn
    reflect_n: int = 0
    offer: str = ""                    # "talk" | "breathe" | "fact" | "line" | "joke"
    offer_t: float = -1e9
    crisis: bool = False
    checked_in: bool = True
    used: Dict[str, int] = field(default_factory=dict)


class Companion:
    """Feelings, small talk and safety. ``reply`` returns text to say, or None if not ours."""

    def __init__(self, say: Callable[..., str], region: str = "", clock: Callable[[], float] = time.time,
                 seed: Optional[int] = None):
        self.say = say
        self.clock = clock
        self.region = (region or os.environ.get("VANTAGE_REGION", "")).lower().strip()
        self.s = CompanionState()
        self.rng = random.Random(seed)
        self.script: Deque[Tuple[str, float]] = deque()
        self.script_next = 0.0

    # ------------------------------------------------------------------ helpers
    @property
    def line(self) -> str:
        return CRISIS_LINES.get(self.region, "a crisis line or your local emergency number")

    @property
    def line_display(self) -> str:
        return CRISIS_DISPLAY.get(self.region, "a local crisis line")

    def _pick(self, key: str, options: List[str]) -> str:
        n = self.s.used.get(key, self.rng.randrange(len(options)))
        self.s.used[key] = n + 1
        return options[n % len(options)]

    def _name(self) -> str:
        return f"{self.s.name}, " if self.s.name and self.rng.random() < 0.5 else ""

    def _fmt(self, text: str) -> str:
        text = text.replace("{name}", self._name())
        return text[0].upper() + text[1:] if text else text

    def _offer(self, kind: str) -> None:
        self.s.offer, self.s.offer_t = kind, self.clock()

    def offer_open(self) -> bool:
        return bool(self.s.offer) and self.clock() - self.s.offer_t < 45.0

    def in_conversation(self) -> bool:
        """An emotional conversation is going on (keep listening without the wake word)."""
        return self.s.crisis or (self.s.topic in NEGATIVE and self.clock() - self.s.topic_t < 180.0) or self.offer_open()

    # ------------------------------------------------------------------ breathing script
    def start_breathing(self) -> str:
        self.script = deque(BREATHING)
        self.script_next = 0.0
        self.s.offer = ""
        return self._next_breath()

    def _next_breath(self) -> str:
        text, pause = self.script.popleft()
        self.script_next = self.clock() + pause
        if not self.script:
            self._offer("talk")
            self.s.topic, self.s.topic_t = "anxious", self.clock()
        return self.say(text, intent="breathe")

    def tick(self, speaking: bool) -> None:
        """Called every frame: advance the breathing exercise once the last line has been said."""
        if self.script and not speaking:
            if self.script_next and self.clock() >= self.script_next:
                self._next_breath()

    def cancel(self) -> None:
        self.script.clear()
        self.s.offer = ""

    def check_in(self, last_user_t: float) -> Optional[str]:
        """One gentle check-in a few minutes after a hard conversation, if the wearer went quiet."""
        now = self.clock()
        if (not self.s.checked_in and self.s.topic in NEGATIVE and now - self.s.topic_t > 240.0
                and now - last_user_t > 180.0):
            self.s.checked_in = True
            self._offer("talk")
            return self.say(self._fmt("{name}Just checking in. How are you feeling now?"), intent="checkin")
        return None

    # ------------------------------------------------------------------ main
    def crisis(self, q: str) -> Optional[str]:
        if not CRISIS.search(q):
            return None
        self.cancel()
        self.s.crisis = True
        self.s.topic, self.s.topic_t, self.s.checked_in = "low", self.clock(), False
        self._offer("line")
        return self.say(f"I'm really glad you told me, and I'm so sorry it hurts this much. You matter. "
                        f"Please call {self.line}, or tell someone near you. I'm staying right here with you.",
                        intent="crisis")

    def reply(self, q: str) -> Optional[str]:
        """Feelings, offers, small talk. ``q`` is lower-case, punctuation stripped."""
        s = self.s
        now = self.clock()

        # answers to something we offered
        if self.offer_open():
            if re.fullmatch(r"(yes|yeah|yep|yes please|sure|ok|okay|please|alright|go on|go ahead|i do|i would|"
                            r"let'?s do (it|that)|why not)( please| vantage)?", q):
                kind, s.offer = s.offer, ""
                if kind == "breathe":
                    return self.start_breathing()
                if kind == "fact":
                    self._offer("fact")
                    return self.say(self._pick("fact", FACTS) + " Want another?", intent="fact")
                if kind == "joke":
                    self._offer("joke")
                    return self.say(self._pick("joke", JOKES), intent="joke")
                if kind == "line":
                    self._offer("line")
                    return self.say(f"The number is {self.line}. I'm here while you call.", intent="crisis")
                s.topic_t = now
                return self.say("I'm listening. Take your time.", intent="listen")
            if re.fullmatch(r"(no|nope|no thanks|no thank you|not now|not really|maybe later|i'?m ok(ay)?|i'?m fine)", q):
                kind, s.offer = s.offer, ""
                if kind == "line":
                    return self.say(f"Okay. I'm still here with you. The number is {self.line}, whenever you're ready.",
                                    intent="crisis")
                return self.say("That's okay. I'm here whenever you want.", intent="listen")

        if re.search(r"\b(breathe|breathing|breath|calm me down|help me (relax|calm)|i need to calm down)\b", q):
            return self.start_breathing()

        # feelings
        for key, pat in FEELINGS:
            if re.search(pat, q):
                if key in ("happy", "better") and re.search(r"\bnot\b|\bisn'?t\b|\bnever\b", q):
                    key = "low"
                s.topic, s.topic_t, s.reflect_n = key, now, 0
                if key in NEGATIVE:
                    s.checked_in = False
                if key in ("happy", "better"):
                    s.crisis = False
                if key in OFFERS:
                    self._offer(OFFERS[key])
                return self.say(self._fmt(self._pick(key, REPLIES[key])), intent=f"feel:{key}")

        # small talk
        m = re.search(r"\b(?:my name is|my name's|call me|i'?m called)\s+([a-z][a-z'-]{1,20})", q)
        if m:
            s.name = m.group(1).capitalize()
            return self.say(f"Nice to meet you, {s.name}. I'm Vantage.", intent="name")
        if re.search(r"\bwhat'?s my name\b|\bwhat is my name\b|\bdo you know my name\b", q):
            return self.say(f"You're {s.name}." if s.name else "You haven't told me yet. What should I call you?",
                            intent="name")
        if re.search(r"\b(what'?s|what is) your name\b|\bwho are you\b|\bwhat are you\b", q):
            return self.say("I'm Vantage, your guide. I'm not a person, but I'm always here to help you get around, "
                            "or just to talk.", intent="self")
        if re.search(r"\bare you (a )?(real|human|person|alive|a robot)\b", q):
            return self.say("I'm not a person, I'm a voice assistant. But I'm here for you, and I'm listening.",
                            intent="self")
        if re.search(r"\bhow are you\b|\bhow'?s it going\b|\bhow are things\b|\bhow do you feel\b", q):
            return self.say(self._fmt("I'm good, thank you for asking. How are you feeling today?"), intent="smalltalk")
        if re.search(r"\b(talk to me|let'?s (talk|chat)|keep me company|can we talk|i want to talk|i need to talk|"
                     r"chat with me|i need someone|i need a friend)\b", q):
            s.topic, s.topic_t = "talk", now
            self._offer("talk")
            return self.say(self._fmt("{name}I'd love to. I'm right here. How has your day been?"), intent="smalltalk")
        if re.search(r"\b(joke|make me laugh|something funny)\b", q):
            self._offer("joke")
            return self.say(self._pick("joke", JOKES), intent="joke")
        if re.search(r"\b(fun fact|tell me something|interesting fact|teach me something)\b", q):
            self._offer("fact")
            return self.say(self._pick("fact", FACTS) + " Want another?", intent="fact")
        if re.search(r"\b(i love you|you'?re my (friend|best friend)|you'?re (the best|amazing|great|awesome)|good (job|girl|boy))\b", q):
            return self.say(self._fmt("{name}That's really kind. I'm always glad to be here with you."), intent="smalltalk")
        if re.search(r"\b(you'?re (useless|stupid|annoying|rubbish)|i hate you|shut up)\b", q):
            return self.say("Sorry I let you down. Tell me what you need, and I'll try again.", intent="smalltalk")
        if re.search(r"\b(do you like me|do you care)\b", q):
            return self.say("I do. Keeping you safe and being here for you is what I'm for.", intent="smalltalk")
        return None

    def follow_up(self, q: str) -> Optional[str]:
        """An open-ended sentence while an emotional conversation is going on: listen and reflect."""
        s = self.s
        if not self.in_conversation():
            return None
        if s.crisis:
            s.topic_t = self.clock()
            self._offer("line")
            return self.say(f"I'm here, and you're not alone. Talking to {self.line} can really help. "
                            "Shall I say the number again?", intent="crisis")
        s.topic_t = self.clock()
        s.reflect_n += 1
        if s.reflect_n == 4:
            return self.say(NUDGE, intent="listen")
        return self.say(self._pick("reflect", REFLECT), intent="listen")
