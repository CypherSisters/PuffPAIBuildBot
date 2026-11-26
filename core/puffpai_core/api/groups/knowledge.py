"""Core API group ``knowledge`` (lane I11): what Toolsmith's builds read into the bot's knowledge.

- ``GET /v1/knowledge/sources`` (her paired device): per item fetched, its source, title, address,
  license, size and date (``zone1.fetched.sources``), newest first, with the total size. Read from the data
  folder only; nothing here reaches the network. The Desktop's Knowledge page shows it (a later lane).
- Where her books and downloads are kept (D103, ``zone1.knowledge_store``): ``GET /v1/knowledge/place`` (where, how
  much room, how a move goes, the plain line when the drive is gone or full); ``POST /v1/knowledge/place``
  ``{path, leave_old?}`` moves them there, in the background, with ``{"path": ""}`` back to the data folder;
  ``POST /v1/knowledge/place/resume`` and ``POST /v1/knowledge/place/cancel``. Every folder goes through
  ``knowledge_folder.problem`` first. Nothing here reaches the network, or touches the vault.
- Documents pinned to this bot (D125, ``zone1.pinned``): ``GET /v1/knowledge/pinned``; ``POST /v1/knowledge/pinned``
  ``{path}`` pins one file and reads it through the gate now; ``POST /v1/knowledge/pinned/remove`` ``{path}`` unpins it.
  ``POST /v1/knowledge/pinned/fiction`` ``{path, on}``: the "No vault for this document" switch (D146).
  Every file goes through ``folders.file_problem`` first. The file itself is only ever read.
- Her one list (PROPOSED for v3, built, not yet tested by her): ``GET /v1/knowledge/documents``; ``POST /v1/knowledge/documents``
  ``{path}`` adds one file and reads it through the gate now; ``POST /v1/knowledge/documents/named`` ``{path, on}``, "Name it
  in every chat"; ``POST /v1/knowledge/documents/remove`` ``{path}``, which deletes a copy in ``uploads`` and never an original.
- ``POST /v1/knowledge/pick`` ``{kind: file | files | folder}`` (D127): Windows's own Open dialog on this computer. From
  another device, or where there is no such dialog, it says so, and a file comes by upload instead (D134).
- ``POST /v1/knowledge/upload?name=<file name>`` (D134, ``zone1.uploads``): the file's bytes as the body, from the
  browser's own file input. It lands in the data folder's ``uploads`` folder; the name is the only thing the client says.
  That folder is its list, so the page need not pin it.
- Her books (D136, ``zone1.books``): ``POST /v1/knowledge/find`` ``{words}``, a plan for books only (D99's card, no apps
  looked for, no model asked); ``POST /v1/knowledge/books/remove`` ``{source, file?}``; ``GET /v1/knowledge/books/read``
  ``?source&file&part``; ``GET /v1/knowledge/books/articles`` ``?source&q&page``; ``GET /v1/knowledge/books/article``
  ``?source&url``; ``POST /v1/knowledge/books/look`` looks for a dropped ``.zim`` now. ``GET /v1/knowledge/sources`` also
  looks, and says each library and where to drop one (with ``pack``, the knowledge pack it came from, and ``can_save``).
- Knowledge packs (D188, ``packages.knowledge_pack``): adding one is ``POST /v1/packages``; ``POST /v1/knowledge/packs/save``
  ``{source, files?, name?}`` saves one library of fetched public material as a pack folder in the bot folder's ``packs``.
- Her files (D136, ``owner_files``): ``GET /v1/knowledge/files``, the newest in My files; ``POST /v1/knowledge/files/open``
  ``{path}`` opens one in its own app on the bot's computer. ``POST /v1/knowledge/files/remove`` ``{path}`` deletes one file
  in My files, her paired device only. ``GET /v1/owner-files`` ``[?path=]``, for a package with ``needs.owner_files`` and its
  own token: where it makes files, or where one file is.
- Search by meaning (D187, ``zone1.meaning``, ``zone2.embedder``): ``GET /v1/knowledge/index`` says it in ``meaning`` (one
  line, one button); ``POST /v1/knowledge/meaning`` ``{on}`` turns it on, after the model's own download Yes card when
  it is not here (``roles.ask_pull``), or off. The model runs on this computer's Ollama only.
"""

