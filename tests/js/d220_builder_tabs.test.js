// D220 (the owner's test 12: "the store goes at the top tabs in builder"): Builder has two tabs at the top, Builds and
// PuffPAI store, on the dashboard (pages/building.js) and in the window's side pane (window.js). The store is read only
// when she opens its tab (D96); a build's redraw never wipes it or flips her back to Builds. No browser, no Core.
// Prints "ok".
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const web = path.join(__dirname, "..", "..", "packages", "desktop", "web");
const L = require(path.join(web, "logic.js"));

class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.on = {}; this.text = ""; this.className = ""; this.hidden = false; this.parentNode = null;
    this.classList = { add: () => {} }; }
  get textContent() { return this.text + this.kids.map((k) => k.textContent).join(" "); }
  set textContent(v) { this.text = String(v); this.kids = []; }
  get childElementCount() { return this.kids.length; }
  append(...k) { k.forEach((c) => c && this.appendChild(typeof c === "string" ? el("#text", { text: c }) : c)); }
  appendChild(c) { c.parentNode = this; this.kids.push(c); return c; }
  prepend(c) { c.parentNode = this; this.kids.unshift(c); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  scrollIntoView() {}
  all(test, out) { out = out || []; this.kids.forEach((k) => { if (test(k)) out.push(k); k.all(test, out); }); return out; }
  find(attr, value) { return this.all((n) => attr in n.attrs && (value === undefined || n.attrs[attr] === value))[0]; }
  click() { return this.on.click && this.on.click(); }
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
const clear = (n) => { n.kids.forEach((k) => { k.parentNode = null; }); n.kids = []; n.text = ""; return n; };
function tile(o) {
  const body = el("div"), head = el("div", {}, [el("h2", { text: o.title })]);
  return { node: el("section", {}, [head, body]), body, head };
}
const tabsOf = (sec) => sec.all((n) => n.attrs.role === "tab");

// ---- the dashboard: pages/building.js ----------------------------------------------------------------------------------
let calls, gate, went, listed;
async function api(method, url) {
  calls.push([method, url]);
  if (gate) await gate;
  if (url === "/v1/toolsmith") return { status: 200, data: { where: "local", builds: [] } };
  if (url === "/v1/models/used") return { status: 404, data: {} };
  return { status: 404, data: { error: "no" } };
}
const defs = {};
const P = { el, clear, L, tile, api, said: (r, f) => f || "no", icon: () => el("span"), page: (id, d) => { defs[id] = d; }, on: () => {},
  redraw: () => {}, go: (v, a) => went.push([v, a]), consentInline: () => {}, keysReady: async () => true,
  storeList: (node) => { listed.push(node); node.appendChild(el("div", { "data-store": "1", text: "the store's rows" })); } };
const box = { window: { Puff: P }, document: { activeElement: null }, console, setTimeout: () => 0, clearTimeout: () => {}, Date, Array, Promise, JSON, String, encodeURIComponent };
vm.createContext(box);
vm.runInContext(fs.readFileSync(path.join(web, "pages", "building.js"), "utf8"), box, { filename: "building.js" });
const draw = defs.building.draw;

(async () => {
  // Builder as she opens it: the tabs first, Builds selected, and the store is not read
  calls = []; went = []; listed = []; gate = null;
  const sec = el("div");
  await draw(sec, "", false);
  assert.strictEqual(sec.kids[0].attrs.role, "tablist");
  assert.deepStrictEqual(tabsOf(sec).map((b) => b.textContent), ["Builds", "PuffPAI store"]);
  assert.deepStrictEqual(tabsOf(sec).map((b) => b.attrs["aria-selected"]), ["true", "false"]);
  assert.deepStrictEqual(tabsOf(sec).map((b) => b.tag), ["button", "button"]);
  assert.strictEqual(listed.length, 0);
  assert.ok(!sec.find("data-builder", "store"));
  assert.ok(!sec.textContent.includes("Open the PuffPAI store"));
  assert.ok(sec.textContent.includes("the PuffPAI store tab at the top") && !sec.textContent.includes("store below"));
  assert.ok(sec.textContent.includes("Ask for something new"));
  // her click on a tab goes to its address: #building/store, and back to #building
  tabsOf(sec)[1].click();
  tabsOf(sec)[0].click();
  assert.deepStrictEqual(went, [["building", "store"], ["building", ""]]);

  // #building/store: the store tab is selected, the store is read, and the builds are not asked for
  calls = []; listed = [];
  await draw(sec, "store", false);
  assert.deepStrictEqual(tabsOf(sec).map((b) => b.attrs["aria-selected"]), ["false", "true"]);
  assert.strictEqual(listed.length, 1);
  assert.strictEqual(sec.kids[1], listed[0]);                       // right under the tabs, nothing above it
  assert.deepStrictEqual(calls, []);
  // a build's redraw (the Bus, a poll) leaves the open store exactly as it is
  const before = sec.kids.slice();
  await draw(sec, "store", true);
  assert.deepStrictEqual(sec.kids, before);
  assert.strictEqual(listed.length, 1);
  assert.deepStrictEqual(calls, []);

  // a slow Builds draw that ends after she opened the store never draws the builds over it
  let open; gate = new Promise((r) => { open = r; });
  calls = []; listed = [];
  const slow = draw(sec, "", false);
  await draw(sec, "store", false);
  open(); gate = null;
  await slow;
  assert.ok(sec.find("data-store", "1"));
  assert.deepStrictEqual(tabsOf(sec).map((b) => b.attrs["aria-selected"]), ["false", "true"]);

  // ---- the window: window.js's Builder ---------------------------------------------------------------------------------
  const src = fs.readFileSync(path.join(web, "window.js"), "utf8").replace(/\r\n/g, "\n");   // a Windows checkout may hold CRLF
  const from = src.indexOf("  const BUILDER_TABS");
  const to = src.indexOf("  async function drawBuilding");
  assert.ok(from > 0 && to > from);
  let stores = 0;
  const tab = { key: "building", node: el("div") };
  const wbox = { el, clear, askNewEl: () => el("div", { "data-ask-new": "" }, [el("h5", { text: "Ask for something new" })]),
    drawStore: () => { stores += 1; }, openTab: () => tab, buildingTab: () => ({}) };
  vm.createContext(wbox);
  vm.runInContext(src.slice(from, to) + "\nthis.builderBox = builderBox; this.builderPane = builderPane; this.openBuilder = openBuilder;", wbox);
  const jobs = wbox.builderBox(tab);
  const wtabs = tabsOf(tab.node);
  assert.strictEqual(tab.node.kids[0].attrs.role, "tablist");
  assert.deepStrictEqual(wtabs.map((b) => b.textContent), ["Builds", "PuffPAI store"]);
  assert.deepStrictEqual(wtabs.map((b) => b.attrs["aria-selected"]), ["true", "false"]);
  assert.ok(!tab.builds.hidden && tab.store.hidden && jobs.parentNode === tab.builds);
  assert.strictEqual(stores, 0);                                   // D96: not read when Builder opens
  assert.ok(!tab.node.textContent.includes("Open the PuffPAI store"));
  wtabs[1].click();                                                // her click on the store tab
  assert.deepStrictEqual(wtabs.map((b) => b.attrs["aria-selected"]), ["false", "true"]);
  assert.ok(tab.builds.hidden && !tab.store.hidden && stores === 1);
  assert.strictEqual(wbox.builderBox(tab), jobs);                  // a build's redraw: same box, still on the store
  assert.ok(!tab.store.hidden && stores === 1);
  wtabs[0].click(); wtabs[1].click();                              // back and forth: read once, kept
  assert.strictEqual(stores, 1);
  wbox.openBuilder();                                              // Builder opened by her (rail, /watch, go("building")): Builds
  assert.ok(!tab.builds.hidden && tab.store.hidden);
  // the window's addresses: /store, go("building", "store") and an old #apps/available all land on the store tab
  assert.ok(/function showStore\(section\) \{\n    const t = openTab\(buildingTab\(\)\);[^\n]*\n    t\.jump = section \|\| "store";\n    builderPane\(t, "store"\);/.test(src));
  assert.ok(src.includes('if (view === "building" && arg === "store") showStore();'));
  assert.ok(src.includes('else if (view === "building") openBuilder();'));
  assert.ok(/if \(name === "\/store"\) \{ showStore\(\);/.test(src));
  assert.ok(!src.includes("Open the PuffPAI store") && !src.includes("openStoreIn") && !src.includes("wantStore"));
  for (const f of ["window.js", "logic.js", "pages/apps.js", "pages/building.js"]) {
    const s = fs.readFileSync(path.join(web, f), "utf8");
    assert.ok(!/store below|on Builder in the side pane|under the builds/.test(s), f);
  }
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
