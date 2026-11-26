// D201, D202: setup.js draws a long label at reading size, and the plan's Toolsmith row says where a cloud model key
// goes (packages/desktop/web/setup.js), with node. Prints "ok".
const assert = require("assert");
const path = require("path");
const WEB = path.join(__dirname, "..", "..", "packages", "desktop", "web");
const L = require(path.join(WEB, "logic.js"));

function Node(tag) { this.tag = tag; this.children = []; this.parentNode = null; this.cls = ""; this.textContent = ""; this.attrs = {}; }
Node.prototype.appendChild = function (n) { if (n) { n.parentNode = this; this.children.push(n); } return n; };
Node.prototype.remove = function () { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((x) => x !== this); this.parentNode = null; };
Node.prototype.all = function () { return this.children.flatMap((c) => [c].concat(c.all())); };
Node.prototype.querySelectorAll = function (sel) {
  const tests = sel.split(",").map((s) => s.trim().replace(/^\./, "").split("."));
  return this.all().filter((n) => tests.some((t) => t.every((k) => (" " + n.cls + " ").indexOf(" " + k + " ") >= 0 || n.tag === k)));
};
Node.prototype.querySelector = function (sel) {
  return sel.indexOf(":checked") >= 0 ? this.all().find((n) => n.tag === "input" && n.checked) || null : null;
};
Object.defineProperty(Node.prototype, "childElementCount", { get() { return this.children.length; } });
Node.prototype.addEventListener = function (t, fn) { this.on = this.on || {}; this.on[t] = fn; };
const el = (tag, a, kids) => {
  const n = new Node(tag);
  a = a || {};
  n.cls = a.class || ""; n.textContent = a.text || ""; n.attrs = a; n.value = a.value; n.checked = !!a.checked;
  (kids || []).forEach((k) => (typeof k === "string" ? n.appendChild(Object.assign(new Node("#text"), { textContent: k })) : k && n.appendChild(k)));
  return n;
};

const CONSENT = "When Toolsmith finds and installs apps, it sends Anthropic your goal and your bot's jobs, the names and " +
  "descriptions of the apps it found, each app's README, docs and file list. Everything else stays on this computer.";
const ADD = "Have a key for a cloud model (Anthropic, Google, OpenAI)? Add it here. You pick the company and say Yes to " +
  "what is sent to it, then Toolsmith can use it for its builds.";
const online = { question: "Can your bot go online?", lines: ["Nothing leaves your computer without your consent."], places: [],
                 options: [{ value: "search", label: "Yes, let it look" }, { value: "closed", label: "No, stay offline" }], needed: "Pick one." };
const screens = {
  toolsmith: [
    // an older Core: the whole consent as the label
    { status: "ask", step: "toolsmith", title: "How Toolsmith thinks", lines: [], field: { id: "consent", type: "confirm", label: CONSENT } },
    // this Core (D201): a short question, the consent as help
    { status: "ask", step: "toolsmith", title: "How Toolsmith thinks", lines: [],
      field: { id: "consent", type: "confirm", label: "Do you agree to send this to Anthropic?", help: CONSENT } }],
  review: [],
};
const plan = () => ({ status: "ask", step: "review", title: "Here's the plan", lines: [], field: { id: "online", type: "choice", label: "Can your bot go online?",
  plan: { intro: "", online, ready: false, ok: "Looks good", change: "Change", rows: [
    { id: "places", label: "Where your things are kept", said: "Your things: x." },
    { id: "toolsmith", label: "How Toolsmith thinks", said: "On this computer", add: ADD, change: "Add a cloud model key" }] } } });
screens.review.push(plan(), plan(), { status: "open", step: "review", open: "toolsmith", lines: [] });
const where = (error) => ({ status: "ask", step: "toolsmith", title: "How Toolsmith thinks", lines: [], error,
  field: { id: "where", type: "choice", label: "Where should Toolsmith think?", default: "local",
           options: [{ value: "local", label: "This computer", note: "Recommended" }, { value: "cloud", label: "A cloud model, for Toolsmith only" }] } });
