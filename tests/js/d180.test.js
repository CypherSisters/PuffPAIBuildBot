// D180, the first hour (packages/desktop/web/logic.js and setup.js), with node. Prints "ok".
const assert = require("assert");
const path = require("path");
const WEB = path.join(__dirname, "..", "..", "packages", "desktop", "web");
const L = require(path.join(WEB, "logic.js"));

// -- the plan card's layout: every card line is shown in full above the buttons or in Details, word for word --------
for (const goal of ["A bot that knows everything about space", "Help me plan meals for my family"]) {
  const plan = {
    title: "Build this plan?", sentence: "Toolsmith finds and installs apps for 3 jobs for \"" + goal + "\".",
    lines: ["Mission status: try mission-board first (Tries as a program on this computer, as you).",
            "Mission status: FitFam is in the PuffPAI store: it can log a workout. Tick to add it.",
            "Star map: Nothing found yet. Paste a GitHub address for this job.",
            "Space news: Nothing found yet. Paste a GitHub address for this job.",
            "After your Yes, Toolsmith may read any public web page while it builds. A try runs as a program on your computer, as you.",
            "Knowledge from Wikipedia (en.wikipedia.org): up to 8 articles per topic. License: CC BY-SA 4.0."],
    offers: [{ job: 0, job_name: "Mission status", package: "fitfam", name: "FitFam", store: true,
               line: "Mission status: FitFam is in the PuffPAI store: it can log a workout. Tick to add it." }],
    jobs_keep: [{ job: 0, line: "Mission status: build this job" }, { job: 1, line: "Star map: build this job" },
                { job: 2, line: "Space news: build this job" }],
    site_offers: [{ value: "site:wikipedia", line: "Wikipedia: https://en.wikipedia.org", host: "en.wikipedia.org" }],
  };
  const raw = { id: "9e7bc3aa11", lines: [plan.sentence].concat(plan.lines, ["Places on the internet: auth.docker.io"]),
                title: plan.title, card: { covers: { build: "b1", plan_sha: "x", card: plan } } };
  const c = L.consentCard(raw);
  assert.ok(c.plan && c.source === raw);
  const lay = L.planLayout(c.source, c, "Nova");
  assert.strictEqual(lay.headline, "A plan for Nova: 3 jobs, 1 source");
  assert.deepStrictEqual(lay.jobs.map((j) => j.name), ["Mission status", "Star map", "Space news"]);
  assert.strictEqual(lay.jobs[0].status, "try mission-board first.");          // its first clause; the rest is in Details
  assert.strictEqual(lay.jobs[1].status, "Nothing found yet.");
  assert.strictEqual(lay.jobs[0].offers.length, 1);                             // the store tick sits under its job
  assert.ok(lay.jobs.every((j) => j.tick && j.tick.value.indexOf("job:") === 0));
  assert.deepStrictEqual(lay.groups.map((g) => g.group), ["sites"]);
  assert.strictEqual(lay.groups[0].rows[0].text, "Wikipedia");                  // no host on the main line
  assert.deepStrictEqual(lay.must, [plan.lines[4]]);
  for (const line of c.lines) assert.ok(lay.must.indexOf(line) >= 0 || lay.details.indexOf(line) >= 0, line);
  assert.ok(lay.details.indexOf("Wikipedia: https://en.wikipedia.org") >= 0);    // a row shown shorter is whole here
  assert.ok(lay.details.indexOf("Card " + L.cardShort(c.id)) >= 0 && lay.details.indexOf("Build this plan?") >= 0);
  // every tick box is on a row: the answer reads the same boxes
  const shown = lay.jobs.flatMap((j) => [j.tick].concat(j.offers)).concat(lay.groups.flatMap((g) => g.rows.map((r) => r.tick)));
  assert.strictEqual(shown.length, c.ticks.items.length);
}

// -- Home: her bot first ----------------------------------------------------------------------------------------------
const done = { wizard_complete: true, goal: "a bot that knows everything about space", bot: { name: "Nova" } };
assert.strictEqual(L.botAbout(done, 0), "A bot that knows everything about space.");
assert.strictEqual(L.botAbout({ wizard_complete: true }, 0), "Ask me anything in chat.");      // never "everything you added"
assert.ok(/menu/.test(L.botAbout({ wizard_complete: true }, 2)));
assert.deepStrictEqual(L.botNow({ settings: done, plans: 1 }).action, { text: "See the plan", href: "#yourturn" });
assert.strictEqual(L.botNow({ settings: done, live: 5 }).line, "Building 5 jobs now.");
assert.strictEqual(L.botNow({ settings: done, finding: { state: "looking", line: "Looking." } }).state, "looking");
assert.strictEqual(L.botNow({ settings: done, finding: { state: "failed", line: "No." } }).action.kind, "find");
assert.strictEqual(L.botNow({ settings: done }).state, "ready");
assert.strictEqual(L.botNow({ settings: {} }).state, "setup");
assert.strictEqual(L.botNow({ settings: done, plans: 1, live: 2 }).state, "plan");            // her Yes comes first

