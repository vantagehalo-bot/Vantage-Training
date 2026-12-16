"""Tests for the voice assistant, the governor's reply channel and the two-mode web app."""

from __future__ import annotations

import json
import math
import time
import urllib.request

import numpy as np
import pytest

from spatial_hud.assistant.dialogue import Assistant, metres, side_words
from spatial_hud.cognition.governor import Governor
from spatial_hud.config import GovernorConfig, HUDConfig, TTCConfig
from spatial_hud.datatypes import CueKind, Tier, Track
from spatial_hud.runtime.hud import SpatialHUD
from spatial_hud.runtime.realtime import SimSource
from spatial_hud.vlm_gate.worker import InlineVLM


def _track(x, y, tier):
    tr = Track(id=1, pos=np.array([x, y]), vel=np.array([0.0, -1.0]), nearest=np.array([x, y]), radius=0.25,
               band=1, min_h=0.0, max_h=1.7, hits=5)
    tr.tier = tier
    tr.ttc = math.hypot(x, y)
    return tr


# ----------------------------------------------------------------------------- governor reply channel

class TestReplies:
    def test_reply_is_spoken_whole_and_before_whispers(self):
        g = Governor(GovernorConfig(), TTCConfig())
        g.push_speech(0.0, "Glass door ahead", 0.0)
        long = "Go a little left, about 15 degrees. There's room for about 4 metres."
        g.push_reply(0.0, long)
        cues, _ = g.step(0.0, [], [], None, True)
        sp = [c for c in cues if c.kind == CueKind.SPEECH]
        assert sp and sp[0].text == long

    def test_danger_cuts_reply_then_repeats_once(self):
        g = Governor(GovernorConfig(), TTCConfig())
        g.push_reply(0.0, "Clear ahead for about 5 metres.")
        assert any(c.kind == CueKind.SPEECH for c in g.step(0.0, [], [], None, True)[0])
        cues, _ = g.step(0.1, [_track(0.0, 0.5, Tier.STOP)], [], None, True)
        assert not any(c.kind == CueKind.SPEECH for c in cues)
        said = []
        for k in range(2, 80):
            cues, _ = g.step(k / 15, [], [], None, True)
            said += [c.text for c in cues if c.kind == CueKind.SPEECH]
        assert "Clear ahead for about 5 metres." in said

    def test_stop_speaking(self):
        g = Governor(GovernorConfig(), TTCConfig())
        g.push_reply(0.0, "This is a long answer that the wearer wants to cut short right now.")
        g.step(0.0, [], [], None, True)
        g.stop_speaking(0.2)
        assert not any(c.kind == CueKind.SPEECH for c in g.step(0.3, [], [], None, True)[0])

    def test_quiet_mode_drops_early_warnings(self):
        g = Governor(GovernorConfig(), TTCConfig())
        g.quiet = True
        for k in range(20):
            cues, _ = g.step(k / 15, [_track(0.5, 4.0, Tier.SOFT)], [], None, True)
        assert cues == []
        cues, _ = g.step(2.0, [_track(0.0, 0.5, Tier.STOP)], [], None, True)
        assert any(c.kind == CueKind.STOP for c in cues), "quiet mode never mutes danger"


# ----------------------------------------------------------------------------- assistant

@pytest.fixture(scope="module")
def walk():
    """A HUD + assistant that has watched 3 s of the glass_door scenario."""
    cfg = HUDConfig()
    cfg.camera.fps = 15
    src = SimSource("glass_door", cfg)
    hud = SpatialHUD(cfg, vlm=InlineVLM(cfg.vlm), render_audio=False)
    a = Assistant(hud)

    def run(n):
        for _ in range(n):
            f = src.read()
            hud.goal_deg = src.goal_deg()
            out = hud.process(f)
            a.observe(out)
            src.feedback(out)
    run(45)
    return a, run


@pytest.mark.parametrize("text,intent", [
    ("Hey Vantage, what's ahead?", "describe"), ("is it clear", "clear"), ("vantage which way should I go", "way"),
    ("how busy is it", "crowd"), ("any stairs?", "drops"), ("where's the exit", "find"), ("help", "help"),
    ("quiet mode", "quiet"), ("normal mode", "normal"), ("louder", "volume"), ("repeat", "repeat"),
    ("what time is it", "time"), ("thanks", "thanks"), ("tell me a joke", "unknown"),
])
def test_intents(walk, text, intent):
    a, _ = walk
    reply = a.handle(text)
    assert reply and a.log[-1].intent == intent
    assert len(reply.split()) <= 30


