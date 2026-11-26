"""Stop on bypass (D26): a native package caught connecting around the Bridge proxy is stopped at once.

How: every ``interval`` seconds the watch reads this computer's TCP table
(IPv4 and IPv6, with the owning process id: Windows ``GetExtendedTcpTable``,
Linux ``/proc/net`` joined to ``/proc/<pid>/fd``, Mac ``lsof``) and
compares it with the process ids in each running package's job
(Steward's ``pids(package_id)``, lane L1). A package process that holds a TCP
connection to anything but loopback went around the proxy (the proxy itself
is on 127.0.0.1, and the Core's own traffic is not in any package's
job). Connections that arrive at a port the same process listens on are
inbound (the owner opened the app to her home network) and do not count.

**This computer too (D223).** With ``loopback_ok(package_id, port)`` (the Core wires
``Zone3.loopback_ok``), a package's dial to a program on this computer (any of its addresses:
loopback, 0.0.0.0, its LAN address and its other network cards') counts as a bypass too, unless that program is the package's own, the Bridge
proxy, or the Core's API. A program she said Yes to is reached only through the proxy, never
dialled straight. A dial is told from an accepted connection by the table itself (see
:func:`find_bypass`). Without the hook (the native tries, D198) this computer stays exempt, as
before. Same limits as below: a poll, TCP only, the job's processes only. It sees a raw socket
as well as a well-behaved HTTP client, since it reads the computer's own table. Not seen: a
program on this computer that closed its listener and kept the connection (its end then looks
like a caller's), and toward another computer, a dial made from a port the package listens on.

Steward (lane L1) gives exactly three calls: ``running() -> [id]``,
``pids(id) -> [int]`` (every process in the package's job, so the
real program a launcher started is watched too, not only the launcher) and
``stop(id, reason: str)``. If any of them is missing, or ``running()`` or the
TCP table fails, the watch is **not running** and says so plainly
(:meth:`BypassWatch.status`, and one card that suggests safe mode). It never
quietly watches nothing.

Then, in this order: Steward stops the package (``stop(package_id, reason)``),
one ledger line (``via: direct``, ``around_the_bridge``), ``egress.observed``
on the Bus, and a card with two buttons only: **Start again** and **Remove**.

**Native tries too (D198).** Each of ``sources`` (Toolsmith's ``Trials``) gives
``bypass_watched() -> {key: (subject, [pid])}``: the processes in the job objects
of each open try that runs as a program on this computer (never a try in its
Docker box, nor a Docker app's try: their traffic is Docker's, behind the
wall). A try caught connecting around the proxy is ended by
``bypass_caught(key, conn)`` (its folder goes, nothing of it is added, and the
build's own record says so in a plain line), with the same ledger line and
event under the try's subject. No card for her: the build's record and the job's
line say it. A source that can't list its programs is said once, on a card.
The same honest limits hold for tries as for packages.

Honest limits (said on the Bridge page): this is a poll, so a short
connection that opens and closes between two reads can slip; UDP has no
remote address in the table and is not seen; a process that left the job
(or was started outside it) is not watched; Docker packages are not
watched this way (Docker's traffic does not leave from the package's own
processes), the Docker wall holds them instead (D30). On Linux and Mac a
process that left its session after its parent died has left the job
(``steward.jobs``); a Mac's table comes from ``lsof``, a whole program run
on each pass.
"""

from __future__ import annotations

import ctypes
import ipaddress
import os
import socket
import threading
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Protocol

from ..steward import ports
from . import hosts

AF_INET, AF_INET6 = 2, 23
TCP_TABLE_OWNER_PID_ALL = 5
LISTEN = 2
STATES = {1: "closed", 2: "listen", 3: "syn_sent", 4: "syn_rcvd", 5: "established", 6: "fin_wait1",
          7: "fin_wait2", 8: "close_wait", 9: "closing", 10: "last_ack", 11: "time_wait", 12: "delete_tcb"}
CARD_LINE = ("{name} reached the internet around the Bridge, so it was stopped. "
             "Start it again, or remove it.")
