/* "Connect" on Developer (D228): the connect flow (D226) by clicking, as the first row under "Connect what you already have".
 * Routes: POST /v1/connect {what, way, port?, wants?} starts or finds a flow; POST /v1/connect {id, pick?} takes its next
 * step once the card it waits on has her answer; GET /v1/connect/<id> says where it stands (core/puffpai_core/api/groups/
 * connect.py, connect/integrate.py).
 *
 * The abilities step (D236): the card names exactly what her Yes keeps, and the Core keeps exactly what the card she
 * said Yes to names; a step with no `pick` never keeps more. Every reply while that card waits (and GET) carries
 * `abilities` and `picked`, so this page draws a tick box per ability, ticked as the card keeps. To keep fewer she
 * unticks and presses "Keep only these": that one request sends `pick` with the ticked names, and the Core closes the
 * card and raises one naming only those, shown here in its place. Yes on the card, and Go on, send no pick.
 *
 * One request at a time (Go on, Keep only these and Connect are off while one is in flight; the step after a card
 * answer waits and is taken once nothing is in flight), and only the latest request's reply is shown. After a failed or
 * unreadable reply (one lost on the way, say), Go on reads the flow again (GET) first, which gives back its card and
 * its list, and then takes the step.
 *
 * Every card is the shared one (P.consentInline), with Yes and No and no default; this file never answers a card. The
 * flow's id is kept in this block only, for the open page: never stored in the browser. Each line shown is the Core's
 * own, but for the few lines below that say why this page did not go on.
 *
 * The logic part (no DOM) runs under node too (tests/js/d228_connect.test.js); block() draws with window.Puff. */
