/* D237: a prep bot's plan card offers up to 24 offline libraries, every one unticked; no renderer cuts the list. */
const assert = require("assert");
const test = require("node:test");
const L = require("../../packages/desktop/web/logic.js");

test("24 library offers give 24 unticked tick rows in one group, none cut", () => {
  const offers = Array.from({ length: 24 }, (_, i) => ({
    value: "knowledge:kiwix:lib" + i, line: "Download Library " + i + " (5 MB) from Kiwix. Tick it if you want it.", ticked: false }));
  const raw = { id: "c_237", card: { covers: { build: "b1", card: { knowledge_offers: offers } } } };
  const t = L.cardTicks(raw);
  const books = t.items.filter((i) => String(i.value).indexOf("knowledge:") === 0);
  assert.strictEqual(books.length, 24);
  assert.ok(books.every((i) => i.ticked === false && /Tick it if you want it\.$/.test(i.label)));
  assert.deepStrictEqual(t.body([]).use, []);                                        // nothing unless she ticks it
  assert.deepStrictEqual(t.body(["knowledge:kiwix:lib23"]).use, ["knowledge:kiwix:lib23"]);
  const lay = L.planLayout(raw, { title: "A plan", lines: [], ticks: t, id: "c_237" }, "Prep");
  const rows = lay.groups.reduce((n, g) => n + g.rows.length, 0);
  assert.strictEqual(rows, 24);
});
