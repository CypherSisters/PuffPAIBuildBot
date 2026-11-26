// D209 and D212 on the dashboard's Builder (pages/building.js), drawn on a small stand-in page with a fake Core: which model
// each unfinished build uses, the line when the setting differs, and her Stop (first press: what stops and stays; second:
// the POST). No browser and no real Core. Prints "ok".
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const web = path.join(__dirname, "..", "..", "packages", "desktop", "web");
const L = require(path.join(web, "logic.js"));

class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.on = {}; this.text = ""; this.disabled = false; this.className = ""; this.classList = { add: () => {} }; }
  get textContent() { return this.text + this.kids.map((k) => k.textContent).join(" "); }
  set textContent(v) { this.text = String(v); this.kids = []; }
  get childElementCount() { return this.kids.length; }
  append(...k) { k.forEach((c) => c && this.appendChild(typeof c === "string" ? el("#text", { text: c }) : c)); }
  appendChild(c) { this.kids.push(c); return c; }
  prepend(c) { this.kids.unshift(c); }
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
const clear = (n) => { n.kids = []; n.text = ""; return n; };
function tile(o) {
  const body = el("div"), head = el("div", {}, [el("h2", { text: o.title })]);
  return { node: el("section", {}, [head, body]), body, head };
}

const ID = "20261113-010101-aaaaaa";
let st, full, calls;
async function api(method, url, body) {
  calls.push([method, url, body]);
  if (url === "/v1/toolsmith") return { status: 200, data: st };
  if (url === "/v1/toolsmith/builds/" + ID) return { status: 200, data: full };
  if (url === "/v1/models/used") return { status: 404, data: {} };
  if (method === "POST" && url === "/v1/toolsmith/builds/" + ID + "/stop") return { status: 200, data: { stopped: true, said: "Stopped by you." } };
  return { status: 404, data: { error: "no" } };
}
const defs = {};
const P = { el, clear, L, tile, api, said: (r, f) => f || "no", icon: () => el("span"), page: (id, d) => { defs[id] = d; }, on: () => {},
  redraw: () => {}, go: () => {}, consentInline: () => {}, storeList: () => {}, keysReady: async () => true };
const box = { window: { Puff: P }, document: { activeElement: null }, console, setTimeout: (f) => 0, clearTimeout: () => {}, Date, Array, Promise, JSON, String, encodeURIComponent };
vm.createContext(box);
vm.runInContext(fs.readFileSync(path.join(web, "pages", "building.js"), "utf8"), box, { filename: "building.js" });

(async () => {
  const build = { id: ID, goal: "a recipe box", created_at: "2026-11-13T01:01:01", yes: { given: true }, consent: { id: "c" },
    jobs: [{ id: ID + "-0", name: "Recipes", status: "building: x", run: {} }],
    planned_with: { where: "local" }, uses: { where: "local" } };
  st = { where: "cloud", provider: "anthropic", company: "Anthropic", builds: [build] };
  full = build;
  calls = [];
  const sec = el("div");
  await defs.building.draw(sec, "", false);
  const model = sec.find("data-build-model", ID);
  assert.ok(model.textContent.includes("Using this computer's model."));
  assert.ok(sec.find("data-build-model-changed").textContent.includes("This build was planned with this computer's model, so it keeps using it, and Check again does too. A new build uses Anthropic."));
  assert.ok(model.textContent.includes("To use Anthropic for this goal, start a new build: on Builder press Ask for something new, or type /build a recipe box in the window's chat, or run puffpai build a recipe box in a terminal."));
  // her Stop: the first press only says what stops and what stays
  const stop = sec.find("data-stop-build", ID);
  assert.ok(stop.textContent.includes("Stop this build"));
  await stop.click();
  assert.strictEqual(sec.find("data-stop-said", ID).text, L.buildView(build).stopConfirm);
  assert.ok(!calls.some((c) => c[0] === "POST"));
  await stop.click();
  assert.deepStrictEqual(calls.filter((c) => c[0] === "POST").map((c) => c[1]), ["/v1/toolsmith/builds/" + ID + "/stop"]);
  assert.strictEqual(sec.find("data-stop-said", ID).text, "Stopped by you.");

  // stopped by her: said as hers, no Stop, the model line stays (Check again can go on)
  full = Object.assign({}, build, { jobs: [{ id: ID + "-0", name: "Recipes", status: "held", run: { line: "Stopped by you." } }],
    stopped: { by: "owner", at: "2026-11-13T21:05:00", finished: [], started: true } });
  st = { where: "local", builds: [full] };
  const sec2 = el("div");
  await defs.building.draw(sec2, "", false);
  assert.ok(sec2.find("data-build-stopped-by-you", ID).textContent.includes("Stopped by you, 2026-11-13 21:05."));
  assert.ok(!sec2.find("data-stop-build", ID));
  assert.ok(!sec2.find("data-build-model-changed"));                      // planned here, here now: nothing to say
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
