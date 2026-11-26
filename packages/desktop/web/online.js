/* D179: "go online" with its consent text (GET /v1/bridge `online`, zone3.bridge.online_consent), drawn into *box*.
 * Shared by the window and the Desktop: both load this file and hand goOnline to the pages (P.goOnline), so the
 * Bridge page and Home's offline banner work the same in both. It draws with window.Puff.
 * Her click on Yes is the answer, through setup's own going-online step (POST /v1/wizard/bridge): it opens the
 * Bridge, turns on Toolsmith's search and keeps her Yes with these words. Nothing here answers for her.
 * *o*: { lead (a line before the words), again (look again after: POST /v1/wizard/find), after(), no (her No) }. */
(function (root) {
  "use strict";

  const ONLINE_STEP = "bridge";                 // setup's going-online step (POST /v1/wizard/{step})
  function goOnline(box, view, o) {
    const P = root.Puff, el = P.el, clear = P.clear, api = P.api, said = P.said;
    o = o || {};
    const c = (view && view.online) || {};
    const says = el("p", { class: "w-says", "data-online-says": "" });
    const every = el("ul", { class: "plan-places", "data-plan-places": "" }, (c.places || []).map((t) => el("li", { text: t })));
    every.hidden = true;
    const yes = el("button", { class: "primary", "data-online": "search", text: c.yes || "Yes, let it look", on: { click: async () => {
      yes.disabled = true;
      const r = await api("POST", "/v1/wizard/" + ONLINE_STEP, { answers: { posture: "search" }, renderer: "browser" });
      if (r.status !== 200 || !r.data || r.data.status !== "done") {
        yes.disabled = false;
        says.textContent = r.status === 200 && r.data ? (r.data.lines || []).concat(r.data.error ? [r.data.error] : []).join(" ") : said(r, "That did not work.");
        return;
      }
      if (o.again) await api("POST", "/v1/wizard/find", {});
      P.drawChips();
      if (o.after) o.after();
    } } });
    clear(box).append(...[o.lead ? el("p", { text: o.lead }) : null, el("b", { text: c.question || "" })]
      .concat((c.lines || []).map((t) => el("p", { class: "small", text: t })))
      .concat([el("button", { class: "link", text: "See every place", on: { click: () => { every.hidden = !every.hidden; } } }), every,
        el("div", { class: "row" }, [yes, o.no ? el("button", { "data-online": "closed", text: o.noText || c.no || "No, stay offline", on: { click: o.no } }) : null]),
        says]).filter(Boolean));
    return box;
  }

  const mod = { ONLINE_STEP: ONLINE_STEP, goOnline: goOnline };
  if (typeof module !== "undefined" && module.exports) module.exports = mod;
  else root.PuffOnline = mod;
})(typeof window !== "undefined" ? window : this);
