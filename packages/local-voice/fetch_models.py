"""Voice's setup step: download its two model files once, into ``<data>/models``.

Steward runs this while voice installs, after her Yes, with the Bridge's proxy for the install phase: the Bridge lets
it reach only the hosts her card named (``needs.install_hosts``), and closes them when the install ends. On top of that,
this file checks every file against ``models.json`` in this folder (the repo pins them):

- https only, and only a host ``models.json`` names, for the first address and for every redirect (followed by hand,
  at most 5);
- never more bytes than the pinned size, then exactly that size and that sha256. A file that does not match is
  deleted and the step stops with one plain line;
- the speech model's zip is unpacked only when every name in it stays inside its own folder (no absolute path,
  no "..", no link), then the zip is deleted.

Nothing is written outside ``<data>/models``. A file already here and matching its pin is not downloaded again.
Run: ``python fetch_models.py <data folder>``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
PINS = HERE / "models.json"
DONE = ".done.json"
CHUNK = 1 << 20
MAX_HOPS = 5
TIMEOUT_S = 60
USER_AGENT = "PuffPAI-voice-setup"


class Refused(Exception):
    """A download that stopped. The message is one plain line."""


def load_pins(path: Path = PINS) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    hosts = [str(h).lower() for h in data.get("hosts") or []]
    files = data.get("files") or []
    if not hosts or not files:
        raise Refused("models.json names no hosts or no files.")
    for f in files:
        if not (isinstance(f.get("sha256"), str) and len(f["sha256"]) == 64 and isinstance(f.get("size"), int)
                and f["size"] > 0 and isinstance(f.get("name"), str) and "/" not in f["name"] and "\\" not in f["name"]
                and not f["name"].startswith(".")):
            raise Refused(f"models.json has a file without a good name, sha256 and size: {f.get('name')!r}.")
    return {"hosts": hosts, "files": files}


def check_url(url: str, hosts: list[str]) -> str:
    """The host of *url* when it is https and named in *hosts*; else :class:`Refused`."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https":
        raise Refused(f"The address for {host or 'a file'} is not https, so nothing was downloaded.")
    if parts.port not in (None, 443) or parts.username or parts.password:
        raise Refused(f"The address for {host} is not a plain https address, so nothing was downloaded.")
    if host not in hosts:
        raise Refused(f"The download was sent to {host}, which was not on your card, so nothing was downloaded.")
    return host


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001 - urllib's own signature
        return None                       # urllib raises the 3xx as an HTTPError; fetch() checks the next hop itself


def _open(url: str) -> Any:
    """One GET, through the proxy Steward set (the Bridge, install phase), never following a redirect."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    return urllib.request.build_opener(_NoRedirect()).open(req, timeout=TIMEOUT_S)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def fetch(pin: dict, hosts: list[str], part: Path, open_url: Callable[[str], Any] = _open) -> None:
    """Download *pin* into *part*, checked. Any refusal deletes *part*."""
    url = str(pin["url"])
    size = int(pin["size"])
    try:
        for _hop in range(MAX_HOPS + 1):
            host = check_url(url, hosts)
            try:
                resp = open_url(url)
            except urllib.error.HTTPError as exc:
                if exc.code in (301, 302, 303, 307, 308) and exc.headers.get("Location"):
                    url = urllib.parse.urljoin(url, exc.headers["Location"])
                    continue
                raise Refused(f"{host} answered {exc.code}, so {pin['name']} was not downloaded.") from None
            got = 0
            with resp, open(part, "wb") as out:
                while True:
                    block = resp.read(CHUNK)
                    if not block:
                        break
                    got += len(block)
                    if got > size:
                        raise Refused(f"{pin['name']} is bigger than it should be, so it was deleted.")
                    out.write(block)
            break
        else:
            raise Refused(f"{pin['name']} was sent on too many times, so nothing was downloaded.")
        if part.stat().st_size != size or sha256_of(part) != pin["sha256"]:
            raise Refused(f"{pin['name']} did not match its pinned size and hash, so it was deleted.")
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def unpack(zip_path: Path, into: Path, top: str) -> Path:
    """Unpack the zip whose every name is under *top*/, into *into*/*top*. Anything else refuses (zip path checks)."""
    final = into / top
    tmp = into / f".{top}.unpacking"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            parts = [p for p in name.split("/") if p]
            mode = (info.external_attr >> 16) & 0o170000
            if (name.startswith("/") or ":" in name or not parts or parts[0] != top or ".." in parts
                    or mode == 0o120000):
                raise Refused(f"{zip_path.name} holds a file outside its own folder, so it was not unpacked.")
        tmp.mkdir(parents=True)
        z.extractall(tmp)
    shutil.rmtree(final, ignore_errors=True)
    os.replace(tmp / top, final)
    shutil.rmtree(tmp, ignore_errors=True)
    return final


def _done(models: Path) -> dict:
    try:
        got = json.loads((models / DONE).read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def have(models: Path, pin: dict) -> bool:
    """Already here: the unpacked folder, or the file with its pinned hash."""
    if _done(models).get(pin["name"]) != pin["sha256"]:
        return False
    if pin.get("unzip"):
        return (models / pin["unzip"]).is_dir()
    f = models / pin["name"]
    return f.is_file() and f.stat().st_size == pin["size"] and sha256_of(f) == pin["sha256"]


def install(data: Path, pins: dict, open_url: Callable[[str], Any] = _open, say: Callable[[str], None] = print) -> None:
    models = Path(data) / "models"
    models.mkdir(parents=True, exist_ok=True)
    for pin in pins["files"]:
        if have(models, pin):
            say(f"{pin['name']}: already here")
            continue
        part = models / f".{pin['name']}.part"
        say(f"{pin['name']}: downloading {pin['size'] // 1_000_000} MB")
        fetch(pin, pins["hosts"], part, open_url)
        try:
            if pin.get("unzip"):
                unpack(part, models, pin["unzip"])
            else:
                os.replace(part, models / pin["name"])
        finally:
            part.unlink(missing_ok=True)
        done = _done(models)
        done[pin["name"]] = pin["sha256"]
        (models / DONE).write_text(json.dumps(done, indent=2), encoding="utf-8")
        say(f"{pin['name']}: checked and kept")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Run: python fetch_models.py <data folder>")
        return 2
    try:
        install(Path(argv[1]), load_pins())
    except Refused as exc:
        print(f"Voice setup stopped: {exc}")
        return 1
    except OSError as exc:
        print(f"Voice setup stopped: a download or a file write failed ({type(exc).__name__}).")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
