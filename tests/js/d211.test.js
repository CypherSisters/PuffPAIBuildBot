// D211: the Developer page as one column of rows, on a small page model with no browser (tests/test_t11_d211_developer_rows.py
// runs the same page in real Edge, at 360 px too). Every row is closed at first and opens in place; a closed row says no
// jargon; each guarded action's warning is in its open row before the control; statuses come from the routes' own answers.
// Prints "ok".
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const web = path.join(__dirname, "..", "..", "packages", "desktop", "web");

/* ---- a small page model: only what the Desktop's code uses ---- */
class N {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.on = {}; this.parentNode = null; this.own = ""; this.style = {}; this._value = ""; this.checked = false; this.disabled = false; this.hidden = false; this.className = ""; this.scrollTop = 0; this.scrollHeight = 0; }
  get firstChild() { return this.kids[0] || null; }
  get lastChild() { return this.kids[this.kids.length - 1] || null; }
  get value() { return this._value; }
  set value(v) { this._value = String(v === undefined || v === null ? "" : v); }
  get textContent() { return this.own + this.kids.map((k) => k.textContent).join(""); }
  set textContent(v) { this.kids.forEach((k) => { k.parentNode = null; }); this.kids = []; this.own = String(v); }
  appendChild(c) { if (c.parentNode) c.parentNode.removeChild(c); c.parentNode = this; this.kids.push(c); return c; }
  append(...items) { items.forEach((c) => { if (c !== null && c !== undefined && c !== "") this.appendChild(typeof c === "string" ? text(c) : c); }); }
  removeChild(c) { this.kids.splice(this.kids.indexOf(c), 1); c.parentNode = null; return c; }
  replaceChild(next, old) { const i = this.kids.indexOf(old); if (next.parentNode) next.parentNode.removeChild(next); this.kids[i] = next; next.parentNode = this; old.parentNode = null; return old; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === "value") this._value = String(v); if (k === "disabled") this.disabled = true; if (k === "hidden") this.hidden = true; }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k in this.attrs; }
  addEventListener(ev, fn) { (this.on[ev] = this.on[ev] || []).push(fn); }
  focus() {}
  get classList() { return { toggle: () => false }; }
  querySelectorAll(tag) { return all(this, (n) => n.tag === tag); }
  fire(ev) { (this.on[ev] || []).forEach((fn) => fn({ preventDefault() {} })); }
}
const text = (t) => { const n = new N("#text"); n.own = String(t); return n; };
const all = (root, ok) => root.kids.reduce((out, k) => out.concat(ok(k) ? [k] : [], all(k, ok)), []);
const one = (root, ok) => all(root, ok)[0] || null;
const attr = (name, v) => (n) => n.getAttribute(name) === v;
const cls = (c) => (n) => (" " + n.className + " ").indexOf(" " + c + " ") >= 0;
const flush = async () => { for (let i = 0; i < 16; i++) await new Promise((r) => setImmediate(r)); };
/* Is *a* before *b* in the page's order? */
const order = (root) => [root].concat(all(root, () => true));
const before = (root, a, b) => { const o = order(root); assert.ok(a && b, "both are on the page"); return o.indexOf(a) < o.indexOf(b); };
const withText = (root, words) => one(root, (n) => n.tag !== "#text" && n.own.indexOf(words) >= 0) || one(root, (n) => n.tag === "#text" && n.own.indexOf(words) >= 0);
const button = (root, words) => one(root, (n) => n.tag === "button" && n.textContent.indexOf(words) >= 0);

/* ---- the Desktop's own parts, as desktop.js makes them ---- */
global.document = { createElement: (t) => new N(t), createTextNode: text, getElementById: () => null };
const stored = {};
const store = { getItem: (k) => (k in stored ? stored[k] : null), setItem: (k, v) => { stored[k] = String(v); }, removeItem: (k) => { delete stored[k]; } };
global.window = global;
Object.defineProperty(global, "localStorage", { value: store, configurable: true });
global.location = { search: "", hash: "#developer", href: "http://puffpai.localhost/#developer" };
global.open = () => null;