#: D223: the same card when what it reached was a program on this computer she did not say Yes to.
LOCAL_CARD_LINE = ("{name} reached a program on this computer you did not allow, so it was stopped. "
                   "Start it again, or remove it.")
LOCAL_STOP_FAILED_LINE = ("{name} reached a program on this computer you did not allow. PuffPAI tried to stop it, but "
                          "it did not stop. Remove it, or restart PuffPAI in safe mode.")
STOP_FAILED_LINE = ("{name} reached the internet around the Bridge. PuffPAI tried to stop it, but it did not stop. "
                    "Remove it, or restart PuffPAI in safe mode.")
NOT_WATCHING_LINE = ("PuffPAI can't watch for apps that go around the Bridge right now ({why}), so one that did "
                     "would not be stopped. Restart PuffPAI in safe mode to be sure.")
CANT_WATCH_APP_LINE = ("PuffPAI can't see the programs of {name}, so it can't tell if it goes around the Bridge. "
                       "Stop it, or restart PuffPAI in safe mode.")
CANT_WATCH_TRIES_LINE = ("PuffPAI can't see the programs of the apps Toolsmith is trying, so it can't tell if one goes "
                         "around the Bridge. Stop the build, or restart PuffPAI in safe mode.")
#: D198: the build's record when a native try went around the Bridge (``Trials.bypass_caught`` says its own words).
TRY_LINE = "An app Toolsmith was trying reached the internet around the Bridge, so its try was ended."
STEWARD_CALLS = ("running", "pids", "stop")
WHY = {"steward_incomplete": "Steward can't list, watch or stop apps",
       "running_failed": "Steward couldn't say which apps are running",
       "no_tcp_table": "this computer wouldn't list its connections",
       "not_windows": "this kind of computer has no list of connections the watch can read"}


class Steward(Protocol):
    """What the watch needs from Steward (lane L1)."""

    def running(self) -> Iterable[str]: ...                  # package ids running now
    def pids(self, package_id: str) -> Iterable[int]: ...    # process ids in its job
    def stop(self, package_id: str, reason: str) -> Any: ...  # stop at once, everything in the job


@dataclass(frozen=True)
class Conn:
    pid: int
    local: str
    local_port: int
    remote: str
    remote_port: int
    state: str


def _port(raw: int) -> int:
    return socket.ntohs(raw & 0xFFFF)


def tcp_table() -> list[Conn]:
    """Every TCP connection on this computer with its owning process. Raises when it can't be read."""
    if os.name != "nt":
        return [Conn(*row) for row in ports.tcp_rows()]
    iphlpapi = ctypes.WinDLL("iphlpapi.dll")
    out: list[Conn] = []
    for family in (AF_INET, AF_INET6):
        size = ctypes.c_ulong(0)
        iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False, family, TCP_TABLE_OWNER_PID_ALL, 0)
        for _ in range(4):
            buf = ctypes.create_string_buffer(size.value + 4096)
            size = ctypes.c_ulong(len(buf))
            rc = iphlpapi.GetExtendedTcpTable(buf, ctypes.byref(size), False, family, TCP_TABLE_OWNER_PID_ALL, 0)
            if rc == 0:
                break
            if rc != 122:                    # ERROR_INSUFFICIENT_BUFFER: grow and retry
                raise OSError(rc, "GetExtendedTcpTable failed")
        else:
            raise OSError(122, "GetExtendedTcpTable kept growing")
        raw = buf.raw
        count = int.from_bytes(raw[0:4], "little")
        if family == AF_INET:
            row, base = 24, 4
            for i in range(count):
                r = raw[base + i * row: base + (i + 1) * row]
                state, laddr, lport, raddr, rport, pid = (int.from_bytes(r[j:j + 4], "little") for j in range(0, 24, 4))
                out.append(Conn(pid, socket.inet_ntoa(r[4:8]), _port(lport), socket.inet_ntoa(r[12:16]),
                                _port(rport), STATES.get(state, str(state))))
        else:
            row, base = 56, 4
            for i in range(count):
                r = raw[base + i * row: base + (i + 1) * row]
                laddr, rem = r[0:16], r[24:40]
                lport = int.from_bytes(r[20:24], "little")
                rport = int.from_bytes(r[44:48], "little")
                state = int.from_bytes(r[48:52], "little")
                pid = int.from_bytes(r[52:56], "little")
                out.append(Conn(pid, str(ipaddress.IPv6Address(laddr)), _port(lport),
                                str(ipaddress.IPv6Address(rem)), _port(rport), STATES.get(state, str(state))))
    return out


