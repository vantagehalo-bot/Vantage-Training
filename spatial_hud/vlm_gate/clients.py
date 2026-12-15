"""VLM back-ends for the Whisper loop. All return a list of short spatial tags.

Back-ends: ``mock`` (simulator ground truth, deterministic), ``ollama`` (local, e.g. moondream /
llava / qwen2.5-vl on a laptop or the CM5), ``gemini`` and ``openai`` (cloud, key from env vars
GEMINI_API_KEY / OPENAI_API_KEY). Only the standard library is used for HTTP.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import time
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import numpy as np

from ..datatypes import VLMTag

PROMPT = (
    "You are the eyes of a blind pedestrian wearing a head camera. Depth sensing already handles "
    "people and generic obstacles. Name ONLY things depth cannot: glass doors/walls, wet or shiny floors, "
    "stairs, doors (push/pull), signs, counters, exits. Reply with JSON only: "
    '{"tags":[{"label":"<2-4 words>","az":<degrees, + is right, -45..45>,"el":<degrees, + is up>}]} '
    "with at most 2 tags, most safety-relevant first. Use plain words, e.g. \"Glass door, pull\", "
    "\"Wet floor\", \"Stairs going down\". If nothing matters, reply {\"tags\":[]}."
)


@dataclass
class VLMRequest:
    t: float
    reason: str
    az_hint: float
    rgb: Optional[np.ndarray]
    depth_summary: Dict[str, Any]
    truth: Optional[Dict[str, Any]] = None   # simulator only (mock backend)


def parse_tags(text: str, max_words: int = 4) -> List[VLMTag]:
    """Robustly pull tags out of a model reply; clamps words and angles, drops junk."""
    if not text:
        return []
    m = re.search(r"\{.*\}|\[.*\]", text, flags=re.S)
    if not m:
        return []
    try:
        obj = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    items = obj.get("tags", obj if isinstance(obj, list) else [obj]) if isinstance(obj, dict) else obj
    if isinstance(items, dict):
        items = [items]
    out: List[VLMTag] = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        label = re.sub(r"[^A-Za-z0-9 ,'-]", "", str(it.get("label", ""))).strip()
        words = label.split()
        if not words:
            continue
        label = " ".join(words[:max_words])
        try:
            az = float(np.clip(float(it.get("az", 0.0)), -90, 90))
            el = float(np.clip(float(it.get("el", 0.0)), -60, 60))
        except (TypeError, ValueError):
            az, el = 0.0, 0.0
        out.append(VLMTag(label=label, az_deg=az, el_deg=el))
    return out[:2]


def _jpeg_b64(rgb: Optional[np.ndarray]) -> Optional[str]:
    if rgb is None:
        return None
    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, format="JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode()


def _post(url: str, body: dict, headers: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


class BaseClient:
    name = "base"
    #: rough token cost per call (prompt + image + answer) used by the benchmark
    tokens_per_call = 0

    def query(self, req: VLMRequest) -> List[VLMTag]:
        raise NotImplementedError

    def _text_prompt(self, req: VLMRequest) -> str:
        return PROMPT + f"\nTrigger: {req.reason}. Look around azimuth {req.az_hint:.0f} deg. 5x3 depth (m): " + \
            json.dumps(req.depth_summary)


class MockVLM(BaseClient):
    """Answers from simulator ground truth: the most relevant labelled thing near the trigger direction."""

    name = "mock"
    tokens_per_call = 320  # ~258 image tokens + prompt + short JSON answer

    def query(self, req: VLMRequest) -> List[VLMTag]:
        labels = (req.truth or {}).get("labels", [])
        best = None
        for lab in labels:
            if not lab.get("vlm"):
                continue
            if abs(lab["az"]) > 50 or lab["dist"] > 8.0:
                continue
            score = lab["dist"] + abs(lab["az"] - req.az_hint) / 30.0
            if req.reason == "query":
                score = lab["dist"]
            if best is None or score < best[0]:
                best = (score, lab)
        if best is None:
            return []
        lab = best[1]
        return [VLMTag(label=lab["vlm"], az_deg=float(lab["az"]), el_deg=float(lab.get("el", 0.0)))]


class OllamaClient(BaseClient):
    name = "ollama"
    tokens_per_call = 900

    def __init__(self, model: str = "", endpoint: str = "", timeout: float = 6.0):
        self.model = model or "moondream"
        self.url = (endpoint or "http://localhost:11434") + "/api/generate"
        self.timeout = timeout

    def query(self, req: VLMRequest) -> List[VLMTag]:
        body = {"model": self.model, "prompt": self._text_prompt(req), "stream": False, "format": "json",
                "options": {"temperature": 0.1, "num_predict": 60}}
        img = _jpeg_b64(req.rgb)
        if img:
            body["images"] = [img]
        r = _post(self.url, body, {}, self.timeout)
        return parse_tags(r.get("response", ""))


class GeminiClient(BaseClient):
    name = "gemini"
    tokens_per_call = 420

    def __init__(self, model: str = "", endpoint: str = "", timeout: float = 6.0):
        self.model = model or "gemini-2.5-flash"
        self.key = os.environ.get("GEMINI_API_KEY", "")
        self.base = endpoint or "https://generativelanguage.googleapis.com/v1beta"
        self.timeout = timeout

    def query(self, req: VLMRequest) -> List[VLMTag]:
        if not self.key:
            raise RuntimeError("GEMINI_API_KEY not set")
        parts: List[dict] = [{"text": self._text_prompt(req)}]
        img = _jpeg_b64(req.rgb)
        if img:
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": img}})
        body = {"contents": [{"parts": parts}],
                "generationConfig": {"temperature": 0.1, "maxOutputTokens": 80, "responseMimeType": "application/json"}}
        r = _post(f"{self.base}/models/{self.model}:generateContent", body, {"x-goog-api-key": self.key}, self.timeout)
        text = r["candidates"][0]["content"]["parts"][0].get("text", "")
        return parse_tags(text)


class OpenAIClient(BaseClient):
    name = "openai"
    tokens_per_call = 400

    def __init__(self, model: str = "", endpoint: str = "", timeout: float = 6.0):
        self.model = model or "gpt-4o-mini"
        self.key = os.environ.get("OPENAI_API_KEY", "")
        self.url = (endpoint or "https://api.openai.com/v1") + "/chat/completions"
        self.timeout = timeout

    def query(self, req: VLMRequest) -> List[VLMTag]:
        if not self.key:
            raise RuntimeError("OPENAI_API_KEY not set")
        content: List[dict] = [{"type": "text", "text": self._text_prompt(req)}]
        img = _jpeg_b64(req.rgb)
        if img:
            content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img}", "detail": "low"}})
        body = {"model": self.model, "messages": [{"role": "user", "content": content}],
                "max_tokens": 80, "temperature": 0.1, "response_format": {"type": "json_object"}}
        r = _post(self.url, body, {"Authorization": f"Bearer {self.key}"}, self.timeout)
        return parse_tags(r["choices"][0]["message"]["content"])


def make_client(backend: str, model: str = "", endpoint: str = "", timeout: float = 6.0) -> Optional[BaseClient]:
    backend = (backend or "none").lower()
    if backend == "none":
        return None
    if backend == "mock":
        return MockVLM()
    if backend == "ollama":
        return OllamaClient(model, endpoint, timeout)
    if backend == "gemini":
        return GeminiClient(model, endpoint, timeout)
    if backend == "openai":
        return OpenAIClient(model, endpoint, timeout)
    raise ValueError(f"unknown VLM backend {backend!r}")
