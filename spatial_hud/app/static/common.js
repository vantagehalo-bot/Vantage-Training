// Shared by both modes: API calls, the device's audio in the browser (with a level meter for the orb),
// hands-free listening (wake word "Vantage", follow-ups, barge-in), push-to-talk and the conversation view.
"use strict";

const COLORS = {
  sensor: "--sensor", drop: "--drop", stop: "--stop", head: "--head", caution: "--caution",
  soft: "--soft", obstacle: "--sensor", beacon: "--free", speech: "--speech",
};
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const cueColor = (kind) => css(COLORS[kind] || "--muted");
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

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
  return a < 30 ? `slightly ${s}` : `on your ${s}`;
}

// distances for people are in walking steps (same rule as the spoken answers: assistant/dialogue.py)
function stepsText(n, cap) {
  let t;
  if (n == null) t = "a long way";
  else if (n < 1) t = "less than a step";
  else if (n === 1) t = "one step";
  else t = `about ${n > 10 ? Math.round(n / 5) * 5 : n} steps`;
  return cap ? t[0].toUpperCase() + t.slice(1) : t;
}
const toSteps = (m, stepM) => (m == null ? null : Math.max(0, Math.round(m / (stepM || 0.7))));
const stepsShort = (m, stepM) => { const n = toSteps(m, stepM); return n === 1 ? "1 step" : n === 0 ? "< 1 step" : `${n} steps`; };

function cueText(c, stepM) {
  if (c.kind === "speech") return `“${c.text}”`;
  let s = `${c.name} · ${sideWords(c.az)}`;
  if (c.dist != null) s += ` · ${stepsShort(c.dist, stepM)} (${c.dist.toFixed(1)} m)`;
  return s;
}

// ------------------------------------------------------------------ audio from the device
class Listener {
  constructor(onState) {
    this.on = false; this.ctx = null; this.pos = -1; this.next = 0; this.onState = onState || (() => {});
    this.gain = null; this.analyser = null; this._buf = null;
  }
  async start() {
    if (this.on) return;
    this.ctx = this.ctx || new (window.AudioContext || window.webkitAudioContext)();
    await this.ctx.resume();
    if (!this.gain) {
      this.gain = this.ctx.createGain();
      this.analyser = this.ctx.createAnalyser(); this.analyser.fftSize = 512;
      this._buf = new Float32Array(this.analyser.fftSize);
      this.gain.connect(this.analyser); this.analyser.connect(this.ctx.destination);
    }
    this.on = true; this.pos = -1; this.next = 0;
    this.onState(true);
    this._poll();
  }
  stop() { this.on = false; this.onState(false); }
  toggle() { return this.on ? this.stop() : this.start(); }
  level() {   // 0..1 loudness of what is playing right now
    if (!this.on || !this.analyser) return 0;
    this.analyser.getFloatTimeDomainData(this._buf);
    let s = 0; for (const v of this._buf) s += v * v;
    return Math.min(1, Math.sqrt(s / this._buf.length) * 5);
  }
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

// ------------------------------------------------------------------ speech recognition
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
const SPEECH_OK = !!SR && window.isSecureContext;

/** Always-on listening. Every finished phrase goes to the server with voice:true, where the
 *  hands-free rules decide whether it was meant for Vantage (wake word, follow-up window, barge-in). */
class HandsFree {
  constructor({ onState, onInterim, onReply }) {
    this.supported = SPEECH_OK;
    this.enabled = false; this.running = false; this.state = "off";
    this.onState = onState || (() => {}); this.onInterim = onInterim || (() => {}); this.onReply = onReply || (() => {});
    if (!this.supported) return;
    this.rec = new SR();
    this.rec.lang = "en-US"; this.rec.interimResults = true; this.rec.continuous = true;
    this.rec.onresult = (e) => {
      let interim = "";
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const r = e.results[i];
        if (r.isFinal) this._final(r[0].transcript);
        else interim += r[0].transcript;
      }
      this.onInterim(interim.trim());
      this._set(interim ? "hearing" : "listening");
    };
    this.rec.onerror = (e) => {
      if (e.error === "not-allowed" || e.error === "service-not-allowed") { this.enabled = false; this._set("blocked"); }
    };
    this.rec.onend = () => {
      this.running = false;
      if (this.enabled) setTimeout(() => this._start(), 250);    // Chrome stops after a pause: keep going
      else this._set("off");
    };
  }
  _set(s) { if (s !== this.state) { this.state = s; this.onState(s); } }
  _start() { if (!this.enabled || this.running) return; try { this.rec.start(); this.running = true; this._set("listening"); } catch (e) { /* already */ } }
  async _final(text) {
    text = text.trim();
    this.onInterim("");
    if (!text) return;
    try { const r = await api("/api/say", { text, voice: true }); this.onReply(text, r); } catch (e) { /* offline */ }
  }
  enable() { if (!this.supported) { this._set("unsupported"); return false; } this.enabled = true; this._start(); return true; }
  disable() { this.enabled = false; try { this.rec.stop(); } catch (e) { /**/ } this._set("off"); }
  toggle() { return this.enabled ? (this.disable(), false) : this.enable(); }
}

