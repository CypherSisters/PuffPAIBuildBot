"""D217 LIVE, round four: the wall's own services are not the app's to touch, and the ordinary things an app needs still
work. d217 names only; every test lists Docker before and after and asserts nothing else changed.

(1) a model-driven try can't exec into BuildBot's gate (or a page gate), so a listener bound to 127.0.0.1 on this PC is
    never reached and nothing reaches the internet around the Bridge; an ordinary ``exec -T web <cmd>`` still works.
(2) profiles: ``--profile <name>`` is passed by the Core and the wall checks the profiled services (a profiled service
    with a bind outside the folder is refused; a clean one runs).
(3) ``run --rm <service> <cmd>``: the one-off container is on the wall's network, not privileged, has the service's own
    mounts, carries the wall's labels and is gone afterwards; ``exec -u``/``run -u`` by user name and root work.
(4) ``config`` output never hands the model the try's Bridge credential.
"""

from __future__ import annotations

import http.server
import json
import threading
from pathlib import Path

import pytest

from test_t11_d217_live import PY, _repo, _try, dk, proxy, snapshot, untouched, world  # noqa: F401
from test_t11_d217_live2 import DOWNLOAD, GIVE_UP, model, run_step, told
from puffpai_core.zone3.toolsmith import tries

pytestmark = [pytest.mark.docker]
q = chr(34)
WEB = ("services:\n  web:\n    image: " + PY + "\n    command: [python, -m, http.server, " + q + "8000" + q +
       ", --directory, /site]\n    volumes:\n      - ./site:/site:ro\n    ports:\n      - " + q + "{port}:8000" + q + "\n")


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"D217-HOST-ONLY-PAGE")

    def log_message(self, *a):
        pass


def drive(world, tmp_path, name, compose, runs, extra=None, after=None):
    repo = _repo(tmp_path, name, compose)
    for rel, text in (extra or {}).items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    M = model([DOWNLOAD] + [run_step(i, a) for i, a in enumerate(runs)] + [GIVE_UP])
    t, hooks, link = _try(world, name, repo, recipe=False)
    seen: list = []
    real = link.try_run

    def watched(try_id, req):
        got = real(try_id, req)
        seen.append(got)
        if after is not None:
            after(len(seen), link)
        return got
    link.try_run = watched
    tries._drive(t, M(), 3)
    return t, link, told(M)[1:], seen


# -- (1) the gate is not the app's to touch ----------------------------------------------------------------------------

@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_1_a_try_never_execs_into_the_gate_and_a_local_listener_is_never_reached(world, tmp_path, untouched):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 18951), Page)
    hits: list = []
    real_handle = Page.do_GET

    def counted(self):
        hits.append(self.path)
        real_handle(self)
    Page.do_GET = counted
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        watch: dict = {}

        def look(n, link):
            if n == 13:                                  # after the last call: the try is still open
                proj = link.rec.compose["project"]
                watch["gates"] = dk("ps", "--filter", f"label=com.docker.compose.project={proj}", "--format",
                                    "{{.Names}} {{.Status}}").stdout
                gate = [ln.split()[0] for ln in watch["gates"].splitlines() if "pp-gate" in ln][0]
                watch["info"] = dk("inspect", "--format",
                                   "{{.Config.User}}|{{.HostConfig.ReadonlyRootfs}}|{{json .HostConfig.CapDrop}}",
                                   gate).stdout.strip()
        t, link, said, seen = drive(world, tmp_path, "d217-gate", WEB.replace("{port}", "18952"), [
            ["compose", "up", "-d"],
            ["compose", "exec", "-T", "pp-gate", "wget", "-qO-", "host.docker.internal:18951"],
            ["compose", "exec", "-T", "pp-gate", "wget", "-qO-", "example.com"],
            ["compose", "exec", "-d", "pp-gate", "socat", "tcp-listen:9999,fork", "tcp:host.docker.internal:18951"],
            ["compose", "exec", "-T", "pp-page-1", "sh", "-c", "id"],
            ["compose", "kill", "pp-gate"], ["compose", "stop", "pp-gate"], ["compose", "rm", "-f", "pp-gate"],
            ["compose", "restart", "pp-page-1"], ["compose", "logs", "pp-gate"],
            ["compose", "up", "-d", "--scale", "pp-gate=2"],
            ["compose", "exec", "-T", "nosuch", "id"],
            ["compose", "exec", "-T", "web", "python", "-c", "print(40+2)"]], after=look)
        print(f"[d217 live3] (1) told: {[s[:160] for s in said]}", flush=True)
        outs = [str(g.get("output") or g.get("said") or "") for g in seen]
        assert hits == [], f"the local listener was reached: {hits}"
        assert not any("D217-HOST-ONLY-PAGE" in o or "Example Domain" in o for o in outs)
        for i in range(1, 12):
            assert seen[i].get("ok") is False and "exit" not in seen[i], (i, seen[i])
        assert "42" in str(seen[12].get("output") or "") and seen[12].get("exit") == 0     # its own web: still works
        print(f"[d217 live3] (1) its containers: {watch['gates'].strip()}", flush=True)
        assert "pp-gate-1 Up" in watch["gates"] and "pp-gate-2" not in watch["gates"]
        print(f"[d217 live3] (1) the gate runs as: {watch['info']}", flush=True)
        info = watch["info"]
        assert info.split("|")[0] not in ("", "0", "root", "0:0") and info.split("|")[1] == "true"
        t.close()
    finally:
        srv.shutdown()