from __future__ import annotations

from pathlib import Path

from flask import Blueprint, g, jsonify, request, send_file

from ... import owner_files
from ...zone1 import books, fetched, knowledge_store
from ..auth import OWNER, OWNER_DEVICE, PACKAGE_OK
from ..network import NETWORK_LISTENER, NETWORK_PAGE_LISTENER
from ..routing import current_core, route

bp = Blueprint("knowledge", __name__)
MAX_PATH = 1000


def _refused(exc: knowledge_store.MoveRefused):
    status = 409 if exc.code in ("running", "unfinished", "source_away", "switched", "stuck", "none", "downloading") else 400
    r = jsonify(error=str(exc), code=exc.code)
    r.status_code = status
    return r


def _downloading() -> bool:
    try:
        from .toolsmith import service
        builds = service().store.all()
    except Exception:  # noqa: BLE001 - no Toolsmith here: no download either
        return False
    return any(isinstance(b, dict) and (b.get("knowledge_run") or {}).get("state") == "fetching" for b in builds)


def _no_downloads_now() -> None:
    """A download running now would write to the old place behind the move: she moves after it ends."""
    if _downloading():
        raise knowledge_store.MoveRefused("Toolsmith is downloading right now. Move them when that ends.", "downloading")
    if books.learning(current_core().state):
        raise knowledge_store.MoveRefused("Your bot is learning a library you added. Move them when that ends.", "downloading")


def _library():
    from ...zone1.archivist import for_state
    from ...zone1.folders import Library
    core = current_core()
    return Library(for_state(core.state, core.bus), core.state)


def _pinned(status: int = 200):
    r = jsonify(pinned=_library().pinned_view(),
                line="Your bot reads these in every chat, where they are. It never copies, moves or changes them.")
    r.status_code = status
    r.headers["Cache-Control"] = "no-store"
    return r


def _documents(lib, **more):
    r = jsonify(documents=lib.documents_view(), **more)
    r.headers["Cache-Control"] = "no-store"
    return r


def _file_arg() -> str | None:
    body = request.get_json(silent=True)
    raw = body.get("path") if isinstance(body, dict) else None
    if not isinstance(raw, str) or not raw.strip() or len(raw) > MAX_PATH or "\x00" in raw:
        return None
    return raw.strip().strip('"')


@route(bp, "POST", "/v1/knowledge/pick", access=OWNER_DEVICE)
def knowledge_pick():
    """Windows's own Open dialog, on this computer (D127), so she never types a path. It answers a path and changes
    nothing: Pin and Link check it as they check a typed one. From another device there is no dialog to see."""
    from ... import send_file
    body = request.get_json(silent=True)
    kind = body.get("kind") if isinstance(body, dict) else None
    if kind not in ("file", "files", "folder"):
        return jsonify(error='Send {"kind": "file"}, {"kind": "files"} or {"kind": "folder"}.'), 400
    # D130: which listener, set by the server. Never the peer's address alone: being local is no proof on the network.
    if request.environ.get("puffpai.listener") in (NETWORK_LISTENER, NETWORK_PAGE_LISTENER) \
            or request.remote_addr not in ("127.0.0.1", "::1") or not send_file.can_pick():
        if kind in ("file", "files"):                    # D134: the browser's own file input, then an upload
            return jsonify(path="", typed=True, upload=True, line="Choose the file from this device.")
        return jsonify(path="", typed=True, line=FOLDER_TYPED)
    try:
        if kind == "files":
            return jsonify(paths=[p.strip() for p in send_file.pick(kind).split("\n") if p.strip()])
        return jsonify(path=send_file.pick(kind))
    except send_file.SendRefused as exc:
        return jsonify(error=str(exc)), 409


FOLDER_TYPED = ("A folder is read where it is, so it can't come from this device. Type the path of a folder on your bot, "
                "or add its files one at a time.")


