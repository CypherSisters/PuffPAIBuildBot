// Lane t11-punch: the window (window.js) and the Desktop (desktop.js) hand the shared pages the same helper names,
// and the Bridge page draws with the Desktop's helper (it once threw "P.goOnline is not a function" there).
// Run by tests/test_desktop_js.py. Prints "ok".
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const WEB = path.join(__dirname, "..", "..", "packages", "desktop", "web");
const read = (name) => fs.readFileSync(path.join(WEB, name), "utf8");

/* The entries of `window.Puff = { ... }` in a face's file: [name, its text], split at the top-level commas. */
function helperEntries(src) {
  const at = src.indexOf("window.Puff = {");
  assert.ok(at >= 0, "no window.Puff");
  const out = [];
  let depth = 0, seg = "", q = null;
  for (let i = src.indexOf("{", at) + 1; i < src.length; i++) {
    const ch = src[i];
    if (q) { seg += ch; if (ch === "\\") seg += src[++i]; else if (ch === q) q = null; continue; }
    if (ch === '"' || ch === "'" || ch === "`") { q = ch; seg += ch; continue; }
    if ("({[".includes(ch)) depth += 1;
    if (")}]".includes(ch)) { if (depth === 0) { out.push(seg); break; } depth -= 1; }
    if (ch === "," && depth === 0) { out.push(seg); seg = ""; continue; }
    seg += ch;
  }
  return out.map((s) => s.trim()).filter(Boolean).map((s) => {
    const m = s.match(/^([A-Za-z_$][\w$]*)\s*(?::\s*([\s\S]*))?$/);
    assert.ok(m, "an entry: " + s);
    return [m[1], m[2] === undefined ? m[1] : m[2]];
  });
}
const windowKeys = helperEntries(read("window.js")).map(([k]) => k).sort();
const desktopEntries = helperEntries(read("desktop.js"));
const desktopKeys = desktopEntries.map(([k]) => k).sort();
assert.ok(windowKeys.length > 30 && windowKeys.includes("goOnline") && windowKeys.includes("consentEl"), windowKeys.join(","));
// the same names in both faces: a page that works in one never meets a missing helper in the other
assert.deepStrictEqual(desktopKeys, windowKeys);
assert.ok(desktopKeys.includes("goOnline"));
// both load the shared online.js before their own code
assert.ok(read("window.html").indexOf('src="online.js"') < read("window.html").indexOf('src="window.js"'));
assert.ok(read("index.html").indexOf('src="/ui/online.js"') >= 0 &&
          read("index.html").indexOf('src="/ui/online.js"') < read("index.html").indexOf('src="/ui/desktop.js"'));

/* ---- a small page model: only what the pages use ---- */
class N {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.on = {}; this.parentNode = null; this.own = ""; this.hidden = false; this.disabled = false; this.className = ""; }
  get firstChild() { return this.kids[0] || null; }
  get textContent() { return this.own + this.kids.map((k) => k.textContent).join(""); }
  set textContent(v) { this.kids.forEach((k) => { k.parentNode = null; }); this.kids = []; this.own = String(v); }
  appendChild(c) { if (c.parentNode) c.parentNode.removeChild(c); c.parentNode = this; this.kids.push(c); return c; }
  append(...items) { items.forEach((c) => this.appendChild(typeof c === "string" ? text(c) : c)); }
  removeChild(c) { this.kids.splice(this.kids.indexOf(c), 1); c.parentNode = null; return c; }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k in this.attrs; }
  addEventListener(ev, fn) { (this.on[ev] = this.on[ev] || []).push(fn); }
  fire(ev) { return Promise.all((this.on[ev] || []).map((fn) => fn({ preventDefault() {} }))); }
}
const text = (t) => { const n = new N("#text"); n.own = String(t); return n; };
const all = (root, ok) => root.kids.reduce((out, k) => out.concat(ok(k) ? [k] : [], all(k, ok)), []);
const button = (root, words) => all(root, (n) => n.tag === "button" && n.textContent.indexOf(words) >= 0)[0] || null;
const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };

