// D228: the "Connect" row on Developer (packages/desktop/web/connectrow.js), with node. Prints "ok".
// A small stand-in for window.Puff keeps what the block draws as plain objects. The Core's replies are the shapes
// core/puffpai_core/connect/integrate.py returns ({id, outcome, line, card, ...}); no Core, no port is reached.
const assert = require("assert");
const fs = require("fs");
const path = require("path");
global.window = global;                    // the block draws with window.Puff, as on the page
const file = path.join(__dirname, "..", "..", "packages", "desktop", "web", "connectrow.js");
const C = require(file);
const source = fs.readFileSync(file, "utf8");

function node(tag, attrs, kids) {
  const n = { tag, attrs: attrs || {}, kids: [], text: (attrs || {}).text, value: "", listeners: {}, disabled: false, hidden: false, checked: false };
  Object.defineProperty(n, "textContent", { get() { return n.text || ""; }, set(v) { n.text = String(v); n.kids = []; } });
  n.appendChild = (c) => { n.kids.push(c); return c; };
  n.append = (...cs) => { cs.forEach((c) => { if (c) n.kids.push(c); }); };
  n.addEventListener = (ev, fn) => { n.listeners[ev] = fn; };
  Object.entries((attrs || {}).on || {}).forEach(([ev, fn]) => { n.listeners[ev] = fn; });
  (kids || []).forEach((c) => { if (c) n.kids.push(c); });
  return n;
}
const walk = (n, fn) => { if (n && typeof n === "object") { fn(n); n.kids.forEach((c) => walk(c, fn)); } };
const words = (n) => { const out = []; walk(n, (x) => { if (x.text) out.push(x.text); }); return out.join(" "); };
const find = (root, value) => { let hit = null; walk(root, (n) => { if (!hit && n.attrs["data-connect"] === value) hit = n; }); return hit; };
const findAll = (root, value) => { const out = []; walk(root, (n) => { if (n.attrs["data-connect"] === value) out.push(n); }); return out; };
const flush = async () => { for (let i = 0; i < 8; i++) await new Promise((ok) => setImmediate(ok)); };

function fakePuff(replies) {
  const calls = [], inline = [];
  return {
    calls, inline,
    el: node,
    clear(n) { n.kids = []; n.text = undefined; return n; },
    tile(o) { const body = node("div"); return { node: node("section", { "data-tile": o.id }, [node("h2", { text: o.title }), body]), body }; },
    said: (r, fallback) => (r.data && (r.data.error || r.data.line)) || fallback || "That did not work.",
    consentInline(box, id, after) { inline.push({ box, id, after }); box.appendChild(node("div", { "data-card": id })); },
    async api(method, route, body) {
      calls.push({ method, route, body: body ? JSON.parse(JSON.stringify(body)) : body });
      const list = replies[method + " " + route];
      const fn = Array.isArray(list) ? list.shift() : list;
      return fn ? fn(body) : { status: 500, data: { error: "no reply set" } };
    },
  };
}

const posts = (P) => P.calls.filter((c) => c.method === "POST" && c.route === "/v1/connect").map((c) => c.body);
const card = (id) => ({ consent_id: id, card: {}, card_sha: "x", title: "t", lines: ["l"], floor: false });

