// Voice in the chat box (D190, packages/desktop/web/voice.js): its pure rules, with node. Prints "ok".
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const WEB = path.join(__dirname, "..", "..", "packages", "desktop", "web");
const V = require(path.join(WEB, "voice.js"));

// -- the recording becomes a plain 16 kHz mono 16-bit WAV, whatever the microphone's own rate
function header(wav) {
  const dv = new DataView(wav.buffer, wav.byteOffset, wav.byteLength);
  const s = (at, n) => String.fromCharCode(...wav.slice(at, at + n));
  return { riff: s(0, 4), wave: s(8, 4), fmt: s(12, 4), pcm: dv.getUint16(20, true), ch: dv.getUint16(22, true),
    rate: dv.getUint32(24, true), bits: dv.getUint16(34, true), data: s(36, 4), bytes: dv.getUint32(40, true), size: dv.getUint32(4, true) };
}
const tone = new Float32Array(48000);                                  // one second at 48 kHz
for (let i = 0; i < tone.length; i++) tone[i] = 0.5 * Math.sin(2 * Math.PI * 440 * i / 48000);
const wav = V.toWav(tone, 48000);
const h = header(wav);
assert.deepStrictEqual([h.riff, h.wave, h.fmt, h.data], ["RIFF", "WAVE", "fmt ", "data"]);
assert.deepStrictEqual([h.pcm, h.ch, h.rate, h.bits], [1, 1, 16000, 16]);
assert.strictEqual(h.bytes, 16000 * 2);
assert.strictEqual(wav.length, 44 + 16000 * 2);
assert.strictEqual(h.size, wav.length - 8);
const peak = Math.max(...Array.from({ length: 16000 }, (_, i) => Math.abs(new DataView(wav.buffer).getInt16(44 + i * 2, true))));
assert.ok(peak > 14000 && peak <= 16384, peak);                       // the level survives the resample
// 44.1 kHz too, and a sample past full scale is held to it
assert.strictEqual(header(V.toWav(new Float32Array(44100).fill(2), 44100)).bytes, 16000 * 2);
assert.strictEqual(new DataView(V.toWav(new Float32Array(100).fill(2), 16000).buffer).getInt16(44, true), 32767);
assert.strictEqual(new DataView(V.toWav(new Float32Array(100).fill(-2), 16000).buffer).getInt16(44, true), -32768);
// never more than 60 seconds, so the Core's cap is never hit by a long hold
assert.strictEqual(header(V.toWav(new Float32Array(16000 * 75), 16000)).bytes, 60 * 16000 * 2);

// -- an answer is spoken only for a message she spoke, or with Read answers aloud on; never an error or nothing
assert.strictEqual(V.shouldSpeak({ text: "Hi.", spoken: true, readAloud: false }), true);
assert.strictEqual(V.shouldSpeak({ text: "Hi.", spoken: false, readAloud: true }), true);
assert.strictEqual(V.shouldSpeak({ text: "Hi.", spoken: false, readAloud: false }), false);   // typed, switch off
assert.strictEqual(V.shouldSpeak({ text: "", spoken: true, readAloud: true }), false);
assert.strictEqual(V.shouldSpeak({ text: "x", error: "The brain did not answer.", spoken: true, readAloud: true }), false);
assert.strictEqual(V.shouldSpeak(undefined), false);

// -- what is read aloud: no markdown marks, no addresses, at most 1000 characters, cut at a sentence
assert.strictEqual(V.speakable("**FreshTable** has `4` items. See [the list](https://x.example/a)."), "FreshTable has 4 items. See the list.");
assert.strictEqual(V.speakable("Before ```code here``` after"), "Before after");
const long = ("This is one sentence of the answer. ").repeat(60);
const cut = V.speakable(long);
assert.ok(cut.length <= V.MAX_SAY && /\.$/.test(cut), cut.length);

// -- the microphone's states, and one plain sentence for each way the browser refuses it
assert.strictEqual(V.buttonView("listening").pressed, true);
assert.ok(/stop/i.test(V.buttonView("listening").title));
assert.strictEqual(V.buttonView("hearing").busy, true);
assert.ok(/off/.test(V.buttonView("off").title) && /Settings/.test(V.buttonView("off").title));
// a microphone at rest follows each fresh voice state (Settings turned it on or off); a busy one is left alone
assert.strictEqual(V.restState("off", { state: "on" }), "idle");
assert.strictEqual(V.restState("idle", { state: "off" }), "off");
assert.strictEqual(V.restState("idle", { state: "installing" }), "off");
assert.strictEqual(V.restState("listening", { state: "off" }), null);
assert.strictEqual(V.restState("starting", { state: "on" }), null);
// the Voice tile never sends her to itself: off is just off there; the Core's line stays for the chat box
assert.strictEqual(V.tileLine({ state: "off", line: "Voice is off. Turn it on in Settings, Voice." }), "Voice is off.");
assert.strictEqual(V.tileLine({ state: "stopped", line: "Voice is turned off. Turn it on again in Settings, Voice." }), "Voice is off.");
assert.strictEqual(V.tileLine({ state: "installing", line: "Voice is being set up: its download runs now." }), "Voice is being set up: its download runs now.");
assert.ok(/"data-voice-state": v\.state, text: tileLine\(v\)/.test(fs.readFileSync(path.join(WEB, "voice.js"), "utf-8")));
for (const name of ["NotAllowedError", "NotFoundError", "NotReadableError", "insecure", "Other"]) {
  const line = V.micLine({ name });
  assert.ok(line && line.split(". ").length <= 2 && !/\u2014/.test(line), line);
}
assert.ok(/Allow it/.test(V.micLine({ name: "NotAllowedError" })));
assert.ok(/this computer/.test(V.micLine({ name: "insecure" })));

// -- the page part: heard words go through the chat's own send, nothing plays on load, nothing is kept
const src = fs.readFileSync(path.join(WEB, "voice.js"), "utf-8");
assert.ok(/o\.input\.value = text;[\s\S]{0,160}o\.send\(text\)/.test(src), "heard words are put in the box and sent by the chat's own send");
assert.ok(!/localStorage\.setItem\([^)]*(wav|text|audio)/i.test(src), "only the switch is kept on the device");
assert.ok(!/\.play\(\)|autoplay/.test(src), "no media element that could play by itself");
assert.ok(!/innerHTML|console\.|createElement\(/.test(src));
assert.ok(src.indexOf("stream.getTracks().forEach((t) => t.stop())") > 0, "the microphone is let go after each recording");
assert.ok(/mics\.forEach\(\(m\) => m\(v\)\)/.test(src) && /mics\.add\(rest\)/.test(src), "every fresh state reaches each chat box's microphone");
assert.ok(/const v = await voiceState\(true\);\s*if \(v\.state !== "on"\) \{ paint\("off"\); o\.said[^\n]*o\.openSettings\(\)/.test(src), "a press asks the Core again before sending her to Settings");
const chat = fs.readFileSync(path.join(WEB, "pages", "chat.js"), "utf-8");
assert.ok(/send: \(\) => form\.requestSubmit\(\)/.test(chat), "the dashboard sends heard words through its own form");
const win = fs.readFileSync(path.join(WEB, "window.js"), "utf-8");
assert.ok(/send: \(\) => \$\("composer"\)\.requestSubmit\(\)/.test(win), "the window sends heard words through its own composer");
for (const page of ["window.html", "index.html"]) assert.ok(/voice\.js/.test(fs.readFileSync(path.join(WEB, page), "utf-8")), page);
console.log("ok");