global.document = { createElement: (t) => new N(t), createTextNode: text };
global.window = global;
function el(tag, attrs, kids) {
  const n = document.createElement(tag);
  Object.entries(attrs || {}).forEach(([k, v]) => {
    if (v === null || v === undefined || v === false) return;
    if (k === "text") n.textContent = v;
    else if (k === "on") Object.entries(v).forEach(([ev, fn]) => n.addEventListener(ev, fn));
    else if (k === "class") n.className = v;
    else n.setAttribute(k, v === true ? "" : v);
  });
  (kids || []).forEach((c) => c && n.appendChild(typeof c === "string" ? text(c) : c));
  return n;
}
const clear = (n) => { while (n.firstChild) n.removeChild(n.firstChild); return n; };
const L = require(path.join(WEB, "logic.js"));
global.PuffOnline = require(path.join(WEB, "online.js"));

const ONLINE = { question: "Let it go online?", lines: ["What leaves: search words."], places: ["github.com"], yes: "Yes, let it look", no: "No, stay offline" };

/* The Desktop's helper: every name desktop.js hands the pages, each a plain stand-in, except goOnline, which is
 * desktop.js's own entry, run as written. */
function desktopHelper(calls, o) {
  const P = {};
  desktopEntries.forEach(([k]) => { P[k] = () => {}; });
  Object.assign(P, {
    L, S: { settings: {} }, el, clear, said: (r, fb) => (r && r.data && r.data.error) || fb || "That did not work.",
    api: async (method, p, body) => {
      calls.push(method + " " + p);
      if (method === "GET" && p === "/v1/bridge") return { status: 200, data: { state: "closed", setting: "closed", search: false, switches: {}, online: ONLINE } };
      if (method === "GET" && p.indexOf("/v1/bridge/ledger") === 0) return { status: 200, data: [] };
      if (method === "POST" && p === "/v1/wizard/bridge") { assert.deepStrictEqual(body.answers, { posture: "search" }); return { status: 200, data: { status: "done" } }; }
      return { status: 404, data: {} };
    },
    loadRegistry: async () => [], names: () => ({}), bridgeButton: async () => null,
    tile(t) {
      const body = el("div"), head = el("div", {}, [el("h2", { text: t.title })]);
      return { node: el("section", {}, [head, body]), body, head };
    },
    redraw: (id) => calls.push("redraw " + id), drawChips: () => calls.push("chips"), drawPrivate: () => calls.push("private"),
    page: (id, def) => { P.drawn = def.draw; },
  });
  const goOnline = desktopEntries.find(([k]) => k === "goOnline")[1];
  P.goOnline = vm.runInThisContext("(" + goOnline + ")");
  if (o && o.withoutGoOnline) delete P.goOnline;
  return P;
}

(async () => {
  // The Bridge page with the Desktop's helper: drawn, the online question in its box, and her Yes goes through setup.
  const calls = [];
  global.Puff = desktopHelper(calls);
  vm.runInThisContext(read("pages/outside.js"));
  const sec = el("div");
  await global.Puff.drawn(sec);
  assert.ok(sec.textContent.indexOf("The Bridge") >= 0 && sec.textContent.indexOf("CLOSED") >= 0, sec.textContent);
  const open = button(sec, "Open the Bridge");
  assert.ok(open);
  assert.ok(sec.textContent.indexOf("Opening the Bridge also lets Toolsmith look for apps and knowledge.") >= 0);
  assert.ok(sec.textContent.indexOf("Let it go online?") >= 0 && sec.textContent.indexOf("Keep it closed") >= 0);
  await button(sec, "Yes, let it look").fire("click");
  await flush();
  assert.ok(calls.includes("POST /v1/wizard/bridge") && calls.includes("chips") && calls.includes("redraw outside"), calls.join(" | "));

  // Without goOnline (the old Desktop helper) the same page fails to draw: the check above would have caught it.
  global.Puff = desktopHelper([], { withoutGoOnline: true });
  vm.runInThisContext(read("pages/outside.js"));
  let threw = null;
  try { await global.Puff.drawn(el("div")); } catch (e) { threw = e; }
  assert.ok(threw && /goOnline/.test(String(threw)), String(threw));
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