/** Hold-to-talk: whatever is said is addressed to Vantage (no wake word needed). */
class PushToTalk {
  constructor({ onText, onLive }) {
    this.supported = SPEECH_OK;
    this.onText = onText; this.onLive = onLive || (() => {});
    this.live = false; this.heard = "";
    if (!this.supported) return;
    this.rec = new SR();
    this.rec.lang = "en-US"; this.rec.interimResults = true; this.rec.continuous = true;
    this.rec.onresult = (e) => {
      let s = "";
      for (let i = 0; i < e.results.length; i++) s += e.results[i][0].transcript;
      this.heard = s; this.onLive(true, s);
    };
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
function renderConvo(el, chat, interim, empty) {
  const key = JSON.stringify(chat.map((m) => m.t + m.text)) + (interim || "");
  if (el.dataset.key === key) return;
  el.dataset.key = key;
  el.innerHTML = "";
  if (!chat.length && !interim) {
    el.insertAdjacentHTML("beforeend", `<div class="msg note">${esc(empty || "Say “Vantage” and ask anything, or just talk.")}</div>`);
  }
  for (const m of chat) {
    if (m.text === "…") { el.insertAdjacentHTML("beforeend", '<div class="msg vantage typing"><i></i><i></i><i></i></div>'); continue; }
    const note = m.text.startsWith("(");
    el.insertAdjacentHTML("beforeend", `<div class="msg ${note ? "note" : m.who}">${esc(note ? m.text.replace(/[()]/g, "") : m.text)}</div>`);
  }
  if (interim) el.insertAdjacentHTML("beforeend", `<div class="msg user ghost">${esc(interim)}…</div>`);
  el.scrollTop = el.scrollHeight;
}

const ICONS = {
  mic: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>',
  micOff: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 3l18 18M9 9v2a3 3 0 0 0 5.1 2.1M15 9.3V6a3 3 0 0 0-5.7-1.3"/><path d="M5 11a7 7 0 0 0 11.5 5.4M19 11a7 7 0 0 1-.6 2.8M12 18v3"/></svg>',
  sound: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M11 5 6 9H3v6h3l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13"/></svg>',
  soundOff: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M11 5 6 9H3v6h3l5 4z"/><path d="m22 9-6 6M16 9l6 6"/></svg>',
  keyboard: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="6" width="20" height="12" rx="2.5"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 14h10"/></svg>',
  send: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>',
};

const SEPARATE_MODE = (S, here) => S && S.mode && S.mode !== here && !new URLSearchParams(location.search).has("stay");

function themeFromQuery() {
  const t = new URLSearchParams(location.search).get("theme");
  if (t === "dark" || t === "light") document.documentElement.dataset.theme = t;
}
themeFromQuery();
