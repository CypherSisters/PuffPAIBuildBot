/* Harvested from PuffPAIBuildBot@774e27a4:dashboard/app/dashboard/jobs/[id]/page.tsx (adapted: every Toolsmith
 * build and job, live, from GET /v1/toolsmith, builds/<id> and jobs/<id>/next; the Bus refreshes it). */
(function () {
  "use strict";
  const P = window.Puff, L = P.L, el = P.el, clear = P.clear;
  let poll = null;

  function pillClass(j) {
    if (j.active) return "state-pill live";
    if (L.jobGood(j)) return "state-pill good";
    return j.library ? "state-pill" : "state-pill stop";       // D123: no app yet, nothing stopped
  }

  /* D231: the projects worth a look for a job: each its name as a link that opens a new tab of her browser, its one line,
   * its address as text and where it was found, then that her bot did not download or run them. */
  function worthEl(j) {
    return el("div", { class: "small", "data-worth": j.id }, [el("p", {}, [el("b", { text: L.WORTH_HEAD })]),
      el("ul", {}, j.worth.map((w) => el("li", {}, [el("a", { href: w.url, target: "_blank", rel: "noopener noreferrer", text: w.name }),
        (w.does ? ": " + w.does : "") + " (" + w.url + (w.found ? ", found on " + w.found : "") + ")"]))),
      el("p", { class: "muted", text: L.WORTH_NOT_RUN })]);
  }

  function jobEl(j) {
    const said = el("div", { class: "small" });
    const parts = [el("div", { class: "head" }, [el("span", { class: "name", text: j.name }), el("span", { class: pillClass(j), text: j.words }),
      el("span", { class: "grow" }),
      j.canNext ? el("button", { on: { click: async () => {
        const r = await P.api("POST", "/v1/toolsmith/jobs/" + encodeURIComponent(j.id) + "/next", {});
        said.textContent = r.status === 200 ? (r.data && r.data.said) || "Toolsmith moves to the next app." : P.said(r);
      } } }, [P.icon("skip_next"), "Try next app"]) : null])];
    if (j.does) parts.push(el("p", { class: "muted small", text: j.does }));
    if (j.reuse) parts.push(el("p", { class: "small", text: "Uses " + j.reuse + ", already on your bot." }));
    if (j.trying) parts.push(el("p", { class: "small", text: "Trying now: " + j.trying }));
    const still = L.stillWorking(j, Date.now());
    if (j.now || still) parts.push(el("p", { class: "now", text: still || j.now }));
    if (j.line) parts.push(el("p", { text: j.line }));
    if (j.tries.length) parts.push(el("details", {}, [el("summary", { class: "small", text: "Apps it may try (" + j.tries.length + ")" }),
      el("ul", { class: "small" }, j.tries.map((t) => el("li", { text: t })))]));
    if (j.worth.length) parts.push(worthEl(j));          // D231: found, recommended, never downloaded or run
    if (j.tried.length) parts.push(el("p", { class: "faint small", text: "Tried: " + j.tried.join(", ") }));
    if (j.lines.length) parts.push(el("details", {}, [el("summary", { class: "small", text: "What it said" }),
      el("ul", { class: "small" }, j.lines.map((t) => el("li", { text: t })))]));
    if (j.result) parts.push(el("details", {}, [el("summary", { class: "small", text: "The details" }),
      el("pre", { class: "box", text: JSON.stringify(j.result, null, 2) })]));
    parts.push(said);
    return el("div", { class: "job" }, parts);
  }

  /* Lane I18e: "Check again" for a build that stopped with unfinished jobs. The Core decides: it starts them again
   * under her Yes, or raises ONE new Yes card (shown here; her Yes there starts them, as a plan card's does). */
  function againEl(v) {
    const box = el("div", { class: "card note", "data-check-again": v.id });
    const said = el("p", { class: "small" });
    const cardBox = el("div");
    const unlockBox = el("div", { "data-unlock-for": v.id });
    box.append(el("div", { class: "row" }, [
      el("span", { class: "grow", text: L.againLine(v, v.triesOn) }),     // D231: true for the tries switch
      !L.againButton(v, v.triesOn) ? null : el("button", { class: "primary", on: { click: async () => {
        if (!(await P.keysReady(v.id, unlockBox, said, null, null))) return;   // D68: a locked vault asks here
        said.textContent = "Asking Toolsmith to check again.";
        const r = await P.api("POST", "/v1/toolsmith/builds/" + encodeURIComponent(v.id) + "/again", {});
        if (r.status !== 200) { said.textContent = P.said(r, "Toolsmith could not check again."); return; }
        const asking = r.data && r.data.again && r.data.again.state === "asking" ? String(r.data.again.consent_id || "") : "";
        if (asking) {
          said.textContent = "Your Yes is needed again: " + String(r.data.again.why || "");
          clear(cardBox);
          P.consentInline(cardBox, asking, () => P.redraw("building"));
          return;
        }
        said.textContent = "Toolsmith is checking again.";
        P.redraw("building");
      } } }, [P.icon("refresh"), "Check again"])]), unlockBox, said, cardBox);
    if (v.againAsking) P.consentInline(cardBox, v.againAsking, () => P.redraw("building"));
    return box;
  }

  /* Lane I19b: the picture model this build uses and what it has read (never "made"), and its library fetch,
   * said plainly as BuildBot downloading into her library on this computer, with the way to open it. */
  function pictureEl(id, pic) {
    return el("div", { class: "card note", "data-picture-model": id }, [el("h3", { text: "Picture model" }),
      el("p", { text: pic.head }), el("p", { class: "small", text: pic.what }),
      pic.use ? el("p", { class: "small", text: pic.use }) : null, pic.now ? el("p", { class: "warn-t small", text: pic.now }) : null]);
  }

  function libraryEl(lib) {
    return el("div", { class: "card note", "data-library": lib.id }, [el("h3", { text: "Library" }),
      el("p", { text: lib.line }), lib.now ? el("p", { class: "now", text: lib.now }) : null,
      el("p", { class: "small", text: lib.note }), lib.end ? el("p", { class: "faint small", text: lib.end }) : null,
      el("div", { class: "row" }, [el("a", { href: lib.href, text: "Open your library" })])]);
  }

  /* D68 (lane I19a): a build that needs its key while the vault is locked asks for her PIN right here. */
  function unlockEl(v) {
    const said = el("p", { class: "small" });
    const box = P.pin("Your PIN");
    const open = async () => {
      const secret = box.value; box.value = "";
      if (!secret) { said.textContent = "Type your PIN first."; return; }
      const x = await P.api("POST", "/v1/vault/unlock", { method: "pin", secret });
      if (x.status !== 200) { said.textContent = P.said(x, "Your vault did not open."); return; }
      said.textContent = "Your vault is open. Toolsmith goes on.";
      P.redraw("building");
    };
    box.addEventListener("keydown", (e) => { if (e.key === "Enter") open(); });
    return el("div", { class: "card note", "data-unlock-for": v.id }, [el("p", { text: L.UNLOCK_WAITING }),
      el("div", { class: "row" }, [box, el("button", { class: "primary", on: { click: open } }, [P.icon("lock_open"), "Unlock"])]), said]);
  }

  /* A PIN she is typing on this page is never wiped by the short poll or a Bus redraw. */
  function typingPin(sec) {
    return Array.from(sec.querySelectorAll('input[type="password"]')).some((i) => i.value || document.activeElement === i);
  }

  /* D189: a build's other Yes cards on Builder, after its plan card: each one still waiting, drawn as the card itself; and,
   * when every card has her answer and her plan Yes is there but the build did not start, the start (the Core checks
   * every answer again). Shared by the window and the dashboard (P.consentInline is each one's own card). */
  function othersEl(v) {
    const out = v.others.filter((o) => o.waiting).map((o) => {
      const c = el("div", { "data-part-card": o.part });
      P.consentInline(c, o.consentId, () => P.redraw("building"));
      return c;
    });
    if (v.startReady && v.consentId) {
      const said = el("p", { class: "small" });
      out.push(el("div", { class: "card note", "data-start-ready": v.id }, [el("p", { text: "Every card has your answer." }),
        el("div", { class: "row" }, [el("button", { class: "primary", on: { click: async () => {
          const r = await P.api("POST", "/v1/toolsmith/builds/" + encodeURIComponent(v.id) + "/start", { consent_id: v.consentId });
          said.textContent = r.status === 200 ? "Toolsmith started the build." : P.said(r, "The build did not start.");
          P.redraw("building");
        } } }, [P.icon("play_arrow"), "Start the build"])]), said]));
    }
    return out;
  }

  /* D209: which model an unfinished build uses, from its own record, and when Toolsmith's setting now differs, what
   * that means for it and where a new build for the same goal starts. */
  function modelEl(full, st) {
    if (!L.buildUnfinished(full)) return null;
    const changed = L.buildModelChanged(full, st, "This build");
    return el("div", { class: changed ? "card note" : null, "data-build-model": full.id }, [el("p", { class: "small", text: L.buildUses(full) }),
      changed ? el("p", { class: "small", "data-build-model-changed": "", text: changed }) : null,
      changed ? el("p", { class: "small muted", text: L.newBuildWhere(full, st) }) : null]);
  }

  /* D212: her Stop for one build. The first press says what stops and what stays; the second stops it. D230: the first
   * press is kept by build id outside this button (L.stopArm), since the poll redraws Builder while a build runs. */
  function stopEl(v) {
    const armed = L.stopArmed(v.id, Date.now());
    const said = el("p", { class: "small", "data-stop-said": v.id, text: armed ? v.stopConfirm : null });
    const b = el("button", { "data-stop-build": v.id, on: { click: async () => {
      if (!L.stopArmed(v.id, Date.now())) { L.stopArm(v.id, Date.now()); said.textContent = v.stopConfirm; b.textContent = "Yes, stop this build"; return; }
      L.stopDisarm(v.id);
      b.disabled = true;
      said.textContent = "Stopping...";
      const r = await P.api("POST", "/v1/toolsmith/builds/" + encodeURIComponent(v.id) + "/stop", {});
      said.textContent = r.status === 200 ? String((r.data && r.data.said) || "") : P.said(r, "The build was not stopped.");
      P.redraw("building");
    } } }, armed ? ["Yes, stop this build"] : [P.icon("stop_circle"), "Stop this build"]);
    return el("div", { class: "row" }, [b, said]);
  }

  function stoppedEl(v) {
    return el("div", { class: "card note", "data-build-stopped-by-you": v.id }, [el("p", {}, [el("b", { text: v.stopped.head })])]
      .concat(v.stopped.lines.map((l) => el("p", { class: "small", text: l }))));
  }

  function buildEl(v, open, lib, pic, model) {
    const t = P.tile({ icon: v.active ? "progress_activity" : "inventory_2", title: v.goal || "A build", wide: true,
                       stat: (v.active ? "LIVE, " : "") + v.created.replace("T", " ").slice(0, 16) });
    if (v.stopped && !v.active) t.body.appendChild(stoppedEl(v));
    if (v.canStop) t.body.appendChild(stopEl(v));
    if (model) t.body.appendChild(model);
    if (v.now) t.body.appendChild(el("p", { class: "now", text: (v.planning && L.stillWords(v.now, v.nowAt, Date.now())) || v.now }));
    if (v.planning) t.body.appendChild(el("p", { class: "muted", text: "Toolsmith is planning: finding apps for each job." }));
    if (v.said) t.body.appendChild(el("p", { class: "warn-t", text: v.said }));
    if (v.todo) t.body.appendChild(el("p", { class: "warn-t", "data-build-todo": v.id, text: v.todo }));   // D182
    if (v.active && v.yes && v.unlock) t.body.appendChild(unlockEl(v));
    if (v.planLines.length) t.body.appendChild(el("details", open || !v.yes ? { open: true } : {}, [el("summary", { text: v.yes ? "The plan you said Yes to" : "The plan" }),
      el("ul", {}, v.planLines.map((l) => el("li", { text: l })))]));
    if (v.consentId && !v.yes) { const c = el("div"); t.body.appendChild(c); P.consentInline(c, v.consentId, () => P.redraw("building")); }
    // D189: the plan's other cards, in order (tries, make, store), each with its own Yes and No. Her last answer starts it.
    if (!v.yes) othersEl(v).forEach((n) => t.body.appendChild(n));
    if (v.store.record) {
      t.body.appendChild(el("div", { class: "card note", "data-store-adds": v.id }, [el("h3", { text: "PuffPAI store apps first" })]
        .concat(v.store.lines.map((l) => el("p", { text: l })))));
      if (v.store.asking) { const c = el("div"); t.body.appendChild(c); P.consentInline(c, v.store.asking, () => P.redraw("building")); }
    }
    if (pic) t.body.appendChild(pictureEl(v.id, pic));
    if (lib) t.body.appendChild(libraryEl(lib));
    if (v.setup.length) t.body.appendChild(el("p", { class: "small", text: "Programs it needs first: " + v.setup.join(", ") + ". They are on Your turn." }));
    if (!v.jobs.length && !v.planning) t.body.appendChild(el("p", { class: "empty", text: "No jobs in this build." }));
    if (v.canAgain) t.body.appendChild(againEl(v));
    v.jobs.forEach((j) => t.body.appendChild(jobEl(j)));
    if (v.knowledge.length) t.body.appendChild(el("details", {}, [el("summary", { class: "small", text: "Knowledge for this build (" + v.knowledge.length + "): Wikipedia and Gutenberg are read after your Yes" }),
      el("ul", { class: "small" }, v.knowledge.map((k) => el("li", { text: k.title + (k.source ? ", " + k.source : "") + ": " + k.status })))]));
    if (v.cost) t.body.appendChild(el("p", { class: "faint small", text: "Cloud cost so far: " + v.cost }));
    return t.node;
  }

  /* D220: Builder has two tabs at the top, Builds and the PuffPAI store (pages/apps.js's tabs). The store is read only when
   * she opens its tab (D96); a build's redraw leaves it, and her tab, as they are. */
  const TABS = [["builds", "Builds"], ["store", "PuffPAI store"]];
  function tabs(cur) {
    return el("div", { class: "tabs", role: "tablist", "aria-label": "Builder" }, TABS.map(([id, label]) =>
      el("button", { class: id === cur ? "on" : "", role: "tab", "aria-selected": id === cur ? "true" : "false", "data-builder-tab": id,
        on: { click: () => P.go("building", id === "store" ? "store" : "") } }, [label])));
  }

  let drawn = 0;                                           // the newest draw: an older one never draws over it
  async function draw(sec, arg, redraw) {
    const gen = ++drawn;
    if (arg === "store") {
      clearTimeout(poll);
      if (redraw) return;                                  // the store stays as she has it
      const node = el("div", { class: "tiles", "data-builder": "store", role: "tabpanel" });
      clear(sec).append(tabs("store"), node);
      P.storeList(node);
      return;
    }
    if (redraw && typingPin(sec)) { clearTimeout(poll); poll = setTimeout(() => P.redraw("building"), 4000); return; }
    const r = await P.api("GET", "/v1/toolsmith", undefined, L.POLL_WAIT_MS);
    if (gen !== drawn) return;
    const box = el("div", { class: "tiles" });
    if (r.status !== 200) {
      const retry = L.pollCanRetry(r.status);                // D113: never the end of the page, and what it showed stays
      if (redraw && retry && sec.childElementCount) {
        if (!sec.querySelector("[data-poll-trouble]")) sec.prepend(el("p", { class: "fail", "data-poll-trouble": "1", text: L.POLL_RETRY }));
      } else clear(sec).appendChild(el("p", { class: "fail", text: P.said(r, "Toolsmith did not answer.") + (retry ? " Trying again." : "") }));
      clearTimeout(poll);
      if (retry) poll = setTimeout(() => P.redraw("building"), 4000);
      return;
    }
    const now = L.buildingNow(r.data);
    const head = el("div", { class: "row" }, [el("span", { class: "muted", text: now.where + ". " + now.total + (now.total === 1 ? " build." : " builds.") }), el("span", { class: "grow" }),
      el("button", { class: "primary", on: { click: () => P.go("apps", "add") } }, [P.icon("add_circle"), "Ask for something new"])]);
    const stopped = now.live.length ? null : L.buildStopped(r.data);   // lane I18c: said plainly, first
    if (stopped) box.appendChild(el("p", { class: "warn-t", "data-build-stopped": stopped.id,
      text: stopped.here }));
    const reading = now.live.length ? null : L.buildReading(r.data);   // D123
    if (reading) box.appendChild(el("p", { "data-build-reading": reading.id, text: reading.head + " " + reading.next }));
    const builds = (r.data.builds || []).slice().sort((a, b) => String(b.created_at).localeCompare(String(a.created_at))).slice(0, 12);
    if (!builds.length) box.appendChild(el("p", { class: "empty", text: "Nothing built yet. Tell Toolsmith what you want from Apps, Ask Toolsmith, or in chat. Or add a ready-made app from the PuffPAI store tab at the top." }));
    let live = false;
    const views = [];
    const used = await P.api("GET", "/v1/models/used", undefined, L.POLL_WAIT_MS);   // what the picture model has read (lane I19b)
    for (const [i, b] of builds.entries()) {
      const full = await P.api("GET", "/v1/toolsmith/builds/" + encodeURIComponent(b.id), undefined, L.POLL_WAIT_MS);
      if (full.status !== 200) { live = live || L.pollCanRetry(full.status); continue; }   // D113: the poll goes on
      const v = L.buildView(full.data);
      v.triesOn = r.data.tries === true;                     // D231: the switch, as GET /v1/toolsmith says it
      views.push(v);
      live = live || v.active || !!(b.library && b.library.state === "fetching");
      box.appendChild(buildEl(v, i === 0, L.libraryLine(b.library, b.goal, b.id), L.pictureModel(full.data, used.status === 200 ? used.data : null),
        modelEl(full.data, r.data)));
    }
    if (gen !== drawn) return;
    head.classList.add("lede");
    const work = L.workNow(views, r.data, Date.now());            // D159: what is happening now, first
    clear(sec).append(tabs("builds"), head, el("div", { "data-work-now": work.running.length ? "running" : "idle" }, [el("p", {}, [el("b", { text: work.head })]),
      ...work.running.map((line) => el("p", { text: line })),
      work.waiting.length ? el("p", { class: "muted", text: "Waiting:" }) : null,
      ...work.waiting.map((line) => el("p", { class: "small muted", text: line }))].filter(Boolean)), box);
    const want = arg && !redraw ? sec.querySelector('[data-check-again="' + String(arg).replace(/[^0-9a-f-]/g, "") + '"]') : null;
    if (want) want.scrollIntoView({ block: "center" });      // from Home's "stopped" line (lane I18e)
    clearTimeout(poll);
    if (live) poll = setTimeout(() => P.redraw("building"), 4000);      // its job lines are not on the Bus: a short poll while it runs
  }

  ["consent.granted", "consent.requested", "checklist.changed", "notify.posted", "wizard.progress"].forEach((t) => P.on(t, () => P.redraw("building")));
  P.page("building", { title: "Builder", draw });
})();
