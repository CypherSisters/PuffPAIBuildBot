"""D211: the Developer page as one calm column of rows, in plain words (layout and words only).

The page model (tests/js/d211.test.js, run here with the Core's own look lines): every row closed at first, opened by a
click, the open ones kept in this browser only; no jargon in a closed row or an open row's first line; each warning in
its open row before the control it guards; each status from its route's own answer.

One real-Edge run (skipped where Edge is absent): every row closed at first; a row opens and closes by its keyboard keys,
with a visible focus ring; closed rows are one height; and at 360 px wide, with every row open, in every look the
product ships, nothing is wider than the screen.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from conftest import REPO

NODE = shutil.which("node")
WEB = REPO / "packages" / "desktop" / "web"
TOUCHED = ["pages/developer.js", "devzones.js", "connectrow.js", "github.js", "searchkeys.js", "addapi.js", "ownprograms.js", "window.js"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("system", ["windows", "mac", "linux"])
def test_the_rows_on_a_small_page_model(system):
    from puffpai_core.zone2 import programs
    for name in TOUCHED:
        got = subprocess.run([NODE, "--check", str(WEB / name)], capture_output=True, text=True, timeout=60)
        assert got.returncode == 0, (name, got.stderr)
    env = dict(os.environ, D211_LOOK_LINE=programs.LOOK_LINES[system])
    got = subprocess.run([NODE, str(REPO / "tests" / "js" / "d211.test.js")], capture_output=True, text=True, timeout=120, env=env)
    assert got.returncode == 0 and got.stdout.strip() == "ok", got.stderr


def test_the_words_follow_the_writing_rules():
    for name in TOUCHED + ["desktop.css"]:
        text = (WEB / name).read_text(encoding="utf-8")
        assert chr(0x2014) not in text and "doors" not in text.lower(), name
        assert "innerHTML" not in text and "eval(" not in text, name
    dev = (WEB / "pages" / "developer.js").read_text(encoding="utf-8")
    assert '"ZONE' not in dev and "toUpperCase()" not in dev            # no ZONE stamp on what she reads
    assert "localStorage" in dev and "P.api(\"PUT\", \"/v1/settings" not in dev[dev.index("const OPEN_KEY"):dev.index("function face(")]


def test_the_window_pane_says_what_key_to_make_before_its_key_box():
    js = (WEB / "window.js").read_text(encoding="utf-8")
    pane = js[js.index("async function drawGitHub("):js.index("function drawSettings(")]
    help_ = pane[pane.index("const help = el("):pane.index("const link = btn(")]
    assert help_.index("GH.KIND_LINE") < help_.index("field,") < help_.index("GH.TOKEN_STEPS")
    assert "row.append(field" not in pane


def test_no_new_colour_or_font_in_the_rows():
    import re
    css = (WEB / "desktop.css").read_text(encoding="utf-8")
    rows = css[css.index("/* D211:"):css.index("@container (max-width: 520px)")]
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsl", rows)          # the look's own variables only
    assert "font-family" not in rows and "@font-face" not in rows


# -- one real-Edge run ------------------------------------------------------------------------------------------------

#: Every element in the Developer view wider than the screen, as "tag.class: right edge".
OVERFLOW = """(() => { const w = document.documentElement.clientWidth; const out = [];
  document.querySelectorAll('#view-developer *').forEach((n) => { const r = n.getBoundingClientRect();
    if (r.width > 0 && r.right > w + 1) out.push(n.tagName + '.' + String(n.className) + ': ' + Math.round(r.right)); });
  return {page: document.documentElement.scrollWidth, screen: w, wide: out.slice(0, 8)}; })()"""


def _key(b, key, code, vk, text=""):
    down = {"type": "keyDown", "key": key, "code": code, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
    if text:
        down["text"] = text
    b.ws.call("Input.dispatchKeyEvent", down)
    b.ws.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": key, "code": code, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk})


def test_the_rows_in_real_edge(state, tmp_path, monkeypatch, drawbridge):
    from test_i10a_desktop_clicks import EDGE, WHERE, _call, _desktop, _point
    if os.name != "nt" or EDGE is None:
        pytest.skip("Windows Job Objects and Microsoft Edge")
    head = "#view-developer [data-row={}] .dev-row-head"
    expanded = "document.querySelector('" + head + "').getAttribute('aria-expanded')"
    with _desktop(state, tmp_path, monkeypatch, complete=True) as b:
        b.click(*_point(b, ".rail a.item[href='#developer']", 0))
        assert b.wait("document.querySelectorAll('#view-developer section.dev-row').length === 10 && "
                      "!!document.querySelector('#view-developer [data-row=parts] .dev-row-stat').textContent", timeout_s=30), b.js(WHERE)
        # every row closed at first, its part not on screen
        assert b.js("Array.from(document.querySelectorAll('#view-developer section.dev-row')).every((r) => "
                    "r.querySelector('.dev-row-head').getAttribute('aria-expanded') === 'false' && r.querySelector('.dev-row-body').offsetHeight === 0)")
        assert b.js("document.querySelector('#view-developer').innerText.indexOf('ZONE') < 0")
        # closed rows are one height, and no name or status is cut
        heights = b.js("Array.from(document.querySelectorAll('#view-developer .dev-row-head')).map((h) => Math.round(h.getBoundingClientRect().height))")
        assert max(heights) - min(heights) <= 2, heights
        assert b.js("Array.from(document.querySelectorAll('#view-developer .dev-row-name, #view-developer .dev-row-stat')).every((n) => n.scrollWidth <= n.clientWidth + 1)")
        # by keyboard: Tab to a row, a visible ring; Enter opens it, Space closes it
        b.js("document.querySelector('" + head.format("own-programs") + "').focus(); 0")
        _key(b, "Tab", "Tab", 9)
        assert b.js("document.activeElement === document.querySelector('" + head.format("own-folder") + "')"), b.js("document.activeElement.outerHTML.slice(0, 200)")
        assert b.js("getComputedStyle(document.activeElement).outlineStyle") == "solid"
        _key(b, "Enter", "Enter", 13, "\r")
        assert b.wait(expanded.format("own-folder") + " === 'true'"), b.js(WHERE)
        assert b.js("document.querySelector('#view-developer [data-row=own-folder] .dev-row-body').offsetHeight > 0")
        assert b.js("document.querySelector('#view-developer [data-row=own-folder]').innerText.indexOf('shows you its Yes card first') >= 0")
        _key(b, " ", "Space", 32, " ")
        assert b.wait(expanded.format("own-folder") + " === 'false'"), b.js(WHERE)
        # a click opens one; going away and back, it is still open (kept in this browser only)
        b.click(*_point(b, head.format("search-keys"), 0))
        assert b.wait(expanded.format("search-keys") + " === 'true'")
        assert b.js("JSON.parse(localStorage.getItem('puffpai.developer.open'))") == ["search-keys"]
        b.js("location.hash = '#settings'; 0")
        assert b.wait("location.hash === '#settings'")
        b.js("location.hash = '#developer'; 0")
        assert b.wait("!!document.querySelector('" + head.format("search-keys") + "') && " + expanded.format("search-keys") + " === 'true'", timeout_s=30)
        assert b.js("document.querySelector('#view-developer [data-row=search-keys]').innerText.indexOf('Not linked. Not linked.') < 0")
        # GitHub: what kind of key to make is on screen, above the key box, with the row open and How this works closed
        assert _call(b, "POST", "/v1/vault/setup", {"pin": "Tq7#mz2Lp!"})["status"] == 201      # a made-up test PIN: its key box shows
        b.js("location.reload(); 0")
        assert b.wait("document.querySelectorAll('#view-developer section.dev-row').length === 10 && !!document.querySelector('#view-developer [data-row=github] input[aria-label=\"GitHub key\"]')", timeout_s=40), b.js(WHERE)
        assert b.wait("!!document.querySelector('" + head.format("github") + "')", timeout_s=30)
        b.click(*_point(b, head.format("github"), 0))
        assert b.wait("!!document.querySelector('#view-developer [data-row=github] input[aria-label=\"GitHub key\"]')", timeout_s=20), b.js(WHERE)
        kind = b.js("""(() => { const k = document.querySelector('#view-developer [data-row=github] [data-gh=kind]');
          const f = document.querySelector('#view-developer [data-row=github] input[aria-label="GitHub key"]');
          return [k.offsetHeight > 0, k.getBoundingClientRect().bottom <= f.getBoundingClientRect().top, k.textContent]; })()""")
        assert kind == [True, True, "Make it read-only, for public projects only. BuildBot does not use private projects."], kind
        # 768 px: the rows never reach past the page's own column (the top bar's width there is the shared shell's)
        b.ws.call("Emulation.setDeviceMetricsOverride", {"width": 768, "height": 900, "deviceScaleFactor": 1, "mobile": False})
        assert b.js("""Array.from(document.querySelectorAll('#view-developer .dev-rows')).every((n) =>
          n.getBoundingClientRect().right <= document.querySelector('main').getBoundingClientRect().right + 1)""")
        # 360 px wide, every row open (and its More options and How this works), in every look the product ships
        b.ws.call("Emulation.setDeviceMetricsOverride", {"width": 360, "height": 780, "deviceScaleFactor": 1, "mobile": True})
        b.js("document.querySelectorAll('#view-developer .dev-row-head[aria-expanded=false]').forEach((h) => h.click()); "
             "document.querySelectorAll('#view-developer details').forEach((d) => { d.open = true; }); 0")
        assert b.wait("Array.from(document.querySelectorAll('#view-developer button.dev-row-head')).every((h) => h.getAttribute('aria-expanded') === 'true')")
        themes = _call(b, "GET", "/v1/settings/themes")["data"]
        assert len(themes) >= 3
        for theme in themes:
            for mode in (["day", "night"] if theme["mode"] == "both" else [theme["mode"]]):
                tokens = theme["day_tokens"] if mode == "day" and theme["mode"] == "both" else theme["tokens"]
                b.js(f"""(() => {{ const h = document.documentElement; h.setAttribute('data-puff-theme', {json.dumps(mode)});
                  const t = {json.dumps(tokens)}; Object.keys(t).forEach((k) => h.style.setProperty(k, t[k])); return 0; }})()""")
                got = b.js(OVERFLOW)
                assert got["page"] <= got["screen"] and not got["wide"], (theme["id"], mode, got)
