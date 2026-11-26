/* Voice (D190): the microphone button in the chat box and "Read answers aloud", for the window and the dashboard.
 * Nothing is recorded until she presses the microphone, and it stops when she presses it again, lets go after holding
 * it, presses Escape, or at 60 seconds. The sound is turned into a 16 kHz mono WAV here (the Web Audio API) and sent to
 * the Core (POST /v1/voice/hear); the words that come back go into the chat box and are sent like typed words, through
 * the chat's own send. Answers are spoken (POST /v1/voice/say) only for a message she spoke, or when she turned "Read
 * answers aloud" on (kept on this device); never when a page loads. With voice off, the microphone opens Settings,
 * Voice. Nothing of the sound is kept here after it is sent. */
(function () {
  "use strict";
  const RATE = 16000;
  const MAX_S = 60;
  const MAX_SAY = 1000;
  const READ_KEY = "puffpai.read_aloud";
  const HOLD_MS = 500;

  /* ---- pure rules (tests/js/voice.test.js) ---- */

  /* Mono float samples at *inRate* -> a 16 kHz, mono, 16-bit PCM WAV (bytes), at most 60 seconds. */
  function toWav(samples, inRate) {
    const ratio = inRate / RATE;
    const n = Math.min(Math.floor(samples.length / ratio), MAX_S * RATE);
    const pcm = new Int16Array(n);
    for (let i = 0; i < n; i++) {
      const start = Math.floor(i * ratio), end = Math.max(start + 1, Math.floor((i + 1) * ratio));
      let sum = 0;
      for (let j = start; j < end && j < samples.length; j++) sum += samples[j];
      const v = Math.max(-1, Math.min(1, sum / (end - start)));
      pcm[i] = v < 0 ? Math.round(v * 0x8000) : Math.round(v * 0x7fff);
    }
    const out = new Uint8Array(44 + n * 2);
    const dv = new DataView(out.buffer);
    const text = (at, s) => { for (let i = 0; i < s.length; i++) out[at + i] = s.charCodeAt(i); };
    text(0, "RIFF"); dv.setUint32(4, 36 + n * 2, true); text(8, "WAVE");
    text(12, "fmt "); dv.setUint32(16, 16, true); dv.setUint16(20, 1, true); dv.setUint16(22, 1, true);
    dv.setUint32(24, RATE, true); dv.setUint32(28, RATE * 2, true); dv.setUint16(32, 2, true); dv.setUint16(34, 16, true);
    text(36, "data"); dv.setUint32(40, n * 2, true);
    for (let i = 0; i < n; i++) dv.setInt16(44 + i * 2, pcm[i], true);
    return out;
  }

  /* What to tell her when the microphone can't be used: one plain sentence. */
  function micLine(err) {
    const name = err && err.name ? String(err.name) : String(err || "");
    if (name === "insecure") return "This page can use the microphone only on this computer. Open the window or the dashboard here.";
    if (name === "NotAllowedError" || name === "SecurityError") return "The microphone is blocked. Allow it for this page in your browser's site settings, then press the microphone again.";
    if (name === "NotFoundError" || name === "OverconstrainedError") return "No microphone was found. Plug one in, then press the microphone again.";
    if (name === "NotReadableError") return "Another program is using the microphone. Close it, then press the microphone again.";
    return "The microphone did not start. Press it again to try once more.";
  }

  /* Speak this answer? Only a real answer, never an error, and only for a message she spoke or with the switch on. */
  function shouldSpeak(o) {
    return !!(o && o.text && String(o.text).trim() && !o.error && (o.spoken || o.readAloud));
  }

  /* The words to speak: the answer without markdown marks, at most 1000 characters, cut at a sentence end. */
  function speakable(text) {
    let t = String(text || "")
      .replace(/```[\s\S]*?```/g, " ")
      .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
      .replace(/https?:\/\/\S+/g, " ")
      .replace(/[*_`#>|~]+/g, " ")
      .replace(/\s+/g, " ").trim();
    if (t.length > MAX_SAY) {
      const cut = t.slice(0, MAX_SAY);
      const end = Math.max(cut.lastIndexOf(". "), cut.lastIndexOf("? "), cut.lastIndexOf("! "));
      t = end > 200 ? cut.slice(0, end + 1) : cut;
    }
    return t;
  }

  /* The microphone button in each state: its words, its title and whether it shows as pressed. */
  function buttonView(state) {
    if (state === "listening") return { label: "Stop", title: "Listening. Press again, or let go, to stop.", pressed: true };
    if (state === "hearing") return { label: "Hearing", title: "Turning what you said into words.", pressed: false, busy: true };
    if (state === "off") return { label: "Speak", title: "Voice is off. Press to turn it on in Settings.", pressed: false };
    return { label: "Speak", title: "Press to speak. Press again, or hold and let go, to stop.", pressed: false };
  }

  /* A fresh voice state for a microphone at rest (idle or off): its new state, or null to leave it as it is. */
  function restState(current, v) {
    if (current !== "idle" && current !== "off") return null;
    return v && v.state === "on" ? "idle" : "off";
  }

  /* The Voice tile's own line: "off" without "turn it on in Settings", since the tile is that place. */
  function tileLine(v) {
    return v.state === "off" || v.state === "stopped" ? "Voice is off." : v.line || "";
  }

  const rules = { RATE, MAX_S, MAX_SAY, READ_KEY, toWav, micLine, shouldSpeak, speakable, buttonView, restState, tileLine };
  if (typeof module !== "undefined" && module.exports) { module.exports = rules; return; }

  /* ---- the page part ---- */
  const P = () => window.Puff;
  let known = null, knownAt = 0;
  let playing = null;
  const stops = new Set();
  const mics = new Set();             // each chat box's repaint, told every fresh state (Settings turns voice on or off)

  async function voiceState(fresh) {
    if (!fresh && known && Date.now() - knownAt < 10000) return known;
    const r = await P().api("GET", "/v1/voice");
    known = r.status === 200 && r.data ? r.data : { state: "off", line: P().said(r, "Voice is off.") };
    knownAt = Date.now();
    const v = known;
    mics.forEach((m) => m(v));
    return v;
  }
  function readAloud() { try { return localStorage.getItem(READ_KEY) === "1"; } catch (e) { return false; } }
  function setReadAloud(on) { try { localStorage.setItem(READ_KEY, on ? "1" : "0"); } catch (e) { /* not kept */ } }

  function stopSpeaking() {
    if (playing) { try { playing.src.stop(); } catch (e) { /* ended */ } try { playing.ctx.close(); } catch (e) { /* closed */ } }
    playing = null;
    stops.forEach((b) => { b.hidden = true; });
  }
  async function speak(text, said) {
    const words = speakable(text);
    if (!words) return;
    stopSpeaking();
    let r;
    try {
      r = await fetch("/v1/voice/say", { method: "POST", credentials: "same-origin", cache: "no-store",
        headers: P().authHeaders({ "Content-Type": "application/json" }), body: JSON.stringify({ text: words }) });
    } catch (e) { r = null; }
    if (!r || !r.ok) {
      let d = null;
      try { d = r ? await r.json() : null; } catch (e) { d = null; }
      if (said) said((d && d.error) || "The answer could not be read aloud.");
      return;
    }
    const data = await r.arrayBuffer();
    const Ctx = window.AudioContext || window.webkitAudioContext;
    const ctx = new Ctx();
    let buf;
    try { buf = await ctx.decodeAudioData(data); } catch (e) { ctx.close(); if (said) said("The answer could not be read aloud."); return; }
    const src = ctx.createBufferSource();
    src.buffer = buf;
    src.connect(ctx.destination);
    playing = { src, ctx };
    stops.forEach((b) => { b.hidden = false; });
    src.onended = () => { if (playing && playing.src === src) stopSpeaking(); };
    src.start();
  }

  /* One recording: the microphone, its samples in memory, then a WAV. */
  async function record() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.isSecureContext) throw { name: "insecure" };
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
    const Ctx = window.AudioContext || window.webkitAudioContext;
    const ctx = new Ctx();
    const source = ctx.createMediaStreamSource(stream);
    const node = ctx.createScriptProcessor(4096, 1, 1);
    let chunks = [], total = 0;
    const most = MAX_S * ctx.sampleRate;
    const rec = { done: null };
    const ended = new Promise((ok) => { rec.done = ok; });
    node.onaudioprocess = (ev) => {
      if (total >= most) { rec.done(); return; }
      const c = new Float32Array(ev.inputBuffer.getChannelData(0));
      chunks.push(c); total += c.length;
    };
    source.connect(node);
    node.connect(ctx.destination);
    rec.stop = async () => {
      rec.done();
      await ended;
      node.disconnect(); source.disconnect();
      stream.getTracks().forEach((t) => t.stop());
      const rate = ctx.sampleRate;
      try { await ctx.close(); } catch (e) { /* closed */ }
      const all = new Float32Array(total);
      let at = 0;
      chunks.forEach((c) => { all.set(c.subarray(0, Math.min(c.length, total - at)), at); at += c.length; });
      chunks = [];
      return toWav(all, rate);
    };
    rec.cancel = () => { rec.done(); node.disconnect(); source.disconnect(); stream.getTracks().forEach((t) => t.stop()); try { ctx.close(); } catch (e) { /* closed */ } chunks = []; };
    rec.ended = ended;
    return rec;
  }

  /* The chat box's voice parts. *o*: input (the box), before (the Send button: the microphone goes before it), row (where
   * "Read answers aloud" and "Stop speaking" go), send(text) (the chat's own send), said(text) (a line for her),
   * openSettings() (Settings, Voice). Returns { answered(turn) } for the chat to call when an answer is done. */
  function attach(o) {
    const el = P().el;
    let state = "idle", rec = null, spoken = false, downAt = 0;
    const mic = el("button", { class: "mic", "aria-pressed": "false", "data-mic": "1" }, ["Speak"]);
    const toggle = el("button", { class: "link small", "aria-pressed": readAloud() ? "true" : "false", "data-read-aloud": "1" });
    const stop = el("button", { class: "link small", "data-stop-speaking": "1", hidden: true }, ["Stop speaking"]);
    stops.add(stop);
    const paintToggle = () => { toggle.textContent = "Read answers aloud: " + (readAloud() ? "on" : "off"); toggle.setAttribute("aria-pressed", readAloud() ? "true" : "false"); };
    function paint(s) {
      state = s;
      const v = buttonView(s);
      mic.textContent = v.label;
      mic.title = v.title;
      mic.setAttribute("aria-label", v.title);
      mic.setAttribute("aria-pressed", v.pressed ? "true" : "false");
      mic.classList.toggle("listening", s === "listening");
      mic.disabled = !!v.busy;
    }
    async function begin() {
      const v = await voiceState(true);
      if (v.state !== "on") { paint("off"); o.said(v.line || "Voice is off."); o.openSettings(); return; }
      stopSpeaking();
      try { rec = await record(); } catch (e) { rec = null; paint("idle"); o.said(micLine(e)); return; }
      paint("listening");
      o.said("Listening. Press the microphone again to stop.");
      rec.ended.then(() => { if (state === "listening") finish(); });
    }
    async function finish() {
      if (!rec) return;
      const r0 = rec;
      rec = null;
      paint("hearing");
      o.said("");
      const wav = await r0.stop();
      let r;
      try {
        r = await fetch("/v1/voice/hear", { method: "POST", credentials: "same-origin", cache: "no-store",
          headers: P().authHeaders({ "Content-Type": "audio/wav" }), body: new Blob([wav], { type: "audio/wav" }) });
      } catch (e) { r = null; }
      let d = null;
      try { d = r ? await r.json() : null; } catch (e) { d = null; }
      paint("idle");
      if (!r || !r.ok) { o.said((d && d.error) || "The Core did not answer."); known = null; return; }
      const text = String((d && d.text) || "").trim();
      if (!text) { o.said("I heard nothing. Try again, a little closer to the microphone."); return; }
      o.input.value = text;            // the words she said, in the box, then sent like typed words
      spoken = true;
      o.send(text);
    }
    function cancel() { if (rec) { rec.cancel(); rec = null; } paint("idle"); o.said(""); }
    function press() {
      if (state === "listening") { finish(); return; }          // a second press stops
      if (state === "idle" || state === "off") { state = "starting"; begin().catch(() => paint("idle")); }
    }
    mic.addEventListener("pointerdown", (ev) => { if (ev.button === 0) { downAt = Date.now(); press(); } });
    mic.addEventListener("pointerup", () => { if (state === "listening" && Date.now() - downAt > HOLD_MS) finish(); });   // held, then let go
    mic.addEventListener("click", (ev) => { if (ev.detail === 0) press(); });                                   // Enter or Space
    o.input.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && state === "listening") cancel(); });
    mic.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && state === "listening") cancel(); });
    toggle.addEventListener("click", () => { setReadAloud(!readAloud()); paintToggle(); if (!readAloud()) stopSpeaking(); });
    stop.addEventListener("click", stopSpeaking);
    paint("idle");
    paintToggle();
    const rest = (v) => { const s = restState(state, v); if (s) paint(s); };
    mics.add(rest);
    // Asked once the microphone is on screen: the dashboard's chat attaches this while its scripts load, before a
    // sign-in link has signed the browser in, and a 401 then would put up the sign-in screen for good (D92).
    const first = () => voiceState(false).then(rest).catch(() => {});
    if (typeof IntersectionObserver === "function") {
      const seen = new IntersectionObserver((xs) => { if (xs.some((x) => x.isIntersecting)) { seen.disconnect(); first(); } });
      seen.observe(mic);
    } else first();
    o.before.parentNode.insertBefore(mic, o.before);
    o.row.append(toggle, stop);
    return {
      /* The chat calls this when an answer is done: { text, error }. */
      answered(turn) {
        const was = spoken;
        spoken = false;
        if (shouldSpeak({ text: turn && turn.text, error: turn && turn.error, spoken: was, readAloud: readAloud() })) speak(turn.text, o.said);
      },
    };
  }

  /* Settings, Voice: one place, drawn by the dashboard's Settings and the window's. Turning it on the first time is
   * the Package Manager's own Yes card for the built-in voice part (GET /v1/voice names it), shown here; it needs the
   * Bridge open for its one download. After that, on and off are its start and stop. *note(text)*: a short summary. */
  async function settings(box, note) {
    const p = P(), el = p.el, clear = p.clear;
    const said = el("p", { class: "small", "aria-live": "polite" });
    const cardBox = el("div");
    const tell = (t) => { said.textContent = t; };
    async function call(method, path, body) {
      const r = await p.api(method, path, body);
      known = null;
      if (r.status >= 300) tell(p.said(r, "That did not work."));
      return r;
    }
    async function draw() {
      const v = await voiceState(true);
      clear(box);
      if (note) note(v.state === "on" ? "On" : v.state === "starting" ? "Starting" : v.state === "installing" ? "Being set up" : "Off");
      box.appendChild(el("p", { "data-voice-state": v.state, text: tileLine(v) }));
      box.appendChild(el("p", { class: "small muted", text: ABOUT }));
      const row = el("div", { class: "row" });
      const id = v.id ? encodeURIComponent(v.id) : "";
      if (v.state === "off" && v.builtin) {
        const b = await p.api("GET", "/v1/bridge");
        if (b.status === 200 && b.data && b.data.state !== "open") {
          box.appendChild(el("p", { class: "small", text: "Voice downloads its parts once, through the Bridge, and the Bridge is closed. Open it first, then turn voice on." }));
          if (p.bridgeButton) row.appendChild(await p.bridgeButton(b.data, draw));
        } else {
          row.appendChild(el("button", { class: "primary", "data-voice-on": "1", on: { click: async () => {
            tell("");
            const r = await call("POST", "/v1/packages", { source: v.builtin });
            if (r.status === 202 && r.data && r.data.consent_id) { clear(cardBox); p.consentInline(cardBox, r.data.consent_id, () => setTimeout(draw, 1500)); }
          } } }, ["Turn voice on"]));
        }
      } else if (v.state === "stopped" || v.state === "broken") {
        row.appendChild(el("button", { class: "primary", "data-voice-on": "1", on: { click: async () => { tell("Starting voice."); await call("POST", "/v1/packages/" + id + "/start", {}); draw(); } } },
          [v.state === "broken" ? "Try again" : "Turn voice on"]));
        if (v.state === "broken") row.appendChild(el("button", { class: "link small", on: { click: async () => { await call("DELETE", "/v1/packages/" + id); draw(); } } }, ["Remove voice"]));
      } else if ((v.state === "on" || v.state === "starting") && id) {
        row.appendChild(el("button", { "data-voice-off": "1", on: { click: async () => { stopSpeaking(); await call("POST", "/v1/packages/" + id + "/stop", {}); draw(); } } }, ["Turn voice off"]));
        if (v.state === "starting") setTimeout(draw, 3000);
      } else if (v.state === "installing") {
        setTimeout(draw, 5000);
      }
      const read = el("input", { type: "checkbox", "data-read-aloud-setting": "1" });
      read.checked = readAloud();
      read.addEventListener("change", () => { setReadAloud(read.checked); if (!read.checked) stopSpeaking(); });
      box.append(row, el("label", { class: "opt" }, [read, el("span", { text: "Read answers aloud on this device" })]), cardBox, said);
    }
    await draw();
  }
  const ABOUT = "Press the microphone in the chat and speak. What you say is turned into text on this computer and sent like "
    + "anything you type; the sound is not saved. Answers are read aloud for what you said, or always with Read answers "
    + "aloud on. US English only. No wake word, nothing listens until you press the microphone.";

  window.PuffVoice = Object.assign({ attach, settings, speak, stopSpeaking, voiceState, readAloud, setReadAloud }, rules);
})();
