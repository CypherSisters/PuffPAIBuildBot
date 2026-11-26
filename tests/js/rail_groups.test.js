// D240: the window's rail in groups that open and close, and skills in the / list. Run by tests/test_window_page.py.
const assert = require("assert");
const path = require("path");
const L = require(path.join(__dirname, "..", "..", "packages", "desktop", "web", "logic.js"));

const rows = [
  { id: "notes-app", name: "Notes", kind: "app", status: "running", health: { ok: true }, description: "Lists and groceries" },
  { id: "page-one", name: "A Page", kind: "page", status: "stopped", process: false },
  { id: "broken-app", name: "Broken", kind: "app", status: "broken", health: { ok: false } },
  { id: "a-tool", name: "A Tool", kind: "tool", status: "running", health: { ok: true } },
  { id: "failing-tool", name: "Failing", kind: "tool", status: "running", health: { ok: false, checked_at: "2026-11-17T01:00:00Z", reason: "No answer." } },
  { id: "new-tool", name: "Not checked yet", kind: "tool", status: "running", health: { ok: false, checked_at: null, reason: "Not checked yet." } },
  { id: "bare-tool", name: "No health at all", kind: "tool", status: "running" },
  { id: "off-tool", name: "Stopped by her", kind: "tool", status: "stopped", health: { ok: false, checked_at: "2026-11-17T01:00:00Z" } },
  { id: "helper", name: "Helper", kind: "agent", status: "running", health: { ok: true } },
  { id: "cook", name: "Recipe writer", kind: "skill", status: "stopped", process: false, description: "Writes a recipe card from a list. Then more." },
  { id: "bad-skill", name: "Bad skill", kind: "skill", status: "broken", description: "Changed on disk." },
  { id: "persona", name: "A persona", kind: "personality", status: "stopped" },
  { id: "books", name: "Some books", kind: "knowledge", status: "stopped" },
  { id: "gone", name: "Gone", kind: "tool", status: "removed" },
  { id: "face", name: "A face", kind: "avatar", status: "running" },
];
const apps = L.windowApps(rows);

// -- the installed packages by kind, in the store's own sections; nothing in the flat list is dropped
const kinds = L.railKinds(apps, rows);
assert.deepStrictEqual(kinds.map((g) => g.id), ["apps", "tools", "agents", "skills", "other"]);
assert.deepStrictEqual(kinds.map((g) => g.title), ["Apps", "Tools", "Agents", "Skills", "Other parts"]);
const ids = (g) => kinds.find((k) => k.id === g).items.map((a) => a.pkg);
assert.deepStrictEqual(ids("apps"), ["notes-app", "page-one", "broken-app"]);
assert.deepStrictEqual(ids("other"), ["persona", "books"]);
const inGroups = [].concat(...kinds.map((g) => g.items.map((a) => a.pkg))).sort();
assert.deepStrictEqual(inGroups, apps.map((a) => a.pkg).sort());          // every row of the old flat list, once
assert.deepStrictEqual(L.railKinds([{ pkg: "x", name: "X" }], []).map((g) => g.id), ["other"]);   // no row known: shown, never dropped
assert.deepStrictEqual(L.railKinds(L.windowApps([rows[3]]), [rows[3]]).map((g) => g.id), ["tools"]);   // a kind with nothing: no group
assert.deepStrictEqual(L.railKinds([], []), []);
assert.deepStrictEqual(L.storeSections([{ id: "a", kind: "agent" }]).map((s) => s.title), ["Other parts"]);   // the store keeps its sections
assert.deepStrictEqual(L.railKinds(null, null), []);

// -- a closed group's mark: something in it needs her
assert.strictEqual(L.railMark("apps", kinds[0].items), true);              // broken
assert.strictEqual(L.railMark("tools", kinds[1].items), true);             // running, failing its check
const need = (id) => kinds.find((k) => k.items.some((a) => a.pkg === id)).items.find((a) => a.pkg === id).needs;
assert.deepStrictEqual(["broken-app", "failing-tool", "new-tool", "bare-tool", "off-tool", "page-one", "notes-app"].map(need),
  [true, true, false, false, false, false, false]);     // no check made yet, or stopped: not "not working", and no mark
assert.strictEqual(L.railMark("tools", kinds[1].items.filter((a) => a.pkg !== "failing-tool")), false);
assert.strictEqual(L.railMark("agents", kinds[2].items), false);
assert.strictEqual(L.railMark("skills", kinds[3].items), true);            // the broken skill
assert.strictEqual(L.railMark("skills", kinds[3].items.slice(0, 1)), false);  // a skill has no process: stopped is not "down"
assert.strictEqual(L.railMark("other", []), false);
const live = { id: "b1", jobs: [{ status: "building" }] }, done = { id: "b2", jobs: [{ status: "working" }], ended: true };
assert.strictEqual(L.railMark("builds", [done]), false);
assert.strictEqual(L.railMark("builds", [done, live]), true);
assert.strictEqual(L.railMark("builds", [done], new Set(["b2"])), true);   // its plan card waits for her Yes
assert.strictEqual(L.railMark("builds", null), false);

