"""One zone provider process, spoken to over stdin and stdout, one JSON object per line (Z1C 3.1).

The Core starts the program in a job of its own (``steward.jobs``, no shell, no window), with the
environment the caller gives (no token, no keys; proxy variables only for hosts its install card
granted). One question at a time: :meth:`Wire.ask` writes one line and waits for the line with the
same ``id``, never longer than the time it is given. It never raises: it answers ``(answer, why)``,
``why`` one of ``ok``, ``timeout``, ``busy``, ``crashed``, ``malformed``, ``too_big``, ``not_running``.

- Writing happens on a thread of its own, so a program that stops reading never holds the caller.
- A line longer than :data:`MAX_LINE` bytes is ``too_big`` and the program is stopped at once (a
  flood is never read into memory). Lines nobody asked for are dropped past :data:`QUEUE_LINES`.
- Its stderr is read and thrown away (never written to a log: a raw reader could print what it read).
- A late answer to an earlier question is skipped by its id; any other line is ``malformed``.
"""

from __future__ import annotations

import io
import json
import queue
import threading
import time
from pathlib import Path
from typing import Any

from ..steward import jobs, noshell

MAX_LINE = 256 * 1024          # bytes in one answer line
QUEUE_LINES = 64               # unread answer lines kept; more are dropped
_EOF = object()
_TOO_BIG = object()


class WireError(RuntimeError):
    """The program could not be started (plain words)."""


class Wire:
    def __init__(self, name: str, argv: list[str], cwd: Path | str, env: dict) -> None:
        self.name = name
        self.argv, self.cwd, self.env = list(argv), Path(cwd), dict(env)
        self.job: jobs.Job | None = None
        self._lines: queue.Queue = queue.Queue(QUEUE_LINES)
        self._out: queue.Queue = queue.Queue(4)
        self._ask = threading.Lock()
        self._n = 0
        self.dropped = 0

    # -- start and stop ---------------------------------------------------------
    def start(self) -> "Wire":
        try:
            argv = noshell.resolve(self.argv)
            job = jobs.Job.spawn_piped(argv, self.cwd, self.env)
        except (OSError, noshell.NoShell) as exc:
            raise WireError(f"{self.name} could not start: {getattr(exc, 'reason', None) or exc}.") from None
        if not job.contained:
            job.terminate()
            job.close()
            raise WireError(f"{self.name} could not be held in a job of its own, so it was not started.")
        self.job = job
        out = io.BufferedReader(job.proc.stdout, 65536)       # type: ignore[arg-type]
        threading.Thread(target=self._read, args=(out,), name=f"provider-read-{self.name}", daemon=True).start()
        threading.Thread(target=self._drain, args=(job.proc.stderr,), name=f"provider-err-{self.name}",
                         daemon=True).start()
        threading.Thread(target=self._write, args=(job.proc.stdin,), name=f"provider-write-{self.name}",
                         daemon=True).start()
        return self

    def alive(self) -> bool:
        return self.job is not None and self.job.proc.poll() is None

    def stop(self) -> None:
        job, self.job = self.job, None
        if job is not None:
            job.terminate(wait_s=5)
            job.close()
        try:
            self._out.put_nowait(None)
        except queue.Full:
            pass

    # -- the threads ------------------------------------------------------------
    def _read(self, out: io.BufferedReader) -> None:
        while True:
            try:
                line = out.readline(MAX_LINE + 1)
            except (OSError, ValueError):
                line = b""
            if not line:
                self._put(_EOF)
                return
            if len(line) > MAX_LINE and not line.endswith(b"\n"):
                self._put(_TOO_BIG)
                self.stop()                       # a flood: stopped, never read on
                return
            self._put(line)

    def _put(self, item: Any) -> None:
        try:
            self._lines.put_nowait(item)
        except queue.Full:
            if item is _EOF or item is _TOO_BIG:  # the end always gets through
                try:
                    self._lines.get_nowait()
                except queue.Empty:
                    pass
                self._lines.put_nowait(item)
            else:
                self.dropped += 1

    @staticmethod
    def _drain(err: Any) -> None:
        try:
            while err.read(65536):
                pass
        except (OSError, ValueError):
            pass

    def _write(self, pipe: Any) -> None:
        while True:
            data = self._out.get()
            if data is None:
                return
            try:
                view = memoryview(data)
                while view:
                    n = pipe.write(view)
                    view = view[n or len(view):]
                pipe.flush()
            except (OSError, ValueError):
                return

    # -- one question -----------------------------------------------------------
    def ask(self, req: dict, timeout_s: float) -> tuple[dict | None, str]:
        end = time.monotonic() + max(0.0, timeout_s)
        if not self.alive():
            return None, "not_running"
        if not self._ask.acquire(timeout=max(0.0, timeout_s)):
            return None, "busy"
        try:
            while True:                            # what is left from earlier questions is stale
                try:
                    item = self._lines.get_nowait()
                except queue.Empty:
                    break
                if item is _EOF or item is _TOO_BIG:
                    return None, "crashed" if item is _EOF else "too_big"
            self._n += 1
            rid = f"q{self._n}"
            try:
                self._out.put_nowait((json.dumps(dict(req, id=rid), ensure_ascii=True) + "\n").encode("ascii"))
            except queue.Full:
                return None, "busy"
            while True:
                left = end - time.monotonic()
                if left <= 0:
                    return None, "timeout"
                try:
                    item = self._lines.get(timeout=left)
                except queue.Empty:
                    return None, "timeout"
                if item is _EOF:
                    return None, "crashed"
                if item is _TOO_BIG:
                    return None, "too_big"
                try:
                    got = json.loads(item)
                except ValueError:
                    return None, "malformed"
                if not isinstance(got, dict):
                    return None, "malformed"
                if got.get("id") == rid:
                    return got, "ok"
                old = got.get("id")
                if isinstance(old, str) and old[:1] == "q" and old[1:].isdigit() and int(old[1:]) < self._n:
                    continue                       # a late answer to an earlier question
                return None, "malformed"
        finally:
            self._ask.release()


__all__ = ["MAX_LINE", "Wire", "WireError"]
