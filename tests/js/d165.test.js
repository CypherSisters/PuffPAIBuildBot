/* D165: the plan card's ticks in groups, each job removable before her one Yes. */
const assert = require("assert");
const test = require("node:test");
const L = require("../../packages/desktop/web/logic.js");

test("each job is ticked to start, and an unticked one goes as off:<n>", () => {
  const card = { id: "c_1", card: { covers: { build: "b1", card: {
    jobs_keep: [{ job: 0, line: "Recipes: build this job" }, { job: 1, line: "Invoices: build this job" }],
    knowledge_offers: [{ value: "knowledge:kiwix:a", line: "A book", ticked: true }] } } } };
  const t = L.cardTicks(card);
  assert.deepStrictEqual(t.items.map((i) => [i.value, i.ticked === true, i.group]),
    [["job:0", true, "apps"], ["job:1", true, "apps"], ["knowledge:kiwix:a", true, "books"]]);
  assert.deepStrictEqual(t.body(["job:1", "knowledge:kiwix:a"]).use, ["knowledge:kiwix:a", "off:0"]);
  assert.deepStrictEqual(t.body(["job:0", "job:1"]).use, []);
  assert.ok(t.note.indexOf("vault open") >= 0 && L.TICK_GROUPS.apps && L.TICK_GROUPS.books);
});

test("a card with no jobs list is as it was", () => {
  const t = L.cardTicks({ id: "c_2", card: { covers: { build: "b1", card: { offers: [{ job: 0, line: "use it", package: "p" }] } } } });
  assert.deepStrictEqual(t.items.map((i) => i.value), [0]);
  assert.deepStrictEqual(t.body([0]).use, [0]);
});

test("D167: sites and skills are ticked to start, and an unticked one goes as its own off", () => {
  const t = L.cardTicks({ id: "c_3", card: { covers: { build: "b1", card: {
    site_offers: [{ value: "site:wikipedia", line: "Wikipedia: https://en.wikipedia.org", host: "en.wikipedia.org" }],
    skill_offers: [{ value: "skill:0", line: "pdf: https://github.com/a/s/tree/HEAD/pdf", url: "u", job: 0, name: "pdf" }] } } } });
  assert.deepStrictEqual(t.items.map((i) => [i.value, i.ticked === true, i.group]), [["site:wikipedia", true, "sites"], ["skill:0", true, "skills"]]);
  assert.deepStrictEqual(t.body([]).use, ["siteoff:wikipedia", "skilloff:0"]);
  assert.deepStrictEqual(t.body(["site:wikipedia", "skill:0"]).use, []);
  assert.ok(L.TICK_GROUPS.sites && L.TICK_GROUPS.skills);
});

test("D173: what Toolsmith may also use: on ones go as tooloff, off ones she ticks go as toolon", () => {
  const t = L.cardTicks({ id: "c_4", card: { covers: { build: "b1", card: {
    tool_offers: [{ value: "tool:newsfeed", line: "Tool you added: Newsfeed", group: "tools", ticked: true },
                  { value: "toolon:calendar", line: "Holds your own things: Calendar (off unless you tick it)", group: "private", ticked: false }] } } } });
  assert.deepStrictEqual(t.items.map((i) => [i.value, i.ticked === true, i.group]),
    [["tool:newsfeed", true, "toolsmith"], ["toolon:calendar", false, "toolsmith"]]);
  assert.deepStrictEqual(t.body(["tool:newsfeed"]).use, []);
  assert.deepStrictEqual(t.body(["toolon:calendar"]).use, ["toolon:calendar", "tooloff:newsfeed"]);
  assert.ok(L.TICK_GROUPS.toolsmith === "Toolsmith may also use" && t.note.indexOf("asks you first") >= 0);
});
