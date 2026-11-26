"""The window refuses every browser permission but the microphone, and that only for the bot's own origin's top page.

WebView2 is stubbed here. The real one was run once by hand (lane t11-punch2, runtime SDK 1.0.3856): its request
carries only the origin, ``http://puffpai.localhost:<port>/``, never the page.
"""

from __future__ import annotations

import sys
import types

import pytest

from puffpai_core import window

PORT = 51234
OWN = f"http://puffpai.localhost:{PORT}/"
KINDS = ["Camera", "Geolocation", "Notifications", "OtherSensors", "ClipboardRead", "MultipleAutomaticDownloads",
         "FileReadWrite", "Autoplay", "LocalFonts", "MidiSystemExclusiveMessages", "WindowManagement",
         "UnknownPermission", "SomethingNew", "microphone", "", None, 1]


class _Event:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self


class _NoEvent:
    def __iadd__(self, handler):
        raise RuntimeError("no such event on this WebView2")


class _Edge:
    def __init__(self):
        self.ran = []

    def on_navigation_start(self, s, a):
        pass

    def on_web_resource_request(self, s, a):
        pass

    def on_new_window_request(self, s, a):
        pass

    def on_script_notify(self, s, a):
        pass

    def on_webview_ready(self, s, a):
        self.ran.append("ready")


def _args(kind, uri):
    return types.SimpleNamespace(PermissionKind=kind, Uri=uri, State="Default", Handled=False)


@pytest.fixture
def webview2(monkeypatch):
    """The .NET names the handlers import, stubbed; and a locked window that has started."""
    core_mod = types.SimpleNamespace(CoreWebView2PermissionState=types.SimpleNamespace(Deny="Deny"))
    for name in ("Microsoft", "Microsoft.Web", "Microsoft.Web.WebView2"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "Microsoft.Web.WebView2.Core", core_mod)

    class Edge(_Edge):
        pass
    failed = []
    window.lock_down(Edge, PORT, failed.append)
    core = types.SimpleNamespace(Settings=types.SimpleNamespace(), PermissionRequested=_Event(), FrameCreated=_Event())
    edge = Edge()
    edge.on_webview_ready(types.SimpleNamespace(CoreWebView2=core, AllowExternalDrop=True),
                          types.SimpleNamespace(IsSuccess=True))
    return types.SimpleNamespace(edge=edge, core=core, failed=failed)


def test_only_the_microphone_of_the_own_origin_may_ask_her():
    assert window.may_ask_permission("Microphone", OWN, PORT)
    assert window.may_ask_permission("Microphone", OWN.rstrip("/"), PORT)


@pytest.mark.parametrize("kind", KINDS)
def test_every_other_kind_is_refused_even_from_the_own_origin(kind):
    assert not window.may_ask_permission(kind, OWN, PORT)


@pytest.mark.parametrize("uri", [
    f"http://puffpai.localhost:{PORT + 1}/", f"https://puffpai.localhost:{PORT}/", f"http://127.0.0.1:{PORT}/",
    f"http://localhost:{PORT}/", f"http://example-page.localhost:{PORT}/", f"http://x@puffpai.localhost:{PORT}/",
    OWN + "ui/", OWN + "window/", "https://evil.test/", "about:blank", "null", "", None])
def test_the_microphone_is_refused_anywhere_else(uri):
    assert not window.may_ask_permission("Microphone", uri, PORT)


def test_the_window_takes_over_both_events_before_the_first_page(webview2):
    assert len(webview2.core.PermissionRequested.handlers) == 1 and len(webview2.core.FrameCreated.handlers) == 1
    assert webview2.edge.ran == ["ready"] and webview2.failed == []


@pytest.mark.parametrize("kind", KINDS)
def test_the_handler_refuses_every_other_kind(webview2, kind):
    args = _args(kind, OWN)
    webview2.core.PermissionRequested.handlers[0](None, args)
    assert args.State == "Deny" and args.Handled is True


def test_the_handler_leaves_her_own_microphone_to_her(webview2):
    args = _args("Microphone", OWN)
    webview2.core.PermissionRequested.handlers[0](None, args)
    assert args.State == "Default" and args.Handled is False


def test_a_frame_never_gets_the_microphone_even_on_the_own_origin(webview2):
    frame = types.SimpleNamespace(PermissionRequested=_Event())
    webview2.core.FrameCreated.handlers[0](None, types.SimpleNamespace(Frame=frame))
    for kind in ("Microphone", "Camera"):
        args = _args(kind, OWN)
        frame.PermissionRequested.handlers[0](None, args)
        assert args.State == "Deny" and args.Handled is True
    assert webview2.failed == []


def test_a_frame_that_cant_be_watched_closes_the_window(webview2):
    webview2.core.FrameCreated.handlers[0](None, types.SimpleNamespace(Frame=types.SimpleNamespace(PermissionRequested=_NoEvent())))
    assert webview2.failed == ["its browser part could not take over a frame's permission requests"]


def test_an_odd_request_is_refused(webview2):
    args = types.SimpleNamespace(State="Default", Handled=False)     # no kind, no address: the check itself fails
    webview2.core.PermissionRequested.handlers[0](None, args)
    assert args.State == "Deny" and args.Handled is True


def test_a_request_that_cant_be_refused_closes_the_window(webview2):
    class Stuck:
        PermissionKind, Uri, Handled = "Camera", OWN, False

        def __setattr__(self, name, value):
            raise RuntimeError("read only")
    webview2.core.PermissionRequested.handlers[0](None, Stuck())
    assert webview2.failed == ["its browser part could not refuse a permission request"]


def test_no_page_loads_when_the_events_cant_be_taken_over(monkeypatch):
    class Edge(_Edge):
        pass
    failed = []
    window.lock_down(Edge, PORT, failed.append)
    core = types.SimpleNamespace(Settings=types.SimpleNamespace(), PermissionRequested=_NoEvent(), FrameCreated=_Event())
    edge = Edge()
    edge.on_webview_ready(types.SimpleNamespace(CoreWebView2=core), types.SimpleNamespace(IsSuccess=True))
    assert failed == ["its browser part could not take over permission requests"] and edge.ran == []
