"""D173 test kit: a Core with Toolsmith's host on fake ports, packages in the Registry, and the Core's own tool path
faked at the port (``open_tools``, ``open_tool_call``, ``open_skills``), so no real model, package or network."""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

from toolsmith_fakes import FakePorts, Link, World, flask_transport
from puffpai_core.registry.store import row_from_manifest

JOB = {"name": "Daily headlines", "does": "Shows the news headlines", "sample_ask": "What are the headlines?"}
CAND = {"full_name": "acme/newsboard", "stars": 5}


class HeldRunner:
    """Toolsmith's process "runs" (never ends by itself); the test holds its token and drives the routes."""

    def __init__(self) -> None:
        self.tokens: dict[str, str] = {}
        self.exits: dict[str, object] = {}
        self.done: set[str] = set()

    def launch(self, do, build_id, token, *, cache, on_exit):
        self.tokens[build_id] = token
        self.exits[build_id] = on_exit
        return self

    def wait(self, timeout=None):
        return False

    def stop(self):
        pass


class Kit:
    def __init__(self, tmp_path, state) -> None:
        self.ports = FakePorts(tmp_path)
        self.manifests: dict[str, dict] = {}
        self.ports.steward = SimpleNamespace(read_manifest=lambda pid: self.manifests.get(pid))
        self.tool_lists: dict[str, list[dict]] = {}
        self.calls: list[tuple[str, dict]] = []
        self.answer = lambda name, args: {"ok": True, "result": "Top story: rain tomorrow.", "asked": False}
        self.skills: list[dict] = []
        self.ports.open_tools = lambda pkgs: [t for p in pkgs for t in self.tool_lists.get(p, [])]
        self.ports.open_tool_call = self._call
        self.ports.open_skills = lambda ids: [s for s in self.skills if s["id"] in ids]
        self.world = World(tmp_path, state, ports=self.ports)
        self.host = self.world.host
        self.runner = HeldRunner()
        self.host.runner = self.runner

    def _call(self, name, args):
        self.calls.append((name, dict(args)))
        return self.answer(name, args)

    def add(self, pid, kind="tool", *, data_dir=None, keys=(), changes=(), owner_files=None, tools=(), desc=""):
        man = {"id": pid, "kind": kind, "name": pid.title(), "description": desc or f"{pid} things",
               "needs": {**({"keys": list(keys)} if keys else {}), **({"owner_files": owner_files} if owner_files else {})},
               "abilities": {"changes": list(changes)}, "data": {"keep_on_remove": "ask"}}
        self.manifests[pid] = man
        sha = hashlib.sha256(json.dumps(man, sort_keys=True).encode("utf-8")).hexdigest()   # its installed manifest sha
        self.world.registry.add(row_from_manifest(man, "store:verified", status="running", data_dir=data_dir,
                                                  manifest_sha=sha))
        self.tool_lists[pid] = [{"name": f"{pid}__{n}", "description": d,
                                 "input_schema": {"type": "object", "properties": {"q": {"type": "string",
                                                                                          "description": d}}}}
                                for n, d in tools]

    def plan(self) -> tuple[dict, str]:
        st = self.host.settings()
        b = self.host.store.create("daily news headlines", [JOB], st)
        got = self.host.agent_plan(b["id"], {"jobs": [{**JOB, "plan": {"candidates": [CAND]}}]})
        return self.host.store.read(b["id"]), got["consent"]

    def yes(self, build_id, cid, use=None) -> dict:
        if use is not None:
            self.host.use_offers(build_id, cid, use)
        self.ports.consent.say_yes(cid)
        self.host.start(build_id, cid)
        return self.host.store.read(build_id)

    def link(self, build_id) -> Link:
        return Link(flask_transport(self.world.app, self.runner.tokens[build_id]), build_id)

    def model_tools(self, build_id, job_id="") -> list[dict]:
        """The tools the Core gives the model for one turn (a local turn, recorded by the fake model)."""
        seen = {}

        def turn(system, messages, tools):
            seen["tools"], seen["messages"] = tools, messages
            return {"content": [{"type": "text", "text": "ok"}], "stop": "end_turn", "usage": None}
        self.ports.local_replies = turn
        self.host.agent_model(build_id, {"system": "s", "messages": [{"role": "user", "content": [
            {"type": "text", "text": "The job: Daily headlines"}]}], "tools": [{"name": "download"}], "job": job_id})
        return seen


__all__ = ["CAND", "HeldRunner", "JOB", "Kit"]