(async () => {
  // ---- the pure parts: the bodies the API takes, for each way ----
  assert.deepStrictEqual(C.WAYS.map((w) => w.value), ["port", "command", "files"]);
  assert.deepStrictEqual(C.startBody("port", " ComfyUI ", " 8193 ", " make pictures "), { what: "ComfyUI", way: "port", port: "8193", wants: "make pictures" });
  assert.deepStrictEqual(C.startBody("port", "ComfyUI", "", ""), { what: "ComfyUI", way: "port" });
  assert.deepStrictEqual(C.startBody("command", "ffmpeg", "8193", "convert video"), { what: "ffmpeg", way: "command" });     // never a port for a way with none
  assert.deepStrictEqual(C.startBody("files", "Recipes", "8193", "x"), { what: "Recipes", way: "files" });
  assert.deepStrictEqual(C.startBody("folder", "x", "1", ""), { what: "x", way: "port", port: "1" });                     // only the ways the Core takes
  assert.deepStrictEqual(C.stepBody("abcdef012345"), { id: "abcdef012345" });
  assert.deepStrictEqual(C.stepBody("abcdef012345", ["a", "b"]), { id: "abcdef012345", pick: ["a", "b"] });
  // D236: "Keep only these" sends what is ticked, even nothing (the Core says that changed nothing); never "keep all"
  [[], null, [""], [3], "a"].forEach((p) => assert.deepStrictEqual(C.stepBody("abcdef012345", p), { id: "abcdef012345", pick: [] }, JSON.stringify(p)));
  assert.deepStrictEqual(C.replyView({ status: 202, data: { id: "abcdef012345", outcome: "abilities", line: "L", card: card("c1"), abilities: [{ name: "a" }], picked: ["a", 3] } }).picked, ["a"]);
  assert.strictEqual(C.replyView({ status: 202, data: { id: "abcdef012345", outcome: "look", line: "L", card: card("c1") } }).picked, null);
  assert.strictEqual(C.replyView({ status: 403, data: { error: "Connecting something is only for you at a paired device." } }).line, "Connecting something is only for you at a paired device.");
  assert.strictEqual(C.replyView({ status: 202, data: { id: "abcdef012345", outcome: "look", line: "L", card: card("c1") } }).active, true);
  assert.strictEqual(C.replyView({ status: 200, data: { id: "abcdef012345", outcome: "not_yet", line: "L", card: null } }).active, false);
  assert.strictEqual(C.replyView({ status: 202, data: { id: null, outcome: "in_store", line: "L", card: card("c9") } }).active, false);

  // ---- the page never writes HTML, keeps nothing in the browser, never answers a card, says no em dash ----
  ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "localStorage", "sessionStorage", "console.", "cookie"].forEach((b) =>
    assert.ok(!source.includes(b), b));
  assert.ok(!/\/v1\/consent/.test(source), "this file never touches the consent routes");
  assert.ok(!/8188|842[012]/.test(source));
  assert.ok(!source.includes(String.fromCharCode(0x2014)) && !/[^\x00-\x7f]/.test(source));

  // ---- the whole flow by clicking: start, the look card, the company card, the abilities with ticks, install, done ----
  const ID = "abcdef012345";
  const P = fakePuff({ "POST /v1/connect": [
    () => ({ status: 202, data: { id: ID, outcome: "look", line: "Your Yes on the card in Your turn comes first. Nothing is looked at before it.", card: card("c_look") } }),
    () => ({ status: 202, data: { id: ID, outcome: "ask_model", line: "Toolsmith can ask Anthropic to write the connection. Your Yes on the card in Your turn comes first.", card: card("c_model") } }),
    () => ({ status: 202, data: { id: ID, outcome: "abilities", line: "Here is what your bot could do with \"Lamps\". Your Yes on the card writes it; No writes nothing.", card: card("c_ab"),
      abilities: [{ name: "status", does: "Says if the lamps are on.", changes: false }, { name: "switch", does: "Turns a lamp on or off.", changes: true }], picked: ["status", "switch"] } }),
    () => ({ status: 202, data: { id: ID, outcome: "abilities", line: "The card now keeps only: status.", card: card("c_ab2"),
      abilities: [{ name: "status", does: "Says if the lamps are on.", changes: false }, { name: "switch", does: "Turns a lamp on or off.", changes: true }], picked: ["status"] } }),
    () => ({ status: 202, data: { id: ID, outcome: "install", line: "The connection for \"Lamps\" is written and passed its checks. Your Yes on its card in Your turn adds it.", card: card("c_install") } }),
    () => ({ status: 200, data: { id: ID, outcome: "done", line: "\"Lamps\" is connected. Asked status: it answered on.", card: null, package: "lamps" } }),
  ] });
  global.Puff = P;
  const t = C.block({ frame: P.tile });
  global.Puff = P;
  const shown = C.block();
  assert.ok(t && shown.attrs["data-tile"] === "connect");
  assert.ok(words(shown).includes(C.QUESTION));
  const portPart = find(shown, "port-part");
  assert.strictEqual(portPart.hidden, false);                                    // the first way needs a port
  find(shown, "way").value = "command"; find(shown, "way").listeners.change();
  assert.strictEqual(portPart.hidden, true);                                     // a program by name: no port box
  find(shown, "way").value = "files"; find(shown, "way").listeners.change();
  assert.strictEqual(portPart.hidden, true);
  find(shown, "way").value = "port"; find(shown, "way").listeners.change();
  assert.strictEqual(portPart.hidden, false);
  assert.ok(words(portPart).includes("asks your Yes before it looks at it"));

  // nothing typed: nothing sent
  find(shown, "start").listeners.click();
  await flush();
  assert.deepStrictEqual(posts(P), []);
  assert.strictEqual(find(shown, "line").text, C.NEED_WHAT);

  find(shown, "what").value = "Lamps"; find(shown, "port").value = "8493"; find(shown, "wants").value = "switch the lamps";
  find(shown, "start").listeners.click();
  await flush();
  assert.deepStrictEqual(posts(P), [{ what: "Lamps", way: "port", port: "8493", wants: "switch the lamps" }]);
  assert.ok(/Nothing is looked at before it/.test(find(shown, "line").text));
  assert.deepStrictEqual(P.inline.map((x) => x.id), ["c_look"]);                // the shared card, Yes and No, no default
  await flush();
  assert.strictEqual(posts(P).length, 1, "no step is taken before her answer");
  assert.strictEqual(find(shown, "go-on").hidden, false);

  P.inline[0].after("yes");
  await flush();
  assert.deepStrictEqual(posts(P)[1], { id: ID });
  assert.ok(/ask Anthropic/.test(find(shown, "line").text));
  assert.deepStrictEqual(P.inline.map((x) => x.id), ["c_look", "c_model"]);

  P.inline[1].after("yes");
  await flush();
  assert.deepStrictEqual(posts(P)[2], { id: ID });
  const ticks = findAll(shown, "pick");
  assert.strictEqual(ticks.length, 2);
  assert.ok(ticks.every((b) => b.checked === true), "ticked as the card keeps: all of them, by name");
  assert.ok(words(find(shown, "picks")).includes("switch: Turns a lamp on or off. It changes things, so it asks you each time."));
  assert.ok(words(find(shown, "picks")).includes(C.PICK_HELP));
  assert.strictEqual(P.inline[2].id, "c_ab");

  // D236: she unticks one and presses Keep only these: the pick goes, and the card raised again is shown in its place
  ticks[1].checked = false;
  find(shown, "keep").listeners.click();
  await flush();
  assert.deepStrictEqual(posts(P)[3], { id: ID, pick: ["status"] });
  assert.strictEqual(P.inline[3].id, "c_ab2");
  assert.strictEqual(find(shown, "card").kids.length, 1, "only the new card on screen");
  assert.deepStrictEqual(findAll(shown, "pick").map((b) => b.checked), [true, false], "ticked as the new card keeps");
  // her Yes on it: the step goes with no pick; the Core keeps what that card names
  P.inline[3].after("yes");
  await flush();
  assert.deepStrictEqual(posts(P)[4], { id: ID });
  assert.strictEqual(P.inline[4].id, "c_install");
  assert.strictEqual(findAll(shown, "pick").length, 0);

  P.inline[4].after("yes");
  await flush();
  assert.deepStrictEqual(posts(P)[5], { id: ID });
  assert.strictEqual(find(shown, "line").text, "\"Lamps\" is connected. Asked status: it answered on.");
  assert.strictEqual(find(shown, "go-on").hidden, true);
  find(shown, "go-on").listeners.click();                                        // the flow ended: its id is forgotten
  await flush();
  assert.strictEqual(posts(P).length, 6);
  assert.ok(!P.calls.some((c) => /consent/.test(c.route)));

  // ---- her No: the next step is asked without picks, and the Core's line is shown ----
  const N = fakePuff({ "POST /v1/connect": [
    () => ({ status: 202, data: { id: ID, outcome: "look", line: "Your Yes on the card in Your turn comes first. Nothing is looked at before it.", card: card("c_n") } }),
    () => ({ status: 200, data: { id: ID, outcome: "ended", line: "You said No, so nothing was done and nothing was kept.", card: null } }),
  ] });
  global.Puff = N;
  const no = C.block();
  find(no, "what").value = "Lamps"; find(no, "port").value = "8494";
  find(no, "start").listeners.click(); await flush();
  N.inline[0].after("no"); await flush();
  assert.deepStrictEqual(posts(N)[1], { id: ID });
  assert.strictEqual(find(no, "line").text, "You said No, so nothing was done and nothing was kept.");
  assert.strictEqual(find(no, "go-on").hidden, true);

  // ---- a refusal from the server is shown as given; no card, no step ----
  const REFUSED = "A look works only on this computer itself, not from another device.";
  const R = fakePuff({ "POST /v1/connect": () => ({ status: 403, data: { error: REFUSED, line: REFUSED } }) });
  global.Puff = R;
  const ref = C.block();
  find(ref, "what").value = "Lamps"; find(ref, "port").value = "8495";
  find(ref, "start").listeners.click(); await flush();
  assert.strictEqual(find(ref, "line").text, REFUSED);
  assert.strictEqual(R.inline.length, 0);
  assert.strictEqual(find(ref, "go-on").hidden, true);

  // ---- the honest endings: "not yet" for a key, and a way she connects by hand, shown as the Core says them ----
  const KEY = "\"Lamps\" asks for a key. A connection with a key is written by hand for now: puffpai new connector <id> --way web-api.";
  const TEMPLATE = "A program you run is connected by hand for now: puffpai new connector <id> --way command starts one from the connector-command template.";
  const E = fakePuff({ "POST /v1/connect": [
    () => ({ status: 200, data: { id: null, outcome: "template", line: TEMPLATE, card: null } }),
    () => ({ status: 202, data: { id: ID, outcome: "look", line: "x", card: card("c_k") } }),
    () => ({ status: 200, data: { id: ID, outcome: "not_yet", line: KEY, card: null, not_yet: [KEY] } }),
  ] });
  global.Puff = E;
  const ends = C.block();
  find(ends, "what").value = "ffmpeg"; find(ends, "port").value = "8496"; find(ends, "wants").value = "convert";
  find(ends, "way").value = "command"; find(ends, "way").listeners.change();
  find(ends, "start").listeners.click(); await flush();
  assert.deepStrictEqual(posts(E)[0], { what: "ffmpeg", way: "command" });           // no port, no wants for this way
  assert.strictEqual(find(ends, "line").text, TEMPLATE);
  assert.strictEqual(E.inline.length, 0);
  find(ends, "way").value = "port"; find(ends, "way").listeners.change();
  find(ends, "what").value = "Lamps";
  find(ends, "start").listeners.click(); await flush();
  E.inline[0].after("yes"); await flush();
  assert.strictEqual(find(ends, "line").text, KEY);
  assert.strictEqual(find(ends, "go-on").hidden, true);

  // ---- in the store: its own install card, and no flow step after it ----
  const S = fakePuff({ "POST /v1/connect": () => ({ status: 202, data: { id: null, outcome: "in_store", line: "\"ComfyUI\" is in the store already. Your Yes on its card in Your turn adds it.", card: card("c_store"), package: "comfyui" } }) });
  global.Puff = S;
  const store = C.block();
  find(store, "what").value = "ComfyUI";
  find(store, "start").listeners.click(); await flush();
  assert.deepStrictEqual(posts(S), [{ what: "ComfyUI", way: "port" }]);
  assert.deepStrictEqual(S.inline.map((x) => x.id), ["c_store"]);
  S.inline[0].after("yes"); await flush();
  assert.strictEqual(posts(S).length, 1);
  assert.strictEqual(find(store, "go-on").hidden, true);

  // ---- answered on Your turn instead: Go on asks for the next step; a step still waiting shows its card again ----
  const W = fakePuff({ "POST /v1/connect": [
    () => ({ status: 202, data: { id: ID, outcome: "look", line: "x", card: card("c_w") } }),
    () => ({ status: 202, data: { id: ID, outcome: "look", line: "Your Yes is waiting on the card in Your turn. Nothing is done before it.", card: card("c_w") } }),
  ] });
  global.Puff = W;
  const wait = C.block();
  find(wait, "what").value = "Lamps"; find(wait, "port").value = "8497";
  find(wait, "start").listeners.click(); await flush();
  find(wait, "go-on").listeners.click(); await flush();
  assert.deepStrictEqual(posts(W)[1], { id: ID });
  assert.ok(/waiting/.test(find(wait, "line").text));
  assert.deepStrictEqual(W.inline.map((x) => x.id), ["c_w", "c_w"]);
  assert.strictEqual(find(wait, "card").kids.length, 1, "one card on screen, not two");

  // ---- the abilities step (D236): Yes and Go on send no pick; Keep only these sends exactly the ticked names ----
  const WAITING = "Your Yes is waiting on the card in Your turn. Nothing is done before it. That card keeps: status, switch.";
  const LAMPS = [{ name: "status", does: "Reads.", changes: false }, { name: "switch", does: "Changes.", changes: true }];
  const abReply = (cid, picked, line) => ({ status: 202, data: { id: ID, outcome: "abilities", line: line || "Here is what your bot could do.", card: card(cid), abilities: LAMPS, picked } });
  const offer = () => abReply("c_ab", ["status", "switch"]);
  const waiting = () => abReply("c_ab", ["status", "switch"], WAITING);          // integrate.py: every waiting reply has the list
  const install = () => ({ status: 202, data: { id: ID, outcome: "install", line: "x", card: card("c_inst") } });
  const ended = () => ({ status: 200, data: { id: ID, outcome: "ended", line: "You said No, so nothing was done and nothing was kept.", card: null } });
  // a POST with a pick only ever comes from Keep only these; every other step is { id } alone
  const steps = (P) => posts(P).filter((b) => b.id);
  const toAbilities = async (P, port) => {
    global.Puff = P;
    const b = C.block();
    find(b, "what").value = "Lamps"; find(b, "port").value = port;
    find(b, "start").listeners.click(); await flush();
    return b;
  };

  // the verifier's case: untick one, Go on before answering (no pick; the card still waits), then Keep only these, then Yes
  const G = fakePuff({ "POST /v1/connect": [offer, waiting, () => abReply("c_ab2", ["status"]), install] });
  const g = await toAbilities(G, "8481");
  findAll(g, "pick")[1].checked = false;                                         // she unticks "switch"
  find(g, "go-on").listeners.click(); await flush();
  assert.deepStrictEqual(steps(G)[0], { id: ID }, "Go on sends no pick");
  assert.strictEqual(find(g, "line").text, WAITING);                             // Go on is not a Yes: the card still waits
  assert.deepStrictEqual(findAll(g, "pick").map((b) => b.checked), [true, false], "the same card keeps her ticks");
  find(g, "keep").listeners.click(); await flush();
  assert.deepStrictEqual(steps(G)[1], { id: ID, pick: ["status"] });
  assert.strictEqual(G.inline[G.inline.length - 1].id, "c_ab2", "the card raised again is the one shown");
  G.inline[G.inline.length - 1].after("yes"); await flush();
  assert.deepStrictEqual(steps(G)[2], { id: ID }, "her Yes goes on with no pick");
  assert.strictEqual(findAll(g, "pick").length, 0, "past the step, the ticks go");

  // all ticked: Yes goes on with no pick (the card names both)
  const A = fakePuff({ "POST /v1/connect": [offer, install] });
  const a = await toAbilities(A, "8482");
  A.inline[0].after("yes"); await flush();
  assert.deepStrictEqual(posts(A)[1], { id: ID });

  // none ticked: Keep only these sends the empty pick and shows the Core's own line; the card stays
  const NONE = "That pick named no ability, so nothing changed. The card keeps: status, switch.";
  const Z = fakePuff({ "POST /v1/connect": [offer, () => abReply("c_ab", ["status", "switch"], NONE)] });
  const z = await toAbilities(Z, "8483");
  findAll(z, "pick").forEach((b) => { b.checked = false; });
  find(z, "keep").listeners.click(); await flush();
  assert.deepStrictEqual(posts(Z)[1], { id: ID, pick: [] });
  assert.strictEqual(find(z, "line").text, NONE);
  assert.deepStrictEqual(findAll(z, "pick").map((b) => b.checked), [false, false], "the same card: her ticks stay as she left them");

  // her No on the abilities card: the step with no pick, which ends it in the Core
  const NO = fakePuff({ "POST /v1/connect": [offer, ended] });
  const no2 = await toAbilities(NO, "8484");
  findAll(no2, "pick")[0].checked = false;
  NO.inline[0].after("no"); await flush();
  assert.deepStrictEqual(posts(NO)[1], { id: ID });
  assert.strictEqual(find(no2, "go-on").hidden, true);

  // Connect again while this page has a flow on that step: allowed (the Core finds it and keeps only what its card says)
  const B = fakePuff({ "POST /v1/connect": [offer, waiting] });
  const bb = await toAbilities(B, "8486");
  find(bb, "start").listeners.click(); await flush();
  assert.deepStrictEqual(posts(B)[1], { what: "Lamps", way: "port", port: "8486" });
  assert.strictEqual(find(bb, "line").text, WAITING);

  // D228 round 3's stuck case: the reply carrying the list is lost. Go on reads the flow again and gets it back.
  const U = fakePuff({ "POST /v1/connect": [() => ({ status: 202, data: { id: ID, outcome: "ask_model", line: "x", card: card("c_ask") } }),
    () => ({ status: 0, data: { error: "BuildBot did not answer." } }), waiting],
    ["GET /v1/connect/" + ID]: [offer] });
  const u = await toAbilities(U, "8487");
  U.inline[0].after("yes"); await flush();                                       // its reply (the one with the list) is lost
  assert.strictEqual(find(u, "line").text, "BuildBot did not answer. " + C.LOOK_AGAIN);
  assert.strictEqual(find(u, "go-on").hidden, false);
  assert.strictEqual(findAll(u, "pick").length, 0);
  find(u, "go-on").listeners.click(); await flush();
  assert.strictEqual(U.calls.filter((c) => c.method === "GET").length, 1, "read again first");
  assert.strictEqual(findAll(u, "pick").length, 2, "the list is back");
  assert.strictEqual(U.inline[U.inline.length - 1].id, "c_ab");
  assert.deepStrictEqual(steps(U)[1], { id: ID }, "then the step, with no pick");
  assert.strictEqual(find(u, "line").text, WAITING);
  assert.ok(!words(u).includes("does not have the list"), "no dead end");

  // ---- replies late or failing: one request at a time, and only the latest request's reply is shown ----
  // A stand-in whose replies are held until the test lets each one go.
  function heldPuff() {
    const P = fakePuff({}), held = [];
    P.api = (method, route, body) => { P.calls.push({ method, route, body: body ? JSON.parse(JSON.stringify(body)) : body });
      return new Promise((ok) => held.push(ok)); };
    P.held = held;
    return P;
  }
  const askCard = { status: 202, data: { id: ID, outcome: "ask_model", line: "May Toolsmith ask a company?", card: card("c_ask") } };
  const abCard = abReply("c_ab", ["status", "switch"]);
  const abWait = abReply("c_ab", ["status", "switch"], WAITING);
  const toAsk = async (P) => {
    global.Puff = P;
    const b = C.block();
    find(b, "what").value = "Lamps"; find(b, "port").value = "7860";
    find(b, "start").listeners.click(); await flush();
    P.held.shift()(askCard); await flush();
    return b;
  };

  // the verifier's sequence: Go on (slow), Yes on the company card, its old "still waiting" reply lands, then the abilities
  const S1 = heldPuff();
  const s1 = await toAsk(S1);
  find(s1, "go-on").listeners.click(); await flush();                            // R1, held
  assert.strictEqual(find(s1, "go-on").disabled, true, "Go on is unavailable while a request is in flight");
  assert.strictEqual(find(s1, "start").disabled, true, "and so is Connect");
  S1.inline[S1.inline.length - 1].after("yes"); await flush();                   // her Yes: its step waits for R1
  assert.strictEqual(S1.calls.length, 2, "no second request while one is in flight");
  S1.held.shift()({ status: 202, data: { id: ID, outcome: "ask_model", line: "Your Yes is waiting...", card: null } }); await flush();
  assert.deepStrictEqual(S1.calls[2].body, { id: ID }, "her Yes's step, taken after R1");
  S1.held.shift()(abCard); await flush();
  assert.strictEqual(find(s1, "keep").disabled, false);
  findAll(s1, "pick")[1].checked = false;
  find(s1, "keep").listeners.click(); await flush();
  assert.strictEqual(find(s1, "keep").disabled, true, "Keep only these is off while it is in flight");
  assert.deepStrictEqual(S1.calls[3].body, { id: ID, pick: ["status"] });
  S1.inline[S1.inline.length - 1].after("yes"); await flush();                   // her Yes on the card shown lands first
  assert.strictEqual(S1.calls.length, 4, "no second request while one is in flight");
  const FINAL = "You already said Yes to the card that keeps: status, switch. An answer is final, so that pick changed nothing. Going on writes it with those.";
  S1.held.shift()(abReply("c_ab", ["status", "switch"], FINAL)); await flush();   // so the Core refused the pick
  assert.strictEqual(find(s1, "line").text, FINAL);
  assert.deepStrictEqual(findAll(s1, "pick").map((b) => b.checked), [true, false], "the same card: her ticks as she left them");
  assert.deepStrictEqual(S1.calls[4].body, { id: ID }, "her Yes's step: the Core keeps what that card names");
  S1.held.shift()(install()); await flush();
  assert.strictEqual(findAll(s1, "pick").length, 0);

  // the same, when R1's reply already carries the abilities: the queued step of the older card is not taken again
  const S2 = heldPuff();
  const s2 = await toAsk(S2);
  find(s2, "go-on").listeners.click(); await flush();
  S2.inline[S2.inline.length - 1].after("yes"); await flush();
  S2.held.shift()(abCard); await flush();
  assert.strictEqual(S2.calls.length, 2, "that card's step was taken already");
  S2.inline[S2.inline.length - 1].after("yes"); await flush();
  assert.deepStrictEqual(S2.calls[2].body, { id: ID });

  // a reply about another flow, or one that is not an answer: not shown; Go on reads again, then the step with no pick
  const S3 = heldPuff();
  const s3 = await toAsk(S3);
  S3.inline[0].after("yes"); await flush();
  S3.held.shift()(abCard); await flush();
  findAll(s3, "pick")[1].checked = false;
  find(s3, "go-on").listeners.click(); await flush();
  S3.held.shift()({ status: 202, data: { id: "ffffffffffff", outcome: "look", line: "other", card: card("c_other") } }); await flush();
  assert.strictEqual(find(s3, "line").text, C.UNSURE);
  assert.deepStrictEqual(findAll(s3, "pick").map((b) => b.checked), [true, false], "her ticks stay");
  find(s3, "go-on").listeners.click(); await flush();
  assert.strictEqual(S3.calls[S3.calls.length - 1].method, "GET", "read again before any step");
  S3.held.shift()(abWait); await flush();
  assert.deepStrictEqual(S3.calls[S3.calls.length - 1].body, { id: ID });

  // her pick fails with a 500: unknown; Connect is allowed; Go on reads the flow first, then the step with no pick
  const S4 = heldPuff();
  const s4 = await toAsk(S4);
  S4.inline[0].after("yes"); await flush();
  S4.held.shift()(abCard); await flush();
  findAll(s4, "pick")[1].checked = false;
  find(s4, "keep").listeners.click(); await flush();
  S4.held.shift()({ status: 500, data: { error: "boom" } }); await flush();
  assert.strictEqual(find(s4, "line").text, "boom " + C.LOOK_AGAIN);
  assert.deepStrictEqual(findAll(s4, "pick").map((b) => b.checked), [true, false], "a failure keeps her ticks");
  const before4 = S4.calls.length;
  find(s4, "go-on").listeners.click(); await flush();
  assert.strictEqual(S4.calls[before4].method, "GET");
  S4.held.shift()(abReply("c_ab2", ["status"], WAITING)); await flush();            // the pick had been taken after all
  assert.deepStrictEqual(findAll(s4, "pick").map((b) => b.checked), [true, false], "ticked as the card the Core holds");
  assert.deepStrictEqual(S4.calls[before4 + 1].body, { id: ID });
  // ...and when the read again fails too, nothing more is sent
  const S5 = heldPuff();
  const s5 = await toAsk(S5);
  find(s5, "go-on").listeners.click(); await flush();
  S5.held.shift()({ status: 200, data: "not json" }); await flush();             // unparseable: unknown, not "ended"
  assert.strictEqual(find(s5, "go-on").hidden, false);
  find(s5, "go-on").listeners.click(); await flush();
  assert.strictEqual(S5.calls[S5.calls.length - 1].method, "GET");
  S5.held.shift()({ status: 0, data: { error: "BuildBot did not answer." } }); await flush();
  assert.strictEqual(S5.held.length, 0, "no step after a failed read");

  // double Yes: one step
  const S6 = heldPuff();
  const s6 = await toAsk(S6);
  S6.inline[0].after("yes"); S6.inline[0].after("yes"); await flush();
  S6.held.shift()(abCard); await flush();
  assert.strictEqual(S6.calls.length, 2);
  assert.strictEqual(S6.held.length, 0);
  assert.ok(s6);

  // ---- randomized against a stand-in of the D236 Core: replies late, lost, failing or junk, clicks at any time ----
  let seed = 236;
  const rnd = () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff; };
  const any = (a) => a[Math.floor(rnd() * a.length)];
  const NAMES = ["a", "b", "c"];
  let bad = 0, picks = 0, kept = 0, recovered = 0;
  for (let run = 0; run < 3000; run++) {
    const srv = { step: "look", card: null, status: "active", keep: null }, cardState = {}, cardKeep = {};
    let nc = 0, yesCard = null, keepClicks = 0;
    const newCard = (keep) => { const id = "k" + (++nc); cardState[id] = "pending"; cardKeep[id] = keep || null; return id; };
    const list = () => ({ abilities: NAMES.map((n) => ({ name: n, does: "d" })), picked: cardKeep[srv.card] });
    const out = (outcome, extra) => ({ status: srv.card ? 202 : 200, data: Object.assign({ id: ID, outcome, line: "", card: srv.card ? card(srv.card) : null },
      srv.step === "abilities" && srv.status === "active" ? list() : {}, extra || {}) });
    function advance(pick) {                                                     // integrate.py's rule, in small
      if (srv.status !== "active") return { status: 200, data: { id: ID, outcome: "ended", line: "", card: null } };
      if (!srv.card) { srv.card = newCard(); return out(srv.step); }
      const ans = cardState[srv.card];
      if (ans === "declined") { srv.status = "gone"; return { status: 200, data: { id: ID, outcome: "ended", line: "", card: null } }; }
      if (srv.step === "abilities" && pick !== undefined) {
        const want = NAMES.filter((n) => pick.includes(n));
        if (!pick.length || pick.some((n) => !NAMES.includes(n))) return out("abilities");
        if (want.join() !== cardKeep[srv.card].join()) {
          if (ans === "granted") return out("abilities");
          cardState[srv.card] = "expired"; srv.card = newCard(want); return out("abilities");
        }
      }
      if (ans === "pending") return out(srv.step);
      if (srv.step === "look") { srv.step = "ask_model"; srv.card = newCard(); return out("ask_model"); }
      if (srv.step === "ask_model") { srv.step = "abilities"; srv.card = newCard(NAMES.slice()); return out("abilities"); }
      if (srv.step === "abilities") { srv.keep = cardKeep[srv.card]; srv.step = "install"; srv.card = newCard(); return out("install"); }
      srv.status = "ended"; return { status: 200, data: { id: ID, outcome: "installed", line: "", card: null } };
    }
    const pending = [];
    let page = null, flaky = true;
    const X = fakePuff({});
    X.api = (method, route, body) => new Promise((ok) => {
      if (body && body.pick !== undefined) {
        picks++;
        const now = findAll(page, "ability").filter((l) => l.kids[0].checked).map((l) => l.kids[1].text.split(":")[0]);
        if (!keepClicks || body.pick.join() !== now.join()) bad++;              // a pick only from Keep only these, as ticked
        keepClicks = 0;
      }
      pending.push(() => {
        const r = flaky ? rnd() : 1;
        if (r < 0.08) return ok({ status: 500, data: { error: "boom" } });     // failed, not processed
        if (r < 0.14) { if (method === "POST" && body.id) advance(body.pick); return ok({ status: 0, data: { error: "x" } }); }   // processed, reply lost
        if (r < 0.17) return ok({ status: 200, data: "junk" });
        if (method === "GET") return ok(srv.status === "active" ? out(srv.step) : { status: 404, data: { error: "gone" } });
        ok(body.id ? advance(body.pick) : (srv.status === "active" ? advance(undefined) : { status: 202, data: { id: null, outcome: "in_store", line: "", card: null } }));
      });
    });
    global.Puff = X;
    page = C.block();
    for (let i = 0; i < 40; i++) {
      const act = any(["start", "goon", "goon", "yes", "yes", "no", "untick", "tick", "keep", "keep", "deliver", "deliver", "deliver", "deliver", "dbl"]);
      if (act === "start") { const s = find(page, "start"); if (!s.disabled) { find(page, "what").value = "x"; find(page, "port").value = "1"; s.listeners.click(); } }
      else if (act === "goon") { const g = find(page, "go-on"); if (!g.hidden && !g.disabled) g.listeners.click(); }
      else if (act === "keep") { const k = find(page, "keep"); if (k && !k.disabled) { keepClicks++; k.listeners.click(); } }
      else if (act === "yes" || act === "no" || act === "dbl") {
        const c = X.inline[X.inline.length - 1];
        if (c && cardState[c.id] === "pending") {
          cardState[c.id] = act === "no" ? "declined" : "granted";
          if (act !== "no" && cardKeep[c.id]) yesCard = c.id;
          c.after(act === "no" ? "no" : "yes"); if (act === "dbl") c.after("yes");
        }
      } else if (act === "untick" || act === "tick") { const l = findAll(page, "ability"); if (l.length) any(l).kids[0].checked = act === "tick"; }
      else if (act === "deliver" && pending.length) pending.splice(Math.floor(rnd() * pending.length), 1)[0]();
      await flush();
      assert.ok(pending.length <= 1, "one request at a time");
      keepClicks = Math.min(keepClicks, 1);
    }
    if (srv.keep) { kept++; assert.deepStrictEqual(srv.keep, cardKeep[yesCard], "kept what the card she said Yes to names"); }
    // then every reply arrives: a page that lost one sees where the flow stands again after Go on (its card, its list)
    flaky = false;
    for (let i = 0; i < 6 && pending.length; i++) { pending.shift()(); await flush(); }
    const g = find(page, "go-on");
    if (srv.status === "active" && !g.hidden) {
      g.listeners.click(); await flush();
      for (let i = 0; i < 6 && pending.length; i++) { pending.shift()(); await flush(); }
      const shownCard = (find(page, "card").kids[0] || { attrs: {} }).attrs["data-card"];
      if (srv.status === "active") {
        assert.strictEqual(shownCard, srv.card, "after Go on the page shows the card the Core holds");
        if (srv.step === "abilities") {
          assert.strictEqual(findAll(page, "ability").length, NAMES.length, "and the list");
          recovered++;
        }
      }
    }
  }
  assert.strictEqual(bad, 0, "a pick only from Keep only these, exactly as ticked, in 3000 runs");
  assert.ok(picks > 300 && kept > 100 && recovered > 50, "the runs reached the abilities step: " + [picks, kept, recovered]);

  // the face line and the open row say truly when Toolsmith writes one
  assert.ok(words(a).includes(C.WRITE_LINE));
  assert.ok(/needs no key/.test(C.WRITE_LINE) && /company's model/.test(C.WRITE_LINE));

  console.log("ok");
})().catch((e) => { process.stderr.write(String(e && e.stack || e) + "\n"); process.exit(1); });