// -- open or closed: the defaults, and what was kept wins
assert.deepStrictEqual(L.RAIL_OPEN_FIRST, ["chats", "apps"]);
["chats", "apps"].forEach((g) => assert.strictEqual(L.railIsOpen({}, g), true, g));
["builds", "tools", "agents", "skills", "other", "more"].forEach((g) => assert.strictEqual(L.railIsOpen({}, g), false, g));
const kept = L.railState({ chats: false, skills: true, more: "yes", "bad key": true, __proto__x: true, tools: 1 });
assert.deepStrictEqual(kept, { chats: false, skills: true });
assert.strictEqual(L.railIsOpen(kept, "chats"), false);
assert.strictEqual(L.railIsOpen(kept, "skills"), true);
assert.strictEqual(L.railIsOpen(kept, "apps"), true);                      // not kept: the default
// a group opened by itself (forced) is open, but never kept: only her clicks are
assert.strictEqual(L.railIsOpen({ more: false }, "more", "more"), true);
assert.strictEqual(L.railIsOpen({ more: false }, "other", "more"), false);
const t1 = L.railToggle({ other: false, more: false }, "more", "skills", true);
assert.deepStrictEqual(t1, { state: { other: false, more: false, skills: true }, forced: "more" });   // "more" not saved open
const t2 = L.railToggle(t1.state, t1.forced, "more", false);                  // she closes the forced one: hers, and kept
assert.deepStrictEqual(t2, { state: { other: false, more: false, skills: true }, forced: "" });
assert.strictEqual(L.railIsOpen(t2.state, "more", t2.forced), false);
assert.deepStrictEqual(L.railToggle("{{broken", null, "apps", false), { state: { apps: false }, forced: "" });
// broken or missing storage: the defaults, and nothing throws
[null, undefined, "x", 5, [], [true], true].forEach((bad) => assert.deepStrictEqual(L.railState(bad), {}, String(bad)));
assert.strictEqual(L.railIsOpen(null, "apps"), true);
assert.strictEqual(L.railIsOpen(undefined, "more"), false);
assert.strictEqual(L.RAIL_KEY, "puffpai.window.rail");

// -- the group holding what the side pane shows opens by itself
assert.strictEqual(L.railGroupOf("app:cook", kinds), "skills");
assert.strictEqual(L.railGroupOf("app:helper", kinds), "agents");
assert.strictEqual(L.railGroupOf("app:books", kinds), "other");
assert.strictEqual(L.railGroupOf("app:nobody", kinds), "");
["page:knowledge", "settings", "page:routines", "page:people", "page:agents", "page:outside", "page:developer"].forEach((k) => assert.strictEqual(L.railGroupOf(k, kinds), "more", k));
["page:home", "building", "turn", "", null, "page:vault"].forEach((k) => assert.strictEqual(L.railGroupOf(k, kinds), "", String(k)));

// -- chats: the first 8 (Main chat, then the newest), the one she is in always, then Show all
const chats = Array.from({ length: 12 }, (_, i) => ({ id: i ? "c-" + i : "main", title: "Chat " + i }));
const cut = L.railChats(chats, "main", false);
assert.strictEqual(L.RAIL_CHATS_SHOWN, 8);
assert.deepStrictEqual(cut.shown.map((c) => c.id), chats.slice(0, 8).map((c) => c.id));
assert.strictEqual(cut.more, 4);
const deep = L.railChats(chats, "c-11", false);
assert.strictEqual(deep.shown.length, 9);
assert.strictEqual(deep.shown[8].id, "c-11");
assert.strictEqual(deep.more, 3);
assert.deepStrictEqual(L.railChats(chats, "main", true), { shown: chats, more: 0 });
assert.deepStrictEqual(L.railChats(chats.slice(0, 8), "main", false).more, 0);
assert.deepStrictEqual(L.railChats(null, "main", false), { shown: [], more: 0 });

// -- skills in the / list: one Skill row each, found by any word of its name or description
const list = L.WINDOW_COMMANDS.concat(L.appCommands(apps, rows));
const skill = list.filter((c) => c.starter);
assert.deepStrictEqual(skill.map((c) => c.args), ["Recipe writer"]);       // a broken skill: the brain does not read it
const row = skill[0];
assert.strictEqual(row.name, "/skill");
assert.strictEqual(row.what, "Skill: Writes a recipe card from a list.");
assert.strictEqual(row.from, "Recipe writer");
assert.strictEqual(row.starter, "Use the Recipe writer skill to ");
assert.strictEqual(L.skillStarter("X"), "Use the X skill to ");
const hit = (q) => L.commandHits(q, list).filter((c) => c.starter).map((c) => c.args);
assert.deepStrictEqual(hit("/recipe"), ["Recipe writer"]);
assert.deepStrictEqual(hit("/card list"), ["Recipe writer"]);
assert.deepStrictEqual(hit("/cook"), ["Recipe writer"]);
assert.deepStrictEqual(hit("/skill"), ["Recipe writer"]);
["/skill", "/skills", "/Skills"].forEach((q) => assert.strictEqual(L.commandHits(q, list)[0].args, "Recipe writer", q));   // before /store
assert.ok(L.commandHits("/skills", list).some((c) => c.name === "/store"));     // the store row still follows
assert.deepStrictEqual(L.commandHits("/password", L.WINDOW_COMMANDS).map((c) => c.name), ["/vault", "/unlock", "/lock"]);   // order kept
assert.deepStrictEqual(hit("/"), ["Recipe writer"]);
assert.deepStrictEqual(hit("/groceries"), []);
assert.ok(!list.some((c) => c.name === "/show" && c.args === "Recipe writer"));   // one row per skill, not two
assert.ok(list.some((c) => c.name === "/show" && c.args === "Bad skill"));        // still listed, as it was
assert.ok(list.filter((c) => c.name === "/show").every((c) => !c.starter));         // an app row is not a skill row
const bare = L.appCommands(L.windowApps([{ id: "s2", name: "Plain", kind: "skill", status: "running" }]), [{ id: "s2", name: "Plain", kind: "skill", status: "running" }]);
assert.strictEqual(bare[0].what, "Skill: starts a message that uses it");

console.log("ok");