function el(tag, attrs, kids) {
  const n = document.createElement(tag);
  Object.entries(attrs || {}).forEach(([k, v]) => {
    if (v === null || v === undefined || v === false) return;
    if (k === "text") n.textContent = v;
    else if (k === "on") Object.entries(v).forEach(([ev, fn]) => n.addEventListener(ev, fn));
    else if (k === "class") n.className = v;
    else if (k === "checked") n.checked = true;
    else n.setAttribute(k, v === true ? "" : v);
  });
  if (tag === "button" && !n.hasAttribute("type")) n.setAttribute("type", "button");
  (kids || []).forEach((c) => c && n.appendChild(typeof c === "string" ? text(c) : c));
  return n;
}
const clear = (n) => { while (n.firstChild) n.removeChild(n.firstChild); return n; };
const icon = (name) => el("span", { class: "msr", "aria-hidden": "true", text: name });

const load = (name) => { const m = { exports: {} }; vm.runInThisContext("(function (module) {" + fs.readFileSync(path.join(web, name), "utf-8") + "\n})")(m); return m.exports; };
const L = require(path.join(web, "logic.js"));
global.PuffDev = require(path.join(web, "devzones.js"));
const D = global.PuffDev;

/* The Core's answers, as the routes give them (each route's own tests hold these shapes). */
/* The Core's own look line: tests/test_t11_d211_developer_rows.py hands it over from zone2/programs.py; a copy when run alone. */
const WINDOWS_LOOK = process.env.D211_LOOK_LINE || ("Your bot reads the names of programs in your Start Menu, and where each one is, and looks for a short " +
  "list of well-known tools. It runs nothing, and the list stays on this computer. Nothing is added until you tick it and press Add the " +
  "ticked ones. After that, your bot asks you before each run of a command line tool, unless you switch on Always allow for it, and asks " +
  "the first time it opens files in a program with a window (every time for a file that could run code, like a script, a web page or an " +
  "Office file). A program it leaves out, like one with no plain Start Menu shortcut, can be added by typing its path above.");
const calls = [];
const sent = [];                 // every write, with its body
let over = {};                   // a scenario's own answers, by "METHOD /path" (an Error: the call throws)
function answer(method, p, body) {
  const call = method + " " + p;
  if (method !== "GET") { calls.push(call); sent.push([call, body]); }
  if (call in over) { if (over[call] instanceof Error) throw over[call]; return over[call]; }
  switch (call) {
    case "GET /v1/vault/status": return { status: 200, data: { state: "locked", inbox: 0, items: 0 } };
    case "GET /v1/model": return { status: 200, data: { settings: { model: "qwen3.5:9b" }, state: { state: "ready" } } };
    case "GET /v1/bridge": return { status: 200, data: { state: "closed", setting: "closed", search: false } };
    case "GET /v1/toolsmith": return { status: 200, data: { where: "cloud", provider: "anthropic", company: "Anthropic", model: "m", builds: [] } };
    case "GET /v1/programs": return { status: 200, data: { programs: [{ id: "p11111111", name: "git", kind: "cli", path: "C:/git.exe", commands: [] }], look_line: WINDOWS_LOOK } };
    case "GET /v1/programs/look": return { status: 200, data: { rows: [{ name: "Sheets", kind: "desktop", path: "C:/Apps/Sheets.exe" }] } };
    case "GET /v1/github/key": return { status: 200, data: { linked: false, line: "Not linked. Toolsmith searches GitHub as a visitor." } };
    case "GET /v1/toolsmith/search-key/brave": return { status: 200, data: { linked: false, line: "Not linked. Toolsmith does not use Brave Search." } };
    case "GET /v1/toolsmith/search-key/marginalia": return { status: 200, data: { linked: false, line: "Not linked. Toolsmith does not use Marginalia Search." } };
    case "GET /v1/toolsmith/apis": return { status: 200, data: { apis: [{ id: "a1", name: "One", host: "one.example", key_in: "none", on: true, tested: true, yes: true },
      { id: "a2", name: "Two", host: "two.example", key_in: "header", key_name: "X-Key", linked: false }] } };
    case "GET /v1/network": return { status: 200, data: { on: false } };
    case "GET /v1/dev/shell": return { status: 200, data: [] };
    case "GET /v1/signin": return { status: 200, data: {} };
    case "GET /v1/providers": return { status: 200, data: [] };
  }
  if (method === "GET" && p.indexOf("/v1/audit") === 0) return { status: 200, data: { chain_ok: true, bad_line: 0, check: { state: "whole", count: 3, line: "Every line links to the one before it, and the log is as long as BuildBot's record says." }, lines: [] } };
  throw new Error("the page asked for a route this test does not know: " + call);
}
let draw = null;
global.Puff = {
  L, el, clear, icon,
  api: async (method, p, body) => answer(method, p, body),
  said: (r, fb) => (r && r.data && (r.data.error || r.data.line)) || fb || "That did not work.",
  missing: (r) => r.status === 501 || r.status === 405,
  later: (m) => el("div", { class: "card later", text: m }),
  names: () => ({}),
  page: (name, def) => { draw = def.draw; },
  tile(o) {
    const body = el("div", { class: "tile-body" });
    const head = el("div", { class: "tile-head" }, [icon(o.icon), el("h2", { text: o.title || "" })]);
    return { node: el("section", { class: "tile", "data-tile": o.id }, [head, body]), body, head };
  },
  kv: () => el("dl"),
  pin: (label) => el("input", { type: "password", placeholder: label }),
  drawPrivate() {}, drawChips() {}, signinWhere: async () => null, consentInline() {}, loadRegistry: async () => [], sleep: async () => {},
  bridgeButton: async () => null,
};
global.PuffGitHub = load("github.js");
global.PuffSearchKeys = load("searchkeys.js");
global.PuffAddApi = load("addapi.js");
global.PuffOwnPrograms = load("ownprograms.js");
global.PuffConnect = load("connectrow.js");
vm.runInThisContext(fs.readFileSync(path.join(web, "pages", "developer.js"), "utf-8"));

