/* Harvested from PuffPAIBuildBot@774e27a4:dashboard/app/dashboard/developer/_components/AddYourOwn.tsx (adapted): the
 * program and desktop app cards, as one tile with v2's plain classes.
 *
 * "A program on this computer" on Developer (D16, D138). PROPOSED, not tested by the owner.
 * D234: each added program's row says what her bot can and cannot do with it now, and right after an Add, what that
 * gave her and one thing to say in chat.
 * Routes: GET and POST /v1/programs, GET /v1/programs/look (D208), DELETE and PATCH /v1/programs/<id>,
 * POST /v1/programs/<id>/launch.
 *
 * "Look at this computer" (D208): nothing on this computer is read until she presses it. The rows it finds stay on this
 * page; none is ticked, and each ticked one is added with its own POST /v1/programs, the same as one she types.
 *
 * The logic part (no DOM) runs under node too (tests/js/ownprograms.test.js); block() draws with window.Puff. */
(function (root) {
  "use strict";

  /* D211: the open row's first line, then what each kind may do, said before Add. */
  const FIRST_LINE = "Add a program you already use, by its name or its file.";
  const WHAT_LINE = "A command line tool: your bot reads its help, lists what it can do, and asks you before each run, unless you switch on Always allow.";
  const DESKTOP_LINE = "A program with a window, like Word or Excel: your bot can open it, and open your files in it. It asks you the first time it opens a file, and every time for a file that could run code.";
  /* Said before the first look when the Core gave no line of its own for this computer: the part before the button, and
   * the rest (with the found list, before Add the ticked ones, and under How this works). */
  const LOOK_BEFORE = "Your bot reads the names of programs on this computer and checks a short list of well-known tools. It runs nothing, and the list stays on this computer.";
  const LOOK_REST = "Nothing is added until you tick it and press Add the ticked ones. After that, your bot asks you before each run of a command line tool, unless you switch on Always allow for it, and asks the first time it opens files in a program with a window (every time for a file that could run code, like a script, a web page or an Office file).";
  const LOOK_LINE = LOOK_BEFORE + " " + LOOK_REST;
  const LOOK_END = "the list stays on this computer.";
  /* The Core's line for this computer, cut after "the list stays on this computer.": one line before the button, the rest kept. */
  function lookSplit(line) {
    const s = String(line || "").trim();
    const at = s.indexOf(LOOK_END);
    if (at < 0) return { before: s, rest: "" };
    return { before: s.slice(0, at + LOOK_END.length), rest: s.slice(at + LOOK_END.length).trim() };
  }
  /* D211: the row's short status, from GET /v1/programs. */
  function statusOf(programs) {
    const n = Array.isArray(programs) ? programs.length : 0;
    return n ? n + " added" : "None added";
  }
  /* A found row whose name trips Drawbridge's screen (the Core says why in `flag`): it is added only under her own name. */
  const FLAG_LINE = "This name can't be its name here: {why}. Type your own name for it.";
  const NEED_NAME = "Type your own name for it first.";
  /* A row whose shortcut carried extra settings (arguments): they are not kept. */
  const ARGS_LINE = "Its shortcut had extra settings. Your bot keeps the program without them.";
  /* D234: so opening it may not open what the shortcut did (a web app's shortcut starts the browser with settings). */
  const ARGS_AFTER = "{name}'s shortcut had extra settings your bot does not keep, so opening {name} may not open what the shortcut did.";
  /* D234: what her bot can and cannot do with one program now, from its kind as the Core reports it (and whether its
   * file is still there, `here`). The Core's own note for a command shell, whose help it never runs. */
  const SHELL_HELP = "A command shell: BuildBot passes it one command at a time.";
  const CONNECT_LINE = "To have your bot read or do things inside a program, it needs a connection: use Connect, the first row of this section. Some programs can't be connected yet.";
  function nameOf(p) { return String((p && p.name) || "this program"); }
  function batch(p) { return /\.(bat|cmd)$/i.test(String((p && p.path) || "")); }
  function canLine(p) {
    const name = nameOf(p);
    if (p && p.here === false) return "Your bot can't find " + name + " at its place any more, so it can't start it. Add it again, or remove it.";
    if (p && p.kind === "desktop") {
      return "Your bot can open " + name + ", and open files from your folders in it. It cannot see or read what is inside " + name + ", and it cannot click or type in it.";
    }
    const n = Array.isArray(p && p.commands) ? p.commands.length : 0;
    const help = String((p && p.help) || "");
    const read = n ? "Your bot read its help and lists " + n + (n === 1 ? " thing" : " things") + " it can do."
      : help === SHELL_HELP ? "It is a command shell, so your bot did not run its help."
      : help ? "Your bot read its help." : "Your bot has no help text for it.";
    const ask = batch(p) ? "It asks you before each run (Always allow can't be on for a batch file)."
      : p && p.always_allow === true ? "Always allow is on, so a plain run of it does not ask you."
      : "It asks you before each run, unless you switch on Always allow.";
    return read + " In chat it can run " + name + " for you. " + ask;
  }
  /* One thing she can say in chat that really works for that kind: open_in_program for a window, run_command for a tool. */
  function sayLine(p) {
    if (p && p.kind === "desktop") return 'Say "open ' + nameOf(p) + '" in chat.';
    const word = String((p && p.command) || "");
    if (!word || batch(p) || String(p.help || "") === SHELL_HELP) return "";
    return 'Say "run ' + word + ' --help" in chat.';
  }
  const NONE_TICKED = "Tick the ones you want first.";
  const FILTER_FROM = 20;

  /* Which field the words go in: anything with a slash is a path, anything else a name on this computer's PATH. */
  function addBody(kind, what, name) {
    const v = String(what || "").trim();
    const body = /[\\/]/.test(v) ? { kind: kind, path: v } : { kind: kind, command: v };
    if (name) body.name = String(name);
    return body;
  }

  /* One row as what the tile draws. A desktop program has Open; a command line one has the Always allow switch. */
  function rowView(p) {
    const desktop = p.kind === "desktop";
    return { id: p.id, name: String(p.name || ""), where: String(p.path || p.command || ""), kindWords: desktop ? "Has a window" : "Command line",
             open: desktop, canAlways: !desktop, always: p.always_allow === true,
             commands: (Array.isArray(p.commands) ? p.commands : []).slice(0, 12).map(function (c) { return String((c && c.command) || ""); }).filter(Boolean) };
  }

  /* What a look found, as the page groups it, and the one line about what was left out. */
  function lookGroups(found) {
    const f = found || {};
    const rows = (Array.isArray(f.rows) ? f.rows : []).filter(function (r) { return r && r.name && r.path && (r.kind === "desktop" || r.kind === "cli"); })
      .map(function (r) { return { name: String(r.name), kind: r.kind, path: String(r.path), added: r.added === true,
                                   flagged: !!r.flag, flag: r.flag ? String(r.flag) : "", args: r.args === true }; });
    const notes = [];
    if (f.capped) notes.push("Your bot stopped at " + (f.max || rows.length) + " programs, so some are not shown.");
    if (f.stopped) notes.push("Your bot stopped looking after " + (f.seconds || "a few") + " seconds, so some may not be shown.");
    if (!rows.length) notes.push("Your bot found no programs here that it can offer.");
    return { desktop: rows.filter(function (r) { return r.kind === "desktop"; }), cli: rows.filter(function (r) { return r.kind === "cli"; }),
             count: rows.length, filter: rows.length > FILTER_FROM, note: notes.join(" ") };
  }

  /* Does a found row match what she typed in the filter? Every word, in its name or its place. */
  function lookMatch(row, words) {
    const hay = (String(row.name || "") + " " + String(row.path || "")).toLowerCase();
    return String(words || "").toLowerCase().split(/\s+/).filter(Boolean).every(function (w) { return hay.indexOf(w) >= 0; });
  }

  /* What she reads after "Add the ticked ones": what was added, what was not and why, and the rules that now apply. */
  /* D234: each done one is the Core's row (name, kind, command, help, commands): what that gives her, one example to say
   * in chat, and for a program with a window, where to go for more than opening it. */
  function addedLine(done, failed) {
    const ok = done || [], bad = failed || [];
    if (!ok.length && !bad.length) return NONE_TICKED;
    const parts = [];
    const names = function (list) { const n = list.map(nameOf); return n.length > 1 ? n.slice(0, -1).join(", ") + " and " + n[n.length - 1] : n.join(""); };
    if (ok.length) parts.push("Added: " + ok.map(nameOf).join(", ") + ".");
    if (bad.length) parts.push("Not added: " + bad.map(function (b) { return b.name + " (" + b.error + ")"; }).join(", ") + ".");
    const win = ok.filter(function (d) { return d.kind === "desktop"; }), cli = ok.filter(function (d) { return d.kind !== "desktop"; });
    if (win.length) parts.push("Your bot can now open " + names(win) + ", and open files from your folders in " + (win.length > 1 ? "them" : "it") + ", asking you the first time.");
    if (cli.length) parts.push("Your bot can now run " + names(cli) + " for you in chat, asking you before each run unless you switch on Always allow.");
    ok.filter(function (d) { return d.args === true; }).forEach(function (d) { parts.push(ARGS_AFTER.replace(/\{name\}/g, nameOf(d))); });
    const say = ok.map(sayLine).filter(Boolean)[0];
    if (say) parts.push(say);
    if (win.length) parts.push(CONNECT_LINE);
    return parts.join(" ");
  }

  /* opts.frame: what to draw it in (the Developer page's row, D211); a tile when not given. */
  function block(opts) {
    const P = root.Puff, el = P.el, clear = P.clear;
    opts = opts || {};
    const t = (opts.frame || P.tile)({ id: "own-programs", icon: "terminal", title: "A program on this computer" });
    const hn = opts.frame ? "h4" : "h3";                // under a row's own h3 heading, its parts are h4
    const list = el("div", { "data-own": "list" }), said = el("p", { class: "small", "data-own": "said" });
    const what = el("input", { type: "text", placeholder: "ffmpeg, or the program's full path", autocomplete: "off", spellcheck: "false", "aria-label": "The program's name or full path" });
    const kind = el("select", { "data-own": "kind", "aria-label": "What kind of program" }, [el("option", { value: "cli", text: "Command line" }), el("option", { value: "desktop", text: "Has a window" })]);
    const lookLine = el("p", { class: "small", "data-own": "look-line", text: LOOK_BEFORE });
    const lookMore = el("p", { "data-own": "look-more", text: LOOK_REST });
    const found = el("div", { "data-own": "found" });
    let looked = false;

    async function act(promise, done) {
      const r = await promise;
      said.textContent = r.status >= 400 || r.status === 0 ? P.said(r) : (r.data && r.data.warning) || done;
      if (r.status === 200) draw(said.textContent);
    }

    function rowEl(p) {
      const v = rowView(p);
      const parts = [el(hn, { text: v.name }), el("p", { class: "small", "data-own": "can", text: canLine(p) }),
        el("p", { class: "small muted", text: v.kindWords + ": " + v.where })];
      if (v.commands.length) parts.push(el("p", { class: "small muted", text: v.commands.join(", ") }));
      const buttons = el("div", { class: "row" });
      if (v.canAlways) {
        const box = el("input", { type: "checkbox", role: "switch", checked: v.always, "data-own": "always" });
        box.addEventListener("change", () => act(P.api("PATCH", "/v1/programs/" + encodeURIComponent(v.id), { always_allow: box.checked }),
          box.checked ? "Always allow is on for " + v.name + "." : "Always allow is off for " + v.name + "."));
        buttons.append(el("label", { class: "opt" }, [box, el("span", { text: "Always allow this program" })]));
      }
      if (v.open) buttons.append(el("button", { "data-own": "open", text: "Open", on: { click: () => act(P.api("POST", "/v1/programs/" + encodeURIComponent(v.id) + "/launch", {}), "Opening " + v.name + ".") } }));
      buttons.append(el("button", { "data-own": "remove", text: "Remove", on: { click: () => act(P.api("DELETE", "/v1/programs/" + encodeURIComponent(v.id)), "Removed " + v.name + ".") } }));
      parts.push(buttons);
      return el("div", { class: "dev-sub", "data-own-row": v.id }, parts);
    }

    async function draw(line) {
      const r = await P.api("GET", "/v1/programs");
      if (r.status !== 200) { if (t.status) t.status("Can't tell"); clear(list).append(el("p", { class: "fail", text: P.said(r) })); return; }
      const mine = r.data.programs || [];
      clear(list).append(...mine.map(rowEl));
      if (mine.some(function (p) { return p.kind === "desktop"; })) list.append(el("p", { class: "small muted", "data-own": "connect-line", text: CONNECT_LINE }));
      if (t.status) t.status(statusOf(r.data.programs));
      if (r.data.look_line && !looked) {
        const cut = lookSplit(r.data.look_line);
        lookLine.textContent = cut.before;
        if (cut.rest) lookMore.textContent = cut.rest;
      }
      if (line) said.textContent = line;
    }

    /* The found rows, grouped, each with its own tick (none ticked), a filter when the list is long, and one Add. */
    function showFound(g) {
      looked = true;
      const ticks = [];
      const out = [];
      if (g.note) out.push(el("p", { class: "small muted", "data-own": "look-note", text: g.note }));
      const rowsOf = [];
      const filter = g.filter ? el("input", { type: "text", placeholder: "Filter the list", autocomplete: "off", spellcheck: "false", "data-own": "look-filter", "aria-label": "Filter the list" }) : null;
      if (filter) out.push(filter);
      [["Programs with a window", g.desktop], ["Command line tools", g.cli]].forEach(function (pair) {
        if (!pair[1].length) return;
        out.push(el(hn, { text: pair[0] }));
        pair[1].forEach(function (r) {
          const where = el("span", { class: "small muted", text: " " + r.path });
          let item;
          if (r.added) item = el("p", { "data-own": "look-added" }, [el("span", { text: r.name }), where, el("span", { class: "small", text: " Added already." })]);
          else {
            const box = el("input", { type: "checkbox", "data-own": "tick" });
            const own = r.flagged ? el("input", { type: "text", placeholder: "Your name for it", autocomplete: "off", spellcheck: "false", "data-own": "look-name", "aria-label": "Your name for it" }) : null;
            ticks.push({ box: box, row: r, own: own });
            const kids = [box, el("span", { text: r.name }), where];
            if (r.args) kids.push(el("span", { class: "small muted", "data-own": "look-args", text: " " + ARGS_LINE }));
            if (own) kids.push(el("span", { class: "small fail", "data-own": "look-flag", text: " " + FLAG_LINE.replace("{why}", r.flag) }), own);
            item = el("label", { class: "opt", "data-own": "look-row" }, kids);
          }
          rowsOf.push({ node: item, row: r });
          out.push(item);
        });
      });
      if (filter) filter.addEventListener("input", function () { rowsOf.forEach(function (x) { x.node.hidden = !lookMatch(x.row, filter.value); }); });
      if (ticks.length) {
        out.push(el("p", { class: "small muted", "data-own": "look-rules", text: lookMore.textContent }));   // what Add means, before it
        const addAll = el("button", { class: "primary", "data-own": "add-ticked", text: "Add the ticked ones" });
        addAll.addEventListener("click", async function () {
          const chosen = ticks.filter(function (x) { return x.box.checked; });
          if (!chosen.length) { said.textContent = NONE_TICKED; return; }
          addAll.disabled = true;
          const done = [], failed = [];
          for (const x of chosen) {             // one program per call: every check on an added program still applies
            const ownName = x.own ? String(x.own.value || "").trim() : "";
            if (x.own && !ownName) { failed.push({ name: x.row.name, error: NEED_NAME }); continue; }
            const r = await P.api("POST", "/v1/programs", addBody(x.row.kind, x.row.path, x.own ? ownName : x.row.name));
            if (r.status === 200) { done.push(Object.assign({ name: x.row.name, kind: x.row.kind }, (r.data && r.data.program) || {}, { args: x.row.args })); x.row.added = true; }
            else failed.push({ name: x.row.name, error: P.said(r) });
          }
          addAll.disabled = false;
          showFound(g);
          draw(addedLine(done, failed));
        });
        out.push(addAll);
      }
      clear(found).append(...out);
    }

    const lookBtn = el("button", { "data-own": "look", text: "Look at this computer" });
    lookBtn.addEventListener("click", async function () {
      lookBtn.disabled = true;
      said.textContent = "Looking at this computer. This takes a few seconds.";
      const r = await P.api("GET", "/v1/programs/look");
      lookBtn.disabled = false;
      if (r.status !== 200) { said.textContent = P.said(r); return; }
      said.textContent = "";
      lookLine.hidden = true;
      showFound(lookGroups(r.data));
    });

    const add = el("button", { class: "primary", "data-own": "add", text: "Add", on: { click: async () => {
      const r = await P.api("POST", "/v1/programs", addBody(kind.value, what.value));
      if (r.status !== 200) { said.textContent = P.said(r); return; }
      what.value = "";
      draw(addedLine([r.data.program], []) + (r.data.note ? " " + r.data.note : ""));
    } } });
    const pick = P.pickPath ? el("button", { "data-own": "pick", text: "Pick a file", on: { click: async () => {
      const path = await P.pickPath("file", said);
      if (path) what.value = path;
    } } }) : null;
    /* D211: the programs she added first, then how to add one (what each kind may do, said before Add), then the look:
     * one line before its button, the rest with what it found and under How this works. */
    t.body.append(el("p", { class: "small", "data-own": "first", text: FIRST_LINE }), list,
      el("p", { class: "small muted", text: WHAT_LINE }), el("p", { class: "small muted", text: DESKTOP_LINE }),
      el("div", { class: "row" }, [what, kind, pick, add]), said,
      el(hn, { text: "Look at this computer" }), lookLine, el("div", { class: "row" }, [lookBtn]), found,
      el("details", { class: "dev-how" }, [el("summary", { text: "How this works" }), lookMore]));
    draw();
    return t.node;
  }

  const api = { FIRST_LINE: FIRST_LINE, WHAT_LINE: WHAT_LINE, DESKTOP_LINE: DESKTOP_LINE, LOOK_LINE: LOOK_LINE, LOOK_BEFORE: LOOK_BEFORE, LOOK_REST: LOOK_REST,
                NONE_TICKED: NONE_TICKED, CONNECT_LINE: CONNECT_LINE, SHELL_HELP: SHELL_HELP, ARGS_AFTER: ARGS_AFTER,
                canLine: canLine, sayLine: sayLine,
                FLAG_LINE: FLAG_LINE, NEED_NAME: NEED_NAME, ARGS_LINE: ARGS_LINE,
                addBody: addBody, rowView: rowView, lookGroups: lookGroups, lookMatch: lookMatch, lookSplit: lookSplit, statusOf: statusOf, addedLine: addedLine, block: block };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.PuffOwnPrograms = api;
})(typeof window !== "undefined" ? window : this);
