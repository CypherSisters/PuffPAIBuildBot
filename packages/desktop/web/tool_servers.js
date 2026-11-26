/* The "Add my own tool" block on Developer > Brain (D137): an outside MCP tool server by its web address.
 * Routes: GET/POST /v1/tools/servers, DELETE /v1/tools/servers/<id>, POST /v1/tools/servers/<id>/refresh.
 *
 * A password is read from its box once, sent in the POST body only, and the box is cleared after the send. It is never
 * kept here, never put in an address, and the Core never sends it back (only "has_password").
 *
 * NOTHING HERE GRANTS. A server off this computer waits for the Bridge's address card: the Core's reply carries it and
 * P.consentInline shows it, the same card as on Your turn. After her Yes, Refresh connects.
 *
 * Every word from the Core, and a server's name above all, goes on the page as text. This file never writes HTML.
 *
 * The logic part (no DOM) runs under node too (tests/js/tool_servers.test.js); block() draws with window.Puff. */
(function (root) {
  "use strict";

  const TITLE = "Add my own tool";
  const WHAT_LINE = "Add an MCP tool server: one at a web address, or a program on this computer that starts one. Its tools then show up for the brain. Any password or key goes into your vault.";
  const ADDRESS_HELP = "Its web address, like http://127.0.0.1:8000/mcp. One on your home network or the internet also needs your Yes on the Bridge page. BuildBot connects to it first and keeps it only if it answers.";
  const NONE_LINE = "No tool servers added yet.";
  const ADD = "Add this tool server";
  /* D170: a program on this computer becomes a small tool package, with its own Yes card naming the exact program. */
  const CHOICES = [["web", "A web address"], ["program", "A program on this computer"], ["paste", "Paste a config"]];
  const PROGRAM_HELP = "The program that starts the server, and its arguments, the same as in other AI apps. BuildBot starts it with no shell. Before anything runs, a Yes card shows the exact program. It runs as you, so it can read your files.";
  const SETTINGS_HELP = "Settings (optional). A value that looks like a key, or might be one, goes into your vault, never into a file. Your vault must be open for that.";
  const PASTE_HELP = "Paste the mcpServers part of another AI app's config. BuildBot reads it as text and runs nothing. Tick the servers you want; each gets its own Yes card.";
  const ADD_PROGRAM = "Add this program";
  const SHOW_SERVERS = "Show the servers in it";
  const ADD_TICKED = "Add the ticked ones";
  const NAME_RE = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;

  /* What she typed, checked before it is sent. The Core checks it all again, and only the Core decides. */
  function formProblem(f) {
    if (!String(f.name || "").trim()) return "Give it a short name.";
    const address = String(f.address || "").trim();
    if (!address) return "Type its web address.";
    if (!/^https?:\/\//i.test(address)) return "Give a web address that starts with http:// or https://.";
    return "";
  }

  /* The body for POST: the name, the address, and the password only when one was typed. */
  function formBody(f) {
    const body = { name: String(f.name || "").trim(), address: String(f.address || "").trim() };
    const password = String(f.password || "").trim();
    if (password) body.password = password;
    return body;
  }

  /* A program on this computer (D170): checked before it is sent. The Core checks it all again, and only the Core decides. */
  function programProblem(f) {
    if (!String(f.name || "").trim()) return "Give it a short name.";
    const command = String(f.command || "").trim();
    if (!command) return "Type the program, like npx.";
    if (/[|&;<>$`"'\r\n]/.test(command)) return "Give the program on its own, with no shell characters. A path with spaces is fine. Put each argument on its own line below.";
    const bad = (f.settings || []).find((s) => String(s.name || "").trim() && !NAME_RE.test(String(s.name).trim()));
    if (bad) return "A setting's name is letters, digits and _, starting with a letter.";
    return "";
  }

  /* The body for POST: one argument per line, each as typed (no splitting, no shell); settings by name. */
  function programBody(f) {
    const args = String(f.args || "").split("\n").map((a) => a.replace(/\r$/, "")).filter((a) => a.trim() !== "");
    const body = { name: String(f.name || "").trim(), command: String(f.command || "").trim(), args: args };
    const env = {};
    (f.settings || []).forEach((s) => { const n = String(s.name || "").trim(); if (n) env[n] = String(s.value || ""); });
    if (Object.keys(env).length) body.env = env;
    return body;
  }

  /* One row of a pasted config, from the Core's reply: never a setting's value, only names. */
  function pasteRowView(r) {
    const kind = r.kind === "program" ? "program" : r.kind === "web" ? "web" : "unknown";
    const kept = Array.isArray(r.kept_in_vault) ? r.kept_in_vault.map(String) : [];
    return {
      name: String(r.name || ""), kind: kind,
      what: kind === "program" ? String(r.program || "") : kind === "web" ? String(r.address || "") : "",
      kindWord: kind === "program" ? "A program on this computer" : kind === "web" ? "A web address" : "Not a server BuildBot knows",
      vault: kept.length ? "Kept in your vault: " + kept.join(", ") : "",
      problem: String(r.problem || ""),
      can: !r.problem && kind !== "unknown",
    };
  }

  /* One row from GET /v1/tools/servers, in her words. The fixed words here never come from a reply. */
  function rowView(r) {
    const ready = r.state === "ready";
    const n = Number.isFinite(r.tool_count) ? r.tool_count : (Array.isArray(r.tools) ? r.tools.length : 0);
    return {
      id: String(r.id || ""),
      name: String(r.name || r.id || ""),
      address: String(r.address || ""),
      url: String(r.url || ""),
      where: String(r.where_said || ""),
      tools: n,
      toolsWord: n + (n === 1 ? " tool" : " tools"),
      password: r.has_password === true,
      state: ready ? "ready" : "waiting",
      stateWord: ready ? "Ready" : "Waiting",
      line: String(r.line || ""),
    };
  }

  /* What a POST answered: the card to show, or only a line. */
  function replyView(reply) {
    const d = reply && reply.data && typeof reply.data === "object" ? reply.data : {};
    const ok = !!reply && reply.status >= 200 && reply.status < 300;
    return { ok: ok, consentId: ok && typeof d.consent_id === "string" ? d.consent_id : "", line: String(d.line || d.error || (ok ? "" : "That did not work.")) };
  }

  function drawRow(P, row, redraw) {
    const v = rowView(row);
    const el = P.el;
    const said = el("p", { class: "small", "data-server": "said" });
    const cardBox = el("div", { "data-server": "card" });
    const remove = el("button", { class: "link", "data-server": "remove", on: { click: async () => {
      remove.disabled = true;
      const x = await P.api("DELETE", "/v1/tools/servers/" + encodeURIComponent(v.id));
      remove.disabled = false;
      if (x.status !== 200) { said.textContent = P.said(x, "That was not removed."); return; }
      redraw(x.data && x.data.line ? String(x.data.line) : "Removed.");
    } } }, ["Remove"]);
    const refresh = el("button", { class: "link", "data-server": "refresh", on: { click: async () => {
      refresh.disabled = true;
      const x = await P.api("POST", "/v1/tools/servers/" + encodeURIComponent(v.id) + "/refresh");
      refresh.disabled = false;
      const r = replyView(x);
      if (x.status === 200) { redraw(r.line); return; }
      said.textContent = r.line;
      if (r.consentId) { P.clear(cardBox); P.consentInline(cardBox, r.consentId, () => redraw()); }
    } } }, ["Refresh"]);
    return el("div", { "data-server-row": v.id, "data-server-state": v.state }, [
      el("h3", { text: v.name }),
      el("p", { class: "small" }, [el("b", { text: v.address }), ", ", el("span", { "data-server": "where", text: v.where }), ", ",
        el("span", { "data-server": "tools", text: v.toolsWord }), v.password ? ", its password is in your vault" : ""]),
      el("p", { class: "now" }, [el("b", { "data-server": "state", text: v.stateWord + ". " }), v.line]),
      el("div", { class: "row" }, [refresh, remove]), said, cardBox]);
  }

  /* The form: a name, a web address, a password if it needs one. A server off this computer shows its Yes card here. */
  function form(P, done) {
    const el = P.el;
    const name = el("input", { type: "text", "aria-label": "Name", placeholder: "my_tools", autocomplete: "off", spellcheck: "false", maxlength: "60" });
    const address = el("input", { class: "grow", type: "text", "aria-label": "Web address", placeholder: "http://127.0.0.1:8000/mcp", autocomplete: "off", spellcheck: "false", maxlength: "300" });
    const password = el("input", { type: "password", "aria-label": "Password, if it needs one", placeholder: "Password, if it needs one", autocomplete: "off", spellcheck: "false", maxlength: "4096" });
    const said = el("p", { class: "small", "data-server": "form-said" });
    const cardBox = el("div", { "data-server": "card" });
    const go = el("button", { class: "primary", type: "submit" }, [P.icon("add"), ADD]);
    const f = el("form", { autocomplete: "off", "data-server": "form" }, [el("p", { class: "small muted", text: ADDRESS_HELP }),
      el("div", { class: "row" }, [name, address]), el("div", { class: "row" }, [password]), el("div", { class: "row" }, [go]), said, cardBox]);
    f.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const given = { name: name.value, address: address.value, password: password.value };
      password.value = "";                           // read once: the box is empty again before anything is sent
      const problem = formProblem(given);
      said.textContent = problem;
      if (problem) { given.password = ""; return; }
      P.clear(cardBox);
      go.disabled = true;
      const body = formBody(given);
      given.password = "";
      const r = await P.api("POST", "/v1/tools/servers", body);
      delete body.password;
      go.disabled = false;
      const v = replyView(r);
      said.textContent = v.line;
      if (!v.ok) return;
      name.value = "";
      address.value = "";
      done();
      if (v.consentId) P.consentInline(cardBox, v.consentId, () => done());
    });
    return f;
  }

  /* A program on this computer: name, program, one argument per line, optional settings (each value in a password box). */
  function programForm(P, done) {
    const el = P.el;
    const name = el("input", { type: "text", "aria-label": "Name", placeholder: "my_files", autocomplete: "off", spellcheck: "false", maxlength: "60" });
    const command = el("input", { type: "text", "aria-label": "Program", placeholder: "npx", autocomplete: "off", spellcheck: "false", maxlength: "260" });
    const args = el("textarea", { class: "ts-lines", rows: "3", "aria-label": "Arguments, one per line", placeholder: "-y\n@modelcontextprotocol/server-filesystem\nC:\\Users\\you\\Documents", spellcheck: "false" });
    const rows = el("div", { "data-server": "settings" });
    const settings = [];
    function addSetting() {
      const n = el("input", { type: "text", "aria-label": "Setting name", placeholder: "API_KEY", autocomplete: "off", spellcheck: "false", maxlength: "64" });
      const v = el("input", { type: "password", "aria-label": "Setting value", placeholder: "Its value", autocomplete: "off", spellcheck: "false", maxlength: "4096" });
      settings.push({ n: n, v: v });
      rows.appendChild(el("div", { class: "row" }, [n, v]));
    }
    const more = el("button", { class: "link", "data-server": "add-setting", on: { click: () => addSetting() } }, ["Add a setting"]);
    const said = el("p", { class: "small", "data-server": "program-said" });
    const cardBox = el("div", { "data-server": "card" });
    const go = el("button", { class: "primary", type: "submit" }, [P.icon("add"), ADD_PROGRAM]);
    const f = el("form", { autocomplete: "off", "data-server": "program-form" }, [el("p", { class: "small muted", text: PROGRAM_HELP }),
      el("div", { class: "row" }, [name, command]), args, el("p", { class: "small muted", text: SETTINGS_HELP }), rows,
      el("div", { class: "row" }, [more]), el("div", { class: "row" }, [go]), said, cardBox]);
    f.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const given = { name: name.value, command: command.value, args: args.value,
        settings: settings.map((s) => ({ name: s.n.value, value: s.v.value })) };
      settings.forEach((s) => { s.v.value = ""; });   // read once: the value boxes are empty before anything is sent
      const problem = programProblem(given);
      said.textContent = problem;
      if (problem) { given.settings = []; return; }
      P.clear(cardBox);
      go.disabled = true;
      const body = programBody(given);
      given.settings = [];
      const r = await P.api("POST", "/v1/tools/servers", body);
      delete body.env;
      go.disabled = false;
      const v = replyView(r);
      said.textContent = v.line;
      if (!v.ok) return;
      name.value = ""; command.value = ""; args.value = "";
      settings.forEach((s) => { s.n.value = ""; });
      if (v.consentId) P.consentInline(cardBox, v.consentId, () => done());
    });
    return f;
  }

  /* Paste a config: the Core reads it (JSON only) and lists its servers; she ticks some; each ticked one gets its card. */
  function pasteForm(P, done) {
    const el = P.el;
    const text = el("textarea", { class: "ts-lines ts-paste", rows: "6", "aria-label": "A config to paste", spellcheck: "false",
      placeholder: "{\"mcpServers\": {\"files\": {\"command\": \"npx\", \"args\": [\"-y\", \"some-server\"]}}}" });
    const found = el("div", { "data-server": "found" });
    const said = el("p", { class: "small", "data-server": "paste-said" });
    const cards = el("div", { "data-server": "cards" });
    let ticks = [];
    const add = el("button", { class: "primary", "data-server": "add-ticked", hidden: true, on: { click: async () => {
      const pick = ticks.filter((x) => x.box.checked).map((x) => x.name);
      if (!pick.length) { said.textContent = "Tick at least one server."; return; }
      add.disabled = true;
      const r = await P.api("POST", "/v1/tools/servers/import", { text: text.value, pick: pick });
      add.disabled = false;
      if (r.status !== 200) { said.textContent = P.said(r, "That did not work."); return; }
      const results = r.data && Array.isArray(r.data.results) ? r.data.results : [];
      P.clear(cards);
      said.textContent = results.map((x) => String(x.name || "") + ": " + String(x.line || x.error || "")).join(" ");
      if (results.some((x) => x.status >= 200 && x.status < 300)) { text.value = ""; P.clear(found); ticks = []; add.hidden = true; done(); }
      results.forEach((x) => { if (typeof x.consent_id === "string" && x.consent_id) {
        const box = el("div", { "data-server": "card" });
        cards.appendChild(box);
        P.consentInline(box, x.consent_id, () => done());
      } });
    } } }, [P.icon("add"), ADD_TICKED]);
    const show = el("button", { "data-server": "show-servers", on: { click: async () => {
      P.clear(found); P.clear(cards); ticks = []; add.hidden = true;
      if (!text.value.trim()) { said.textContent = "Paste a config first."; return; }
      const r = await P.api("POST", "/v1/tools/servers/import", { text: text.value });
      if (r.status !== 200) { said.textContent = P.said(r, "That is not a config BuildBot can read."); return; }
      const rows = r.data && Array.isArray(r.data.servers) ? r.data.servers.map(pasteRowView) : [];
      said.textContent = rows.length + (rows.length === 1 ? " server found." : " servers found.");
      rows.forEach((v) => {
        const box = el("input", { type: "checkbox", "aria-label": "Add " + v.name, disabled: !v.can });
        if (v.can) ticks.push({ name: v.name, box: box });
        found.appendChild(el("label", { class: "ts-found", "data-server-found": v.kind }, [box,
          el("span", {}, [el("b", { text: v.name }), " ", el("span", { class: "small muted", text: v.kindWord })]),
          el("span", { class: "small", text: v.what }), el("span", { class: "small", text: v.vault }),
          el("span", { class: "small", text: v.problem })]));
      });
      add.hidden = !ticks.length;
    } } }, [SHOW_SERVERS]);
    return el("div", { "data-server": "paste-form" }, [el("p", { class: "small muted", text: PASTE_HELP }), text,
      el("div", { class: "row" }, [show]), found, el("div", { class: "row" }, [add]), said, cards]);
  }

  /* ---- the block (DOM, with window.Puff) ---- */
  function block(given) {
    const P = given || root.Puff, el = P.el;
    const t = P.tile({ id: "tool-servers", icon: "extension", title: TITLE, wide: true });
    const list = el("div", { "data-server": "list" });
    const note = el("p", { class: "small", "data-server": "note" });
    const formBox = el("div");
    let drawn = false;
    async function draw(line) {
      const r = await P.api("GET", "/v1/tools/servers");
      P.clear(list);
      note.textContent = line || "";
      if (P.missing(r)) { list.appendChild(P.later("the tool servers route (GET /v1/tools/servers)")); return; }
      if (r.status !== 200) { note.textContent = P.said(r); return; }
      const d = r.data && typeof r.data === "object" ? r.data : {};
      const rows = Array.isArray(d.servers) ? d.servers : [];
      rows.forEach((row) => list.appendChild(drawRow(P, row, draw)));
      if (!rows.length) list.appendChild(el("p", { class: "small muted", text: NONE_LINE }));
      if (!drawn) {                                  // once: a redraw never takes away the card or what she is typing
        drawn = true;
        const forms = { web: form(P, () => draw()), program: programForm(P, () => draw()), paste: pasteForm(P, () => draw()) };
        const buttons = CHOICES.map(([key, label]) => el("button", { class: "ts-choice", "data-server-choice": key,
          "aria-pressed": key === "web" ? "true" : "false", on: { click: () => pick(key) } }, [label]));
        function pick(key) {
          buttons.forEach((b) => b.setAttribute && b.setAttribute("aria-pressed", b.getAttribute && b.getAttribute("data-server-choice") === key ? "true" : "false"));
          Object.entries(forms).forEach(([k, f]) => { f.hidden = k !== key; });
        }
        pick("web");
        formBox.append(el("div", { class: "row ts-choices", role: "group", "aria-label": "What to add" }, buttons), forms.web, forms.program, forms.paste);
      }
    }
    t.body.append(el("p", { class: "small muted", text: WHAT_LINE }), list, note, formBox);
    draw();
    return t.node;
  }

  const api = { TITLE: TITLE, WHAT_LINE: WHAT_LINE, ADD: ADD, ADD_PROGRAM: ADD_PROGRAM, SHOW_SERVERS: SHOW_SERVERS, CHOICES: CHOICES,
    formProblem: formProblem, formBody: formBody, programProblem: programProblem, programBody: programBody,
    pasteRowView: pasteRowView, rowView: rowView, replyView: replyView, block: block };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.PuffToolServers = api;
})(typeof window !== "undefined" ? window : this);
