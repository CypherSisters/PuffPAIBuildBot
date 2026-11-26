// D245, the owner's decision of 11-24 ("Yes, plan locally"): Apps > Add (pages/apps.js, shared by the window and the
// dashboard) and the window's own Ask (window.js askPlan). A locked vault never stops a plan: the plan comes at once, made
// on this computer, and under it one offer: unlock (the PIN box, the PIN sent only to POST /v1/vault/unlock), then the same
// ask again with no retyping. No browser, no Core. Prints "ok".
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const web = path.join(__dirname, "..", "..", "packages", "desktop", "web");
const L = require(path.join(web, "logic.js"));

class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.on = {}; this.text = ""; this.className = ""; this.value = "";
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
const tick = () => new Promise((ok) => setTimeout(ok, 0));

const PIN = "40718293";
const LOCKED = "Your vault is locked, so your cloud model was not used for this plan. The model on this computer chose the search words and topics. Unlock your vault and ask again to use your cloud model.";
const viewOf = (locked) => ({ id: "b1", goal: "a recipe box", jobs: [], card: { lines: locked ? [LOCKED] : [] },
  words_by: locked ? { by: "local", why: "locked", company: "Anthropic", line: LOCKED } : { by: "cloud", company: "Anthropic" },
  consent: { id: "c1", said: "" } });

function world() {
  const calls = [];
  const st = { locked: true };
  const defs = {};
  const P = { el, clear, L, tile, said: (r, f) => (r && r.data && r.data.error) || f || "no", icon: () => el("span"),
    page: (id, d) => { defs[id] = d; }, go: () => {}, consentInline: () => {}, repoAdded: () => {},
    pin: (label) => el("input", { type: "password", placeholder: label }),
    api: async (m, u, b) => {
      calls.push([m, u, JSON.parse(JSON.stringify(b || null))]);
      if (u === "/v1/vault/unlock") { if (b.secret !== PIN) return { status: 400, data: { error: "That PIN did not open it." } }; st.locked = false; return { status: 200, data: {} }; }
      if (u === "/v1/toolsmith/plan") return { status: 201, data: viewOf(st.locked) };
      return { status: 200, data: {} };
    } };
  const box = { window: { Puff: P }, console, Array, Promise, JSON, String, Object, setTimeout };
  vm.createContext(box);
  vm.runInContext(fs.readFileSync(path.join(web, "pages", "apps.js"), "utf8"), box, { filename: "apps.js" });
  return { P, defs, calls, st };
}

async function submitAdd(w, words) {
  const sec = el("div");
  await w.defs.apps.draw(sec, "add");
  sec.all((n) => n.tag === "textarea")[0].value = words;
  await sec.all((n) => n.tag === "form")[0].on.submit({ preventDefault() {} });
  await tick();
  return sec;
}
const plans = (w) => w.calls.filter((c) => c[1] === "/v1/toolsmith/plan");

