// Home's Building now tile (packages/desktop/web/pages/home.js): setup's "Looking for what your bot needs" line shows
// only until the plan has arrived. A plan card waiting, or a build going, ends it. Runs the real page with node and
// stubbed answers. Prints "ok".
const assert = require("assert");
const path = require("path");
const WEB = path.join(__dirname, "..", "..", "packages", "desktop", "web");
const L = require(path.join(WEB, "logic.js"));

function Node(tag, attrs) { this.tag = tag; this.attrs = attrs || {}; this.children = []; this.textContent = (attrs || {}).text || ""; }
Node.prototype.appendChild = function (n) { if (n) this.children.push(n); return n; };
Node.prototype.insertBefore = function (n) { if (n) this.children.unshift(n); return n; };
Node.prototype.querySelector = function () { return null; };
Node.prototype.querySelectorAll = function () { return []; };
Object.defineProperty(Node.prototype, "lastChild", { get() { return this.children[this.children.length - 1] || new Node("x"); } });
function el(tag, attrs, kids) {
  const n = new Node(tag, attrs);
  (kids || []).forEach((k) => n.appendChild(typeof k === "string" ? new Node("#text", { text: k }) : k));
  return n;
}
function find(node, key) {
  if (!node || typeof node !== "object") return null;
  if (node.attrs && node.attrs[key] !== undefined) return node;
  for (const c of node.children || []) { const got = find(c, key); if (got) return got; }
  return null;
}

let page = null, tiles = {}, answers = {};
global.window = { location: { href: "http://127.0.0.1:8420/" }, localStorage: { getItem: () => null, setItem() {} } };
global.document = { getElementById: () => null };
window.Puff = {
  L, el, S: { rows: [], pages: "", settings: { wizard_complete: true } },
  api: async (method, url) => answers[url] || { status: 500, data: null },
  pendingConsents: async () => answers.cards,
  tile: (o) => { const t = { node: el("section"), head: el("div"), body: el("div") }; tiles[o.id] = t; return t; },
  icon: () => el("i"), pic: () => el("img"), said: () => "", on() {}, page: (id, p) => { page = p; },
  loadRegistry: async () => [],
};
require(path.join(WEB, "pages", "home.js"));
assert.ok(page && typeof page.draw === "function");

const LOOKING = { status: 200, data: { finding: { state: "looking", line: "Looking for what your bot needs.", at: "x" } } };
const IDLE = { status: 200, data: { builds: [] } };
const LIVE = { status: 200, data: { builds: [{ id: "b1", goal: "g", created_at: "1", jobs: [{ name: "Job", status: "building" }] }] } };
const PLAN = { status: 200, cards: [{ id: "c1", title: "A plan", plan: { goal: "g" } }] };
const OTHER = { status: 200, cards: [{ id: "c2", title: "Add an app?" }] };

async function building(wiz, tool, cards) {
  tiles = {};
  answers = { "/v1/wizard": wiz, "/v1/toolsmith": tool, "/v1/checklist": { status: 200, data: [] }, cards };
  // draw makes every tile, then stops at the first page call this small stub does not have (placing the tiles).
  try { await page.draw(el("section")); } catch (_e) { /* expected */ }
  return tiles.building;
}

(async () => {
  // A stub that stopped draw too early would make every "gone" case below pass: so first, the line shows while looking.
  const looking = await building(LOOKING, IDLE, { status: 200, cards: [] });
  assert.ok(looking, "the Building now tile was made");
  assert.ok(find(looking.body, "data-finding"), "the looking line shows while nothing has arrived");
  assert.ok(find((await building(LOOKING, IDLE, OTHER)).body, "data-finding"), "another kind of card does not end it");
  assert.ok(find((await building(LOOKING, IDLE, { status: 500, cards: [] })).body, "data-finding"), "unknown cards: still shown");
  assert.ok(find((await building(LOOKING, { status: 500 }, { status: 200, cards: [] })).body, "data-finding"), "unknown builds: still shown");

  // The plan has arrived: its card is waiting, or she said Yes and it is building. The line is gone.
  assert.strictEqual(find((await building(LOOKING, IDLE, PLAN)).body, "data-finding"), null, "a plan card ends it");
  assert.strictEqual(find((await building(LOOKING, LIVE, { status: 200, cards: [] })).body, "data-finding"), null, "a live build ends it");
  // The look ended: done says nothing here; failed keeps its line and Try again.
  const done = { status: 200, data: { finding: { state: "done", line: "A plan is waiting." } } };
  assert.strictEqual(find((await building(done, IDLE, { status: 200, cards: [] })).body, "data-finding"), null);
  const failed = { status: 200, data: { finding: { state: "failed", line: "No apps." } } };
  assert.strictEqual(find((await building(failed, IDLE, { status: 200, cards: [] })).body, "data-finding").attrs["data-finding"], "failed");
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
