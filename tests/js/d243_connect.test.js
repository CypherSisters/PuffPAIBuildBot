// D243: the "Connect" row's command and folder boxes (packages/desktop/web/connectrow.js), with node. Prints "ok".
// No Core and no port: the replies are the shapes core/puffpai_core/connect/integrate.py returns.
const assert = require("assert");
const path = require("path");
global.window = global;
const C = require(path.join(__dirname, "..", "..", "packages", "desktop", "web", "connectrow.js"));

function node(tag, attrs, kids) {
  const n = { tag, attrs: attrs || {}, kids: [], text: (attrs || {}).text, value: "", listeners: {}, disabled: false, hidden: false, checked: false };
  Object.defineProperty(n, "textContent", { get() { return n.text || ""; }, set(v) { n.text = String(v); n.kids = []; } });
  n.appendChild = (c) => { n.kids.push(c); return c; };
  n.append = (...cs) => { cs.forEach((c) => { if (c) n.kids.push(c); }); };
  n.addEventListener = (ev, fn) => { n.listeners[ev] = fn; };
  (kids || []).forEach((c) => { if (c) n.kids.push(c); });
  return n;
}
const walk = (n, fn) => { if (n && typeof n === "object") { fn(n); n.kids.forEach((c) => walk(c, fn)); } };
const find = (root, value) => { let hit = null; walk(root, (n) => { if (!hit && n.attrs["data-connect"] === value) hit = n; }); return hit; };
const flush = async () => { for (let i = 0; i < 8; i++) await new Promise((ok) => setImmediate(ok)); };

(async () => {
  // the bodies: a command only for "command", a folder only for "files", nothing of either for "port"
  assert.deepStrictEqual(C.startBody("command", "Time", "", "", " mcp-server-time ", "C:\\x"), { what: "Time", way: "command", command: "mcp-server-time" });
  assert.deepStrictEqual(C.startBody("files", "Notes", "1", "x", "srv", " C:\\Notes "), { what: "Notes", way: "files", folder: "C:\\Notes" });
  assert.deepStrictEqual(C.startBody("port", "Thing", "7860", "", "srv", "C:\\Notes"), { what: "Thing", way: "port", port: "7860" });
  assert.deepStrictEqual(C.startBody("command", "ffmpeg", "", "", "", ""), { what: "ffmpeg", way: "command" });
  // the steps the Core now waits on, and the pointer outcome is gone
  ["add_server", "files"].forEach((s) => assert.ok(C.ACTIVE.indexOf(s) >= 0, s));
  ["need_command", "need_folder"].forEach((s) => assert.ok(C.ENDS.indexOf(s) >= 0, s));
  assert.ok(C.ENDS.indexOf("tool_server") < 0);
  assert.ok(C.ACTIVE.indexOf("files") < C.ACTIVE.indexOf("install") && C.ACTIVE.indexOf("look") < C.ACTIVE.indexOf("add_server"));
  assert.ok(/own program/.test(C.COMMAND_LINE) && /linked/.test(C.FOLDER_LINE) && /reads/.test(C.FOLDER_LINE));

  // the block: each box shows only for its way, and Connect sends what that way takes
  const calls = [];
  window.Puff = {
    el: node, clear(n) { n.kids = []; return n; },
    tile(o) { const body = node("div"); return { node: node("section", { "data-tile": o.id }, [body]), body }; },
    consentInline(box, id) { box.appendChild(node("div", { "data-card": id })); },
    async api(method, route, body) { calls.push({ method, route, body }); return { status: 202, data: { id: "abcdef012345", outcome: "files", line: "l", card: { consent_id: "c1" } } }; },
  };
  const page = C.block();
  const way = find(page, "way"), commandPart = find(page, "command-part"), folderPart = find(page, "folder-part"), portPart = find(page, "port-part");
  assert.ok(!portPart.hidden && commandPart.hidden && folderPart.hidden);
  way.value = "command"; way.listeners.change();
  assert.ok(portPart.hidden && !commandPart.hidden && folderPart.hidden);
  way.value = "files"; way.listeners.change();
  assert.ok(portPart.hidden && commandPart.hidden && !folderPart.hidden);
  find(page, "what").value = "My Notes";
  find(page, "folder").value = "C:\\Notes";
  find(page, "command").value = "should-not-go";
  find(page, "start").listeners.click(); await flush();
  assert.deepStrictEqual(calls[0].body, { what: "My Notes", way: "files", folder: "C:\\Notes" });
  assert.strictEqual(find(page, "card").kids[0].attrs["data-card"], "c1");
  console.log("ok");
})().catch((e) => { process.stderr.write(String(e && e.stack || e) + "\n"); process.exit(1); });