(async () => {
  // locked: planned at once on this computer; the card is there, with one offer under it (never a gate, no PIN box yet)
  let w = world();
  let sec = await submitAdd(w, "a recipe box for my family");
  assert.ok(sec.textContent.includes("The plan: a recipe box"));
  const unlock = sec.find("data-vault-ask", "unlock");
  assert.ok(unlock && unlock.textContent.includes("Unlock and plan again with Anthropic"));
  assert.ok(!sec.find("data-vault-ask", "local"), "no this-computer button: it already planned here");
  assert.ok(!sec.all((n) => n.tag === "input" && n.attrs.type === "password").length, "no PIN box until she picks unlock");
  assert.strictEqual(plans(w).length, 1);

  // unlock: a wrong PIN says so and plans nothing more; the right one plans the same ask again, with no retyping
  unlock.on.click();
  let pin = sec.all((n) => n.tag === "input" && n.attrs.type === "password")[0];
  pin.value = "1111";
  await sec.find("data-vault-ask", "open").on.click();
  assert.ok(sec.find("data-vault-ask", "says").textContent.includes("That PIN did not open it.") && pin.value === "");
  assert.strictEqual(plans(w).length, 1);
  pin.value = PIN;
  await sec.find("data-vault-ask", "open").on.click();
  await tick();
  assert.strictEqual(pin.value, "", "the box is cleared the moment it is read");
  assert.strictEqual(plans(w).length, 2);
  assert.deepStrictEqual(plans(w)[1][2], plans(w)[0][2], "the same ask, not retyped, and no PIN in it");
  assert.ok(sec.textContent.includes("The plan: a recipe box") && !sec.find("data-vault-ask", "unlock"), "no offer once open");
  w.calls.forEach(([, u, b]) => { if (u !== "/v1/vault/unlock") assert.ok(!JSON.stringify(b).includes(PIN), u); });
  assert.ok(!sec.textContent.includes(PIN));

  // vault open from the start: no offer at all
  w = world();
  w.st.locked = false;
  sec = await submitAdd(w, "a recipe box for my family");
  assert.ok(!sec.find("data-vault-ask", "unlock"));

  // the window: askPlan plans at once and offers the same unlock under its plan
  w = world();
  const src = fs.readFileSync(path.join(web, "window.js"), "utf8").replace(/\r\n/g, "\n");
  const from = src.indexOf("  async function askPlan(view, plan, words) {");
  const to = src.indexOf("  async function addFrom(view, source) {");
  assert.ok(from > 0 && to > from);
  const msgs = [];
  const wbox = { el, L, S: { inChat: new Set() }, api: w.P.api, currentView: () => "v", window: { Puff: w.P },
    say: (v, t) => { const m = { words: t, asks: el("div") }; msgs.push(m); return m; }, repoInChat: () => {},
    planInChat: (v) => msgs.push({ words: "planned " + v.goal, asks: el("div") }), said: w.P.said, String };
  vm.createContext(wbox);
  vm.runInContext(src.slice(from, to) + "\nthis.askPlan = askPlan;", wbox);
  await wbox.askPlan("v", { goal: "a recipe box", words: "a recipe box" }, "Toolsmith is finding apps for that and planning.");
  assert.ok(msgs.some((m) => m.words === "planned a recipe box"));
  assert.ok(msgs.some((m) => m.asks.find("data-vault-ask", "unlock")));
  assert.strictEqual(plans(w).length, 1);

  // round 2: the window's Settings key note says what goes before her Yes in the consent sentence's own words (D241)
  assert.ok(!src.includes("Nothing is sent to the company before you say Yes to a plan."));
  assert.ok(src.includes('"data-cloud": "key-note", text: L.cloudKeyNote(p)'));
  const provs = path.join(__dirname, "..", "..", "core", "puffpai_core", "zone3", "toolsmith_host", "providers");
  ["anthropic", "google", "openai"].forEach((id) => {
    const tm = JSON.parse(fs.readFileSync(path.join(provs, id, "puffpai.json"), "utf8")).toolsmith_model;
    const p = { consent: tm.consent, key: { vault_name: "toolsmith." + id } };
    const at = tm.consent.indexOf(". ");
    // D251: the next sentence too: her ask goes before any Yes when she asks Toolsmith to find something
    const first = tm.consent.slice(0, tm.consent.indexOf(". ", at + 2) + 1);
    assert.ok(first.startsWith("While Toolsmith makes a plan, it sends " + tm.company + " your goal and each job's name"));
    assert.ok(first.slice(at + 2).startsWith("When you ask Toolsmith to find something, it sends " + tm.company + " your ask"));
    assert.strictEqual(L.cloudKeyNote(p), "It goes into your vault as toolsmith." + id + ", never into chat. " + first
      + " Anything more is sent only after your Yes to a plan or a card.");
  });
  assert.strictEqual(L.cloudKeyNote({ consent: "Something else.", key: { vault_name: "toolsmith.x" } }),
    "It goes into your vault as toolsmith.x, never into chat. Nothing is sent to it before your Yes to a plan or a card.");
  assert.ok(!fs.readFileSync(path.join(web, "logic.js"), "utf8").includes("Nothing else is sent to it before you say Yes"));
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
