// D223: a call to a program on this computer (a package's needs.local_services) reads as local in the outside log,
// with its port; every other host reads as before. Prints "ok".
const assert = require("assert");
const path = require("path");
const L = require(path.join(__dirname, "..", "..", "packages", "desktop", "web", "logic.js"));

const who = { "comfy-link": "Comfy Link" };
const done = L.ledgerLine({ subject: "pkg:comfy-link", host: "127.0.0.1", port: 8188, outcome: "done", code: "granted" }, who);
assert.strictEqual(done.text, "Comfy Link reached a program on this computer (port 8188): you said Yes to it.");
assert.strictEqual(done.allowed, true);
const refused = L.ledgerLine({ subject: "pkg:comfy-link", host: "127.0.0.1", port: 9100, outcome: "refused", code: "not_on_list" }, who);
assert.strictEqual(refused.text, "Comfy Link was refused a program on this computer (port 9100): that host is not on its list.");
const caught = L.ledgerLine({ subject: "pkg:comfy-link", host: "127.0.0.1", port: 9100, outcome: "refused", code: "around_the_bridge" }, who);
assert.ok(caught.text.indexOf("a program on this computer (port 9100)") > 0 && caught.allowed === false);
const noPort = L.ledgerLine({ subject: "pkg:comfy-link", host: "127.0.0.1", outcome: "refused", code: "inside_address" }, who);
assert.ok(noPort.text.indexOf("(port unknown)") > 0);
// any other host: as before
assert.strictEqual(L.ledgerLine({ subject: "pkg:comfy-link", host: "api.example.org", outcome: "done", code: "granted" }, who).host,
                   "api.example.org");
assert.strictEqual(L.ledgerLine({ subject: "pkg:comfy-link", host: "", outcome: "failed", code: "no_answer" }, who).host,
                   "a host it did not name");
console.log("ok");
