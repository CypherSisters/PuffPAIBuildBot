/* Setup: the one browser renderer of the wizard (03 1.6), shared by the dashboard's Setup page and the window (D172).
 * It only draws the engine's screens (POST /v1/wizard/<step>); every rule and every word comes from the Core. Text is
 * always set as text, never as HTML. D172: a finished step goes straight on to the next, one question per screen; the
 * plan screen ("review", D179) asks going online first with its consent words and no pick, then shows each part with Change; a picked brain shows its pick, with the list behind Change; the
 * goal's examples fill the box when tapped; a locked vault is opened here with the PIN, on the vault's own route. */
(function () {
  "use strict";

  /* D201: a label is one short question, drawn large. A longer one (a paragraph) gets "long": body size, never a heading. */
  const LONG_LABEL = 140;
  /* D200: the one question on the screen; the focused Setup view is named by it, so a screen reader says the question. */
  const QUESTION_ID = "setup-question";

  /* *o*: { steps, wiz (elements), api, el, clear, L, said, themePicker, applyTheme, themes(), title(text), visible(),
   * finish() }. Returns { load(stepId), refresh() }. */
  function mount(o) {
    const L = o.L, api = o.api, el = o.el, said = o.said;
    const $ = (id) => (id === "wiz" ? o.wiz : id === "wiz-steps" ? o.steps : null);
    const S = { wizard: null, step: null, transcript: null, pollTimer: null, pollParked: null, pollS: 2, carried: [], cloudHint: false,
                get view() { return o.visible() ? "setup" : "away"; } };
    const clear = o.clear;

    async function loadWizard(stepId) {
      const r = await api("GET", "/v1/wizard");
      if (r.status !== 200) { clear($("wiz")).appendChild(el("p", { class: "err", text: said(r, "Setup did not load.") })); return; }
      S.wizard = r.data;
      if (o.title) o.title("Setup");
      drawSteps();
      const want = stepId && S.wizard.steps.some((s) => s.id === stepId) ? stepId : null;
      if (want && want !== S.step) startStep(want);
      else if (!S.step) startStep(S.wizard.current || S.wizard.steps[0].id);
      else if (S.pollParked === S.step) { S.pollParked = null; send({}, true); }   // back on this page: its poll goes on (D113)
    }
    function drawSteps() {
      const ol = $("wiz-steps");
      if (!ol) return;
      clear(ol);
      S.wizard.steps.filter((s) => !s.behind).forEach((s) => {    // a step behind the plan screen opens from its Change
        const cur = s.id === S.step || (S.wizard.steps.find((x) => x.id === S.step) || {}).behind === s.id;
        const li = el("li", { class: s.state + (cur ? " cur" : ""), text: s.title });
        li.addEventListener("click", () => startStep(s.id));
        ol.appendChild(li);
      });
    }
    async function startStep(id, carried) {
      clearTimeout(S.pollTimer);
      S.pollParked = null;
      S.step = id;
      S.carried = carried || [];
      if (id !== "toolsmith") S.cloudHint = false;      // D202: the hint is for the Toolsmith screen the link opens
      if (o.scroller) o.scroller.scrollTop = 0;         // D200: a new step starts at the top (a redraw after an error does not)
      S.transcript = new L.WizardTranscript();
      clear($("wiz"));
      if (S.wizard) drawSteps();
      await send({});
    }
    /* *poll*: the build's "ask again", the only send that may go again by itself: it carries no answer. */
    async function send(answers, poll) {
      const step = S.step;
      const r = await api("POST", "/v1/wizard/" + encodeURIComponent(step), { answers, renderer: "browser" }, poll ? L.POLL_WAIT_MS : 0);
      if (poll && step !== S.step) return;
      if (r.status !== 200) {
        if (poll && L.pollCanRetry(r.status)) { drawAlive(null, L.POLL_RETRY); pollSoon(step, S.pollS); return; }
        $("wiz").appendChild(el("p", { class: "err", text: said(r) }));
        return;
      }
      drawScreen(r.data);
    }
    function pollSoon(step, seconds) {
      clearTimeout(S.pollTimer);
      S.pollS = seconds || 2;
      S.pollTimer = setTimeout(() => {
        if (S.step !== step) return;
        if (S.view === "setup") send({}, true); else S.pollParked = step;
      }, S.pollS * 1000);
    }
    /* How things stand now (D113), in one place under the lines, redrawn with each answer: never added up. */
    function drawAlive(sc, trouble) {
      const wiz = $("wiz");
      wiz.querySelectorAll("[data-setup-alive]").forEach((n) => n.remove());
      const now = L.setupAlive(sc && sc.alive, Date.now());
      if (trouble) wiz.appendChild(el("p", { class: "err", "data-setup-alive": "1", text: trouble }));
      now.lines.forEach((t) => wiz.appendChild(el("p", { class: "line", "data-setup-alive": "1", text: t })));
    }
    function drawScreen(sc) {
      S.transcript.push(sc);
      const wiz = $("wiz");
      if (sc.clear || sc.show) wiz.querySelectorAll(".code, .code-line").forEach((n) => { n.parentNode.removeChild(n); });
      wiz.querySelectorAll(".q, .line.said").forEach((n) => n.remove());   // D180: what the last step said, next screen only
      const box = el("div", { class: "screen" }, [wiz.childElementCount ? null : el("h2", { text: sc.title })]);
      S.carried.forEach((l) => box.appendChild(el("p", { class: "line said", text: l })));   // what the last step said
      S.carried = [];
      (sc.lines || []).forEach((l) => box.appendChild(el("p", { class: "line", text: l })));
      if (sc.show) {
        box.appendChild(el("div", { class: "code", text: sc.show.value }));
        box.appendChild(el("p", { class: "line code-line", text: sc.show.line }));
      }
      if (box.childElementCount) wiz.appendChild(box);
      drawAlive(sc);
      if ((sc.status === "ask" || sc.status === "show") && sc.field) {
        wiz.appendChild(question(sc.field, sc.error));
        focusView();
        if (sc.unlock) wiz.appendChild(unlockBox());
        return;
      }
      if (sc.status === "working") { pollSoon(sc.step, sc.poll_s); return; }   // the step goes on by itself: ask again for new lines
      if (sc.status === "open" && sc.open) { startStep(sc.open); return; }     // Change on the plan screen (D172)
      if (sc.status === "done" && sc.next) { refreshSteps(); startStep(sc.next, sc.lines || []); return; }   // one screen each
      const acts = el("div", { class: "acts" });
      if (sc.next) {
        acts.appendChild(el("button", { class: "primary big", text: "Next", on: { click: () => { startStep(sc.next); refreshSteps(); } } }));
      } else {
        acts.appendChild(el("button", { class: "primary big", text: "Open my bot", on: { click: () => o.finish() } }));
      }
      wiz.appendChild(acts);
      refreshSteps();
    }
    async function refreshSteps() {
      const r = await api("GET", "/v1/wizard");
      if (r.status === 200) { S.wizard = r.data; drawSteps(); }
    }
    /* The vault is locked where a step needs it open (a new recovery code): her PIN, here, on the vault's own route. */
    function unlockBox() {
      const pin = el("input", { type: "password", autocomplete: "off", "aria-label": "Your PIN", placeholder: "Your PIN" });
      const says = el("p", { class: "help" });
      const f = el("form", { class: "q unlock", autocomplete: "off" }, [el("label", { class: "lab", text: "Open your vault" }), pin, says,
        el("div", { class: "acts" }, [el("button", { type: "submit", class: "primary", text: "Open" })])]);
      f.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const secret = pin.value;
        pin.value = "";
        if (!secret) { says.textContent = "Type your PIN first."; return; }
        const r = await api("POST", "/v1/vault/unlock", { method: "pin", secret });
        says.textContent = r.status === 200 ? "Your vault is open. Type new again." : said(r, "Your vault did not open.");
        if (r.status === 200) f.querySelector("button").disabled = true;
      });
      return f;
    }
    /* "Here's the plan" (D179): the online question first, its consent text right under it and no pick made for her;
     * then each part with what it is set to and Change. "Looks good" stays off until she picks Yes or No. Only her
     * own click on a button here sends an online answer. Both questions of the step draw this same screen. */
    function planScreen(f, error) {
      const P = f.plan, on = P.online || {};
      const picked = on.picked === "search" || on.picked === "closed" ? on.picked : null;
      const typed = (v) => S.transcript.typed(f, v);
      const answer = (extra) => send(Object.assign(f.id === "online" && picked ? { online: picked } : {}, extra));
      const q = el("form", { class: "q plan", autocomplete: "off" }, [
        P.intro ? el("p", { class: "help", text: P.intro }) : null, error ? el("p", { class: "err", text: error }) : null]);
      const every = el("ul", { class: "plan-places", "data-plan-places": "" }, (on.places || []).map((t) => el("li", { text: t })));
      every.hidden = true;
      const picks = (on.options || []).map((o) => el("button", { type: "button", class: "plan-pick" + (picked === o.value ? " picked" : ""),
        "aria-pressed": picked === o.value ? "true" : "false", "data-online": o.value, text: o.label,
        on: { click: () => { typed(o.value); send({ online: o.value }); } } }));
      q.appendChild(el("div", { class: "plan-row plan-online", "data-plan-row": "online" }, [
        el("b", { class: "plan-q", id: QUESTION_ID, text: on.question }),
        el("div", { class: "plan-consent" }, (on.lines || []).map((t) => el("p", { class: "small", text: t }))),
        el("button", { type: "button", class: "link", text: "See every place", on: { click: () => { every.hidden = !every.hidden; } } }),
        every,
        el("div", { class: "acts" }, picks),
        picked === "closed" ? el("p", { class: "line", "data-online-no": "", text: on.no_line }) : null]));
      (P.rows || []).forEach((r) => q.appendChild(el("div", { class: "plan-row" + (r.add ? " plan-has-add" : ""), "data-plan-row": r.id }, [
        el("b", { text: r.label }), el("span", { class: "plan-said", text: r.said }),
        el("button", { type: "button", class: "link", text: r.change || P.change || "Change",
          on: { click: () => { S.cloudHint = r.id === "toolsmith" && !!r.add; answer({ change: r.id }); } } }),
        r.add ? el("p", { class: "plan-add", text: r.add }) : null])));   // D202: what this row's link is for
      const ok = el("button", { type: "submit", class: "primary big", text: P.ok || "Looks good", disabled: !P.ready });
      q.appendChild(el("div", { class: "acts" }, [ok]));
      if (!P.ready) q.appendChild(el("p", { class: "help", "data-plan-needed": "", text: on.needed }));
      q.addEventListener("submit", (ev) => { ev.preventDefault(); if (P.ready && picked) answer({ change: "ok" }); });
      return q;
    }
    /* D200: the keys (PageDown, Space, End) scroll Setup as soon as a screen is drawn, with no click first: the
     * scrolling view takes the focus, unless a box on the screen has it (then the keys are the box's). */
    function focusView() {
      const view = o.scroller;
      if (!view || typeof view.focus !== "function") return;
      if (typeof view.setAttribute === "function") view.setAttribute("aria-labelledby", QUESTION_ID);   // said: the question
      setTimeout(() => {
        const at = typeof document !== "undefined" ? document.activeElement : null;
        if (at && view.contains(at) && /^(INPUT|TEXTAREA|SELECT)$/.test(at.tagName)) return;
        view.focus({ preventScroll: true });
      }, 0);
    }
    function question(f, error) {
      const cloudHint = S.cloudHint;                    // D202: used by this one drawing, then gone
      S.cloudHint = false;
      if (f.plan) return planScreen(f, error);
      const inp = L.wizardInput(f);
      const q = el("form", { class: "q", autocomplete: "off" }, [
        el("label", { class: "lab" + (String(f.label || "").length > LONG_LABEL ? " long" : ""), id: QUESTION_ID, text: f.label }),
        f.help ? el("p", { class: "help", text: f.help }) : null,
        f.example_line && inp.kind !== "text" && !f.suggestions ? el("p", { class: "help", text: f.example_line }) : null,
        error ? el("p", { class: "err", text: error }) : null]);
      let get;
      const answer = (value) => {
        S.transcript.typed(f, value);
        q.querySelectorAll("input[type=password]").forEach((p) => { p.value = ""; });
        send({ [f.id]: value });
      };
      if (f.type === "review") {                       // an older Core's plan screen (no f.plan): each part, with Change
        const opts = f.options || [];
        opts.filter((x) => x.value !== f.default).forEach((x) => q.appendChild(el("div", { class: "plan-row" }, [
          el("span", { class: "plan-said", text: x.label }),
          el("button", { type: "button", class: "link", text: x.note || "Change", on: { click: () => answer(x.value) } })])));
        q.appendChild(el("div", { class: "acts" }, [el("button", { type: "submit", class: "primary big", text: "Looks good" })]));
        get = () => f.default;
      } else if (inp.kind === "choice") {
        const name = "q-" + f.id;
        // D202: arriving by "Add a cloud model key", the cloud option is shown checked, for this one drawing only. It is
        // held in this page alone (never the Core's default, settings or progress); only her press of Next sends it.
        const hint = cloudHint && S.step === "toolsmith" && f.id === "where" && inp.options.some((x) => x.value === "cloud");
        const shown = hint ? "cloud" : inp.value;
        const list = el("div", { class: "opts" });
        inp.options.forEach((x) => list.appendChild(el("label", { class: "opt" }, [
          el("input", { type: "radio", name, value: x.value, checked: x.value === shown }),
          el("span", {}, [x.label + " ", x.note ? el("small", { class: "muted", text: x.note + (x.why ? " " + x.why : "") }) : null])])));
        const pick = inp.options.find((x) => x.value === shown);
        if (f.collapsed && pick) {                     // the pick, with the list behind Change (D172)
          list.hidden = true;
          q.appendChild(el("div", { class: "plan-row" }, [
            el("span", { class: "plan-said" }, [el("b", { text: pick.label }), pick.note ? " " + pick.note : ""]),
            el("button", { type: "button", class: "link", text: "Change", on: { click: (ev) => { list.hidden = false; ev.target.remove(); } } })]));
        }
        q.appendChild(list);
        get = () => { const c = q.querySelector("input[name='" + name + "']:checked"); return c ? c.value : ""; };
      } else if (inp.kind === "theme") {               // the same swatches as Looks (lane I16), shown on this page when picked
        const name = "q-" + f.id;
        const themes = inp.options.map((x) => {
          const t = L.themeById(o.themes() || [], x.value);
          return t && t.id === x.value ? Object.assign({}, t, { name: x.label || t.name, line: x.note || t.line })
            : { id: x.value, name: x.label || x.value, mode: x.mode || "both", modeWords: "", tokens: {}, dayTokens: {}, line: x.note || "" };
        });
        q.appendChild(o.themePicker(themes, inp.value, name, (id) => o.applyTheme(id)));
        get = () => { const c = q.querySelector("input[name='" + name + "']:checked"); return c ? c.value : ""; };
      } else if (inp.kind === "confirm") {
        let val = null;
        const yes = el("button", { type: "submit", class: "primary big", text: "Yes" });
        const no = el("button", { type: "submit", text: "No" });
        yes.addEventListener("click", () => { val = true; });
        no.addEventListener("click", () => { val = false; });
        q.appendChild(el("div", { class: "acts" }, [yes, no]));
        get = () => val;
      } else {
        const box = el("input", { type: inp.kind === "password" ? "password" : inp.kind === "number" ? "number" : "text",
          value: inp.value === undefined || inp.value === null ? "" : String(inp.value), placeholder: inp.placeholder || null,
          autocomplete: inp.kind === "password" ? "new-password" : "off", spellcheck: "false" });
        q.appendChild(box);
        const taps = L.setupChips(f);
        if (taps.length) {                             // tap one to fill the box (D172; the name's ideas too, D180)
          q.appendChild(el("div", { class: "chips" }, taps.map((s) => el("button", { type: "button", class: "chip", text: s,
            on: { click: () => { box.value = s; box.focus(); } } }))));
        } else if (f.example_line && inp.kind === "text") q.appendChild(el("p", { class: "help", text: f.example_line }));
        get = () => box.value;
        setTimeout(() => box.focus(), 0);
      }
      if (f.hint) q.appendChild(el("p", { class: "help", text: f.hint }));
      if (inp.kind !== "confirm" && f.type !== "review") q.appendChild(el("div", { class: "acts" }, [el("button", { type: "submit", class: "primary big", text: "Next" })]));
      q.addEventListener("submit", (ev) => { ev.preventDefault(); answer(get()); });
      return q;
    }
    return { load: loadWizard, refresh: refreshSteps };
  }

  window.PuffSetup = { mount };
})();