def test_stop_and_wake_word_only(walk):
    a, _ = walk
    assert a.handle("stop") == ""
    assert a.handle("Vantage") == "Yes?"


def test_find_reports_back(walk):
    a, run = walk
    a.handle("where is the glass door")
    run(120)
    texts = [t.text for t in a.log if t.intent == "find"]
    assert any(t.startswith(("Found it", "I couldn't see")) for t in texts), texts


def test_reply_reaches_the_audio_channel(walk):
    a, run = walk
    a.handle("is it clear")
    q = [c.text for _, c in a.hud.gov.speech_q] + ([a.hud.gov.speaking.text] if a.hud.gov.speaking else [])
    assert a.last_reply in q


def test_wording():
    assert side_words(0) == "ahead" and side_words(20) == "slightly right" and side_words(-60) == "on your left"
    assert metres(0.6) == "less than a metre away" and metres(2.2) == "about 2 metres away"


def test_wake_word_filter():
    from spatial_hud.assistant.voice_in import VoskListener
    got = []
    v = VoskListener.__new__(VoskListener)
    v.on_text, v.wake_word, v.open_until = got.append, True, 0.0
    v._utterance("so I told him the meeting is at three")     # conversation nearby: ignored
    v._utterance("hey vantage what's ahead")
    v._utterance("vantage")
    v._utterance("is it clear")                               # follow-up inside the 6 s window
    assert got == ["what's ahead", "vantage", "is it clear"]


def test_chat_client_shapes():
    from spatial_hud.assistant.chat import make_chat
    assert make_chat("none") is None
    c = make_chat("ollama")
    assert c.url.endswith("/api/chat") and c._messages("hi")[-1] == {"role": "user", "content": "hi"}


# ----------------------------------------------------------------------------- web app

@pytest.fixture(scope="module")
def app():
    from spatial_hud.app.engine import Engine
    from spatial_hud.app.server import serve
    eng = Engine("sim:counterflow").start()
    httpd = serve(eng, "127.0.0.1", 0, block=False)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    time.sleep(1.5)
    yield eng, base
    httpd.shutdown()
    eng.stop()


def _get(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return r.status, dict(r.headers), r.read()


def _post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


@pytest.mark.parametrize("path", ["/", "/test", "/wearer", "/static/app.css", "/static/common.js"])
def test_pages(app, path):
    _, base = app
    code, _, body = _get(base + path)
    assert code == 200 and len(body) > 200


def test_state_is_strict_json(app):
    _, base = app
    _, _, body = _get(base + "/api/state")
    s = json.loads(body, parse_constant=lambda c: pytest.fail(f"non-JSON constant {c}"))
    assert s["kind"] == "sim" and s["sensor_ok"] and "cues" in s and "sim" in s and s["t"] > 0


def test_frame_and_audio(app):
    _, base = app
    code, h, jpg = _get(base + "/api/frame.jpg")
    assert jpg[:2] == b"\xff\xd8"
    _, h, _ = _get(base + "/api/audio?from=-1")
    end = int(h["X-Audio-End"])
    time.sleep(0.5)
    _, h2, pcm = _get(base + f"/api/audio?from={end}")
    assert int(h2["X-Audio-End"]) > end and len(pcm) == (int(h2["X-Audio-End"]) - int(h2["X-Audio-Start"])) * 4


def test_say_and_controls(app):
    eng, base = app
    r = _post(base + "/api/say", {"text": "is it clear?"})
    assert r["reply"]
    _post(base + "/api/control", {"action": "quiet", "value": True})
    assert eng.hud.gov.quiet
    _post(base + "/api/control", {"action": "pause", "value": True})
    t0 = eng.out.t
    time.sleep(0.4)
    assert eng.out.t == t0
    _post(base + "/api/control", {"action": "pause", "value": False})
    _post(base + "/api/control", {"action": "scenario", "value": "stairs_down"})
    time.sleep(0.5)
    _, _, w = _get(base + "/api/world")
    assert json.loads(w)["name"] == "stairs_down"
    _post(base + "/api/control", {"action": "drive", "value": [1.0, 0.5]})
    assert eng.src.autopilot is False


def test_expo_demo_has_no_claude_voice():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "vision" / "demo_app.py").read_text()
    assert "claude" not in src.lower() and "anthropic" not in src.lower()
