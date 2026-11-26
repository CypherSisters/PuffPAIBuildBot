// D234: after she adds a program, its row says exactly what her bot can and cannot do with it now
// (packages/desktop/web/ownprograms.js). Prints "ok".
const assert = require("assert");
const path = require("path");

function node(tag) {
  const n = { tag: tag, kids: [], attrs: {}, on: {}, textContent: "", value: "", hidden: false, checked: false,
    append: function (...k) { k.forEach((c) => { if (c) n.kids.push(c); }); },
    addEventListener: function (ev, fn) { n.on[ev] = fn; } };
  return n;
}
function el(tag, attrs, kids) {
  const n = node(tag);
  Object.entries(attrs || {}).forEach(([k, v]) => {
    if (v === null || v === undefined || v === false) return;
    if (k === "text") n.textContent = v;
    else if (k === "on") Object.entries(v).forEach(([ev, fn]) => { n.on[ev] = fn; });
    else if (k === "hidden") n.hidden = true;
    else if (k === "checked") n.checked = true;
    else n.attrs[k] = v;
  });
  (kids || []).forEach((c) => { if (c) n.kids.push(c); });
  return n;
}
function find(n, want, out) {
  out = out || [];
  if (n && want(n)) out.push(n);
  (n && n.kids || []).forEach((k) => find(k, want, out));
  return out;
}
const own = (n, name) => find(n, (x) => x.attrs && x.attrs["data-own"] === name);
const tick = () => new Promise((ok) => setImmediate(ok));

const mail = { id: "p11111111", name: "Proton Mail", kind: "desktop", path: "C:/Apps/Proton Mail/Proton Mail.exe", command: "", help: "", commands: [], always_allow: false, here: true };
const ff = { id: "p22222222", name: "ffmpeg", kind: "cli", path: "C:/Tools/ffmpeg.exe", command: "ffmpeg", help: "usage: ffmpeg ...",
  commands: [{ command: "ffmpeg a" }, { command: "ffmpeg b" }, { command: "ffmpeg c" }], always_allow: false, here: true };
const shell = { id: "p33333333", name: "cmd", kind: "cli", path: "C:/Windows/System32/cmd.exe", command: "cmd", help: "A command shell: BuildBot passes it one command at a time.", commands: [], always_allow: false };
const bat = { id: "p44444444", name: "backup", kind: "cli", path: "C:/Tools/backup.bat", command: "backup", help: "", commands: [], always_allow: false };

let rows = [mail, ff];
const calls = [];
const replies = { "GET /v1/programs": () => ({ status: 200, data: { programs: rows, look_line: "" } }) };
const body = node("div");
global.window = { Puff: { el: el, clear: (n) => { n.kids = []; return n; }, tile: () => ({ node: body, body: body }),
  said: (r) => (r.data && r.data.error) || "No.",
  api: async (method, url, sent) => { calls.push([method, url, sent]); const fn = replies[method + " " + url]; return fn ? fn(sent) : { status: 200, data: {} }; } } };
const O = require(path.join(__dirname, "..", "..", "packages", "desktop", "web", "ownprograms.js"));

// 1. the per-kind line, from the kind the Core reports (never from the name)
assert.strictEqual(O.canLine(mail), "Your bot can open Proton Mail, and open files from your folders in it. It cannot see or read what is inside Proton Mail, and it cannot click or type in it.");
assert.strictEqual(O.canLine(Object.assign({}, mail, { name: "Word", kind: "cli", command: "word", help: "" })).indexOf("can open"), -1);
assert.strictEqual(O.canLine(ff), "Your bot read its help and lists 3 things it can do. In chat it can run ffmpeg for you. It asks you before each run, unless you switch on Always allow.");
assert.strictEqual(O.canLine(Object.assign({}, ff, { always_allow: true, commands: [{ command: "x" }] })),
  "Your bot read its help and lists 1 thing it can do. In chat it can run ffmpeg for you. Always allow is on, so a plain run of it does not ask you.");
assert.strictEqual(O.canLine(shell), "It is a command shell, so your bot did not run its help. In chat it can run cmd for you. It asks you before each run, unless you switch on Always allow.");
assert.strictEqual(O.canLine(bat), "Your bot has no help text for it. In chat it can run backup for you. It asks you before each run (Always allow can't be on for a batch file).");
// a program whose file is gone: nothing is promised
assert.strictEqual(O.canLine(Object.assign({}, mail, { here: false })), "Your bot can't find Proton Mail at its place any more, so it can't start it. Add it again, or remove it.");

// 2. right after an Add: what was added, what it gives her, one thing to say in chat that works for that kind
assert.strictEqual(O.sayLine(mail), 'Say "open Proton Mail" in chat.');
assert.strictEqual(O.sayLine(ff), 'Say "run ffmpeg --help" in chat.');
assert.strictEqual(O.sayLine(shell), "");                 // a shell's help is never run: no example that would
assert.strictEqual(O.sayLine(bat), "");                   // a batch file ignores --help and runs: no example
assert.strictEqual(O.addedLine([mail], []),
  "Added: Proton Mail. Your bot can now open Proton Mail, and open files from your folders in it, asking you the first time. " +
  'Say "open Proton Mail" in chat. ' + O.CONNECT_LINE);
