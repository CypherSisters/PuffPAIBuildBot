// Fix round (D231 freeze): true words under the default. Apps > Add (pages/apps.js) says the GitHub block's fetch line
// while her project is added, and the old "Toolsmith is reading ... and planning" only when tries are on. The Agents
// page's Majordomo row reads right. No browser, no Core. Prints "ok".
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const web = path.join(__dirname, "..", "..", "packages", "desktop", "web");
const L = require(path.join(web, "logic.js"));
const GH = require(path.join(web, "github.js"));

class Node {
  constructor(tag) { this.tag = tag; this.kids = []; this.attrs = {}; this.on = {}; this.text = ""; this.className = ""; this.value = ""; this.checked = false;
    this.disabled = false; this.classList = { add: () => {} }; }
  get textContent() { return this.text + this.kids.map((k) => k.textContent).join(" "); }
  set textContent(v) { this.text = String(v); this.kids = []; }
  append(...k) { k.forEach((c) => c && this.appendChild(typeof c === "string" ? el("#text", { text: c }) : c)); }
  appendChild(c) { this.kids.push(c); return c; }
  addEventListener(ev, fn) { this.on[ev] = fn; }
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
const tile = () => { const body = el("div"); return { node: el("section", {}, [body]), body }; };
const URL = "https://github.com/example/hello-tool";
const REPLY = { repo_add: true, ok: true, line: "hello-tool: its own card asks your Yes.", consent_id: "c_pkg", id: "hello-tool" };

async function shownWhileAdding(tries) {
  const defs = {};
  let sec = null, now = null;
  const P = { el, clear, L, tile, said: (r, f) => f || "no", icon: () => el("span"), page: (id, d) => { defs[id] = d; }, go: () => {},
    consentInline: () => {}, repoAdded: () => {},
    api: async (m, u) => {
      if (m === "GET" && u === "/v1/toolsmith") return { status: 200, data: { tries: tries } };
      if (u === "/v1/toolsmith/plan") now = sec.all((n) => n.className === "now").map((n) => n.text).join(" ");
      return { status: 202, data: REPLY };
    } };
  const box = { window: { Puff: P, PuffGitHub: { FETCHING_LINE: GH.FETCHING_LINE, block: () => el("div") } }, console, Array, Promise, JSON, String, Object };
  vm.createContext(box);
  vm.runInContext(fs.readFileSync(path.join(web, "pages", "apps.js"), "utf8"), box, { filename: "apps.js" });
  sec = el("div");
  await defs.apps.draw(sec, "add");
  sec.all((n) => n.tag === "textarea")[0].value = URL;
  await sec.all((n) => n.tag === "form")[0].on.submit({ preventDefault() {} });
  return now;
}

(async () => {
  const off = await shownWhileAdding(false);
  assert.strictEqual(off, "Fetching that project and checking it. Your bot asks before it adds anything.");
  assert.strictEqual(off, GH.FETCHING_LINE);                       // the GitHub block's own line
  const on = await shownWhileAdding(true);
  assert.ok(on.startsWith("Toolsmith is reading " + URL + " and planning."), on);

  const maj = L.AGENTS.find((a) => a.id === "majordomo");
  assert.strictEqual(maj.does, "Keeps your \"Your turn\" list and runs your routines: things your bot does on its own, on a schedule.");
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
