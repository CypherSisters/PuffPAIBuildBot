// D181, the plan card's "Also popular" group (packages/desktop/web/logic.js), with node. Prints "ok".
const assert = require("assert");
const path = require("path");
const L = require(path.join(__dirname, "..", "..", "packages", "desktop", "web", "logic.js"));

const pop = "Also popular for astronomy: stellarium (10,161 stars): Free open source planetarium. Not ticked: tick it and Toolsmith tries it too.";
const plan = {
  title: "Build this plan?", sentence: "Toolsmith finds and installs apps for 2 jobs for \"A bot about the night sky\".",
  lines: ["Sky map: try sky-atlas first (Tries as a program on this computer, as you).",
          "Sky pictures: Nothing ready-made about astronomy found yet; Toolsmith will build this one.", pop],
  jobs_keep: [{ job: 0, line: "Sky map: build this job" }, { job: 1, line: "Sky pictures: build this job" }],
  popular_offers: [{ value: "popular:2", line: pop, job: 2, ticked: false, title: "Also popular for astronomy" }],
};
const raw = { id: "9e7bc3aa12", lines: [plan.sentence].concat(plan.lines), title: plan.title,
              card: { covers: { build: "b1", plan_sha: "x", card: plan } } };
const c = L.consentCard(raw);
const lay = L.planLayout(c.source, c, "Nova");
assert.deepStrictEqual(lay.jobs.map((j) => j.name), ["Sky map", "Sky pictures"]);        // not a job row
const g = lay.groups.find((x) => x.group === "popular");
assert.ok(g, "the popular group is drawn");
assert.strictEqual(g.title, "Also popular for astronomy");
assert.strictEqual(g.rows.length, 1);
assert.strictEqual(g.rows[0].tick.ticked, false);                                          // unticked by default
assert.strictEqual(g.rows[0].text, pop);
// her Yes with nothing ticked sends no popular project; a tick sends it, like any other offer
const ticks = c.ticks;
const untouched = ticks.body(ticks.items.filter((it) => it.ticked).map((it) => it.value));
assert.ok(untouched.use.indexOf("popular:2") < 0);
const ticked = ticks.body(ticks.items.filter((it) => it.ticked).map((it) => it.value).concat(["popular:2"]));
assert.ok(ticked.use.indexOf("popular:2") >= 0);
for (const line of c.lines) assert.ok(lay.must.indexOf(line) >= 0 || lay.details.indexOf(line) >= 0, line);
console.log("ok");