(function (root) {
  "use strict";

  const FIRST_LINE = "Say what you already have, like a program you use. Nothing is looked at, sent or added before your Yes on its card.";
  const QUESTION = "What do you want to connect?";
  /* The ways Flows.connect takes. Only "port" goes on to a look; the other two get the line for doing it by hand. */
  const WAYS = [
    { value: "port", label: "A program running on this computer, with an address you open" },
    { value: "command", label: "A program I run by name" },
    { value: "files", label: "A folder of files" },
  ];
  const PORT_LINE = "For a program with an address, your bot asks your Yes before it looks at it, again before Toolsmith asks a company to write anything, and again before anything is added.";
  /* D243: a tool server (MCP) she starts with a command, through Add my own tool's own command path and its card. */
  const COMMAND_LINE = "If it is a tool server (MCP) you installed, give the command that starts it. Give the tool server's own program, not python, node, npx or another program that runs it: for those, or a program path with spaces in it, use Add my own tool. Its card names the exact program before anything runs. Any other program you run by name is connected by hand for now.";
  /* D243: a folder she linked, read only, from the files template. */
  const FOLDER_LINE = "Give the folder's whole path. It must be a folder you linked on the Knowledge page, or one inside it. The connection only lists and reads its text files.";
  const NEED_WHAT = "Say what it is first.";
  /* What Toolsmith can write, and when (integrate.py, D243): a tool server it adds as it is, a folder's read-only
   * connection on any model; a web API connection only after a look finds one with no key, and only on a company's
   * model picked for Toolsmith (LOCAL_ONLY otherwise). */
  const WRITE_LINE = "Toolsmith adds a tool server (MCP) as it is and writes a read-only connection to a folder, with any model. It writes a new connection to a program with an address only when that address needs no key, and only when you picked a company's model for Toolsmith, not the model on this computer.";
  const PICK_HELP = "Your Yes on the card keeps exactly the ones it names. To keep fewer, untick them and press Keep only these: the card is made again, naming only those.";
  const KEEP_ONLY = "Keep only these";
  const UNSURE = "This page is not sure where it stands now, so it did not go on. Press Go on to look again.";
  const LOOK_AGAIN = "Press Go on to see where it stands now.";
  /* The steps a flow can wait on, in their order; the outcomes that end it (integrate.OUTCOMES). */
  const ACTIVE = ["look", "add_server", "files", "ask_model", "abilities", "install"];
  const ENDS = ["in_store", "template", "need_port", "need_command", "need_folder", "not_yet", "local_only", "done", "installed", "stopped", "ended", "need_name"];
  const ABILITIES = "abilities";

  function wayOf(v) { return WAYS.some(function (w) { return w.value === v; }) ? v : "port"; }

  /* The body that starts a flow: a port and her words for what it should do, a command or a folder, each only for the
   * way that uses it. */
  function startBody(way, what, port, wants, command, folder) {
    const w = wayOf(way);
    const body = { what: String(what || "").trim(), way: w };
    if (w === "port") {
      const p = String(port || "").trim(), want = String(wants || "").trim();
      if (p) body.port = p;
      if (want) body.wants = want;
    }
    const c = String(command || "").trim(), f = String(folder || "").trim();
    if (w === "command" && c) body.command = c;
    if (w === "files" && f) body.folder = f;
    return body;
  }

  /* The body for the next step: no `pick` (Yes, Go on), or her "Keep only these" with the names she ticked (an empty
   * one is sent too: the Core says it changed nothing). */
  function stepBody(id, pick) {
    const body = { id: String(id) };
    if (pick === undefined) return body;
    body.pick = (Array.isArray(pick) ? pick : []).filter(function (n) { return typeof n === "string" && n; });
    return body;
  }

  /* What a reply means for the page: the Core's line as given, the card to show, the abilities and the ones that card
   * keeps (`picked`; null when the reply does not say), and whether the flow is still under way or ended. */
  function replyView(r) {
    const d = (r && r.data && typeof r.data === "object") ? r.data : {};
    const ok = !!r && (r.status === 200 || r.status === 202);
    if (!ok) return { ok: false, line: String(d.error || d.line || "That did not work."), id: null, cardId: "", abilities: [], picked: null, active: false, gone: !!r && r.status === 404 };
    const card = d.card && typeof d.card === "object" && typeof d.card.consent_id === "string" ? d.card.consent_id : "";
    const id = typeof d.id === "string" && d.id ? d.id : null;
    const abilities = (Array.isArray(d.abilities) ? d.abilities : []).filter(function (a) { return a && typeof a.name === "string" && a.name; })
      .map(function (a) { return { name: a.name, does: String(a.does || ""), changes: a.changes === true }; });
    const picked = Array.isArray(d.picked) ? d.picked.filter(function (n) { return typeof n === "string"; }) : null;
    return { ok: true, line: String(d.line || ""), outcome: String(d.outcome || ""), id: id, cardId: card, abilities: abilities,
             picked: picked, active: !!id && ACTIVE.indexOf(String(d.outcome || "")) >= 0, gone: false };
  }

  function abilityWords(a) {
    return a.name + ": " + a.does + (a.changes ? " It changes things, so it asks you each time." : "");
  }

  /* opts.frame: what to draw it in (the Developer page's row, D211); a tile when not given. */
  function block(opts) {
    const P = root.Puff, el = P.el, clear = P.clear;
    opts = opts || {};
    const t = (opts.frame || P.tile)({ id: "connect", icon: "link", title: "Connect" });
    let flow = null;                                    // the flow under way: this page only
    let step = "";                                      // the step it waits on, from the latest reply shown
    let unknown = false;                                // a request about it failed: it is read again before any step
    let ticks = [];                                     // the abilities she can keep, while that flow is on that step
    let ticksCard = null;                               // the abilities card those ticks were drawn for
    const cards = {};                                   // each card shown: its flow and its step's place in ACTIVE
    const answered = {};                                // the cards whose answer this page has taken
    let busy = false, working = false;                  // a request in flight; a step being worked out
    let sent = 0;                                       // the number of the latest request sent
    let wanted = null;                                  // the step after a card answer, taken once nothing is in flight

    const what = el("input", { type: "text", autocomplete: "off", spellcheck: "false", "data-connect": "what", "aria-label": QUESTION });
    const way = el("select", { "data-connect": "way", "aria-label": "How it runs" }, WAYS.map(function (w) { return el("option", { value: w.value, text: w.label }); }));
    const port = el("input", { type: "text", inputmode: "numeric", autocomplete: "off", spellcheck: "false", placeholder: "Like 7860", "data-connect": "port", "aria-label": "Its port: the number after the colon in its address" });
    const wants = el("input", { type: "text", autocomplete: "off", "data-connect": "wants", placeholder: "You can leave this empty", "aria-label": "What you want your bot to do with it" });
    const portPart = el("div", { "data-connect": "port-part" }, [
      el("label", { class: "opt" }, [el("span", { text: "Its port, the number after the colon in its address: " }), port]),
      el("label", { class: "opt" }, [el("span", { text: "What you want your bot to do with it: " }), wants]),
      el("p", { class: "small muted", "data-connect": "port-line", text: PORT_LINE })]);
    const command = el("input", { type: "text", autocomplete: "off", spellcheck: "false", placeholder: "Like mcp-server-time", "data-connect": "command", "aria-label": "The command that starts it, if it is a tool server" });
    const commandPart = el("div", { "data-connect": "command-part" }, [
      el("label", { class: "opt" }, [el("span", { text: "The command that starts it, if it is a tool server (MCP): " }), command]),
      el("p", { class: "small muted", "data-connect": "command-line", text: COMMAND_LINE })]);
    const folder = el("input", { type: "text", autocomplete: "off", spellcheck: "false", "data-connect": "folder", "aria-label": "The folder's whole path" });
    const folderPart = el("div", { "data-connect": "folder-part" }, [
      el("label", { class: "opt" }, [el("span", { text: "The folder's whole path: " }), folder]),
      el("p", { class: "small muted", "data-connect": "folder-line", text: FOLDER_LINE })]);
    const line = el("p", { class: "small", "data-connect": "line", "aria-live": "polite" });
    const cardBox = el("div", { "data-connect": "card" });
    const pickBox = el("div", { "data-connect": "picks" });
    const goOn = el("button", { "data-connect": "go-on", text: "Go on" });
    const keepOnly = el("button", { "data-connect": "keep", text: KEEP_ONLY });
    const start = el("button", { class: "primary", "data-connect": "start", text: "Connect" });
    goOn.hidden = true;

    function showWay() {
      const w = wayOf(way.value);
      portPart.hidden = w !== "port"; commandPart.hidden = w !== "command"; folderPart.hidden = w !== "files";
    }
    way.addEventListener("change", showWay);
    showWay();

    function picked() { return ticks.filter(function (x) { return x.box.checked; }).map(function (x) { return x.name; }); }
    function forgetTicks() { ticks = []; ticksCard = null; clear(pickBox); }
    function end() { flow = null; step = ""; unknown = false; forgetTicks(); clear(cardBox); goOn.hidden = true; }

    /* Nothing can be clicked into a second request: Go on, Keep only these, Connect and the ticks wait while one is in
     * flight. */
    function controls() {
      const wait = busy || working;
      start.disabled = wait; goOn.disabled = wait; keepOnly.disabled = wait;
      ticks.forEach(function (x) { x.box.disabled = wait; });
    }

    /* One request at a time (run() and the disabled buttons), and only the latest one's reply is ever shown. */
    async function call(method, route, body, forId) {
      const mine = ++sent;
      busy = true; controls();
      let r;
      try { r = await P.api(method, route, body); } catch (e) { r = { status: 0, data: { error: "BuildBot did not answer." } }; }
      if (mine !== sent) return;
      busy = false;
      settle(replyView(r), forId || null);
      controls();
    }
    function send(body) { return call("POST", "/v1/connect", body, body.id); }
    function reread() { return call("GET", "/v1/connect/" + encodeURIComponent(flow), undefined, flow); }

    /* One thing at a time; when it is done, the step her card answer asked for, if it is still the step. */
    async function run(fn) {
      if (busy || working) return;
      working = true; controls();
      try { await fn(); } finally { working = false; controls(); pump(); }
    }
    function pump() {
      if (busy || working || !wanted) return;
      const w = wanted, c = cards[w.card];
      wanted = null;
      // the flow moved on past that card's step since: that step was taken already
      if (!c || c.flow !== flow || (!unknown && ACTIVE.indexOf(step) > c.at)) return;
      run(takeStep);
    }
    function answeredCard(cid, answer) {
      if ((answer !== "yes" && answer !== "no") || answered[cid]) return;
      answered[cid] = true;
      wanted = { card: cid, answer: answer };
      pump();
    }

    /* The next step, with no pick: the Core keeps what the card she said Yes to names. After a failed or unreadable
     * reply it reads the flow first (its card and, on the abilities step, its list), then takes the step. */
    async function takeStep() {
      if (!flow) return;
      if (unknown) {
        await reread();
        if (!flow || unknown) return;
      }
      await send(stepBody(flow));
    }

    /* A reply: shown only when it is an answer about the flow asked for. */
    function settle(v, forId) {
      if (!v.ok) {
        const mine = !!forId && forId === flow;
        if (mine && v.gone) end();
        else if (mine) unknown = true;
        line.textContent = v.line + (mine && !v.gone ? " " + LOOK_AGAIN : "");
        return;
      }
      if (forId && (v.id !== forId || (!v.active && ENDS.indexOf(v.outcome) < 0))) {
        if (forId !== flow) return;                     // not shown: where it stands is read again before any step
        unknown = true; line.textContent = UNSURE; goOn.hidden = false;
        return;
      }
      show(v);
    }

    /* A tick box per ability, ticked as the card keeps (all, when a reply does not say), and "Keep only these". */
    function drawTicks(cardId, abilities, keeps) {
      forgetTicks();
      ticksCard = cardId;
      pickBox.append(el("p", { class: "small muted", "data-connect": "pick-help", text: PICK_HELP }));
      abilities.forEach(function (a) {
        const box = el("input", { type: "checkbox", "data-connect": "pick" });
        box.checked = !keeps || keeps.indexOf(a.name) >= 0;
        ticks.push({ name: a.name, box: box });
        pickBox.append(el("label", { class: "opt", "data-connect": "ability" }, [box, el("span", { text: abilityWords(a) })]));
      });
      pickBox.append(el("div", { class: "row" }, [keepOnly]));
    }

    function show(v) {
      line.textContent = v.line;
      flow = v.active ? v.id : null;
      step = flow ? v.outcome : "";
      unknown = false;
      if (step === ABILITIES) {
        // a new card (the first, or one a pick raised) gets its own ticks; the same card keeps hers
        if (v.abilities.length && (ticksCard !== v.cardId || !ticks.length)) drawTicks(v.cardId, v.abilities, v.picked);
      } else forgetTicks();                             // past that step, or ended: the ticks go
      clear(cardBox);
      if (v.cardId && flow) {
        const cid = v.cardId;
        cards[cid] = { flow: flow, at: ACTIVE.indexOf(step) };
        P.consentInline(cardBox, cid, function (answer) { answeredCard(cid, answer); });
      } else if (v.cardId) P.consentInline(cardBox, v.cardId, function () {});   // the store's own card: no step after it
      goOn.hidden = !flow;                             // answered it on Your turn instead: Go on asks for the next step
    }

    start.addEventListener("click", function () {
      if (busy || working) return;
      if (!String(what.value || "").trim()) { line.textContent = NEED_WHAT; return; }
      end(); wanted = null;
      run(function () { return send(startBody(way.value, what.value, port.value, wants.value, command.value, folder.value)); });
    });
    goOn.addEventListener("click", function () { run(takeStep); });
    keepOnly.addEventListener("click", function () {
      if (flow && step === ABILITIES) run(function () { return send(stepBody(flow, picked())); });
    });

    t.body.append(el("p", { class: "small", "data-connect": "first", text: FIRST_LINE }),
      el("p", { class: "small muted", "data-connect": "write-line", text: WRITE_LINE }),
      el("label", { class: "opt" }, [el("span", { text: QUESTION + " " }), what]),
      el("label", { class: "opt" }, [el("span", { text: "How it runs: " }), way]),
      portPart, commandPart, folderPart, el("div", { class: "row" }, [start]), line, pickBox, cardBox, el("div", { class: "row" }, [goOn]));
    return t.node;
  }

  const api = { FIRST_LINE: FIRST_LINE, QUESTION: QUESTION, WAYS: WAYS, PORT_LINE: PORT_LINE, WRITE_LINE: WRITE_LINE, NEED_WHAT: NEED_WHAT,
                COMMAND_LINE: COMMAND_LINE, FOLDER_LINE: FOLDER_LINE,
                PICK_HELP: PICK_HELP, KEEP_ONLY: KEEP_ONLY, UNSURE: UNSURE, LOOK_AGAIN: LOOK_AGAIN, ENDS: ENDS,
                ACTIVE: ACTIVE, startBody: startBody, stepBody: stepBody, replyView: replyView, block: block };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.PuffConnect = api;
})(typeof window !== "undefined" ? window : this);
