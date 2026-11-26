/* Harvested from PuffPAIBuildBot@774e27a4:dashboard/app/_lib/services/routinesService.ts (ideas only, rewritten: v2's
 * Routines page, D169). What the bot does on its own: the list, on and off, Run now, Remove, and a short form to add
 * one. Every change goes through /v1/routines, the same module chat and the terminal use. */
(function () {
  "use strict";
  const P = window.Puff, el = P.el, clear = P.clear;
  const EXAMPLES = [
    { ask: "Give me a morning summary", when: "daily", time: "07:00" },
    { ask: "Remind me to back up my files", when: "chosen", days: ["friday"], time: "17:00" },
    { ask: "Tell me what changed on my bot today", when: "daily", time: "20:00" },
  ];
  const DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"];
  const WHEN = [["daily", "Every day"], ["weekdays", "Weekdays"], ["weekends", "Weekends"], ["chosen", "Chosen days"],
    ["hours", "Every few hours"], ["once", "One time only"]];
  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);

  function form(onSaved) {
    const ask = el("input", { type: "text", maxlength: "500", "data-name": "ask", placeholder: "Give me a morning summary", "aria-label": "What should it do?" });
    const name = el("input", { type: "text", maxlength: "80", "data-name": "name", placeholder: "Optional", "aria-label": "A short name" });
    const when = el("select", { "data-name": "when", "aria-label": "When?" }, WHEN.map(([v, t]) => el("option", { value: v, text: t })));
    const time = el("input", { type: "time", value: "07:00", "data-name": "time", "aria-label": "At what time" });
    const hours = el("input", { type: "number", min: "1", max: "168", value: "3", "data-name": "hours", "aria-label": "Every how many hours" });
    const date = el("input", { type: "date", "data-name": "date", "aria-label": "On what date" });
    const boxes = DAYS.map((d) => el("input", { type: "checkbox", value: d, "aria-label": cap(d) }));
    const days = el("div", { class: "routine-days" }, boxes.map((b, i) => el("label", {}, [b, " " + cap(DAYS[i]).slice(0, 3)])));
    const atTime = el("label", { class: "routine-field" }, ["At ", time]);
    const everyHours = el("label", { class: "routine-field" }, ["Every ", hours, " hours"]);
    const onDate = el("label", { class: "routine-field" }, ["On ", date]);
    const said = el("p", { class: "small", role: "status" });
    function show() {
      const v = when.value;
      days.hidden = v !== "chosen";
      everyHours.hidden = v !== "hours";
      atTime.hidden = v === "hours";
      onDate.hidden = v !== "once";
    }
    when.addEventListener("change", show);
    function fill(x) {
      ask.value = x.ask; when.value = x.when; time.value = x.time || "07:00";
      boxes.forEach((b) => { b.checked = (x.days || []).indexOf(b.value) >= 0; });
      show();
      ask.focus();
    }
    function body() {
      const b = { ask: ask.value.trim(), name: name.value.trim() };
      const v = when.value;
      if (v === "hours") b.every_hours = Number(hours.value);
      else {
        b.time = time.value;
        if (v === "weekdays" || v === "weekends") b.days = v;
        if (v === "chosen") b.days = boxes.filter((x) => x.checked).map((x) => x.value).join(", ");
        if (v === "once") b.date = date.value;
      }
      return b;
    }
    const save = el("button", { class: "primary", "data-act": "add-routine", on: { click: async () => {
      const b = body();
      if (!b.ask) { said.textContent = "Say what it should do first."; return; }
      if (when.value === "chosen" && !b.days) { said.textContent = "Tick at least one day."; return; }
      const r = await P.api("POST", "/v1/routines", b);
      if (r.status === 201) {
        ask.value = ""; name.value = "";
        said.textContent = "Saved: " + r.data.when_words + ". The first run is " + String(r.data.next_words || "").toLowerCase() + ".";
        onSaved();
      } else said.textContent = P.said(r);
    } } }, [P.icon("schedule"), "Save routine"]);
    show();
    const node = el("div", { class: "routine-form" }, [
      el("label", { class: "routine-field wide" }, [el("span", { text: "What should it do?" }), ask]),
      el("label", { class: "routine-field" }, [el("span", { text: "When?" }), when]),
      atTime, days, everyHours, onDate,
      el("label", { class: "routine-field wide" }, [el("span", { text: "A short name" }), name]),
      el("div", { class: "row" }, [save, said])]);
    return { node, fill };
  }

  function row(r, again) {
    const said = el("span", { class: "small muted" });
    const sw = el("input", { type: "checkbox", checked: r.on ? true : null, "aria-label": "On" });
    sw.addEventListener("change", async () => {
      const got = await P.api("PUT", "/v1/routines/" + encodeURIComponent(r.id), { on: sw.checked });
      if (got.status !== 200) { sw.checked = !sw.checked; said.textContent = P.said(got); } else again();
    });
    const run = el("button", { on: { click: async () => {
      const got = await P.api("POST", "/v1/routines/" + encodeURIComponent(r.id) + "/run");
      said.textContent = got.status === 202 ? "Running now. Its answer shows up as a notice." : P.said(got);
    } } }, [P.icon("play_arrow"), "Run now"]);
    const remove = el("button", { class: "danger", on: { click: async () => {
      const got = await P.api("DELETE", "/v1/routines/" + encodeURIComponent(r.id));
      if (got.status === 200) again(); else said.textContent = P.said(got);
    } } }, [P.icon("delete"), "Remove"]);
    const lines = [el("div", { class: "name", text: r.name }),
      el("div", { class: "small", text: r.when_words + (r.on ? (r.next_words ? ". Next: " + r.next_words : "") : ". Off.") }),
      el("div", { class: "small muted", text: "Asks: " + r.ask })];
    if (r.last_result) lines.push(el("div", { class: "small routine-last", text: "Last: " + r.last_result }));
    lines.push(said);
    return el("div", { class: "app-row", "data-routine": r.id }, [el("div", { class: "icon" }, [P.icon("schedule")]),
      el("div", {}, lines),
      el("div", { class: "acts" }, [el("label", { class: "routine-switch" }, [sw, " On"]), run, remove])]);
  }

  async function draw(sec) {
    const r = await P.api("GET", "/v1/routines");
    const list = P.tile({ icon: "schedule", title: "Your routines", wide: true });
    const add = P.tile({ icon: "add_alarm", title: "Add a routine", wide: true });
    const again = () => draw(sec);
    const f = form(again);
    clear(sec).append(el("p", { class: "lede", text: "Things your bot does on its own, at the times you pick. Each answer shows up as a notice." }),
      el("div", { class: "tiles" }, [list.node, add.node]),
      el("p", { class: "small muted", text: "Majordomo runs your routines, on this computer. A routine can read, but never changes anything without you." }));
    add.body.appendChild(f.node);
    if (r.status !== 200) { list.body.appendChild(el("p", { class: "fail", text: P.said(r) })); return; }
    const rows = (r.data && r.data.routines) || [];
    if (!rows.length) {
      list.body.append(el("p", { class: "empty", text: "No routines yet. Pick an example to start from, or write your own below." }),
        el("div", { class: "row routine-examples" }, EXAMPLES.map((x) => el("button", { on: { click: () => f.fill(x) }, text: x.ask }))));
      return;
    }
    rows.forEach((x) => list.body.appendChild(row(x, again)));
  }

  P.page("routines", { title: "Routines", draw });
  /* A routine's answer came: its last result is new. Never over what she is typing. */
  if (P.on) P.on("notify.posted", () => {
    const box = document.querySelector('#view-routines input[data-name="ask"]');
    if (!box || !box.value) P.redraw("routines");
  });
})();