/* ---- the pure parts ---- */
assert.deepStrictEqual(D.jargonIn("Add a package by its PATH, or a token"), ["package", "token", "path"]);
assert.deepStrictEqual(D.jargonIn("A pathway, a clip, a zoned-out tokenizer"), []);        // whole words only
Object.entries(D.ROWS).forEach(([id, w]) => {
  assert.deepStrictEqual(D.jargonIn(w.name + " " + w.line), [], id);
  assert.ok(w.name.split(/\s+/).length <= 5, "at most five words: " + w.name);
  assert.ok(w.line && w.line.length <= 100, "one short line: " + id);
});
D.zoneCards({}).forEach((c) => assert.deepStrictEqual(D.jargonIn(c.name + " " + c.more), [], c.id));
assert.strictEqual(D.toolsmithStat({ where: "local" }), "This computer");
assert.strictEqual(D.toolsmithStat({ where: "cloud", company: "OpenAI" }), "OpenAI");
assert.strictEqual(D.toolsmithStat(null), "");
assert.strictEqual(D.networkStat({ on: true }), "Home network on");
assert.strictEqual(D.auditStat({ chain_ok: false, bad_line: 7, check: { state: "changed", at: 7 } }), "Changed at line 7");   // D218
assert.strictEqual(D.auditStat({ chain_ok: true, bad_line: 0 }), "Can't tell");                 // D218: no check, never Whole
assert.strictEqual(D.partsStat([1]), "1 part");
const G = global.PuffGitHub, S = global.PuffSearchKeys, A = global.PuffAddApi, O = global.PuffOwnPrograms;
assert.strictEqual(G.statusOf(G.keyView({ status: 200, data: { linked: true } })), "Linked");
assert.strictEqual(G.statusOf(G.keyView({ status: 200, data: { linked: null, vault: "locked" } })), "Vault locked");
assert.strictEqual(S.statusOf([{ name: "Brave", state: "linked" }, { name: "Marginalia", state: "not_linked" }]), "Brave linked");
assert.strictEqual(S.statusOf([{ name: "Brave", state: "linked" }, { name: "Marginalia", state: "linked" }]), "Both linked");
assert.strictEqual(S.statusOf([{ name: "Brave", state: "waiting" }, { name: "Marginalia", state: "not_linked" }]), "Waiting for your Yes");
assert.strictEqual(S.statusOf([{ state: "cant_tell" }, { state: "cant_tell" }]), "Vault locked");
assert.strictEqual(S.nowLine({ title: "Not linked", line: "Not linked. Toolsmith does not use Brave Search." }), "Not linked. Toolsmith does not use Brave Search.");
assert.strictEqual(S.nowLine({ title: "Not linked", line: "" }), "Not linked.");
assert.strictEqual(A.statusOf([]), "None added");
assert.strictEqual(A.statusOf([{ on: true }, { on: false }]), "2 added, 1 on");
assert.strictEqual(O.statusOf([{}, {}]), "2 added");
assert.strictEqual(O.statusOf([]), "None added");
// the long look line: one line before the button, every other fact kept for after it
const cut = O.lookSplit(WINDOWS_LOOK);
assert.ok(cut.before.endsWith("It runs nothing, and the list stays on this computer."), cut.before);
assert.strictEqual(cut.before + " " + cut.rest, WINDOWS_LOOK);
assert.ok(cut.rest.indexOf("Nothing is added until you tick it and press Add the ticked ones.") === 0);
assert.ok(cut.rest.indexOf("every time for a file that could run code") > 0 && cut.rest.indexOf("can be added by typing its path above") > 0);
assert.deepStrictEqual(O.lookSplit("Some other words."), { before: "Some other words.", rest: "" });
assert.ok(O.LOOK_LINE.indexOf(O.LOOK_BEFORE) === 0 && O.LOOK_LINE.indexOf(O.LOOK_REST) > 0);

