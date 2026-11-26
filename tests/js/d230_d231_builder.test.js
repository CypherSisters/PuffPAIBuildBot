// D230 (page side) and D231 on Builder, the dashboard's (pages/building.js) and the window's side pane (window.js), on a
// small stand-in page with a fake Core. No browser, no real Core. Prints "ok".
//
// D230: "Stop this build" takes two presses (the first says what stops and what stays). Builder redraws every few seconds
// while a build runs, and each redraw makes a new button. The first press must survive that redraw, for one build id
// only and only for a short while (L.STOP_ARM_MS), so an old first press never makes a later single press stop a build.
// D231: a job's finds are "Worth a look" with links that open in her browser, and the line that her bot did not download
// or run them; no "Apps it may try", no "Try next app", no "Trying".
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const web = path.join(__dirname, "..", "..", "packages", "desktop", "web");
const L = require(path.join(web, "logic.js"));

class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.on = {}; this.text = ""; this.disabled = false; this.className = "";
    this.classList = { add: () => {} }; this.parentNode = null; }
  get textContent() { return this.text + this.kids.map((k) => k.textContent).join(" "); }
  set textContent(v) { this.text = String(v); this.kids = []; }
  get childElementCount() { return this.kids.length; }
  append(...k) { k.forEach((c) => c && this.appendChild(typeof c === "string" ? el("#text", { text: c }) : c)); }
  appendChild(c) { c.parentNode = this; this.kids.push(c); return c; }
  prepend(c) { this.kids.unshift(c); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener(ev, fn) { this.on[ev] = fn; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  scrollIntoView() {}
  all(test, out) { out = out || []; this.kids.forEach((k) => { if (test(k)) out.push(k); k.all(test, out); }); return out; }
  find(attr, value) { return this.all((n) => attr in n.attrs && (value === undefined || n.attrs[attr] === value))[0]; }
  click() { return this.on.click && this.on.click({ preventDefault() {} }); }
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

const ID = "20261116-010101-aaaaaa", OTHER = "20261116-020202-bbbbbb";
let clock = 1_000_000;
const FakeDate = { now: () => clock };
const posts = [];
let st, builds;
async function api(method, url, body) {
  if (method === "POST") { posts.push(url); return { status: 200, data: { stopped: true, said: "Stopped by you." } }; }
  if (url === "/v1/toolsmith") return { status: 200, data: st };
  const hit = Object.keys(builds).find((id) => url === "/v1/toolsmith/builds/" + id);
  if (hit) return { status: 200, data: builds[hit] };
  return { status: 404, data: { error: "no" } };
}
function running(id, goal) {
  return { id, goal, created_at: "2026-11-16T01:01:01", yes: { given: true }, consent: { id: "c" }, planned_with: { where: "local" }, uses: { where: "local" },
    jobs: [{ id: id + "-0", name: "Recipes", status: "building", run: { state: "building" } }] };
}
const RECOMMEND = [
  { name: "Tandoor", does: "A recipe manager for your family.", url: "https://github.com/TandoorRecipes/recipes", found: "GitHub" },
  { name: "Mealie", does: "", url: "https://github.com/mealie-recipes/mealie", found: "the awesome-selfhosted list" },
];
const worthBuild = { id: OTHER, goal: "a recipe box", created_at: "2026-11-16T02:02:02", yes: { given: true }, consent: { id: "c2" },
  planned_with: { where: "local" }, uses: { where: "local" },
  jobs: [{ id: OTHER + "-0", name: "Recipes", status: "nothing_found", tries: [],
           plan: { candidates: [], recommend: RECOMMEND.concat([{ name: "Bad", url: "javascript:alert(1)" }]) },
           run: { state: "nothing_found", line: "No app does this yet. Worth a look: ..." } }] };

// ---- the dashboard: pages/building.js ----------------------------------------------------------------------------------
const defs = {};
const P = { el, clear, L, tile, api, said: (r, f) => f || "no", icon: () => el("span"), page: (id, d) => { defs[id] = d; }, on: () => {},
  redraw: () => {}, go: () => {}, consentInline: () => {}, storeList: () => {}, keysReady: async () => true };
const box = { window: { Puff: P }, document: { activeElement: null }, console, setTimeout: () => 0, clearTimeout: () => {}, Date: FakeDate,
  Array, Promise, JSON, String, encodeURIComponent };
vm.createContext(box);
vm.runInContext(fs.readFileSync(path.join(web, "pages", "building.js"), "utf8"), box, { filename: "building.js" });
const draw = defs.building.draw;
const stopOf = (sec, id) => sec.find("data-stop-build", id);

// ---- the window: window.js's jobEl to buildEl, with stand-ins for what they call --------------------------------------
const src = fs.readFileSync(path.join(web, "window.js"), "utf8").replace(/\r\n/g, "\n");
const from = src.indexOf("  function jobEl(j) {");
const to = src.indexOf("  /* D212: /stop-build [id]");
assert.ok(from > 0 && to > from);
let loads = 0, opened = [];
const wbox = { el, clear, L, api, Date: FakeDate, said: (r, f) => f || "no", S: { waiting: new Set() }, loadTool: () => { loads += 1; },
  btn: (text, fn, cls) => el("button", { class: cls || null, on: { click: fn } }, [text]), spin: () => el("span"),
  drawCard: () => {}, cardInto: () => {}, keysReady: async () => true, pinBox: () => el("input"), drawStatus: () => {},
  openOutside: (u) => opened.push(u), encodeURIComponent, String, Array, Object };
vm.createContext(wbox);
vm.runInContext(src.slice(from, to) + "\nthis.buildEl = buildEl;", wbox, { filename: "window.js (Builder part)" });
const wDraw = (id) => wbox.buildEl({ id, jobs: builds[id].jobs }, builds[id], [], st);

(async () => {
  st = { where: "local", builds: [] };
  builds = { [ID]: running(ID, "a recipe box") };
  st.builds = [builds[ID]];

  // -- dashboard: two presses on one button stop the build (D212, unchanged)
  let sec = el("div");
  await draw(sec, "", false);
  await stopOf(sec, ID).click();
  assert.strictEqual(sec.find("data-stop-said", ID).text, L.buildView(builds[ID]).stopConfirm);
  assert.ok(stopOf(sec, ID).textContent.includes("Yes, stop this build"));
  assert.deepStrictEqual(posts, []);
  await stopOf(sec, ID).click();
  assert.deepStrictEqual(posts, ["/v1/toolsmith/builds/" + ID + "/stop"]);
  posts.length = 0; L.stopDisarm(ID);

  // -- D230, the cause: the first press, then the poll's redraw (a new button), then one press. It must stop the build,
  // and the redrawn button must still say "Yes, stop this build" with the confirm line under it.
  sec = el("div");
  await draw(sec, "", false);
  await stopOf(sec, ID).click();
  const first = stopOf(sec, ID);
  clock += 4000;                                         // the 4 s poll
  await draw(sec, "", true);
  assert.notStrictEqual(stopOf(sec, ID), first, "the redraw makes a new button");
  assert.ok(stopOf(sec, ID).textContent.includes("Yes, stop this build"), "the redraw forgot her first press");
  assert.strictEqual(sec.find("data-stop-said", ID).text, L.buildView(builds[ID]).stopConfirm);
  await stopOf(sec, ID).click();
  assert.deepStrictEqual(posts, ["/v1/toolsmith/builds/" + ID + "/stop"]);
  posts.length = 0;

  // -- an old first press does not count: past STOP_ARM_MS a single press only asks again
  sec = el("div");
  await draw(sec, "", false);
  await stopOf(sec, ID).click();
  clock += L.STOP_ARM_MS + 1;
  await draw(sec, "", true);
  assert.ok(stopOf(sec, ID).textContent.includes("Stop this build") && !stopOf(sec, ID).textContent.includes("Yes, stop"));
  await stopOf(sec, ID).click();
  assert.deepStrictEqual(posts, [], "an old first press never stops a build on one press");
  L.stopDisarm(ID);

  // -- the first press is for that build only: another build's button still needs its own two presses
  builds[OTHER] = running(OTHER, "a garden log");
  st.builds = [builds[ID], builds[OTHER]];
  sec = el("div");
  await draw(sec, "", false);
  await stopOf(sec, ID).click();
  await draw(sec, "", true);
  await stopOf(sec, OTHER).click();
  assert.deepStrictEqual(posts, []);
  assert.ok(stopOf(sec, OTHER).textContent.includes("Yes, stop this build"));
  L.stopDisarm(ID); L.stopDisarm(OTHER);

  // -- the window: the same, across loadTool's redraw (a new buildEl each time)
  posts.length = 0;
  let pane = wDraw(ID);
  await stopOf(pane, ID).click();
  assert.deepStrictEqual(posts, []);
  clock += 4000;
  pane = wDraw(ID);                                       // loadTool -> redrawTab("building")
  assert.ok(stopOf(pane, ID).textContent.includes("Yes, stop this build"));
  assert.ok(pane.textContent.includes(L.buildView(builds[ID]).stopConfirm));
  await stopOf(pane, ID).click();
  assert.deepStrictEqual(posts, ["/v1/toolsmith/builds/" + ID + "/stop"]);
  posts.length = 0;
  pane = wDraw(ID);
  await stopOf(pane, ID).click();
  clock += L.STOP_ARM_MS + 1;
  pane = wDraw(ID);
  await stopOf(pane, ID).click();
  assert.deepStrictEqual(posts, [], "the window: an old first press never stops a build on one press");
  L.stopDisarm(ID);

  // ---- D231: "Worth a look", on both ------------------------------------------------------------------------------------
  const v = L.buildView(worthBuild);
  assert.deepStrictEqual(v.jobs[0].worth.map((w) => w.name), ["Tandoor", "Mealie"]);     // never a javascript: address
  st = { where: "local", builds: [worthBuild] };
  builds = { [OTHER]: worthBuild };
  sec = el("div");
  await draw(sec, "", false);
  const worth = sec.find("data-worth", OTHER + "-0");
  assert.ok(worth, "the dashboard shows the job's worth a look");
  assert.ok(worth.textContent.includes(L.WORTH_HEAD) && worth.textContent.includes(L.WORTH_NOT_RUN));
  const links = worth.all((n) => n.tag === "a");
  assert.deepStrictEqual(links.map((a) => a.attrs.href), RECOMMEND.map((r) => r.url));
  links.forEach((a) => { assert.strictEqual(a.attrs.target, "_blank"); assert.ok(/noopener/.test(a.attrs.rel)); });
  assert.ok(worth.textContent.includes("A recipe manager for your family.") && worth.textContent.includes("found on GitHub"));
  assert.ok(worth.textContent.includes("https://github.com/TandoorRecipes/recipes"));   // the address as text too
  assert.ok(!sec.textContent.includes("Apps it may try") && !sec.textContent.includes("Try next app") && !sec.textContent.includes("Trying"));

  pane = wbox.buildEl({ id: OTHER, jobs: worthBuild.jobs }, worthBuild, [], st);
  const wworth = pane.find("data-worth", OTHER + "-0");
  assert.ok(wworth, "the window shows the job's worth a look");
  assert.ok(wworth.textContent.includes(L.WORTH_HEAD) && wworth.textContent.includes(L.WORTH_NOT_RUN));
  const wlinks = wworth.all((n) => n.tag === "a");
  assert.deepStrictEqual(wlinks.map((a) => a.attrs.href), RECOMMEND.map((r) => r.url));
  wlinks[0].click();                                      // the window opens it in her real browser
  assert.deepStrictEqual(opened, [RECOMMEND[0].url]);
  assert.ok(!pane.textContent.includes("Try next app") && !pane.textContent.includes("Trying"));

  // D231: with tries frozen (st.tries false) a new build uses this computer's model whatever is picked
  const unfinished = running(ID, "a recipe box");
  assert.strictEqual(L.buildModelChanged(unfinished, { where: "cloud", provider: "anthropic", company: "Anthropic", tries: false }, "This build"), "");
  assert.ok(L.newBuildWhere(unfinished, { where: "cloud", company: "Anthropic", tries: false }).startsWith("To use this computer's model"));
  assert.ok(L.buildModelChanged(unfinished, { where: "cloud", provider: "anthropic", company: "Anthropic" }, "This build").includes("A new build uses Anthropic."));
  // ---- D231 (third round): Check again's words on the default path (tries off) -------------------------------------------
  const ended = { id: OTHER, goal: "a recipe box", created_at: "2026-11-16T02:02:02", yes: { given: true }, consent: { id: "c2" },
    planned_with: { where: "local" }, uses: { where: "local" },
    jobs: [{ id: OTHER + "-0", name: "Recipes", status: "nothing_found", plan: { recommend: RECOMMEND }, run: { state: "nothing_found" } },
           { id: OTHER + "-1", name: "Meals", status: "nothing_found", plan: {}, run: { state: "nothing_found" } }] };
  const ev = L.buildView(ended);
  assert.strictEqual(L.againLine(ev, false), "2 jobs found no app on your bot or in the store. The card shows what Toolsmith found worth a look.");
  assert.strictEqual(L.againLine(Object.assign({}, ev, { unfinished: 1 }), false),
    "1 job found no app on your bot or in the store. The card shows what Toolsmith found worth a look.");
  assert.ok(L.againLine(ev, true).startsWith("2 jobs did not get a working app. Toolsmith can try them again."));
  assert.strictEqual(L.againButton(ev, false), false);                       // nothing to try or read: no button
  assert.strictEqual(L.againButton(Object.assign({}, ev, { missing: "2 articles were not read." }), false), true);
  assert.strictEqual(L.againButton(ev, true), true);
  for (const triesOn of [false, true]) {
    st = { where: "local", builds: [ended], tries: triesOn };
    builds = { [OTHER]: ended };
    sec = el("div");
    await draw(sec, "", false);
    const again = sec.find("data-check-again", OTHER);
    assert.ok(again, "the dashboard says what happened");
    assert.strictEqual(again.textContent.includes("did not get a working app"), triesOn);
    assert.strictEqual(again.textContent.includes("worth a look"), !triesOn);
    assert.strictEqual(again.all((n) => n.tag === "button").length, triesOn ? 1 : 0);
    pane = wbox.buildEl({ id: OTHER, jobs: ended.jobs }, ended, [], st);
    assert.strictEqual(pane.textContent.includes("did not get a working app"), triesOn);
    assert.strictEqual(pane.textContent.includes("found no app on your bot or in the store"), !triesOn);
    assert.strictEqual(pane.all((n) => n.tag === "button" && n.textContent.includes("Check again")).length, triesOn ? 1 : 0);
  }
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
