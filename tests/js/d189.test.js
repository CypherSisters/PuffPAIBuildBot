// D189: four separate Yes cards for a build (packages/desktop/web/logic.js), with node. Prints "ok".
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const WEB = path.join(__dirname, "..", "..", "packages", "desktop", "web");
const L = require(path.join(WEB, "logic.js"));

// A tiny element maker with the pages' own signature: el(tag, attrs, kids). Enough to read what was drawn.
function el(tag, attrs, kids) {
  const n = { tag: tag, attrs: attrs || {}, kids: (kids || []).filter(Boolean) };
  n.text = (attrs && attrs.text) || "";
  return n;
}
function texts(n) { return [n.text].concat((n.kids || []).flatMap(texts)).filter(Boolean); }
function find(n, cls) {
  return ((n.attrs && n.attrs.class) || "").split(" ").indexOf(cls) >= 0 ? [n] : (n.kids || []).flatMap((k) => find(k, cls));
}

// -- the plan card: the one render both pages call --------------------------------------------------------------------
for (const goal of ["A meal planner for the family", "A garden helper", "A home inventory"]) {
  const plan = {
    title: "Build this plan?", sentence: "Toolsmith looks for apps for 2 jobs for \"" + goal + "\".",
    lines: ["Recipes: try recipe-box first (Tries as a program on this computer, as you).",
            "Shopping: Nothing found yet.",
            "Trying found apps and writing apps each have their own card.",
            "If you say Yes, Toolsmith searches the places named here and adds what you leave ticked; it downloads and runs no found app.",
            "If you say No, nothing on this plan happens, and its other cards close."],
    jobs_keep: [{ job: 0, line: "Recipes: build this job" }, { job: 1, line: "Shopping: build this job" }],
    parts: ["tries", "make"],
  };
  const raw = { id: "c-plan-1", lines: [plan.sentence].concat(plan.lines), title: plan.title,
                card: { covers: { build: "b1", plan_sha: "x", card: plan } } };
  const c = L.consentCard(raw);
  assert.ok(c.plan && !c.part);
  assert.deepStrictEqual(L.planParts(raw), ["tries", "make"]);
  const boxes = c.ticks.items.map((it) => ({ it, box: el("input", { type: "checkbox" }) }));
  const nodes = L.planCardNodes(el, c, (it) => (boxes.find((b) => b.it === it) || {}).box || null, "Nova", "Nothing leaves your computer without your consent.");
  const all = nodes.flatMap(texts);
  assert.strictEqual(nodes[0].text, "A plan for Nova: 2 jobs");
  const must = nodes.flatMap((n) => find(n, "w-pmust")).flatMap(texts);
  for (const line of plan.lines.slice(2)) assert.ok(must.indexOf(line) >= 0, line);   // the other cards, Yes and No: above the buttons
  assert.ok(must.indexOf("Nothing leaves your computer without your consent.") >= 0);
  for (const line of c.lines) assert.ok(all.indexOf(line) >= 0 || all.some((t) => t === line), line);
  assert.strictEqual(nodes.flatMap((n) => find(n, "w-prow")).length, 2);            // one row per job, its box the answer's
  assert.ok(nodes.flatMap((n) => find(n, "w-prow")).every((r) => r.kids[0].tag === "input"));
}

// A one-job plan has no job ticks: its headline gives no count, and never "your library" (a books-only card's title).
const one = { id: "c-one", title: "Build this plan?", lines: ["Toolsmith looks for apps for 1 job for \"a garden helper\"."],
              card: { covers: { build: "b2", plan_sha: "y", card: { title: "Build this plan?", lines: [] } } } };
assert.strictEqual(L.planLayout(one, L.consentCard(one), "Nova").headline, "A plan for Nova");
const books = { id: "c-books", title: "Get these for your library?", lines: ["Toolsmith reads public knowledge."],
                card: { covers: { build: "b3", plan_sha: "z", card: { title: "Get these for your library?", lines: [] } } } };
assert.strictEqual(L.planLayout(books, L.consentCard(books), "Nova").headline, "A plan for Nova: your library");

// Both pages draw a plan card with that one render (the dashboard drew an old list before).
for (const file of ["window.js", "desktop.js"]) {
  assert.ok(/L\.planCardNodes\(el, c, boxOf,/.test(fs.readFileSync(path.join(WEB, file), "utf8")), file);
}

// -- the other cards ------------------------------------------------------------------------------------------------------
const tries = { id: "c-tries", title: "May I try these on your computer?", status: "pending",
                lines: ["Toolsmith tries each app on this computer, as a program running as you, to see if it works.", "Recipes: recipe-box (https://github.com/example/recipe-box).",
                        "If you say Yes, Toolsmith may download these and run each one in a folder of its own to try it; keeping one still asks you on its own card.",
                        "If you say No, nothing found is downloaded or run, and the build goes on with library material and store apps only."],
                card: { covers: { part: "tries", of_build: "b1", of_plan: "x", plan_card: "c-plan-1", card: { title: "May I try these on your computer?" } } } };
const t = L.consentCard(tries);
assert.deepStrictEqual(t.part, { build: "b1", part: "tries", planCard: "c-plan-1" });
assert.strictEqual(t.plan, null);                      // its Yes never starts the build by itself
assert.deepStrictEqual(t.buttons.map((b) => b.label), ["Yes", "No"]);    // no default: two plain buttons, neither picked
assert.strictEqual(L.partOf({ card: { covers: { part: "other", of_build: "b1" } } }), null);
assert.strictEqual(L.partOf({ card: { covers: { part: "make" } } }), null);
assert.deepStrictEqual(L.planParts({ card: { covers: { build: "b1", plan_sha: "x", card: { parts: ["tries", "evil"] } } } }), ["tries"]);

// -- Builder: the other cards after the plan's, in order; the start once every card has her answer -----------------------
const view = L.buildView({ id: "b1", consent: { id: "c-plan-1" }, card: { lines: [] }, jobs: [],
  other_cards: [{ part: "tries", title: "T", consent_id: "c-tries", status: "pending" },
                { part: "make", title: "M", consent_id: "c-make", status: "declined" },
                { part: "bogus", consent_id: "c-x", status: "pending" }],
  parts_waiting: ["tries"] });
assert.deepStrictEqual(view.others.map((o) => [o.part, o.waiting]), [["tries", true], ["make", false]]);
assert.strictEqual(view.startReady, false);
assert.strictEqual(L.buildView({ id: "b1", start_ready: true }).startReady, true);
const wait = L.storeProgress({ parts_waiting: ["tries"] });
assert.deepStrictEqual(wait.lines, [L.PARTS_WAIT_LINE]);
assert.strictEqual(wait.done, false);
assert.strictEqual(L.storeProgress({ yes: {}, parts_waiting: ["tries"] }).done, true);

// Builder (shared by the window and the dashboard) draws the waiting ones, and the start when ready.
const building = fs.readFileSync(path.join(WEB, "pages", "building.js"), "utf8");
assert.ok(/v\.others\.filter\(\(o\) => o\.waiting\)/.test(building) && /v\.startReady/.test(building));

console.log("ok");
