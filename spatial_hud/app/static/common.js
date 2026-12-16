// Shared by both modes: API calls, browser audio listener (the device's binaural output),
// push-to-talk speech recognition and the conversation view.
"use strict";

const COLORS = {
  sensor: "--sensor", drop: "--drop", stop: "--stop", head: "--head", caution: "--caution",
  soft: "--soft", obstacle: "--sensor", beacon: "--free", speech: "--speech",
};
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const cueColor = (kind) => css(COLORS[kind] || "--muted");

async function api(path, body) {
  const opt = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const r = await fetch(path, opt);
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json();
}
const control = (action, value) => api("/api/control", { action, value });

function sideWords(az) {
  const a = Math.abs(az);
  if (a < 10) return "ahead";
  const s = az > 0 ? "right" : "left";
  return a < 30 ? `slightly ${s}` : s;
}

function cueText(c) {
  if (c.kind === "speech") return `“${c.text}”`;
  let s = `${c.name} · ${sideWords(c.az)}`;
  if (c.dist != null) s += ` ${c.dist.toFixed(1)} m`;
  return s;
}

// ------------------------------------------------------------------ audio from the device
class Listener {
  constructor(onState) { this.on = false; this.ctx = null; this.pos = -1; this.next = 0; this.onState = onState || (() => {}); this.gain = null; }
  async start() {
    if (this.on) return;
    this.ctx = this.ctx || new (window.AudioContext || window.webkitAudioContext)();
    await this.ctx.resume();
    this.gain = this.gain || this.ctx.createGain();
    this.gain.connect(this.ctx.destination);
    this.on = true; this.pos = -1; this.next = 0;
    this.onState(true);
    this._poll();
  }
  stop() { this.on = false; this.onState(false); }
  toggle() { return this.on ? this.stop() : this.start(); }
  async _poll() {
    while (this.on) {
      try {
        const r = await fetch(`/api/audio?from=${this.pos}`);
        const end = +r.headers.get("X-Audio-End");
        const sr = +r.headers.get("X-Sample-Rate") || 24000;
        const buf = await r.arrayBuffer();
        if (this.pos < 0) { this.pos = end; }
        else if (buf.byteLength >= 4) {
          this.pos = end;
          const pcm = new Int16Array(buf);
          const n = pcm.length / 2;
          const ab = this.ctx.createBuffer(2, n, sr);
          const L = ab.getChannelData(0), R = ab.getChannelData(1);
          for (let i = 0; i < n; i++) { L[i] = pcm[2 * i] / 32768; R[i] = pcm[2 * i + 1] / 32768; }
          const src = this.ctx.createBufferSource();
          src.buffer = ab; src.connect(this.gain);
          const now = this.ctx.currentTime;
          if (this.next < now + 0.04 || this.next > now + 1.2) this.next = now + 0.25;   // (re)buffer
          src.start(this.next);
          this.next += ab.duration;
        }
      } catch (e) { /* server restarting */ }
      await new Promise((res) => setTimeout(res, 120));
    }
  }
}

// ------------------------------------------------------------------ push-to-talk
class PushToTalk {
  constructor({ onText, onLive, onError }) {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    this.supported = !!SR && window.isSecureContext;
    this.onText = onText; this.onLive = onLive || (() => {}); this.onError = onError || (() => {});
    this.live = false; this.heard = "";
    if (!this.supported) return;
    this.rec = new SR();
    this.rec.lang = "en-US"; this.rec.interimResults = true; this.rec.continuous = true;
    this.rec.onresult = (e) => {
      let s = "";
      for (let i = 0; i < e.results.length; i++) s += e.results[i][0].transcript;
      this.heard = s;
      this.onLive(true, s);
    };
    this.rec.onerror = (e) => { if (e.error !== "no-speech" && e.error !== "aborted") this.onError(e.error); };
    this.rec.onend = () => {
      const t = this.heard.trim();
      this.live = false; this.heard = ""; this.onLive(false, "");
      if (t) this.onText(t);
    };
  }
  down() { if (!this.supported || this.live) return; this.live = true; this.heard = ""; this.onLive(true, ""); try { this.rec.start(); } catch (e) { /* already */ } }
  up() { if (!this.supported || !this.live) return; setTimeout(() => { try { this.rec.stop(); } catch (e) { /**/ } }, 250); }
}

// ------------------------------------------------------------------ conversation
function renderConvo(el, chat, interim) {
  const key = JSON.stringify(chat.map((m) => m.t + m.text)) + (interim || "");
  if (el.dataset.key === key) return;
  el.dataset.key = key;
  el.innerHTML = "";
  if (!chat.length && !interim) {
    const m = document.createElement("div");
    m.className = "msg note"; m.textContent = "Ask Vantage anything about the way ahead.";
    el.appendChild(m);
  }
  for (const m of chat) {
    const d = document.createElement("div");
    const note = m.text.startsWith("(");
    d.className = "msg " + (note ? "note" : m.who);
    d.textContent = note ? m.text.replace(/[()]/g, "") : m.text;
    el.appendChild(d);
  }
  if (interim) {
    const d = document.createElement("div");
    d.className = "msg user"; d.style.opacity = .55; d.textContent = interim + "…";
    el.appendChild(d);
  }
  el.scrollTop = el.scrollHeight;
}

const MIC_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>';

function themeFromQuery() {
  const t = new URLSearchParams(location.search).get("theme");
  if (t === "dark" || t === "light") document.documentElement.dataset.theme = t;
}
themeFromQuery();