@route(bp, "POST", "/v1/knowledge/upload", access=OWNER_DEVICE)
def knowledge_upload():
    """One file from the device she is at (D134). It is on her list as a copy, read now. Pin and Send to... work on it.
    A replaced copy that was pinned stays pinned: its path is the same."""
    from ...zone1 import uploads
    lib = _library()
    try:
        got = uploads.save(lib, request.args.get("name"), request.stream, request.content_length)
    except uploads.UploadRefused as exc:
        return jsonify(error=str(exc), code=exc.code), exc.status
    except OSError:
        return jsonify(error=uploads.NOT_SAVED, code="not_saved"), 507
    ok, said = lib.read_now(Path(got["path"]))           # through the gate now, as a pin is. A second copy is read again
    if got["replaced"]:
        said = f"{got['name']} replaces your earlier copy and {said[len(got['name']) + 1:]}"
    return _documents(lib, ok=ok, said=said, **got)


@route(bp, "GET", "/v1/owner-files", access=PACKAGE_OK)
def owner_files_where():
    core = current_core()
    if g.caller.kind == "package" and not ((core.steward.read_manifest(g.caller.package_id) or {}).get("needs") or {}).get("owner_files"):
        return jsonify(error="Only a package that says it works on her own files can ask this."), 403
    if "path" in request.args:
        writes = g.caller.kind == "package" and ((core.steward.read_manifest(g.caller.package_id) or {}).get("needs") or {}).get("owner_files") == "write"
        if writes and not owner_files.edits_on(core.state):   # D140: off, and the package hears it from the Core too
            return jsonify(line=owner_files.EDITS_OFF)
        return jsonify(owner_files.where(core.state, request.args["path"]))
    return jsonify(made=str(owner_files.made_folder(core.state)))


@route(bp, "GET", "/v1/knowledge/files", access=OWNER)
def knowledge_files():
    r = jsonify(files=owner_files.recent(current_core().state))
    r.headers["Cache-Control"] = "no-store"
    return r


@route(bp, "POST", "/v1/knowledge/files/open", access=OWNER_DEVICE)
def knowledge_file_open():
    text = _file_arg()
    if text is None:
        return jsonify(error="Say which file."), 400
    if request.environ.get("puffpai.listener") == NETWORK_LISTENER:   # D130: to the browser that asked, not a far screen
        path, why = owner_files.for_device(current_core().state, text)
        if why:
            return jsonify(error=why), 400
        resp = send_file(path, as_attachment=True, download_name=Path(path).name)
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp
    why = owner_files.open_file(current_core().state, text)
    return (jsonify(error=why), 400) if why else jsonify(opened=True)


@route(bp, "POST", "/v1/knowledge/files/remove", access=OWNER_DEVICE)
def knowledge_file_remove():
    text = _file_arg()
    if text is None:
        return jsonify(error="Say which file."), 400
    why = owner_files.remove_file(current_core().state, text)
    return (jsonify(error=why), 400) if why else jsonify(removed=True, said=f"{Path(text).name} is deleted from your bot.")


@route(bp, "GET", "/v1/knowledge/pinned", access=OWNER)
def knowledge_pinned():
    return _pinned()


@route(bp, "POST", "/v1/knowledge/pinned", access=OWNER_DEVICE)
def knowledge_pin():
    from ...zone1.folders import FolderRefused
    text = _file_arg()
    if text is None:
        return jsonify(error=f'Send {{"path": "<a file on this computer>"}}, at most {MAX_PATH} characters.'), 400
    lib = _library()
    try:
        path = lib.pin(text)                             # the one file check runs in Library.pin
    except FolderRefused as exc:
        return jsonify(error=str(exc)), 400
    lib.scan_file(path)                                  # a line for her now; what it can't read shows on its row
    return _pinned()


@route(bp, "POST", "/v1/knowledge/pinned/remove", access=OWNER_DEVICE)
def knowledge_unpin():
    text = _file_arg()
    if text is None:
        return jsonify(error=f'Send {{"path": "<a pinned file>"}}, at most {MAX_PATH} characters.'), 400
    if not _library().unpin(text):
        return jsonify(error="That file is not pinned."), 404
    return _pinned()


