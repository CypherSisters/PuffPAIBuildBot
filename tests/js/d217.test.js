// D217: the Apps page says what Remove does to an app's Docker storage, and after Remove shows the Core's own words.
// Run by tests/test_t11_d217_name.py.
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const file = path.join(__dirname, "..", "..", "packages", "desktop", "web", "pages", "apps.js");
const src = fs.readFileSync(file, "utf8");
const defs = {};
const P = { L: {}, el: () => ({}), clear: (x) => x, page: (id, d) => { defs[id] = d; } };
vm.runInNewContext(src, { window: { Puff: P } }, { filename: "apps.js" });
const page = defs.apps;
assert.ok(page && typeof page.removedWords === "function");

// the Core's said, whenever it gives one, is what she reads after Remove
const said = "Notes is removed. Its data is deleted, its Docker storage too.";
assert.strictEqual(page.removedWords({ said }, "delete"), said);
assert.strictEqual(page.removedWords({ said: "  " + said + " " }, "keep"), said);
const taken = "Notes is removed. Something else on this computer already uses the Docker name puffpai-notes, and it is " +
  "not this app, so its Docker parts were left alone.";
assert.strictEqual(page.removedWords({ said: taken, data_kept: false }, "delete"), taken);   // never "Its data is deleted."
// no said (an app with no Docker storage): the plain line, as before
assert.strictEqual(page.removedWords({ removed: true }, "keep"), "Its data is kept.");
assert.strictEqual(page.removedWords({ removed: true }, "delete"), "Its data is deleted.");
assert.strictEqual(page.removedWords(null, "delete"), "Its data is deleted.");
assert.strictEqual(page.removedWords({ said: 7 }, "keep"), "Its data is kept.");          // not words: never shown

// the Remove card carries the Docker sentence; the notice reads removedWords, never the fixed text alone
assert.strictEqual(page.dockerStorage, "For an app that runs in Docker, its data includes its Docker storage: kept, " +
  "the same app added again uses it; deleted, it is gone.");
assert.ok(/el\("p", \{ class: "small", text: DOCKER_STORAGE \}\)/.test(src));
assert.ok(/text: removedWords\(r\.data, keep\)/.test(src));
assert.ok(!/text: keep === "keep" \? "Its data is kept\." : "Its data is deleted\." \}/.test(src));
assert.ok(!src.includes(String.fromCharCode(0x2014)));                                                            // no em dash
console.log("d217 apps page: ok");