assert.strictEqual(O.addedLine([ff], []),
  "Added: ffmpeg. Your bot can now run ffmpeg for you in chat, asking you before each run unless you switch on Always allow. " +
  'Say "run ffmpeg --help" in chat.');
const word = Object.assign({}, mail, { name: "Word" });
assert.strictEqual(O.addedLine([mail, word, ff], []),
  "Added: Proton Mail, Word, ffmpeg. Your bot can now open Proton Mail and Word, and open files from your folders in them, asking you the first time. " +
  "Your bot can now run ffmpeg for you in chat, asking you before each run unless you switch on Always allow. " +
  'Say "open Proton Mail" in chat. ' + O.CONNECT_LINE);
// a found shortcut that carried extra settings: opening it may not open what the shortcut did
assert.strictEqual(O.addedLine([Object.assign({}, mail, { args: true })], []),
  "Added: Proton Mail. Your bot can now open Proton Mail, and open files from your folders in it, asking you the first time. " +
  "Proton Mail's shortcut had extra settings your bot does not keep, so opening Proton Mail may not open what the shortcut did. " +
  'Say "open Proton Mail" in chat. ' + O.CONNECT_LINE);
// 3. the Connect pointer: only for a program with a window, and it promises nothing about mail
assert.strictEqual(O.CONNECT_LINE, "To have your bot read or do things inside a program, it needs a connection: use Connect, the first row of this section. Some programs can't be connected yet.");
assert.strictEqual(O.addedLine([ff], []).indexOf(O.CONNECT_LINE), -1);

// no line promises reading, seeing or acting inside a window program
const said = [O.canLine(mail), O.addedLine([mail], []), O.addedLine([mail, ff], []), O.DESKTOP_LINE, O.CONNECT_LINE].join(" ").toLowerCase();
["read your mail", "read your email", "your emails", "can read what", "can see what", "can click", "can type", "look at your", "inside it for you"]
  .forEach((w) => assert.strictEqual(said.indexOf(w), -1, w));
assert.ok(said.indexOf("mail") < 0 || said.split("mail").length - 1 === said.split("proton mail").length - 1);   // "mail" only as her program's name
const all = [O.canLine(mail), O.canLine(ff), O.canLine(shell), O.canLine(bat), O.addedLine([mail, ff], []), O.CONNECT_LINE].join(" ");
assert.strictEqual(all.indexOf("\u2014"), -1);

(async function () {
  // the list: each row's line under its name; the Connect pointer once, since a window program is listed
  O.block();
  for (let i = 0; i < 3; i++) await tick();
  const lines = own(body, "can").map((n) => n.textContent);
  assert.deepStrictEqual(lines, [O.canLine(mail), O.canLine(ff)]);
  assert.strictEqual(own(body, "connect-line").length, 1);
  const first = find(body, (n) => n.attrs && n.attrs["data-own-row"] === mail.id)[0];
  assert.strictEqual(first.kids[0].textContent, "Proton Mail");
  assert.strictEqual(first.kids[1].textContent, O.canLine(mail));            // right under its name

  // one Add: the Core's row decides the words
  replies["POST /v1/programs"] = () => ({ status: 200, data: { ok: true, program: mail } });
  find(body, (n) => n.tag === "input" && n.attrs.type === "text")[0].value = "C:/Apps/Proton Mail/Proton Mail.exe";
  own(body, "add")[0].on.click();
  for (let i = 0; i < 4; i++) await tick();
  assert.strictEqual(own(body, "said")[0].textContent, O.addedLine([mail], []));

  // many: "Add the ticked ones" after "Look at this computer", each said from the Core's own row
  replies["GET /v1/programs/look"] = () => ({ status: 200, data: { rows: [
    { name: "Proton Mail", kind: "desktop", path: "C:/Apps/Proton Mail/Proton Mail.exe", added: false },
    { name: "ffmpeg", kind: "cli", path: "C:/Tools/ffmpeg.exe", added: false }] } });
  own(body, "look")[0].on.click();
  for (let i = 0; i < 4; i++) await tick();
  own(body, "tick").forEach((b) => { b.checked = true; });
  replies["POST /v1/programs"] = (sent) => ({ status: 200, data: { ok: true, program: sent.kind === "cli" ? ff : mail } });
  own(body, "add-ticked")[0].on.click();
  for (let i = 0; i < 8; i++) await tick();
  assert.strictEqual(own(body, "said")[0].textContent, O.addedLine([mail, ff], []));
  assert.ok(own(body, "said")[0].textContent.indexOf('Say "open Proton Mail" in chat.') > 0);

  // with only command line tools listed, no Connect pointer
  rows = [ff];
  replies["DELETE /v1/programs/p11111111"] = () => ({ status: 200, data: { ok: true } });
  own(body, "remove")[0].on.click();
  for (let i = 0; i < 4; i++) await tick();
  assert.strictEqual(own(body, "connect-line").length, 0);
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