@route(bp, "POST", "/v1/knowledge/pinned/fiction", access=OWNER_DEVICE)
def knowledge_pin_fiction():
    from ...zone1.folders import canon, file_problem
    body = request.get_json(silent=True)
    on = body.get("on") if isinstance(body, dict) else None
    text = _file_arg()
    if text is None or not isinstance(on, bool):
        return jsonify(error='Send {"path": "<a pinned file>", "on": true or false}.'), 400
    lib = _library()
    if not lib.set_fiction(text, on):
        return jsonify(error="That file is not pinned."), 404
    for p in lib.pinned():                               # a path can change after the pin: the walk's own check first
        if canon(p) == canon(text) and not file_problem(lib.state, p, data=lib.data_folder):
            lib.scan_file(p)                             # so the row's line is right
    return _pinned()


@route(bp, "GET", "/v1/knowledge/index", access=OWNER_DEVICE)
def knowledge_index():
    """D159: is it indexing now, how far along, and when it last finished. Reads; the first read after the Core starts
    asks for one background pass (D227)."""
    core = current_core()
    r = jsonify(index_status(core.state, core.bus))
    r.headers["Cache-Control"] = "no-store"
    return r


def index_status(state: Path | str, bus=None) -> dict:
    """D227: the one status the Knowledge page and chat both read (``GET /v1/knowledge/index``; chat's
    ``search_knowledge`` says it in words, :func:`index_said`). The first read after the Core starts asks for one pass in
    the background, so files fetched or added while it was stopped are read without a search."""
    from ...zone1.folders import index_on_first_look, index_view
    state = Path(state)
    index_on_first_look(state, bus)
    return dict(index_view(state), downloading=_downloading(), learning=bool(books.learning(state)),
                meaning=_meaning_view(state))


