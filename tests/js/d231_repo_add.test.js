// D231 fix round: her own GitHub address on Apps > Add (pages/apps.js) and in the window's Ask for something new
// (window.js askPlan) is an add with its own card, not a plan: the Core answers 202 {repo_add}, the page shows its line
// and that card, and sends her whole words. No browser, no Core. Prints "ok".
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const web = path.join(__dirname, "..", "..", "packages", "desktop", "web");
const L = require(path.join(web, "logic.js"));

class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.on = {}; this.text = ""; this.className = ""; this.value = ""; this.checked = false;
    this.disabled = false; this.classList = { add: () => {} }; }
  get textContent() { return this.text + this.kids.map((k) => k.textContent).join(" "); }
  set textContent(v) { this.text = String(v); this.kids = []; }
  append(...k) { k.forEach((c) => c && this.appendChild(typeof c === "string" ? el("#text", { text: c }) : c)); }
  appendChild(c) { this.kids.push(c); return c; }
  addEventListener(ev, fn) { this.on[ev] = fn; }
  all(test, out) { out = out || []; this.kids.forEach((k) => { if (test(k)) out.push(k); k.all(test, out); }); return out; }
  find(attr, value) { return this.all((n) => attr in n.attrs && (value === undefined || n.attrs[attr] === value))[0]; }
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
const tile = () => { const body = el("div"); return { node: el("section", {}, [body]), body }; };

const URL = "https://github.com/example/hello-tool";
const REPLY = { repo_add: true, ok: true, line: "hello-tool: its own card asks your Yes to add it, after BuildBot fetched and checked it.",
                consent_id: "c_pkg", id: "hello-tool" };
const calls = [], inline = [];
const defs = {};
const P = { el, clear, L, tile, said: (r, f) => f || "no", icon: () => el("span"), page: (id, d) => { defs[id] = d; }, go: () => {},
  consentInline: (box, cid) => inline.push(cid),
  // the shell's own repoAdded (desktop.js and window.js give it to every page): its line, then the card in place
  repoAdded: (box, d) => { box.appendChild(el("p", { "data-repo-add": d.ok ? "card" : "refused", text: String(d.line || "") })); if (d.ok && d.consent_id) inline.push(d.consent_id); }, api: async (m, u, b) => { calls.push([m, u, b]); return { status: 202, data: REPLY }; } };
const box = { window: { Puff: P }, console, Array, Promise, JSON, String, Object };
vm.createContext(box);
vm.runInContext(fs.readFileSync(path.join(web, "pages", "apps.js"), "utf8"), box, { filename: "apps.js" });

(async () => {
  const sec = el("div");
  await defs.apps.draw(sec, "add");
  const text = sec.all((n) => n.tag === "textarea")[0];
  const form = sec.all((n) => n.tag === "form")[0];
  assert.ok(!sec.textContent.includes("tries it in a folder"), "Add says only what it does");
  text.value = "add " + URL + " and make it dark";
  await form.on.submit({ preventDefault() {} });
  const sent = calls.find((c) => c[1] === "/v1/toolsmith/plan");
  assert.ok(sent && sent[2].goal === "add " + URL + " and make it dark");   // her words: the Core finds her address in them
  assert.ok(L.addSource(URL).plan.words === URL && L.addSource(URL).plan.jobs[0].pasted[0] === URL);
  assert.ok(sec.find("data-repo-add", "card").textContent.includes(REPLY.line));
  assert.deepStrictEqual(inline, ["c_pkg"]);                       // the package's own card, as any add
  assert.ok(!sec.textContent.includes("The plan:"));

  // the window: askPlan shows the line and the card in the chat
  const src = fs.readFileSync(path.join(web, "window.js"), "utf8").replace(/\r\n/g, "\n");
  const from = src.indexOf("  async function askPlan(view, plan, words) {");
  const to = src.indexOf("  async function addFrom(view, source) {");
  assert.ok(from > 0 && to > from);
  const said = [], cards = [];
  const wbox = { el, L, S: { inChat: new Set() }, api: async () => ({ status: 202, data: REPLY }), currentView: () => "v",
    say: (v, t) => { said.push(t); return { asks: el("div") }; }, cardInto: (box2, cid) => cards.push(cid), planInChat: () => { throw new Error("no plan"); },
    said: () => "no", String };
  vm.createContext(wbox);
  vm.runInContext(src.slice(from, to) + "\nthis.askPlan = askPlan;", wbox);
  await wbox.askPlan("v", L.addSource("add " + URL).plan, "Toolsmith is reading that.");
  assert.ok(said.includes(REPLY.line) && cards[0] === "c_pkg");
  // the window gives the pages its own repoAdded (window.Puff), the same line and card in place
  const rfrom = src.indexOf("  function repoAdded(box, d) {");
  assert.ok(rfrom > 0 && /window\.Puff = \{[\s\S]*?\brepoAdded,/.test(src));
  const rbox = { el, inline: [], String };
  rbox.consentInline = (b2, cid) => rbox.inline.push(cid);
  vm.createContext(rbox);
  vm.runInContext(src.slice(rfrom, src.indexOf("\n  }\n", rfrom) + 4) + "\nthis.repoAdded = repoAdded;", rbox);
  const holder = el("div");
  rbox.repoAdded(holder, REPLY);
  assert.ok(holder.find("data-repo-add", "card").textContent.includes(REPLY.line) && rbox.inline[0] === "c_pkg");
  // the GitHub block on the default path: no "use it for a job", and the fetch line
  const GH = require(path.join(web, "github.js"));
  const held = { tries: false, builds: [{ id: "b1", created_at: "2026-11-16", jobs: [{ id: "b1-0", name: "Garden helper", status: "nothing_found" }] }] };
  assert.deepStrictEqual(GH.heldJobs(held), []);
  assert.strictEqual(GH.heldJobs(Object.assign({}, held, { tries: true })).length, 1);
  assert.strictEqual(GH.FETCHING_LINE, "Fetching that project and checking it. Your bot asks before it adds anything.");
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