// -- setup: the name's ideas are chips; the name already in the box is not one ------------------------------------------
assert.deepStrictEqual(L.setupChips({ type: "text", default: "Puff", options: [{ value: "Puff", label: "Puff" },
  { value: "Clover", label: "Clover" }, { value: "Maple", label: "Maple" }, { value: "Wren", label: "Wren" }] }), ["Clover", "Maple", "Wren"]);
assert.deepStrictEqual(L.setupChips({ type: "text", suggestions: ["A bot that knows everything about space"] }),
                       ["A bot that knows everything about space"]);
assert.deepStrictEqual(L.setupChips({ type: "text", hidden: true, options: [{ value: "x" }] }), []);

// -- setup.js: what the last step said shows on the next screen only ---------------------------------------------------
function Node(tag) {
  this.tag = tag; this.children = []; this.parentNode = null; this.cls = ""; this.textContent = ""; this.attrs = {};
}
Node.prototype.appendChild = function (n) { if (n) { n.parentNode = this; this.children.push(n); } return n; };
Node.prototype.remove = function () { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((x) => x !== this); this.parentNode = null; };
Node.prototype.all = function () { return this.children.flatMap((c) => [c].concat(c.all())); };
Node.prototype.querySelectorAll = function (sel) {
  const tests = sel.split(",").map((s) => s.trim().replace(/^\./, "").split("."));
  return this.all().filter((n) => tests.some((t) => t.every((k) => (" " + n.cls + " ").indexOf(" " + k + " ") >= 0)));
};
Object.defineProperty(Node.prototype, "childElementCount", { get() { return this.children.length; } });
Node.prototype.addEventListener = function (t, fn) { this.on = this.on || {}; this.on[t] = fn; };
const el = (tag, a, kids) => {
  const n = new Node(tag);
  a = a || {};
  n.cls = a.class || ""; n.textContent = a.text || "";
  (kids || []).forEach((k) => (typeof k === "string" ? n.appendChild(Object.assign(new Node("#text"), { textContent: k })) : n.appendChild(k)));
  return n;
};
const screens = {
  name: [{ status: "done", step: "name", next: "brain", lines: ["Your bot is called Nova."] }],
  brain: [{ status: "ask", step: "brain", title: "Its brain", lines: [], field: { id: "model", type: "text", label: "Which brain?" } },
          { status: "done", step: "brain", next: "vault", lines: ["Your bot's brain: Qwen3.5 9B, already on this computer."] }],
  vault: [{ status: "ask", step: "vault", title: "Your vault", lines: [], field: { id: "pin", type: "secret", hidden: true, label: "Pick a PIN" } },
          { status: "ask", step: "vault", title: "Your vault", lines: [], field: { id: "pin_again", type: "secret", hidden: true, label: "Again" } },
          { status: "ask", step: "vault", title: "Your vault", lines: [], field: { id: "recovery_confirm", type: "secret", hidden: true, label: "Code" } }],
};
const wiz = new Node("div");
global.setTimeout = (fn) => 0;
global.clearTimeout = () => {};
global.window = {};
require(path.join(WEB, "setup.js"));
const said = () => wiz.querySelectorAll(".line.said").map((n) => n.textContent);
(async () => {
  const api = async (method, url) => {
    if (method === "GET") return { status: 200, data: { steps: [{ id: "name", title: "Its name", state: "todo" }], current: "name" } };
    const step = url.split("/").pop();
    return { status: 200, data: screens[step].shift() };
  };
  const ui = window.PuffSetup.mount({ steps: null, wiz, api, el, clear: (n) => { n.children = []; return n; }, L, said: () => "",
                                       themePicker: () => new Node("div"), applyTheme: () => {}, themes: () => [], visible: () => true });
  const tick = () => new Promise((ok) => setImmediate(ok));
  const submit = async () => { wiz.querySelectorAll("q")[0].on.submit({ preventDefault() {} }); for (let i = 0; i < 5; i++) await tick(); };
  await ui.load("name");
  for (let i = 0; i < 5; i++) await tick();
  assert.deepStrictEqual(said(), ["Your bot is called Nova."]);                    // the brain screen: the next screen
  await submit();                                                                  // the brain's answer
  assert.deepStrictEqual(said(), ["Your bot's brain: Qwen3.5 9B, already on this computer."]);   // the first vault screen
  await submit();
  assert.deepStrictEqual(said(), []);                                              // the second: gone
  await submit();
  assert.deepStrictEqual(said(), []);                                              // the third: gone
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