screens.toolsmith.push(where(), where("Pick one."));
const wiz = new Node("div");
global.setTimeout = (fn) => { if (global.RUN_TIMERS) fn(); return 0; };
global.clearTimeout = () => {};
global.window = {};
require(path.join(WEB, "setup.js"));
const tick = () => new Promise((ok) => setImmediate(ok));
const settle = async () => { for (let i = 0; i < 5; i++) await tick(); };
(async () => {
  let posted = [];
  const api = async (method, url, body) => {
    if (method === "GET") return { status: 200, data: { steps: [{ id: "toolsmith", title: "T", state: "todo" }, { id: "review", title: "R", state: "todo" }, { id: "brain", title: "B", state: "todo" }], current: "toolsmith" } };
    posted.push(body);
    const step = url.split("/").pop();
    return { status: 200, data: screens[step].shift() };
  };
  const ui = window.PuffSetup.mount({ steps: null, wiz, api, el, clear: (n) => { n.children = []; return n; }, L, said: () => "",
                                       themePicker: () => new Node("div"), applyTheme: () => {}, themes: () => [], visible: () => true });
  const labels = () => wiz.all().filter((n) => n.tag === "label");

  // D201: a label longer than a short question reads at body size ("long"); its words are all still there
  await ui.load("toolsmith");
  await settle();
  let lab = labels();
  assert.strictEqual(lab.length, 1);
  assert.ok(CONSENT.length > 140);
  assert.strictEqual(lab[0].cls, "lab long");
  assert.strictEqual(lab[0].textContent, CONSENT);

  // a short question stays large (no "long"); the consent text is shown in full right under it, before the Yes
  await ui.load("review"); await settle();      // a step change redraws (load of another id)
  // back to the toolsmith screen with the short label
  await ui.load("toolsmith"); await settle();
  lab = labels();
  assert.strictEqual(lab[0].cls, "lab");
  const kids = lab[0].parentNode.children;
  const helpAt = kids.findIndex((n) => n.cls === "help" && n.textContent === CONSENT);
  const actsAt = kids.findIndex((n) => n.cls === "acts");
  assert.ok(helpAt > 0 && actsAt > helpAt, "the consent sits between the question and Yes");

  // D202: the plan's Toolsmith row says where a cloud model key goes; the link is worded to match
  await ui.load("review"); await settle();
  const rows = wiz.all().filter((n) => n.attrs && n.attrs["data-plan-row"]);
  const ts = rows.find((n) => n.attrs["data-plan-row"] === "toolsmith");
  const places = rows.find((n) => n.attrs["data-plan-row"] === "places");
  assert.ok(ts && places);
  assert.ok((" " + ts.cls + " ").indexOf(" plan-has-add ") >= 0);
  assert.deepStrictEqual(ts.all().filter((n) => n.cls === "plan-add").map((n) => n.textContent), [ADD]);
  assert.deepStrictEqual(ts.all().filter((n) => n.cls === "link").map((n) => n.textContent), ["Add a cloud model key"]);
  assert.deepStrictEqual(places.all().filter((n) => n.cls === "link").map((n) => n.textContent), ["Change"]);   // other rows as they were
  assert.strictEqual(places.all().filter((n) => n.cls === "plan-add").length, 0);
  // the link does what Change did: it opens the Toolsmith step, and sends no online answer
  posted = [];
  ts.all().find((n) => n.cls === "link").attrs.on.click();
  await settle();
  assert.deepStrictEqual(posted[0].answers, { change: "toolsmith" });
  // D202: arriving by the link, the page shows the cloud option checked (the Core's default stays "local")
  const radios = () => wiz.all().filter((n) => n.tag === "input" && n.attrs.type === "radio");
  const checked = () => radios().filter((n) => n.attrs.checked).map((n) => n.attrs.value);
  assert.deepStrictEqual(checked(), ["cloud"]);
  assert.strictEqual(posted.length, 2);                                            // the link and the step's opening: no answer
  assert.deepStrictEqual(posted[1].answers, {});
  // only her press sends it; the next drawing of the same question is the Core's own pick again
  wiz.all().find((n) => n.tag === "form").on.submit({ preventDefault() {} });
  await settle();
  assert.deepStrictEqual(posted[2].answers, { where: "cloud" });                  // her press
  assert.deepStrictEqual(checked(), ["local"]);
  // any other way in (a load of the step, a reload): the Core's pick
  screens.review.push(plan()); screens.toolsmith.push(where());
  await ui.load("review"); await settle();
  await ui.load("toolsmith"); await settle();
  assert.deepStrictEqual(checked(), ["local"]);
  // D205: the brain step's look at this computer is drawn as lines above its one question, at reading size
  const LOOK = ["Let's see what we're working with here.", "Memory: 31.7 GB", "With this, BuildBot recommends Qwen3.5 9B."];
  screens.brain = [{ status: "ask", step: "brain", title: "Its brain", lines: LOOK,
                     field: { id: "model", type: "choice", label: "Which brain?", options: [{ value: "q", label: "Qwen3.5 9B" }], default: "q" } }];
  await ui.load("brain"); await settle();
  const top = wiz.children;
  const box = top.findIndex((n) => n.cls === "screen");
  const form = top.findIndex((n) => n.tag === "form");
  assert.ok(box >= 0 && form > box, "the lines come before the question");
  assert.deepStrictEqual(top[box].children.filter((n) => n.cls === "line").map((n) => n.textContent), LOOK);
  assert.strictEqual(labels().filter((n) => n.cls.split(" ")[0] === "lab").length, 1);   // one question
  // D200: once a screen is drawn, the scrolling view takes the focus (the keys scroll it), unless a box has it
  const focused = [];
  const wiz2 = new Node("div");
  const named = [];
  const scroller = { focus: (opts) => focused.push(opts), contains: () => true, setAttribute: (k, v) => named.push([k, v]) };
  screens.brain.push(screens.brain[0] || { status: "ask", step: "brain", title: "Its brain", lines: LOOK,
                     field: { id: "model", type: "choice", label: "Which brain?", options: [{ value: "q", label: "Qwen3.5 9B" }], default: "q" } });
  global.RUN_TIMERS = true;
  global.document = { activeElement: null };
  const ui2 = window.PuffSetup.mount({ steps: null, wiz: wiz2, scroller, api, el, clear: (n) => { n.children = []; return n; }, L, said: () => "",
                                        themePicker: () => new Node("div"), applyTheme: () => {}, themes: () => [], visible: () => true });
  await ui2.load("brain"); await settle();
  assert.deepStrictEqual(focused, [{ preventScroll: true }]);
  // a screen reader hears the question, not "Setup": the view is named by the question's label
  assert.deepStrictEqual(named, [["aria-labelledby", "setup-question"]]);
  assert.deepStrictEqual(wiz2.all().filter((n) => n.attrs && n.attrs.id === "setup-question").map((n) => n.textContent), ["Which brain?"]);
  global.document = { activeElement: { tagName: "INPUT" } };                         // a box has the keys: left alone
  screens.toolsmith.push(where());
  scroller.scrollTop = 500;                                                         // she had scrolled down the brain step
  await ui2.load("toolsmith"); await settle();
  assert.strictEqual(focused.length, 1);
  assert.strictEqual(scroller.scrollTop, 0);                                        // a new step starts at the top
  scroller.scrollTop = 300;                                                         // the same step drawn again after an error:
  screens.toolsmith.push(where("Pick one."));
  wiz2.all().find((n) => n.tag === "form").on.submit({ preventDefault() {} });
  await settle();
  assert.ok(wiz2.all().some((n) => n.cls === "err"));
  assert.strictEqual(scroller.scrollTop, 300);                                      // left where she was
  global.RUN_TIMERS = false;
  console.log("ok");
})().catch((e) => { console.error(e); process.exit(1); });
