"""Speech input for the wearer mode on the Halo (no screen).

* ``VoskListener``  - offline speech recognition on the CM5 (``pip install vosk sounddevice`` and a
  small English model, e.g. vosk-model-small-en-us-0.15, ~40 MB). Listens all the time; only
  utterances that start with the wake word ("Vantage ...", "Hey Vantage ...") are passed on, so
  conversations around the wearer are ignored. Saying just "Vantage" opens a 6 s window for the
  question.
* ``KeyboardListener`` - type questions (over SSH, for testing).

The browser GUI has its own microphone button (Web Speech API) and does not need either.
"""

from __future__ import annotations

import json
import os
import queue
import re
import sys
import threading
import time
from typing import Callable, Optional

WAKE_RE = re.compile(r"\b(?:hey |ok |okay )?(vantage|advantage|van tage)\b", re.I)


class KeyboardListener:
    def __init__(self, on_text: Callable[[str], None], prompt: str = "you> "):
        self.on_text = on_text
        self.prompt = prompt
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "KeyboardListener":
        self.thread.start()
        return self

    def _run(self) -> None:
        for line in sys.stdin:
            line = line.strip()
            if line:
                self.on_text(line)

    def stop(self) -> None:
        pass


class VoskListener:
    def __init__(self, on_text: Callable[[str], None], model_path: str = "", wake_word: bool = True,
                 is_busy: Optional[Callable[[], bool]] = None, device=None):
        import sounddevice as sd  # noqa: F401  (fail early with a clear ImportError)
        from vosk import KaldiRecognizer, Model
        path = model_path or os.environ.get("VOSK_MODEL", "")
        if not path or not os.path.isdir(path):
            raise FileNotFoundError("Vosk model folder not found: pass --vosk-model or set VOSK_MODEL "
                                    "(download vosk-model-small-en-us-0.15 from alphacephei.com/vosk/models)")
        self.model = Model(path)
        self.rec = KaldiRecognizer(self.model, 16000)
        self.on_text = on_text
        self.wake_word = wake_word
        self.is_busy = is_busy or (lambda: False)
        self.device = device
        self.q: "queue.Queue[bytes]" = queue.Queue()
        self.open_until = 0.0
        self.running = False
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "VoskListener":
        self.running = True
        self.thread.start()
        return self

    def stop(self) -> None:
        self.running = False

    def _run(self) -> None:
        import sounddevice as sd

        def cb(indata, frames, t, status):
            self.q.put(bytes(indata))

        with sd.RawInputStream(samplerate=16000, blocksize=4000, dtype="int16", channels=1, callback=cb,
                               device=self.device):
            while self.running:
                data = self.q.get()
                if self.is_busy():
                    continue           # do not transcribe Vantage's own voice
                if self.rec.AcceptWaveform(data):
                    text = json.loads(self.rec.Result()).get("text", "").strip()
                    if text:
                        self._utterance(text)

    def _utterance(self, text: str) -> None:
        if not self.wake_word:
            self.on_text(text)
            return
        m = WAKE_RE.search(text)
        now = time.time()
        if m:
            rest = text[m.end():].strip()
            if rest:
                self.on_text(rest)
            else:
                self.open_until = now + 6.0
                self.on_text("vantage")
        elif now < self.open_until:
            self.open_until = 0.0
            self.on_text(text)
