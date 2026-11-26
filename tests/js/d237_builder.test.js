// D237: Builder's "Knowledge for this build" list (pages/building.js) shows each library offer's own status from the Core
// (knowledge.rows): "not ticked" for a 50 MB library, "not ticked, over 2 GB" only for a download unticked for its size.
// A small stand-in page with a fake Core; no browser. Prints "ok".
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const web = path.join(__dirname, "..", "..", "packages", "desktop", "web");
const L = require(path.join(web, "logic.js"));

class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.on = {}; this.text = ""; this.className = "";
    this.classList = { add: () => {} }; }
  get textContent() { return this.text + this.kids.map((k) => k.textContent).join(" "); }
  set textContent(v) { this.text = String(v); this.kids = []; }
  append(...k) { k.forEach((c) => c && this.appendChild(typeof c === "string" ? el("#text", { text: c }) : c)); }
  appendChild(c) { this.kids.push(c); return c; }
  prepend(c) { this.kids.unshift(c); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener(ev, fn) { this.on[ev] = fn; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  scrollIntoView() {}
  all(test, out) { out = out || []; this.kids.forEach((k) => { if (test(k)) out.push(k); k.all(test, out); }); return out; }
}
function el(tag, attrs, kids) {
  const n = new Node(tag);
  Object.entries(attrs || {}).forEach(([k, v]) => {
    if (v === null || v === undefined || v === false) return;
    if (k === "text") n.text = String(v); else if (k === "on") Object.assign(n.on, v); else if (k === "class") n.className = v; else n.attrs[k] = String(v);
  });
  (kids || []).forEach((c) => c && n.appendChild(typeof c === "string" ? el("#text", { text: c }) : c));
  return n;
}
const clear = (n) => { n.kids = []; n.text = ""; return n; };
function tile(o) {
  const body = el("div"), head = el("div", {}, [el("h2", { text: o.title })]);
  return { node: el("section", {}, [head, body]), body, head };
}

const ID = "20261116-030303-cccccc";
const build = { id: ID, goal: "an emergency prep bot", created_at: "2026-11-16T03:03:03", planning: false, consent: { id: "c" },
  planned_with: { where: "local" }, uses: { where: "local" }, jobs: [],
  knowledge: [  // as knowledge.rows() gives them (tests/test_d237_large_libraries.py proves the Core side)
    { source: "kiwix", title: "Small Prep Library", kind: "download", look: "", status: "not ticked" },
    { source: "kiwix", title: "Big Library", kind: "download", look: "", status: "not ticked" },
    { source: "datagov", title: "Rain table", kind: "download", look: "", status: "not ticked, over 2 GB" }] };
const st = { where: "local", builds: [build] };
async function api(method, url) {
  if (url === "/v1/toolsmith") return { status: 200, data: st };
  if (url === "/v1/toolsmith/builds/" + ID) return { status: 200, data: build };
  return { status: 404, data: { error: "no" } };
}
const defs = {};
const P = { el, clear, L, tile, api, said: (r, f) => f || "no", icon: () => el("span"), page: (id, d) => { defs[id] = d; }, on: () => {},
  redraw: () => {}, go: () => {}, consentInline: () => {}, storeList: () => {}, keysReady: async () => true };
const box = { window: { Puff: P }, document: { activeElement: null }, console, setTimeout: () => 0, clearTimeout: () => {}, Date,
  Array, Promise, JSON, String, encodeURIComponent };
vm.createContext(box);
vm.runInContext(fs.readFileSync(path.join(web, "pages", "building.js"), "utf8"), box, { filename: "building.js" });

(async () => {
  const sec = el("div");
  await defs.building.draw(sec, "", false);
  const items = sec.all((n) => n.tag === "li").map((n) => n.textContent.trim());
  assert.ok(items.includes("Small Prep Library, kiwix: not ticked"), items.join(" | "));
  assert.ok(items.includes("Big Library, kiwix: not ticked"), items.join(" | "));
  assert.ok(items.includes("Rain table, datagov: not ticked, over 2 GB"), items.join(" | "));
  assert.strictEqual(items.filter((t) => t.indexOf("over 2 GB") >= 0).length, 1);
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