def _local_only(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_unspecified


def _ip(addr: str) -> Any:
    try:
        ip = ipaddress.ip_address(str(addr).split("%", 1)[0])
    except ValueError:
        return None
    return ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped else ip


def _listeners_at(remote: str, port: int, conns: list[Conn]) -> list[Conn]:
    """D223: the listen rows a dial to (*remote*, *port*) on this computer reaches: those bound to that very address,
    else those bound to every address (0.0.0.0, ``::``), which is where the system sends it. [] when nothing listens
    there: then *remote* is a caller's own port, and the connection was accepted, not dialled."""
    rows = [x for x in conns if x.state == "listen" and x.local_port == port]
    there = _ip(remote)
    exact = [x for x in rows if _ip(x.local) == there]
    if exact:
        return exact
    if getattr(there, "is_unspecified", False):
        return rows
    return [x for x in rows if getattr(_ip(x.local), "is_unspecified", False)]


def find_bypass(pids: Iterable[int], conns: Iterable[Conn],
                loopback_ok: Callable[[int], bool] | None = None) -> list[Conn]:
    """Connections owned by *pids* (the package's whole job) that go around the Bridge proxy.

    Past this computer: every connection, except one whose local port a process of the job listens on (inbound, as
    before; so a dial made from such a port toward another computer is not seen either, an old limit). On this
    computer, with *loopback_ok* (D223): this computer is every address it has (loopback, 0.0.0.0, its LAN and other
    network cards' addresses, IPv6, IPv4-mapped: ``hosts.is_this_computer``, and every local address in the table
    itself), and what the table shows decides. A connection whose other end is a listener was dialled, and
    is a bypass unless the job itself owns that listener (any of its processes, any address, a wildcard bind too) or
    *loopback_ok* says yes to its port (the Bridge proxy, the Core's API, its own port). One whose other end nothing
    listens on was accepted (the other end is a caller's own port), whichever process of the job holds it and whether
    or not its listener is still open. Without *loopback_ok* this computer is exempt, as before D223."""
    watch = {int(p) for p in pids if int(p) > 0}
    if not watch:
        return []
    conns = list(conns)
    mine = [c for c in conns if c.pid in watch]
    listening = {(c.pid, c.local_port) for c in mine if c.state == "listen"}
    here = {_ip(x.local) for x in conns} - {None}          # every address a socket here is bound to is this computer's
    out = []
    for c in mine:
        if c.state == "listen":
            continue
        this_computer = _local_only(c.remote) or (loopback_ok is not None and (_ip(c.remote) in here
                                                                               or hosts.is_this_computer(c.remote)))
        if not this_computer:
            if (c.pid, c.local_port) not in listening:
                out.append(c)
            continue
        if loopback_ok is None or not c.remote_port:
            continue
        owners = _listeners_at(c.remote, c.remote_port, conns)
        if owners and not all(x.pid in watch for x in owners) and not loopback_ok(c.remote_port):
            out.append(c)
    return out


class BypassWatch:
    """The connection watch. ``check_once()`` is one pass; ``start()`` runs it on a thread."""

    def __init__(self, steward: Steward, *, ledger: Any = None, bus: Any = None, registry: Any = None,
                 on_card: Callable[[dict], None] | None = None, interval: float = 0.5,
                 table: Callable[[], list[Conn]] = tcp_table, sources: list | None = None,
                 loopback_ok: Callable[[str, int], bool] | None = None) -> None:
        self.steward = steward
        self.loopback_ok = loopback_ok              # D223: (package id, port) -> may it hold that local connection?
        self.sources = sources if sources is not None else []      # D198: native tries (Trials), watched too
        self.ledger = ledger
        self.bus = bus
        self.registry = registry
        self.on_card = on_card
        self.interval = interval
        self.table = table
        self.stopped: list[dict] = []
        self.missing = [n for n in STEWARD_CALLS if not callable(getattr(steward, n, None))]
        self.problem = "steward_incomplete" if self.missing else \
            ("not_windows" if table is tcp_table and not ports.has_tcp_table() else "")
        self.blind: set[str] = set()                 # packages whose programs it could not list
        self._told: set[str] = set()
        self._halt = threading.Event()
        self._thread: threading.Thread | None = None

    # -- what it says about itself ---------------------------------------------
    def status(self) -> dict:
        """``{running, reason, line, safe_mode, missing, blind}``: plain, never a quiet "all fine"."""
        watching = not self.problem and self._thread is not None and self._thread.is_alive()
        reason = self.problem or ("" if watching else "not_started")
        return {"running": watching, "reason": reason,
                "line": NOT_WATCHING_LINE.format(why=WHY.get(self.problem, "it was not started")) if reason else "",
                "safe_mode": bool(self.problem), "missing": list(self.missing), "blind": sorted(self.blind)}

    def _card_once(self, key: str, card: dict) -> None:
        if key in self._told:
            return
        self._told.add(key)
        if self.on_card is not None:
            try:
                self.on_card(card)
            except Exception:  # noqa: BLE001
                pass

    def _broken(self, problem: str) -> list[dict]:
        self.problem = problem
        self._card_once("watch:" + problem, {"kind": "watch_not_running", "reason": problem,
                                             "line": NOT_WATCHING_LINE.format(why=WHY[problem]),
                                             "buttons": ["safe_mode"]})
        return []

    def check_once(self) -> list[dict]:
        if self.problem:
            return self._broken(self.problem)
        try:
            running = list(self.steward.running())
        except Exception:  # noqa: BLE001 - said plainly, never a silent []
            return self._broken("running_failed")
        tries = self._tries()
        if not running and not tries:
            return []
        try:
            conns = self.table()
        except Exception:  # noqa: BLE001
            return self._broken("no_tcp_table")
        caught = [self._end_try(src, key, subject, hits[0]) for src, key, subject, pids in tries
                  for hits in [find_bypass(pids, conns)] if hits]
        for pkg in running:
            try:
                pids = [int(x) for x in self.steward.pids(pkg)]
            except Exception:  # noqa: BLE001 - this one app can't be watched: said on a card
                self.blind.add(str(pkg))
                self._card_once("blind:" + str(pkg), {"kind": "watch_blind", "package": str(pkg),
                                                      "line": CANT_WATCH_APP_LINE.format(name=self._name(pkg)),
                                                      "buttons": ["stop", "safe_mode"]})
                continue
            self.blind.discard(str(pkg))
            hits = find_bypass(pids, conns, self._local_rule(pkg))
            if hits:
                caught.append(self._stop(pkg, hits[0]))
        return caught

    def _local_rule(self, pkg: str) -> Callable[[int], bool] | None:
        """*pkg*'s ``loopback_ok``, asked once per port in this pass; one that fails says no (fail closed)."""
        if self.loopback_ok is None:
            return None
        said: dict[int, bool] = {}

        def ok(port: int) -> bool:
            if port not in said:
                try:
                    said[port] = self.loopback_ok(pkg, port) is True
                except Exception:  # noqa: BLE001
                    said[port] = False
            return said[port]
        return ok

    def _tries(self) -> list[tuple[Any, str, str, list[int]]]:
        """``(source, key, subject, pids)`` for each native try the sources watch now (D198)."""
        out = []
        for src in list(self.sources):
            try:
                got = src.bypass_watched()
                rows = [(src, str(k), str(s), [int(p) for p in pids]) for k, (s, pids) in dict(got).items()]
            except Exception:  # noqa: BLE001 - this source's tries can't be watched: said once on a card
                self._card_once("blind:tries", {"kind": "watch_blind", "package": None,
                                                "line": CANT_WATCH_TRIES_LINE, "buttons": ["safe_mode"]})
                continue
            out += rows
        return out

    def _end_try(self, src: Any, key: str, subject: str, hit: Conn) -> dict:
        """A native try went around the Bridge: its source ends it at once and keeps the line in the build's record,
        then the same ledger line and event as for a package."""
        try:
            line = str(src.bypass_caught(key, hit) or TRY_LINE)
        except Exception:  # noqa: BLE001 - the ledger line still says it
            line = TRY_LINE
        if self.ledger is not None:
            self.ledger.record(subject, host=hit.remote, port=hit.remote_port, outcome="refused",
                               code="around_the_bridge", via="direct", method="CONNECT")
        if self.bus is not None:
            from ..bus import Bus, Source
            payload = {"subject": subject, "host": hit.remote if ":" not in hit.remote else "unknown",
                       "port": hit.remote_port, "via": "direct", "outcome": "allowed",
                       "reason_code": "around_the_bridge", "matched": None}
            self.bus.publish(Bus.message("egress.observed", payload, Source("core", "core:bridge")))
        card = {"kind": "bypass_try", "try": key, "line": line}
        self.stopped.append(card)
        return card

    def _name(self, pkg: str) -> str:
        try:
            row = self.registry.get(pkg) if self.registry is not None else None
            return (row or {}).get("name") or pkg
        except Exception:  # noqa: BLE001
            return pkg

    def _stop(self, pkg: str, hit: Conn) -> dict:
        here = _local_only(hit.remote)                 # D223: a program on this computer, not the internet
        reason = ("Reached a program on this computer you did not allow" if here
                  else "Reached the internet around the Bridge")
        stopped = True
        try:
            self.steward.stop(pkg, reason)          # first, at once
        except Exception:  # noqa: BLE001 - recorded and carded below, with what happened
            stopped = False
        subject = f"pkg:{pkg}"
        if self.ledger is not None:
            self.ledger.record(subject, host=hit.remote, port=hit.remote_port, outcome="refused",
                               code="around_the_bridge", via="direct", method="CONNECT")
        if self.bus is not None:
            from ..bus import Bus, Source
            payload = {"subject": subject, "host": "unknown", "port": hit.remote_port, "via": "direct",
                       "outcome": "allowed", "reason_code": "around_the_bridge", "matched": None}
            if ":" not in hit.remote:
                payload["host"] = hit.remote
            self.bus.publish(Bus.message("egress.observed", payload, Source("core", "core:bridge")))
        if self.registry is not None:
            try:
                self.registry.update(pkg, status="broken")
                self.registry.set_health(pkg, False, reason + ", so it was stopped.")
            except Exception:  # noqa: BLE001
                pass
        name = self._name(pkg)
        card = {"kind": "bypass", "package": pkg, "stopped": stopped,
                "line": ((LOCAL_CARD_LINE if here else CARD_LINE) if stopped else
                         (LOCAL_STOP_FAILED_LINE if here else STOP_FAILED_LINE)).format(name=name),
                "buttons": ["start_again", "remove"] if stopped else ["remove", "safe_mode"]}
        self.stopped.append(card)
        if self.on_card is not None:
            try:
                self.on_card(card)
            except Exception:  # noqa: BLE001
                pass
        return card

    def start(self) -> None:
        """Run the watch on a thread. A Steward without the three calls: not started, said on a card."""
        if self._thread is not None:
            return
        if self.problem:
            self._broken(self.problem)
            return
        self._halt.clear()

        def loop() -> None:
            while not self._halt.wait(self.interval):
                try:
                    self.check_once()
                except Exception:  # noqa: BLE001 - one bad pass never ends the watch
                    pass
        self._thread = threading.Thread(target=loop, name="bridge-bypass-watch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._halt.set()
        if self._thread is not None:
            self._thread.join(5)
            self._thread = None


__all__ = ["BypassWatch", "CARD_LINE", "Conn", "LOCAL_CARD_LINE", "NOT_WATCHING_LINE", "STEWARD_CALLS", "Steward",
           "TRY_LINE", "find_bypass", "tcp_table"]