def _many(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


#: D227: the Knowledge page's headline when no pass runs (``logic.js`` ``indexNow``), with files and with none.
IDLE_DONE = "Indexing is done for now."
IDLE_NONE = "Not indexing right now."
#: D227: the made_of kinds, in the Knowledge page's own words (``logic.js`` ``madeOfLine``).
_MADE_OF_WORDS = (("fetched", "from books and downloads your bot fetched"), ("data", "in your bot's data folder"),
                  ("yours", "you added"), ("folders", "from folders you linked"), ("other", "from other places"))


def index_said(v: dict) -> str:
    """D227: :func:`index_status` in plain words for chat, from the very numbers the Knowledge page shows."""
    files, done, of = int(v.get("files") or 0), int(v.get("done") or 0), v.get("of")
    made = v.get("made_of") or {}
    parts = [f"{int(made.get(k) or 0):,} {words}" for k, words in _MADE_OF_WORDS if int(made.get(k) or 0)]
    out = []
    if v.get("running"):
        out.append("Indexing now: finding the files." if of is None else f"Indexing now: {done:,} of {_many(int(of), 'file')} checked.")
        out.append(f"{_many(files, 'file')} can be searched so far.")
    else:
        out.append(f"{IDLE_DONE} {_many(files, 'file')} can be searched." if files
                   else f"{IDLE_NONE} Nothing can be searched yet.")
    if files and parts:
        out.append("That is " + ", ".join(parts) + ".")
    bad = int(v.get("not_read") or 0)
    if bad:
        named = "; ".join(f"{x.get('name')}: {str(x.get('reason') or '').rstrip('.')}" for x in v.get("not_read_files") or [])
        out.append(f"{_many(bad, 'file')} could not be read, so {'it is' if bad == 1 else 'they are'} not searchable"
                   + (f" ({named}" + (f"; and {bad - len(v['not_read_files']):,} more" if bad > len(v["not_read_files"]) else "")
                      + ")" if named else "") + ".")
    if v.get("downloading"):
        out.append("Toolsmith is downloading for the library now; what it keeps is indexed as it comes.")
    m = v.get("meaning") or {}
    if m.get("on") or m.get("problem"):
        out.append(str(m.get("line") or ""))           # e.g. no embedding model: searching by words still works
    return " ".join(x for x in out if x)


def _meaning_view(state: Path) -> dict:
    """D187: search by meaning, in one line and one button for the Indexing tile."""
    import sqlite3
    from contextlib import closing
    from ...zone1 import meaning
    from ...zone2 import embedder, models, roles
    state = Path(state)
    v = embedder.view(state)
    model, size = v["model"], (f", {v['size_gb']} GB" if v["size_gb"] else "")
    try:
        here = models.runtime(state).models()
        v["installed"] = roles.catalog.is_installed(model, [str(m.get("name") or "") for m in here])
    except (OSError, ValueError):
        v["installed"] = None                          # the model server is not running: not known
    v["ready"] = v["pieces"] = 0
    db_path = state / "index" / "knowledge.db"
    if db_path.is_file():
        try:
            with closing(sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True, timeout=2)) as db:
                v["pieces"] = db.execute("SELECT COUNT(*) FROM chunks_docsize").fetchone()[0]
                v["ready"] = db.execute("SELECT COUNT(*) FROM vectors WHERE model = ?", (model,)).fetchone()[0]
        except sqlite3.Error:                          # busy, or made before D187: counts next time
            pass
    pull = roles.pulls(state).get(model) or {}
    v["button"] = ""
    v["reading"] = False                               # D203: the page's headline says how far, so this line doesn't
    if v["problem"]:
        v["line"] = f"{embedder.LABEL}: off. {v['problem']}"
    elif pull.get("state") in ("asking", "downloading"):
        v["line"] = f"{embedder.LABEL}: {pull.get('line') or 'downloading.'}"
    elif v["on"]:
        if v["installed"] is False:
            v["line"] = f"{embedder.LABEL}: on, but {model} is not on this computer, so search finds words only."
        elif v["ready"] >= v["pieces"]:
            v["line"] = f"{embedder.LABEL}: on, with {model}. A question finds passages that mean the same, in other words."
        elif v["installed"] is None:                   # the model server did not answer: a search can't read them now
            v["line"] = (f"{embedder.LABEL}: on, with {model}. {v['ready']:,} of {v['pieces']:,} pieces are ready. "
                         "The rest are read after the model server is running again, the next time you search.")
        elif meaning.reading(db_path):
            v["reading"] = True
            v["line"] = f"{embedder.LABEL}: on, with {model}."
        else:                                          # nothing reads them until a search or a new file starts it
            v["line"] = (f"{embedder.LABEL}: on, with {model}. {v['ready']:,} of {v['pieces']:,} pieces are ready. "
                         "The rest are read the next time you search.")
        v["button"] = "Turn off"
    else:
        v["line"] = f"{embedder.LABEL}: off. Search finds the words you type."
        if pull.get("state") in ("failed", "declined", "no_answer", "cancelled") and pull.get("line"):
            v["line"] += " " + pull["line"]
        v["button"] = "Turn on" if v["installed"] else f"Turn on (downloads {model}{size})"
    return v


@route(bp, "POST", "/v1/knowledge/meaning", access=OWNER_DEVICE)
def knowledge_meaning():
    """D187: ``{on: true}`` turns search by meaning on, after a Yes card to download its model when it is not here
    (``roles.ask_pull``, the same path as any model); ``{on: false}`` turns it off. Search finds words meanwhile."""
    from ...zone1 import meaning
    from ...zone2 import embedder, models, roles
    from .models import ask_pull
    body = request.get_json(silent=True)
    on = body.get("on") if isinstance(body, dict) else None
    if not isinstance(on, bool):
        return jsonify(error='Send {"on": true} or {"on": false}.'), 400
    core = current_core()
    state = Path(core.state)
    if not on:
        embedder.save(state, on=False)
        return jsonify(meaning=_meaning_view(state))
    said = embedder.problem(state)
    if said:
        return jsonify(error=said), 409
    model = embedder.model_name(state)
    try:
        here = [str(m.get("name") or "") for m in models.runtime(state).models()]
    except (OSError, ValueError):
        return jsonify(error="The model server is not running, so search by meaning can't be turned on now."), 503

    def turn_on() -> str:
        said = roles.local_problem(state, model, listed_only=False)
        if said:
            return said
        embedder.save(state, on=True, model=model)
        meaning.soon(state, state / "index" / "knowledge.db")
        return f"{embedder.LABEL} is on. Your bot reads your knowledge for meaning in the background."

    if roles.catalog.is_installed(model, here):
        said = turn_on()
        if not embedder.saved(state).get("on"):
            return jsonify(error=said), 409
        return jsonify(meaning=_meaning_view(state))
    row = {"id": model, "label": model, "disk_gb": embedder.SIZES_GB.get(model), "roles": [],
           "for": "search by meaning in your knowledge (it reads only what is already indexed)"}
    return ask_pull(core, row, turn_on)


