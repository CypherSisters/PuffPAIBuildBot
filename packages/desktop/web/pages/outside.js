/* Harvested from PuffPAIBuildBot@774e27a4:dashboard/app/dashboard/outside/page.tsx (adapted: the Bridge's outside
 * log, GET /v1/bridge/ledger, in plain words: who, which host, allowed or refused, and why). */
(function () {
  "use strict";
  const P = window.Puff, L = P.L, el = P.el, clear = P.clear;
  let only = "all";

  /* D179: Toolsmith's search as its own switch, right under the Bridge's, so it is not Developer-only. Off is at once
   * (narrowing). On asks her Yes on the search card (POST /v1/bridge/search), the same card the Developer page uses. */
  function searchRow(b, redraw) {
    const on = !!(b.switches || {})["toolsmith:search"];
    const says = el("p", { class: "small", "data-said": "search" });
    const cardBox = el("div");
    const btn = el("button", { "data-search-switch": on ? "on" : "off", text: on ? "Turn it off" : "Turn it on", on: { click: async () => {
      if (on) {
        const x = await P.api("POST", "/v1/bridge/search", { on: false });
        if (x.status !== 200) { says.textContent = P.said(x, "That did not work."); return; }
        redraw();
        return;
      }
      const x = await P.api("POST", "/v1/bridge/search", { on: true });
      if (x.status !== 202 || !x.data || !x.data.consent_id) { says.textContent = P.said(x, "That did not work."); return; }
      says.textContent = "Its Yes card is below, and on Your turn.";
      P.consentInline(cardBox, x.data.consent_id, (answer) => {
        if (answer !== "yes") { says.textContent = "Toolsmith's search stays off."; return; }
        redraw();
      });
    } } });
    return el("div", { class: "search-row", "data-search-row": "" }, [
      el("div", { class: "row" }, [el("span", { text: "Let Toolsmith search for apps and knowledge: " }), el("b", { text: on ? "On" : "Off" }), btn]),
      says, cardBox]);
  }

  async function draw(sec) {
    const [b, led] = await Promise.all([P.api("GET", "/v1/bridge"), P.api("GET", "/v1/bridge/ledger?limit=500"), P.loadRegistry()]);
    const head = P.tile({ icon: "public", title: "The Bridge", wide: true });
    if (b.status === 200) {
      const bv = L.bridgeView(b.data);           // D179: her setting, and what uses it now, in the Core's one set of words
      const redraw = () => { P.redraw("outside"); P.drawChips(); P.drawPrivate(); };
      head.head.appendChild(el("span", { class: "stat", "data-bridge-state": bv.open ? "open" : "closed", text: bv.open ? "OPEN" : "CLOSED" }));
      head.body.append(el("p", { "data-bridge-said": "", text: bv.text }));
      if (!bv.open && !(b.data.safe_mode || {}).on && b.data.online) {
        // D179: opening alone lets nothing through for a beginner (no app has a place yet), so the main button also
        // turns on Toolsmith's search, and its consent words say so. In safe mode the PIN path below stays.
        const box = el("div", { class: "online-box", "data-online-box": "" });
        box.hidden = true;
        const open = el("button", { class: "primary", "data-bridge-open": "", text: "Open the Bridge",
          on: { click: () => { box.hidden = false; open.remove(); } } });
        P.goOnline(box, b.data, { lead: "Opening the Bridge also lets Toolsmith look for apps and knowledge.", after: redraw,
                                  no: redraw, noText: "Keep it closed" });
        head.body.append(el("div", { class: "row" }, [open]), box);
      } else {
        const btn = await P.bridgeButton(b.data, redraw);
        if (btn) head.body.appendChild(el("div", { class: "row" }, [btn]));
      }
      head.body.appendChild(searchRow(b.data, redraw));
    } else head.body.appendChild(el("p", { class: "fail", text: P.said(b) }));

    const t = P.tile({ icon: "receipt_long", title: "What left your computer", wide: true });
    if (led.status !== 200 || !Array.isArray(led.data)) t.body.appendChild(el("p", { class: "fail", text: P.said(led) }));
    else {
      const all = led.data.map((x) => L.ledgerLine(x, P.names())).reverse();
      const shown = all.filter((x) => only === "all" || (only === "allowed" ? x.allowed === true : x.allowed === false));
      t.head.appendChild(el("span", { class: "stat", text: all.filter((x) => x.allowed === false).length + " REFUSED" }));
      // D218: is this log whole (its lines link and it is as long as BuildBot's sealed record says), from GET /v1/bridge.
      const c = b.status === 200 && b.data ? b.data.ledger_check : null;
      const D = window.PuffDev;
      t.body.appendChild(el("p", { class: "small" + (c && c.state === "whole" ? "" : " warn-t"), "data-ledger-check": c && c.state || "unknown",
        text: D ? D.logStat(c) + ". " + D.logLine(c) : "Can't tell whether this log is whole." }));
      t.body.appendChild(el("div", { class: "tabs" }, [["all", "Everything"], ["allowed", "Allowed"], ["refused", "Refused"]].map(([id, label]) =>
        el("button", { class: only === id ? "on" : "", on: { click: () => { only = id; draw(sec); } } }, [label]))));
      if (!shown.length) t.body.appendChild(el("p", { class: "empty", text: all.length ? "Nothing here with that filter." : "Nothing has tried to leave your computer yet." }));
      t.body.appendChild(el("ul", { class: "lines" }, shown.slice(0, 300).map((x) => el("li", {}, [
        el("span", { class: "dot " + (x.allowed === true ? "ok" : x.allowed === false ? "bad" : "") }),
        el("span", { class: "when", text: x.when.replace("T", " ").slice(0, 19) }), el("span", { text: x.text })]))));
    }
    clear(sec).appendChild(el("div", { class: "tiles" }, [head.node, t.node]));
  }

  P.on("egress.observed", () => P.redraw("outside"));
  P.on("bridge.posture", () => P.redraw("outside"));
  P.page("outside", { title: "The Bridge", draw });
})();