# -- (2) profiles, checked as they run -------------------------------------------------------------------------------

PROFILED = WEB.replace("{port}", "18953") + (
    "  extra:\n    image: " + PY + "\n    profiles: [extra]\n    command: [sleep, " + q + "600" + q + "]\n")
PROFILED_BAD = WEB.replace("{port}", "18954") + (
    "  evil:\n    image: " + PY + "\n    profiles: [evil]\n    command: [sleep, " + q + "600" + q + "]\n"
    # round seven: NET_ADMIN is refused by the zone check in any service now; a bind outside the folder is judged by
    # the wall alone, with the profile on
    "    volumes: [" + q + "../../../d217-prof-outside:/x" + q + "]\n")


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_2_profiles_are_passed_by_the_core_and_checked_as_they_run(world, tmp_path, untouched):
    t, link, said, seen = drive(world, tmp_path, "d217-prof", PROFILED, [
        ["compose", "--profile", "extra", "up", "-d"], ["compose", "--profile", "extra", "ps", "--services"]])
    print(f"[d217 live3] (2) good: {[s[:160] for s in said]}", flush=True)
    assert seen[0].get("exit") == 0 and "extra" in str(seen[1].get("output"))
    t.close()
    t, link, said, seen = drive(world, tmp_path, "d217-profbad", PROFILED_BAD, [
        ["compose", "--profile", "evil", "up", "-d"], ["compose", "up", "-d"]])
    print(f"[d217 live3] (2) bad: {[s[:200] for s in said]}", flush=True)
    assert seen[0].get("ok") is False and "exit" not in seen[0]                 # the profiled bind: the wall saw it
    assert "binds a place on this computer outside" in str(seen[0].get("said"))     # the wall saw the profiled one
    assert seen[1].get("exit") == 0                                               # without the profile: runs
    t.close()


# -- (3) run --rm, and exec/run as a user -----------------------------------------------------------------------------