@route(bp, "GET", "/v1/knowledge/documents", access=OWNER)
def knowledge_documents():
    return _documents(_library())


@route(bp, "POST", "/v1/knowledge/documents", access=OWNER_DEVICE)
def knowledge_add_document():
    from ...zone1.folders import FolderRefused
    text = _file_arg()
    if text is None:
        return jsonify(error=f'Send {{"path": "<a file on this computer>"}}, at most {MAX_PATH} characters.'), 400
    lib = _library()
    try:
        path = lib.add(text)                             # the one file check runs in Library.add
    except FolderRefused as exc:
        return jsonify(error=str(exc)), 400
    ok, said = lib.read_now(path)                        # a line for her now; what it can't read shows on its row
    return _documents(lib, name=path.name, path=str(path), ok=ok, said=said)


@route(bp, "POST", "/v1/knowledge/documents/named", access=OWNER_DEVICE)
def knowledge_document_named():
    from ...zone1.folders import FolderRefused, LibraryBusy
    body = request.get_json(silent=True)
    on = body.get("on") if isinstance(body, dict) else None
    text = _file_arg()
    if text is None or not isinstance(on, bool):
        return jsonify(error='Send {"path": "<a file on your list>", "on": true or false}.'), 400
    lib = _library()
    try:
        if not lib.set_named(text, on):
            return jsonify(error="That file is not on your list."), 404
    except LibraryBusy as exc:
        return jsonify(error=str(exc)), 409
    except FolderRefused as exc:
        return jsonify(error=str(exc)), 400
    return _documents(lib)


@route(bp, "POST", "/v1/knowledge/documents/remove", access=OWNER_DEVICE)
def knowledge_remove_document():
    from ...zone1.folders import LibraryBusy
    text = _file_arg()
    if text is None:
        return jsonify(error=f'Send {{"path": "<a file on your list>"}}, at most {MAX_PATH} characters.'), 400
    lib = _library()
    try:
        said = lib.remove_document(text)
    except LibraryBusy as exc:
        return jsonify(error=str(exc)), 409
    if said is None:
        return jsonify(error="That file is not on your list."), 404
    return _documents(lib, said=said)


@route(bp, "GET", "/v1/knowledge/recommended", access=OWNER_DEVICE)
def knowledge_recommended():
    """What a moved bot came with (D148), for her to pick from. Only reads."""
    from ... import bot_move
    core = current_core()
    r = jsonify(rows=bot_move.recommended(core.state, core.registry))
    r.headers["Cache-Control"] = "no-store"
    return r


@route(bp, "GET", "/v1/knowledge/place", access=OWNER)
def knowledge_place():
    return jsonify(knowledge_store.view(current_core().state))


@route(bp, "POST", "/v1/knowledge/place", access=OWNER_DEVICE)
def knowledge_place_move():
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    raw = body.get("path")
    if not isinstance(raw, str) or len(raw) > MAX_PATH or "\x00" in raw:
        return jsonify(error=f'Send {{"path": "<a folder on this computer>"}}, at most {MAX_PATH} characters.'), 400
    try:
        _no_downloads_now()
        got = knowledge_store.start(current_core().state, raw, leave_old=body.get("leave_old") is True)
    except knowledge_store.MoveRefused as exc:
        return _refused(exc)
    return jsonify(got), 202


@route(bp, "POST", "/v1/knowledge/place/resume", access=OWNER_DEVICE)
def knowledge_place_resume():
    try:
        return jsonify(knowledge_store.resume(current_core().state)), 202
    except knowledge_store.MoveRefused as exc:
        return _refused(exc)


