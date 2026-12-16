"""Optional chat model for questions the built-in intents don't cover.

Back-ends: ``ollama`` (local, private, free: e.g. ``llama3.2:3b`` on a laptop, ``qwen2.5:1.5b`` on the
CM5), ``gemini`` (GEMINI_API_KEY) and ``openai`` (OPENAI_API_KEY). Standard library HTTP only.
Answers are kept short and calm because they are spoken into a bone-conduction headset.
"""

from __future__ import annotations

import json
import os
from collections import deque
from typing import Deque, Dict, List, Optional, Tuple

from ..vlm_gate.clients import _post

SYSTEM = (
    "You are Vantage, the gentle voice of a head-worn navigation aid for a blind or low-vision person, "
    "and also a warm companion. Your words are spoken into bone-conduction headphones while they walk, "
    "so answer in one to three short, plain sentences (under 40 words), calmly and kindly, like a "
    "trusted friend. No lists, no markdown, no emojis. "
    "For the way ahead: never claim to see something that is not in the scene data; directions are "
    "relative to their head (ahead, slightly left/right, on your left/right); give distances in walking "
    "steps as in the scene data, never in metres; when unsure, tell them "
    "gently to rely on their cane or dog. "
    "For feelings: listen first, validate, ask one soft open question; do not lecture or diagnose; "
    "be honest that you are not a person or a therapist, and now and then encourage contact with "
    "people they trust. If they mention suicide or self-harm, respond with care and urge them to "
    "contact a crisis line or emergency services now. "
    "Current scene from the depth camera (JSON): "
)


class ChatClient:
    def __init__(self, backend: str, model: str = "", endpoint: str = "", timeout: float = 8.0, memory: int = 6):
        self.backend = backend
        self.timeout = timeout
        self.history: Deque[Tuple[str, str]] = deque(maxlen=memory)
        if backend == "ollama":
            self.model = model or "llama3.2:3b"
            self.url = (endpoint or "http://localhost:11434") + "/api/chat"
        elif backend == "gemini":
            self.model = model or "gemini-2.5-flash"
            self.key = os.environ.get("GEMINI_API_KEY", "")
            self.base = endpoint or "https://generativelanguage.googleapis.com/v1beta"
        elif backend == "openai":
            self.model = model or "gpt-4o-mini"
            self.key = os.environ.get("OPENAI_API_KEY", "")
            self.url = (endpoint or "https://api.openai.com/v1") + "/chat/completions"
        else:
            raise ValueError(f"unknown chat backend {backend!r}")

    def _messages(self, question: str) -> List[Dict[str, str]]:
        msgs: List[Dict[str, str]] = []
        for q, a in self.history:
            msgs += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
        msgs.append({"role": "user", "content": question})
        return msgs

    def ask(self, question: str, scene: dict) -> str:
        system = SYSTEM + json.dumps(scene)
        msgs = self._messages(question)
        if self.backend == "ollama":
            r = _post(self.url, {"model": self.model, "stream": False, "options": {"temperature": 0.4, "num_predict": 90},
                                 "messages": [{"role": "system", "content": system}] + msgs}, {}, self.timeout)
            ans = r.get("message", {}).get("content", "")
        elif self.backend == "gemini":
            if not self.key:
                raise RuntimeError("GEMINI_API_KEY not set")
            contents = [{"role": "user" if m["role"] == "user" else "model", "parts": [{"text": m["content"]}]} for m in msgs]
            r = _post(f"{self.base}/models/{self.model}:generateContent",
                      {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
                       "generationConfig": {"temperature": 0.3, "maxOutputTokens": 90}},
                      {"x-goog-api-key": self.key}, self.timeout)
            ans = r["candidates"][0]["content"]["parts"][0].get("text", "")
        else:
            if not self.key:
                raise RuntimeError("OPENAI_API_KEY not set")
            r = _post(self.url, {"model": self.model, "max_tokens": 90, "temperature": 0.3,
                                 "messages": [{"role": "system", "content": system}] + msgs},
                      {"Authorization": f"Bearer {self.key}"}, self.timeout)
            ans = r["choices"][0]["message"]["content"]
        ans = " ".join(ans.replace("*", "").split())
        self.history.append((question, ans))
        return ans


def make_chat(backend: Optional[str], model: str = "", endpoint: str = "") -> Optional[ChatClient]:
    backend = (backend or "none").lower()
    if backend in ("none", "", "off"):
        return None
    return ChatClient(backend, model, endpoint)