(async function () {
  const sec = new N("section");
  await draw(sec, "", false);
  await flush();

  /* ---- three headings in her words, no ZONE stamp, the rows in her order ---- */
  assert.deepStrictEqual(all(sec, (n) => n.tag === "h2").map((n) => n.textContent), ["Connect what you already have", "Under the hood", "For builders"]);
  assert.ok(sec.textContent.indexOf("ZONE") < 0 && sec.textContent.indexOf("Zone 1") < 0);
  const ids = (sel) => one(sec, attr("data-dev", sel)).kids.map((n) => n.getAttribute("data-row"));
  assert.deepStrictEqual(ids("add-your-own"), ["connect", "own-programs", "own-folder", "github", "search-keys", "add-api"]);
  assert.deepStrictEqual(ids("zones"), ["zone-vault", "zone-brain", "zone-bridge", null]);
  assert.strictEqual(one(sec, attr("data-dev", "zones")).kids[3].getAttribute("data-goto"), "#settings/toolsmith");
  assert.deepStrictEqual(ids("builders"), ["terminal", "program-key", "audit", "parts"]);
  const rows = all(sec, cls("dev-row")).filter((n) => n.tag === "section");
  assert.strictEqual(rows.length, 10);

  /* ---- every row is closed at first: one real button, aria-expanded false, its part hidden ---- */
  const headOf = (r) => one(r, cls("dev-row-head"));
  const bodyOf = (r) => one(r, cls("dev-row-body"));
  rows.forEach((r) => {
    const h = headOf(r), b = bodyOf(r);
    assert.strictEqual(h.tag, "button", r.getAttribute("data-row"));
    assert.strictEqual(h.getAttribute("type"), "button");
    assert.strictEqual(h.getAttribute("aria-expanded"), "false");
    assert.strictEqual(h.getAttribute("aria-controls"), b.getAttribute("id"));
    assert.strictEqual(b.hidden, true, r.getAttribute("data-row"));
    assert.strictEqual(h.parentNode.tag, "h3");                                  // a heading for each row, under the h2
  });

  /* ---- no jargon in what she reads with every row closed: names, lines, statuses, headings and the lede ---- */
  const closedWords = [one(sec, attr("data-dev", "head")).textContent].concat(all(sec, (n) => n.tag === "h2").map((n) => n.textContent),
    all(sec, (n) => cls("dev-row-name")(n) || cls("dev-row-line")(n) || cls("dev-row-stat")(n)).map((n) => n.textContent));
  closedWords.forEach((w) => assert.deepStrictEqual(D.jargonIn(w), [], w));
  assert.ok(closedWords.join(" ").indexOf("Not linked. Not linked.") < 0);
  /* ... and none in the first line of each open row */
  rows.forEach((r) => {
    const first = one(bodyOf(r), (n) => n.tag === "p");
    assert.ok(first, r.getAttribute("data-row"));
    assert.deepStrictEqual(D.jargonIn(first.textContent), [], r.getAttribute("data-row") + ": " + first.textContent);
  });

  /* ---- each status from the route's own answer ---- */
  const stat = (id) => one(one(sec, attr("data-row", id)), cls("dev-row-stat")).textContent;
  assert.strictEqual(stat("own-programs"), "1 added");
  assert.strictEqual(stat("connect"), "");                                     // D228: no route says how many are connected: nothing said
  assert.strictEqual(stat("own-folder"), "");                                  // no route says which folders run in place: nothing said
  assert.strictEqual(stat("github"), "Not linked");
  assert.strictEqual(stat("search-keys"), "Not linked");
  assert.strictEqual(stat("add-api"), "2 added, 1 on");
  assert.strictEqual(stat("terminal"), "Off");
  assert.strictEqual(stat("program-key"), "Home network off");
  assert.strictEqual(stat("audit"), "Whole");                                    // D218
  assert.strictEqual(stat("parts"), "0 parts");
  assert.strictEqual(one(sec, attr("data-row-stat", "toolsmith")).textContent, "Anthropic");
  assert.strictEqual(one(sec, attr("data-zone-status", "vault")).textContent, "Made, locked");
  assert.strictEqual(one(sec, attr("data-zone-status", "brain")).textContent, "qwen3.5:9b, answering");

  /* ---- a click opens a row in place and is remembered here only; a second click closes it ---- */
  const term = one(sec, attr("data-row", "terminal"));
  headOf(term).fire("click");
  assert.strictEqual(headOf(term).getAttribute("aria-expanded"), "true");
  assert.strictEqual(bodyOf(term).hidden, false);
  assert.deepStrictEqual(JSON.parse(stored["puffpai.developer.open"]), ["terminal"]);
  headOf(term).fire("click");
  assert.strictEqual(bodyOf(term).hidden, true);
  assert.deepStrictEqual(JSON.parse(stored["puffpai.developer.open"]), []);
  headOf(term).fire("click");
  assert.deepStrictEqual(calls, []);                                             // opening and closing sends nothing
  /* drawn again (she comes back): the row she left open is open, the others closed */
  const again = new N("section");
  await draw(again, "", false);
  await flush();
  const openNow = all(again, cls("dev-row")).filter((n) => n.tag === "section" && !bodyOf(n).hidden).map((n) => n.getAttribute("data-row"));
  assert.deepStrictEqual(openNow, ["terminal"]);

  /* ---- each warning is in its open row before the control it guards ---- */
  const rowOf = (id) => bodyOf(one(sec, attr("data-row", id)));
  const guard = (id, words, control) => {
    const b = rowOf(id);
    const w = withText(b, words);
    assert.ok(w, id + ": the warning " + words);
    assert.ok(before(b, w, control(b)), id + ": " + words + " comes before its control");
  };
  guard("terminal", "This is a full command line on your computer. Commands here are not checked by the Bridge.", (b) => button(b, "New terminal"));
  guard("own-programs", "asks you before each run, unless you switch on Always allow", (b) => one(b, attr("data-own", "add")));
  guard("own-programs", "open your files in it", (b) => one(b, attr("data-own", "add")));
  guard("own-programs", "It runs nothing, and the list stays on this computer.", (b) => one(b, attr("data-own", "look")));
  guard("connect", "your bot asks your Yes before it looks at it", (b) => one(b, attr("data-connect", "start")));
  guard("own-folder", "shows you its Yes card first", (b) => button(b, "Add this folder"));
  // what kind of key to make, in plain view before the key box (the steps stay under How this works)
  guard("github", "Make it read-only, for public projects only. BuildBot does not use private projects.", (b) => one(b, attr("aria-label", "GitHub key")));
  assert.ok(!one(rowOf("github"), attr("data-gh", "kind")).parentNode.tag.startsWith("details"));
  guard("github", "it goes to api.github.com only", (b) => one(b, (n) => n.tag === "button" && n.getAttribute("type") === "submit" && n.textContent.indexOf("Link") >= 0));
  guard("search-keys", "charges you for each search", (b) => one(one(b, attr("data-sk", "brave")), (n) => n.tag === "button" && n.getAttribute("type") === "submit"));
  guard("search-keys", "shares your address with them", (b) => one(one(b, attr("data-sk", "marginalia")), (n) => n.tag === "button" && n.getAttribute("type") === "submit"));
  guard("search-keys", "sends only search words to that one place", (b) => one(b, (n) => n.tag === "button" && n.getAttribute("type") === "submit"));
  guard("add-api", "sending only search words to that one place", (b) => button(b, "Add"));
  guard("program-key", "it can use your bot's tools, your documents and knowledge, and real values from your vault while it is open", (b) => one(b, attr("data-dev", "program-key-command")));
  guard("program-key", "The key opens only your bot's chat, not this page or its settings. But that chat can do what your bot can do, as said above. The command shows the key once, so copy it then.", (b) => one(b, attr("data-dev", "program-key-command")));
  guard("program-key", "On this computer it can.", (b) => one(b, attr("data-dev", "program-key-command")));
  guard("parts", "Changing one shows a Yes card first.", (b) => one(b, (n) => n.tag === "ul"));
  assert.strictEqual(rowOf("search-keys").textContent.indexOf("Not linked. Not linked."), -1);            // said once
  assert.ok(rowOf("search-keys").textContent.indexOf("Not linked. Toolsmith does not use Brave Search.") >= 0);
  /* the rest of the look's facts: under How this works, and with what it found, before Add the ticked ones */
  const programs = rowOf("own-programs");
  assert.strictEqual(one(programs, attr("data-own", "look-line")).textContent, cut.before);
  assert.strictEqual(one(programs, attr("data-own", "look-more")).textContent, cut.rest);
  assert.strictEqual(one(programs, attr("data-own", "look-more")).parentNode.className, "dev-how");
  one(programs, attr("data-own", "look")).fire("click");
  await flush();
  guard("own-programs", "Nothing is added until you tick it and press Add the ticked ones.", (b) => one(b, attr("data-own", "add-ticked")));
  assert.strictEqual(one(programs, attr("data-own", "look-rules")).textContent, cut.rest);
  /* the rare choices sit under More options; How this works is a small link inside the open row */
  const more = one(rowOf("add-api"), attr("data-api", "more"));
  assert.ok(more && one(more, attr("aria-label", "Where the key goes")) && one(more, attr("aria-label", "The list of results")));
  assert.ok(one(rowOf("github"), cls("dev-how")).textContent.indexOf("Press Generate token") >= 0);
  assert.ok(one(rowOf("own-folder"), cls("dev-how")).textContent.indexOf("puffpai add <folder> --link") >= 0);
  assert.ok(one(rowOf("program-key"), cls("dev-how")).textContent.indexOf("/openai/v1 and /ollama/api") >= 0);
  assert.deepStrictEqual(calls, []);
  /* headings: h2 for the groups, h3 for each row, h4 inside an open row */
  rows.forEach((r) => assert.deepStrictEqual(all(bodyOf(r), (n) => /^h[1-3]$/.test(n.tag)).map((n) => n.textContent), [], r.getAttribute("data-row")));
  assert.deepStrictEqual(all(rowOf("github"), (n) => n.tag === "h4").map((n) => n.textContent), ["Link your GitHub", "Add code from GitHub"]);

  /* ---- Another search service: It needs no key is a plain tick; each choice sends what it sent before D211 ---- */
  const A2 = global.PuffAddApi;
  const apiRow = rowOf("add-api");
  const addForm = all(apiRow, (n) => n.tag === "form").pop();
  const box = (label) => one(addForm, attr("aria-label", label));
  const noKey = one(addForm, attr("data-api", "no-key"));
  assert.ok(noKey && !one(more, attr("data-api", "no-key")));                   // in the main form, not under More options
  assert.ok(before(addForm, noKey, more));
  box("Name").value = "Free"; box("Search address").value = "https://api.example.com/s?q={q}";
  const submit = async () => { sent.length = 0; addForm.fire("submit"); await flush(); return sent.filter((x) => x[0] === "POST /v1/toolsmith/apis").map((x) => x[1]); };
  over["POST /v1/toolsmith/apis"] = { status: 201, data: { line: "Added." } };
  assert.deepStrictEqual(await submit(), []);                                   // a key in a header, with no name: refused
  assert.ok(addForm.textContent.indexOf("or tick It needs no key.") >= 0);
  const choices = [
    [() => { noKey.checked = true; noKey.fire("change"); }, { key_in: "none" }],
    [() => { noKey.checked = false; noKey.fire("change"); box("Where the key goes").value = "bearer"; }, { key_in: "header", key_name: "Authorization", key_prefix: "Bearer" }],
    [() => { box("Where the key goes").value = "header"; box("Name of the header or address field").value = "X-Key"; }, { key_in: "header", key_name: "X-Key", key_prefix: "" }],
    [() => { box("Where the key goes").value = "query"; box("Name of the header or address field").value = "key"; }, { key_in: "query", key_name: "key", key_prefix: "" }],
  ];
  for (const [pick, keyPart] of choices) {
    pick();
    const want = Object.assign({ name: "Free", search: "https://api.example.com/s?q={q}" }, keyPart);
    assert.deepStrictEqual(await submit(), [want]);
    // the same body formBody made before D211 for that choice (none was a choice in the list then)
    assert.deepStrictEqual(want, A2.formBody({ name: "Free", search: "https://api.example.com/s?q={q}", key_in: keyPart.key_in === "header" && keyPart.key_prefix === "Bearer" ? "bearer" : keyPart.key_in, key_name: keyPart.key_name }));
  }
  noKey.checked = true; noKey.fire("change");
  assert.strictEqual(box("Name of the header or address field").hidden, true);
  delete over["POST /v1/toolsmith/apis"];
  calls.length = 0;

  /* ---- statuses say what is known, and "Can't tell" when it is not ---- */
  const scenario = async (o) => { over = o; const s = new N("section"); await draw(s, "", false); await flush(); over = {};
    return (id) => { const r = one(s, attr("data-row", id)); return r ? one(r, cls("dev-row-stat")).textContent : one(s, attr("data-row-stat", id)).textContent; }; };
  const E500 = { status: 500, data: { error: "x" } };
  let st = await scenario({ "GET /v1/toolsmith/search-key/brave": E500 });
  assert.strictEqual(st("search-keys"), "Can't tell");                           // Brave unread, Marginalia not linked
  st = await scenario({ "GET /v1/toolsmith/search-key/brave": { status: 200, data: { linked: true, yes: true, line: "Linked." } }, "GET /v1/toolsmith/search-key/marginalia": E500 });
  assert.strictEqual(st("search-keys"), "Brave linked");                         // only what is known
  st = await scenario({ "GET /v1/dev/shell": E500, "GET /v1/network": { status: 200, data: { urls: [] } }, "GET /v1/toolsmith": E500,
    "GET /v1/programs": E500, "GET /v1/toolsmith/apis": E500, "GET /v1/audit?limit=60": E500, "GET /v1/providers": E500 });
  ["terminal", "program-key", "toolsmith", "own-programs", "add-api", "audit", "parts"].forEach((id) => assert.strictEqual(st(id), "Can't tell", id));
  st = await scenario({ "GET /v1/dev/shell": new Error("no answer"), "GET /v1/network": new Error("no answer") });
  assert.strictEqual(st("terminal"), "Can't tell");
  assert.strictEqual(st("program-key"), "Can't tell");
  st = await scenario({ "GET /v1/audit?limit=60": { status: 200, data: { chain_ok: false, bad_line: 17, check: { state: "changed", at: 17 }, lines: [] } } });
  assert.strictEqual(st("audit"), "Changed at line 17");                         // D218
  const CUT = { state: "cut_short", missing: 2, line: "The log is shorter than it should be: 2 lines are missing from the end." };
  st = await scenario({ "GET /v1/audit?limit=60": { status: 200, data: { chain_ok: false, bad_line: 0, check: CUT, lines: [] } } });
  assert.strictEqual(st("audit"), "Cut short: 2 lines missing");                 // D218: the open row says it, and its limit
  over = { "GET /v1/audit?limit=60": { status: 200, data: { chain_ok: false, bad_line: 0, check: CUT, lines: [] } } };
  const cutSec = new N("section");
  await draw(cutSec, "", false); await flush(); over = {};
  const cutRow = one(cutSec, attr("data-row", "audit"));
  assert.strictEqual(one(cutRow, attr("data-dev", "audit-check")).textContent, CUT.line);
  assert.ok(/warn-t/.test(one(cutRow, attr("data-dev", "audit-check")).className));
  assert.ok(one(cutRow, attr("data-dev", "audit-limit")).textContent.indexOf("rewrite the log and its record together, or put back old copies of both, and that may not show.") >= 0);
  assert.ok(cutRow.textContent.indexOf("may not.") < 0, "the old \"Lines cut from the end may not.\" is gone");
  /* the audit log claims only what its check knows: never "not changed" */
  const auditSec = new N("section");
  await draw(auditSec, "", false); await flush();
  const auditText = one(auditSec, attr("data-row", "audit")).textContent;
  assert.ok(auditText.indexOf("Each line is tied to the one before it, and BuildBot keeps a sealed record of how long the log is, so a changed line, lines cut from the end and a deleted file all show.") >= 0);   // D218
  assert.ok(auditText.indexOf("Every line links to the one before it, and the log is as long as BuildBot's record says.") >= 0);
  assert.ok(!/not changed|nothing has been changed/i.test(auditSec.textContent));
  /* the command line after a redraw: blank while the Core's answer is on its way, never an earlier draw's "Off" */
  st = await scenario({});
  assert.strictEqual(st("terminal"), "Off");                                     // the Core answered, none runs
  st = await scenario({ "GET /v1/dev/shell": new Promise(() => {}) });            // drawn again, its answer still on its way
  assert.strictEqual(st("terminal"), "");
  /* the command line: Off only from the Core's answer, Open while hers runs, Off again once it ended */
  assert.strictEqual(D.shellStat({}), "");
  assert.strictEqual(D.shellStat({ read: "ok" }), "Off");
  assert.strictEqual(D.shellStat({ read: "fail" }), "Can't tell");
  assert.strictEqual(D.shellStat({ id: "s1", read: "ok" }), "Open");
  assert.strictEqual(D.shellStat({ id: "s1", exited: true }), "Off");
  assert.strictEqual(D.shellStat({ id: "s1", gone: true, closed: true }), "Off");
  assert.strictEqual(D.shellStat({ id: "s1", closed: true }), "Can't tell");          // its stream dropped: not known to run
  /* GitHub linked: where the key stays is said again */
  const linkedSec = new N("section");
  over = { "GET /v1/github/key": { status: 200, data: { linked: true, line: "Linked." } } };
  await draw(linkedSec, "", false); await flush(); over = {};
  assert.ok(one(linkedSec, attr("data-gh", "sent")).textContent.indexOf("Your key stays in your vault. Toolsmith adds your key only") === 0);
  assert.deepStrictEqual(calls, []);

  /* ---- the window's own command line and the GitHub page keep their tiles and rows ---- */
  const alone = new N("section");
  await draw(alone, "terminal", false);
  await flush();
  assert.ok(one(alone, (n) => n.className === "tile" && n.getAttribute("data-tile") === "terminal"));
  const gh = new N("section");
  await draw(gh, "github", false);
  await flush();
  assert.deepStrictEqual(all(gh, (n) => n.tag === "section" && cls("dev-row")(n)).map((n) => n.getAttribute("data-row")), ["github", "search-keys", "add-api"]);
  /* sub-pages: their own names, no "Zone 1: " */
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
