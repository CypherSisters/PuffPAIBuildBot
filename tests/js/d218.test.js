// D218: the audit log and the record of what left, as the pages say them. "Whole" only when the Core's check says whole;
// every other state, and a Core that sends no check, is never Whole. The Bridge page shows the outside log's own check.
// Prints "ok".
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const web = path.join(__dirname, "..", "..", "packages", "desktop", "web");

const D = require(path.join(web, "devzones.js"));
const L = require(path.join(web, "logic.js"));

/* ---- the statuses ---- */
assert.strictEqual(D.logStat({ state: "whole", count: 4 }), "Whole");
assert.strictEqual(D.logStat({ state: "changed", at: 12 }), "Changed at line 12");
assert.strictEqual(D.logStat({ state: "changed", at: 0 }), "Changed");
assert.strictEqual(D.logStat({ state: "cut_short", missing: 3 }), "Cut short: 3 lines missing");
assert.strictEqual(D.logStat({ state: "cut_short", missing: 1 }), "Cut short: 1 line missing");
assert.strictEqual(D.logStat({ state: "cut_short", missing: null }), "Cut short");
assert.strictEqual(D.logStat({ state: "cut_short", source: "vault", missing: 2 }), "Cut short: 2 lines missing");
assert.strictEqual(D.logStat({ state: "cut_short", source: "vault", missing: null }), "Doesn't match your vault");
assert.strictEqual(D.logStat({ state: "longer", extra: 1 }), "Longer than BuildBot's record");
assert.strictEqual(D.logStat({ state: "missing", recorded: 5 }), "File is gone");
assert.strictEqual(D.logStat({ state: "no_record" }), "Can't tell");
assert.strictEqual(D.logStat({ state: "cant_tell" }), "Can't tell");
/* refusals: nothing but the Core's "whole" is Whole */
[null, undefined, {}, { state: "Whole" }, { state: "bogus", status: "Whole" }, { chain_ok: true }, "whole"].forEach((c) =>
  assert.strictEqual(D.logStat(c), "Can't tell", JSON.stringify(c)));
assert.strictEqual(D.logStat({ state: "cut_short", missing: "3" }), "Cut short");          // a count must be a number
assert.strictEqual(D.auditStat({ chain_ok: true, bad_line: 0 }), "Can't tell");           // an older Core: links only
assert.strictEqual(D.auditStat({ chain_ok: false, check: { state: "missing" } }), "File is gone");
assert.strictEqual(D.auditStat(null), "");
assert.strictEqual(D.logLine({ line: "The log file is gone. It had 5 lines." }), "The log file is gone. It had 5 lines.");
assert.strictEqual(D.logLine(null), "BuildBot did not say whether this log is whole.");

/* ---- the log's own lines in plain words ---- */
assert.ok(/started again because the old one did not match BuildBot's record\. The old file is kept beside it\./.test(
  L.auditLine({ event: "chain_restarted", why: "head_mismatch", state: "cut_short", t: "2026-11-14T00:00:00Z" }).text));
assert.strictEqual(L.auditLine({ event: "chain_rotated" }).text, "The audit log started a new file. The old one is kept beside it.");
assert.ok(/finished it at start/.test(L.auditLine({ event: "chain_head_repaired", n: 6 }).text));
assert.strictEqual(L.ledgerLine({ event: "chain_head_repaired" }).allowed, null);
assert.ok(L.ledgerLine({ event: "chain_restarted" }).text.indexOf("The outside log started again.") === 0);

/* ---- the Bridge page shows the outside log's check ---- */
class N {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.on = {}; this.own = ""; this.className = ""; this.hidden = false; }
  get firstChild() { return this.kids[0] || null; }
  get textContent() { return this.own + this.kids.map((k) => k.textContent).join(""); }
  set textContent(v) { this.kids = []; this.own = String(v); }
  appendChild(c) { this.kids.push(c); return c; }
  append(...items) { items.forEach((c) => c && this.appendChild(c)); }
  removeChild(c) { this.kids.splice(this.kids.indexOf(c), 1); return c; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(ev, fn) { (this.on[ev] = this.on[ev] || []).push(fn); }
  remove() {}
}
const text = (t) => { const n = new N("#text"); n.own = String(t); return n; };
const all = (root, ok) => root.kids.reduce((out, k) => out.concat(ok(k) ? [k] : [], all(k, ok)), []);
function el(tag, attrs, kids) {
  const n = new N(tag);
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
global.window = global;
global.PuffDev = D;

async function bridgePage(check) {
  let drawn = null;
  global.Puff = {
    L, el, clear: (n) => { n.kids = []; return n; }, said: () => "That did not work.", names: () => ({}),
    loadRegistry: async () => [], bridgeButton: async () => null, goOnline() {}, redraw() {}, drawChips() {}, drawPrivate() {},
    on() {}, page: (_id, def) => { drawn = def.draw; },
    api: async (method, p) => {
      if (p === "/v1/bridge") return { status: 200, data: Object.assign({ state: "closed", setting: "closed", switches: {} }, check === undefined ? {} : { ledger_check: check }) };
      if (p.indexOf("/v1/bridge/ledger") === 0) return { status: 200, data: [] };
      return { status: 404, data: {} };
    },
    tile(t) { const body = el("div"), head = el("div", {}, [el("h2", { text: t.title })]); return { node: el("section", {}, [head, body]), body, head }; },
  };
  vm.runInThisContext(fs.readFileSync(path.join(web, "pages", "outside.js"), "utf-8"));
  const sec = el("div");
  await drawn(sec);
  return all(sec, (n) => n.getAttribute("data-ledger-check") !== null)[0];
}

(async () => {
  let p = await bridgePage({ state: "cut_short", missing: 2, line: "The log is shorter than it should be: 2 lines are missing from the end." });
  assert.strictEqual(p.getAttribute("data-ledger-check"), "cut_short");
  assert.strictEqual(p.textContent, "Cut short: 2 lines missing. The log is shorter than it should be: 2 lines are missing from the end.");
  assert.ok(/warn-t/.test(p.className));
  p = await bridgePage({ state: "whole", count: 3, line: "Every line links to the one before it, and the log is as long as BuildBot's record says." });
  assert.ok(p.textContent.indexOf("Whole. Every line links") === 0 && !/warn-t/.test(p.className));
  p = await bridgePage(undefined);                                                   // an older Core: never Whole
  assert.strictEqual(p.textContent, "Can't tell. BuildBot did not say whether this log is whole.");
  /* no em dash, ASCII only, in any word these pages add */
  const words = [D.logLine(null), "Can't tell", "Doesn't match your vault", L.auditLine({ event: "chain_restarted" }).text,
    L.auditLine({ event: "chain_head_repaired" }).text];
  words.forEach((w) => assert.ok(/^[\x20-\x7e]*$/.test(w), w));
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