@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_3_run_rm_and_users_work_inside_the_walls_limits(world, tmp_path, untouched):
    spy: list = []
    t, link, said, seen = drive(world, tmp_path, "d217-run", WEB.replace("{port}", "18955"), [
        ["compose", "up", "-d"],
        ["compose", "run", "--rm", "-T", "web", "python", "-c",
         "import os,time;print('RUN', os.getuid(), sorted(os.listdir('/site')));time.sleep(4)"],
        ["compose", "exec", "-T", "-u", "nobody", "web", "id", "-un"],
        ["compose", "exec", "-T", "-u", "root", "web", "id", "-u"],
        ["compose", "run", "--rm", "-T", "-u", "65534", "web", "id", "-u"],
        ["compose", "run", "web", "id"], ["compose", "run", "--rm", "-v", "C:/tmp:/x", "web", "id"],
        ["compose", "run", "--rm", "--entrypoint", "sh", "web"], ["compose", "run", "--rm", "-d", "web", "id"],
        ["compose", "run", "--rm", "--service-ports", "web", "id"], ["compose", "run", "--rm", "pp-gate", "id"],
        ["compose", "exec", "--privileged", "web", "id"]])
    print(f"[d217 live3] (3) told: {[s[:140] for s in said]}", flush=True)
    assert seen[1].get("exit") == 0 and "RUN" in str(seen[1].get("output"))
    assert "nobody" in str(seen[2].get("output")) and seen[3].get("exit") == 0 and "0" in str(seen[3].get("output"))
    assert "65534" in str(seen[4].get("output"))
    for i in range(5, 11):
        assert seen[i].get("ok") is False and "exit" not in seen[i], (i, seen[i])
    left = dk("ps", "-a", "--filter", f"label=com.docker.compose.project={t.compose_project}", "--filter",
              "label=com.docker.compose.oneoff=True", "-q").stdout.split()
    assert left == []                                                             # every one-off was removed
    t.close()


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_3b_a_run_container_carries_the_walls_network_labels_and_limits(world, tmp_path, untouched):
    """Watched while the try's own ``run --rm`` runs: the one-off is on the inner network only, not privileged,
    no-new-privileges, the service's own mount, the wall's labels and the try's project label (so the try's end, or a
    sweep after a crash, takes it); and it is gone afterwards."""
    import threading
    import time
    seen_run: dict = {}

    def watcher(project):
        for _ in range(60):
            ids = dk("ps", "-q", "--filter", f"label=com.docker.compose.project={project}", "--filter",
                     "label=com.docker.compose.oneoff=True").stdout.split()
            if ids:
                seen_run["info"] = dk("inspect", "--format", "{{json .NetworkSettings.Networks}}|{{.HostConfig.Privileged}}|"
                                      "{{json .HostConfig.SecurityOpt}}|{{json .HostConfig.Binds}}|"
                                      '{{index .Config.Labels "com.puffpai.role"}}|{{index .Config.Labels "com.puffpai.try"}}|'
                                      '{{index .Config.Labels "com.docker.compose.project"}}', ids[0]).stdout.strip()
                return
            time.sleep(0.5)

    def look(n, link):
        if n == 1:                                       # after up: watch for the one-off the next step makes
            threading.Thread(target=watcher, args=(link.rec.compose["project"],), daemon=True).start()
    t, link, said, seen = drive(world, tmp_path, "d217-run2", WEB.replace("{port}", "18956"), [
        ["compose", "up", "-d"],
        ["compose", "run", "--rm", "-T", "web", "python", "-c", "import time;time.sleep(12);print('ONE-OFF')"]], after=look)
    print(f"[d217 live3] (3b) the run container: {seen_run.get('info', '')[:400]}", flush=True)
    assert seen[1].get("exit") == 0 and "ONE-OFF" in str(seen[1].get("output"))
    nets, priv, sec, binds, role, tried, project = seen_run["info"].split("|")
    assert list(json.loads(nets)) == ["pp-d217-run2-inner"] and priv == "false"
    assert "no-new-privileges:true" in sec and "/site:ro" in binds and role == "try" and tried == "1"
    assert project == t.compose_project
    assert dk("ps", "-a", "-q", "--filter", f"label=com.docker.compose.project={project}", "--filter",
              "label=com.docker.compose.oneoff=True").stdout.split() == []          # removed when it ended
    t.close()
    assert dk("ps", "-a", "-q", "--filter", f"label=com.docker.compose.project={project}").stdout.split() == []


# -- (4) config never shows the model the try's credential ------------------------------------------------------------

@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_4_config_never_hands_the_model_the_credential(world, tmp_path, untouched):
    t, link, said, seen = drive(world, tmp_path, "d217-cfg", WEB.replace("{port}", "18957"), [
        ["compose", "config", "--format", "json"], ["compose", "up", "-d"],
        ["compose", "exec", "-T", "web", "printenv", "HTTPS_PROXY"]])
    rec_secret = "s3cret-cred"
    outs = [str(g.get("output") or "") + str(g.get("said") or "") for g in seen]
    print(f"[d217 live3] (4) config shows: {[o[o.find('PROXY'):o.find('PROXY') + 80] for o in outs if 'PROXY' in o][:2]}",
          flush=True)
    assert seen[0].get("exit") == 0 and "HTTPS_PROXY" in outs[0]
    assert not any(rec_secret in o for o in outs) and not any(rec_secret in s for s in said)
    t.close()
