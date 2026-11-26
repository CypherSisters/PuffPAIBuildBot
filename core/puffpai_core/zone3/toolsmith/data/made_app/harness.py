"""The test helper of an app Toolsmith made (D177). Standard library only.

``with App() as app:`` starts this app's real server (app.py, one folder up) on a free port of 127.0.0.1, with its own
empty data folder and a known token, and stops it at the end. ``app.call(tool, args)`` calls one tool through /mcp and
gives ``(ok, text)``; ``app.tools()`` the names in tools/list; ``app.get(path, token=...)`` one page as ``(status, text)``.
The app's own tests (tests/test_app.py) use it and run as ``python tests/test_app.py -v``.
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
TOKEN = "made-app-test-token"


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class App:
    def __enter__(self):
        if getattr(self, "proc", None) is not None:
            return self
        self.port = _free_port()
        self.data = tempfile.mkdtemp(prefix="made-app-test-")
        env = {**os.environ, "PUFFPAI_PORT": str(self.port), "PUFFPAI_DATA": self.data, "PUFFPAI_TOKEN": TOKEN}
        self.proc = subprocess.Popen([sys.executable, str(HERE / "app.py")], cwd=str(HERE), env=env)
        end = time.monotonic() + 15
        while time.monotonic() < end:
            try:
                if self.get("/health")[0] == 200:
                    return self
            except OSError:
                pass
            time.sleep(0.2)
        self.__exit__(None, None, None)
        raise RuntimeError("the app did not answer /health within 15 seconds")

    def __exit__(self, *exc):
        self.proc.terminate()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        shutil.rmtree(self.data, ignore_errors=True)

    def _send(self, path, body=None, token=TOKEN):
        if not hasattr(self, "proc"):            # used without "with": started now, stopped when the tests end
            import atexit
            self.proc = None
            self.__enter__()
            atexit.register(self.__exit__, None, None, None)
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method="POST" if body is not None else "GET",
                                     data=json.dumps(body).encode("utf-8") if body is not None else None)
        if body is not None:
            req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace")

    def get(self, path, token=TOKEN):
        return self._send(path, None, token)

    def rpc(self, method, params=None):
        status, text = self._send("/mcp", {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
        if status != 200:
            raise RuntimeError(f"/mcp answered {status}")
        return json.loads(text)

    def tools(self):
        return [t["name"] for t in self.rpc("tools/list")["result"]["tools"]]

    def call(self, tool, args=None):
        got = self.rpc("tools/call", {"name": tool, "arguments": args or {}})["result"]
        return not got.get("isError"), "".join(c.get("text", "") for c in got.get("content") or [])


def main():
    """``python tests/harness.py``: run tests/test_app.py and print one last line, ``MADE_TESTS {test id: ok|FAIL|ERROR|
    skipped}``, so a long traceback never hides which tests passed. Exit 0 only when every test passed."""
    import unittest
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    try:
        suite = unittest.defaultTestLoader.loadTestsFromName("test_app")
    except Exception:  # noqa: BLE001 - a test file that does not even load: said, and nothing counts
        import traceback
        traceback.print_exc()
        print("MADE_TESTS {}", flush=True)
        sys.exit(1)
    statuses = {}

    def walk(s):
        for t in s:
            if isinstance(t, unittest.TestSuite):
                walk(t)
            else:
                statuses[t.id()] = "ok"
    walk(suite)                                    # before the run: a suite lets go of each test it ran
    result = unittest.TextTestRunner(verbosity=1, stream=sys.stderr).run(suite)
    for kind, rows in (("FAIL", result.failures), ("ERROR", result.errors), ("skipped", result.skipped)):
        for t, _why in rows:
            statuses[t.id()] = kind
    print("MADE_TESTS " + json.dumps(statuses), flush=True)
    sys.exit(0 if result.wasSuccessful() and statuses else 1)


if __name__ == "__main__":
    main()