@route(bp, "POST", "/v1/knowledge/place/cancel", access=OWNER_DEVICE)
def knowledge_place_cancel():
    try:
        return jsonify(knowledge_store.cancel(current_core().state))
    except knowledge_store.MoveRefused as exc:
        return _refused(exc)


def _screen():
    """Drawbridge's text rules for a dropped library, as for a download. None here: it waits (fail closed)."""
    from .toolsmith import service
    try:
        return service().ports.screen_knowledge
    except Exception:  # noqa: BLE001 - no Toolsmith host here
        return None


@route(bp, "GET", "/v1/knowledge/sources", access=OWNER_DEVICE)
def knowledge_sources():
    core = current_core()
    state = core.state
    books.look(state, core.registry, _screen())
    items = fetched.sources(state)
    from ...packages import knowledge_pack
    return jsonify(items=[{k: r[k] for k in ("source", "title", "url", "license", "size", "fetched_at", "file")}
                          for r in items],
                   count=len(items), bytes=sum(int(r["size"]) for r in items),
                   libraries=knowledge_pack.mark(state, core.registry, books.libraries(state)),
                   waiting=books.waiting(state), drop_folder=str(fetched.root(state)))


def _book(fn, *args):
    try:
        return jsonify(fn(*args))
    except books.BookRefused as exc:
        return jsonify(error=str(exc)), 400


@route(bp, "POST", "/v1/knowledge/packs/save", access=OWNER_DEVICE)
def knowledge_pack_save():
    """D188: one library of fetched public material as a knowledge pack folder (``{source, files?, name?}``; ``source``
    is the library's own name, never a path). Her folders, documents, uploads and vault are never in one."""
    from ...packages import knowledge_pack
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    if not isinstance(body.get("files", False), bool) or not isinstance(body.get("name") or "", str):
        return jsonify(error='Send {"source": "<a library>", "files": true or false}.'), 400
    try:
        got = knowledge_pack.save(current_core().state, body.get("source"), include_files=bool(body.get("files")),
                                  name=body.get("name"))
    except knowledge_pack.PackError as exc:
        return jsonify(error=exc.problems[0], problems=exc.problems), 400
    return jsonify(saved=got, folder=str(knowledge_pack.packs_dir(current_core().state)))


@route(bp, "POST", "/v1/knowledge/books/remove", access=OWNER_DEVICE)
def knowledge_book_remove():
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    if _downloading():
        return jsonify(error="Toolsmith is downloading right now. Remove it when that ends."), 409
    core = current_core()
    return _book(books.remove, core.state, body.get("source"), body.get("file"), core.registry)


@route(bp, "POST", "/v1/knowledge/books/look", access=OWNER_DEVICE)
def knowledge_book_look():
    core = current_core()
    return jsonify(looking=books.look(core.state, core.registry, _screen()), waiting=books.waiting(core.state))


@route(bp, "GET", "/v1/knowledge/books/read", access=OWNER_DEVICE)
def knowledge_book_read():
    a = request.args
    return _book(books.read_text, current_core().state, a.get("source"), a.get("file"), a.get("part"))


@route(bp, "GET", "/v1/knowledge/books/articles", access=OWNER_DEVICE)
def knowledge_book_articles():
    a = request.args
    return _book(books.articles, current_core().state, a.get("source"), a.get("q"), a.get("page"))


@route(bp, "GET", "/v1/knowledge/books/article", access=OWNER_DEVICE)
def knowledge_book_article():
    a = request.args
    return _book(books.article, current_core().state, a.get("source"), a.get("url"))


@route(bp, "POST", "/v1/knowledge/find", access=OWNER_DEVICE)
def knowledge_find():
    """Find more books (v1's Find more knowledge): her words go through the same screen and the same plan card as any
    build's topics, and nothing downloads before her Yes on that card (D99)."""
    from .toolsmith import Paused, service
    body = request.get_json(silent=True)
    words = " ".join(str(body.get("words") or "").split())[:60] if isinstance(body, dict) else ""
    if not words:
        return jsonify(error="Type what it should know about."), 400
    try:
        return jsonify(service().plan_books(words)), 201
    except Paused as exc:
        return jsonify(error=str(exc)), 409
