"""D217 (round six): the CLOSED list of compose keys. Every key a compose file may carry is in exactly one of:

- ``ok``: harmless (it changes how the app's own containers run, nothing of this computer or another project);
- ``rule``: allowed only under a named rule, judged elsewhere (the wall's ``check``, ``compose_volumes``) or here;
- ``no``: refused.

A key on no list is refused with her words naming it (:data:`UNKNOWN_TRY` / :data:`UNKNOWN_APP`), so a compose feature
added after this list was written can't slip through unseen. Built from the Compose Specification's service, build,
deploy, healthcheck, logging, ``networks``/``volumes``/``configs``/``secrets``, ``develop`` and top-level sections, and
judged on Docker's resolved file (Compose 5.3.1 normalises key names there; ``env_file`` and ``label_file`` are read into
``environment`` and ``labels`` there, so the wall judges their paths on a second view, ``config --no-interpolate``).
``include`` and ``extends`` exist only in a file as written (the zone check), never in the resolved one.

``x-`` keys (Compose's own extension keys, which it ignores) are ``ok`` at every level.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Callable, Iterable

OK, RULE, NO = "ok", "rule", "no"

UNKNOWN_TRY = "This app's Docker file uses a setting BuildBot does not know ({what}), so it was not tried."
UNKNOWN_APP = "This app's Docker file uses a setting BuildBot does not know ({what}), so it was not started."
FILE_OUTSIDE_TRY = "This app's Docker file reads a file that is not in its own folder ({what}), so it was not tried."
FILE_OUTSIDE_APP = "This app's Docker file reads a file that is not in its own folder ({what}), so it was not started."
#: D217 (round seven): a capability not on :data:`CAPS_OK` (no floor card for capabilities exists: NOT BUILT).
POWER_TRY = ("This app's Docker file asks for a power over this computer's Docker that BuildBot does not give ({what}), "
             "so it was not tried.")
POWER_APP = ("This app's Docker file asks for a power over this computer's Docker that BuildBot does not give ({what}), "
             "so it was not started.")
#: Docker's own default set (a container has these unless it drops them), and IPC_LOCK and SYS_NICE (databases and
#: search engines ask for them; they act only inside the container's own limits). The wall drops NET_RAW and MKNOD
#: from every app service (``docker_wall.WALL_DROPS``), so neither is here.
CAPS_OK = frozenset({"CHOWN", "DAC_OVERRIDE", "FOWNER", "FSETID", "KILL", "SETGID", "SETUID", "SETPCAP",
                     "NET_BIND_SERVICE", "SYS_CHROOT", "AUDIT_WRITE", "SETFCAP", "IPC_LOCK", "SYS_NICE"})
#: Places inside Docker Desktop's own machine, or the kernel's: never a source of anything (no floor Yes either).
VM_PREFIXES = ("/run/desktop", "/mnt/host", "/host_mnt", "/var/lib/docker", "/var/run/docker.sock",
               "/run/docker.sock", "/proc", "/sys", "/dev")
#: Device names that are a disk, memory or the kernel's: never given (another device is a floor item, as before).
_DISK = re.compile(r"^/dev/(?:sd|hd|vd|xvd|nvme|loop|dm-|md|sg|sr|mmcblk|nbd|zram|ram|mapper/|disk/|block/|"
                   r"mem$|kmem$|kmsg$|port$|fuse$|vhost)")
_TMPFS_OPTS = frozenset({"size", "mode", "rw", "ro", "noexec", "nosuid", "nodev", "uid", "gid", "nr_inodes"})
_NO_NEW = re.compile(r"(?i)^no-new-privileges(?:[:=]true)?$")
_INSIDE = "inside the app's own folder (real path, through links)"
_OWN = "only the app's own services, as Compose itself checks"
_WALL = "the wall replaces it (inner network only)"

TABLE: dict[str, dict[str, tuple[str, str]]] = {
    "top": {
        "version": (OK, "obsolete; Compose ignores it"),
        "name": (RULE, "ignored: the Core's own -p wins (Docker's resolved file carries the project the Core chose)"),
        "services": (RULE, "each service by the service table"),
        "networks": (RULE, "own networks only: no external, no name of another project, bridge or overlay"),
        "volumes": (RULE, "own volumes only (rule 3): no external, no other driver, no device"),
        "configs": (RULE, "a file " + _INSIDE + " or inline content; no external, no environment"),
        "secrets": (RULE, "a file " + _INSIDE + "; no external, no environment"),
        "include": (RULE, "file as written only: every path " + _INSIDE),
        "models": (NO, "Docker Model Runner runs on this computer, outside the wall"),
    },
    "service": {
        "annotations": (OK, "container annotations"),
        "attach": (OK, "log attach"),
        "blkio_config": (NO, "names this computer's disks"),
        "build": (RULE, "the build table, every place it reads " + _INSIDE),
        "cap_add": (RULE, "closed list: Docker's default set less NET_RAW and MKNOD, plus IPC_LOCK and SYS_NICE; "
                          "anything else refused (no floor card)"),
        "cap_drop": (OK, "fewer rights"),
        "cgroup": (RULE, "private only (host refused)"),
        "cgroup_parent": (NO, "another cgroup of this computer"),
        "command": (OK, "the app's own"),
        "configs": (RULE, _OWN),
        "container_name": (RULE, "a try: dropped by the wall (its containers get the random project's names); an "
                                 "app takes no pp-, ppbox-, ppapp-, puffpai- name"),
        "cpu_count": (OK, "limit"), "cpu_percent": (OK, "limit"), "cpu_shares": (OK, "limit"),
        "cpu_period": (OK, "limit"), "cpu_quota": (OK, "limit"), "cpu_rt_runtime": (OK, "limit"),
        "cpu_rt_period": (OK, "limit"), "cpus": (OK, "limit"), "cpuset": (OK, "limit"),
        "credential_spec": (NO, "reads a Windows account file or registry value of this computer"),
        "depends_on": (RULE, _OWN),
        "deploy": (RULE, "the deploy table; reserved devices by the GPU rule"),
        "develop": (OK, "used only by compose watch, which a try can't run"),
        "device_cgroup_rules": (NO, "device rules of this computer"),
        "devices": (RULE, "a device under /dev that is not a disk, memory or the kernel's: floor Yes; those refused"),
        "dns": (OK, "the wall resets it"), "dns_opt": (OK, "inside the container"),
        "dns_search": (OK, "inside the container"),
        "domainname": (OK, "inside the container"),
        "entrypoint": (OK, "the app's own"),
        "env_file": (RULE, "every file " + _INSIDE + " (both forms)"),
        "environment": (OK, "values from the file; ${X} sees only the minimal environment"),
        "expose": (OK, "inside the inner network"),
        "extends": (RULE, "file as written only: its file " + _INSIDE),
        "external_links": (NO, "another project's container"),
        "extra_hosts": (RULE, "the wall resets every entry (a host-gateway entry is dropped, with a note)"),
        "gpus": (RULE, "the GPU rule (allowed, as on base)"),
        "group_add": (OK, "inside the container"),
        "healthcheck": (OK, "the healthcheck table"),
        "hostname": (OK, "inside the container"),
        "image": (RULE, "a try: never a local image of hers, made here and not BuildBot's (enforced); otherwise Docker "
                        "downloads it itself, outside the Bridge, from any registry (no registry list is enforced on a "
                        "try; its card says Docker downloads outside the Bridge); an installed app: the registries are "
                        "named on its install card (D183: shown, not enforced); an image another service builds runs "
                        "under BuildBot's name"),
        "init": (OK, "inside the container"),
        "ipc": (RULE, "private or shareable; host, container: and service: refused"),
        "isolation": (RULE, "default only"),
        "label_file": (RULE, "every file " + _INSIDE),
        "labels": (RULE, "none starting com.docker.compose. (Docker's own project marks)"),
        "links": (RULE, _OWN),
        "logging": (RULE, "driver json-file, local or none (others send logs out from Docker itself)"),
        "mac_address": (OK, "inner network"),
        "mem_limit": (OK, "limit"), "mem_reservation": (OK, "limit"), "mem_swappiness": (OK, "limit"),
        "memswap_limit": (OK, "limit"),
        "models": (NO, "Docker Model Runner runs on this computer, outside the wall"),
        "network_mode": (RULE, "bridge, default, none, or service: one of the app's own services (behind the wall)"),
        "networks": (RULE, "no name starting pp- (the wall's own); " + _WALL),
        "oom_kill_disable": (OK, "limit"), "oom_score_adj": (RULE, "not below 0"),
        "pid": (RULE, "private only; host, container: and service: refused"),
        "pids_limit": (OK, "limit"),
        "platform": (OK, "which image variant"),
        "ports": (RULE, "the port rule: the wall replaces them with a page gate on 127.0.0.1"),
        "post_start": (RULE, "a command in its own container, never privileged"),
        "pre_stop": (RULE, "a command in its own container, never privileged"),
        "privileged": (NO, "every power over Docker's machine"),
        "profiles": (OK, "checked with the profiles on"),
        "provider": (NO, "runs a program on this computer"),
        "pull_policy": (OK, "when to download"),
        "read_only": (OK, "fewer rights"),
        "restart": (OK, "its own restarts"),
        "runtime": (RULE, "runc or nvidia only"),
        "scale": (OK, "how many"),
        "secrets": (RULE, _OWN),
        "security_opt": (RULE, "no-new-privileges:true only (the wall sets it anyway)"),
        "shm_size": (OK, "limit"),
        "stdin_open": (OK, "inside the container"),
        "stop_grace_period": (OK, "its own stop"), "stop_signal": (OK, "its own stop"),
        "storage_opt": (NO, "tunes Docker's storage driver"),
        "sysctls": (RULE, "net.* only (the container's own network namespace); any other refused"),
        "tmpfs": (RULE, "memory folders; options size, mode, uid, gid, nr_inodes, rw, ro, noexec, nosuid, nodev "
                        "only"),
        "tty": (OK, "inside the container"),
        "ulimits": (OK, "limits"),
        "use_api_socket": (NO, "hands the container the Docker engine and her registry sign-ins"),
        "user": (OK, "inside the container"),
        "userns_mode": (RULE, "host refused"),
        "uts": (RULE, "host refused"),
        "volumes": (RULE, "binds " + _INSIDE + " (else floor Yes; a place in Docker's own machine or the kernel's "
                          "refused); named volumes its own; type bind, volume or tmpfs"),
        "volumes_from": (NO, "another container's storage (round three)"),
        "working_dir": (OK, "inside the container"),
    },
    "build": {
        "context": (RULE, _INSIDE + "; no URL or git"),
        "dockerfile": (RULE, "inside its context"),
        "dockerfile_inline": (OK, "the app's own text"),
        "args": (OK, "${X} sees only the minimal environment"),
        "additional_contexts": (RULE, "local " + _INSIDE + "; docker-image:// by the registry rule; service: own"),
        "cache_from": (RULE, "an image, type=registry, or type=local " + _INSIDE),
        "cache_to": (NO, "uploads"),
        "entitlements": (NO, "extra build rights"),
        "extra_hosts": (RULE, "never this computer (D214)"),
        "isolation": (RULE, "default only"),
        "labels": (OK, "image labels"),
        "network": (RULE, "default or none only (host and another network refused)"),
        "no_cache": (OK, "build option"),
        "platforms": (OK, "build option"),
        "privileged": (NO, "a privileged build"),
        "provenance": (OK, "build attestation"),
        "pull": (OK, "build option"),
        "sbom": (OK, "build attestation"),
        "secrets": (NO, "hands the build a secret of this computer"),
        "shm_size": (OK, "limit"),
        "ssh": (NO, "hands the build her SSH agent or keys"),
        "tags": (NO, "BuildBot names every image it builds"),
        "target": (OK, "build stage"),
        "ulimits": (OK, "limits"),
    },
    "deploy": {k: (OK, "Swarm or limits") for k in ("mode", "replicas", "endpoint_mode", "labels")}
    | {"resources": (RULE, "limits; reserved devices by the GPU rule"), "restart_policy": (OK, "its own restarts"),
       "update_config": (OK, "Swarm"), "rollback_config": (OK, "Swarm"), "placement": (OK, "Swarm")},
    "resources": {"limits": (OK, "limits"), "reservations": (RULE, "devices by the GPU rule")},
    "limits": {"cpus": (OK, "limit"), "memory": (OK, "limit"), "pids": (OK, "limit"),
               "devices": (RULE, "a GPU passes; any other device needs the floor Yes"),
               "generic_resources": (OK, "Swarm")},
    "device": {k: (RULE, "the GPU rule") for k in ("capabilities", "count", "device_ids", "driver", "options")},
    "restart_policy": {k: (OK, "its own restarts") for k in ("condition", "delay", "max_attempts", "window")},
    "update_config": {k: (OK, "Swarm") for k in ("parallelism", "delay", "failure_action", "monitor",
                                                 "max_failure_ratio", "order")},
    "placement": {k: (OK, "Swarm") for k in ("constraints", "preferences", "max_replicas_per_node")},
    "healthcheck": {k: (OK, "its own check") for k in ("test", "interval", "timeout", "retries", "start_period",
                                                       "start_interval", "disable")},
    "logging": {"driver": (RULE, "json-file, local or none"), "options": (OK, "log size and the like")},
    "network": {"name": (RULE, "its own; no key starting pp-"), "driver": (RULE, "bridge or overlay"), "driver_opts": (OK, _WALL),
                "attachable": (OK, _WALL), "enable_ipv4": (OK, _WALL), "enable_ipv6": (OK, _WALL),
                "external": (NO, "another project's network"), "internal": (OK, _WALL), "ipam": (OK, _WALL),
                "labels": (OK, "labels")},
    "ipam": {"driver": (OK, _WALL), "config": (OK, _WALL), "options": (OK, _WALL)},
    "ipam_config": {k: (OK, _WALL) for k in ("subnet", "ip_range", "gateway", "aux_addresses")},
    "volume": {"driver": (RULE, "local only"), "driver_opts": (NO, "names a kernel filesystem, a folder or a share"),
               "external": (NO, "another project's volume"), "labels": (OK, "labels"), "name": (RULE, "its own")},
    "config": {"file": (RULE, _INSIDE), "content": (OK, "inline text"), "environment": (NO, "reads the environment"),
               "external": (NO, "another project's"), "name": (OK, "its own"), "labels": (OK, "labels"),
               "template_driver": (NO, "Swarm only")},
    "secret": {"file": (RULE, _INSIDE), "environment": (NO, "reads the environment"),
               "external": (NO, "another project's"), "name": (OK, "its own"), "labels": (OK, "labels"),
               "driver": (NO, "Swarm only"), "driver_opts": (NO, "Swarm only"), "template_driver": (NO, "Swarm only")},
    "svc_volume": {"type": (RULE, "bind, volume or tmpfs only (npipe, cluster, image refused)"),
                   "source": (RULE, "a bind " + _INSIDE + " (else floor Yes), a volume its own"),
                   "target": (OK, "inside the container"), "read_only": (OK, "fewer rights"),
                   "consistency": (OK, "mount option"), "bind": (OK, "mount options"),
                   "volume": (OK, "mount options"), "tmpfs": (OK, "mount options")},
    "bind": {"propagation": (RULE, "private or rprivate only"), "create_host_path": (OK, "inside the folder"),
             "selinux": (OK, "mount option"), "recursive": (OK, "mount option")},
    "volume_opts": {"nocopy": (OK, "mount option"), "subpath": (RULE, "a path inside the volume (no .., not absolute)")},
    "tmpfs_opts": {k: (OK, "mount option") for k in ("size", "mode")},
    "svc_network": {k: (OK, _WALL) for k in ("aliases", "ipv4_address", "ipv6_address", "link_local_ips",
                                             "mac_address", "driver_opts", "priority", "gw_priority",
                                             "interface_name")},
    "file_ref": {k: (OK, "inside the container") for k in ("source", "target", "uid", "gid", "mode")},
    "depends_on": {k: (OK, _OWN) for k in ("condition", "restart", "required")},
    "port": {k: (OK, "the wall replaces ports") for k in ("target", "published", "host_ip", "protocol", "mode",
                                                          "app_protocol", "name")},
    "env_file": {"path": (RULE, _INSIDE), "required": (OK, "option"), "format": (OK, "option")},
    "develop": {"watch": (OK, "compose watch only")},
    "watch": {k: (OK, "compose watch only") for k in ("path", "action", "target", "ignore", "include",
                                                      "initial_sync", "exec")},
    "hook": {"command": (OK, "in its own container"), "user": (OK, "in its own container"),
             "privileged": (RULE, "never true"), "working_dir": (OK, "in its own container"),
             "environment": (OK, "in its own container")},
    "include": {"path": (RULE, _INSIDE), "project_directory": (RULE, _INSIDE), "env_file": (RULE, _INSIDE)},
    "extends": {"file": (RULE, _INSIDE), "service": (OK, "a service of that file")},
    "ulimit": {"soft": (OK, "limit"), "hard": (OK, "limit")},
}

#: (section, key) -> (shape, child section): "one" a mapping (a string short form is fine), "list" a list whose
#: mapping items are judged, "map" a mapping of names whose mapping values are judged.
CHILD: dict[tuple[str, str], tuple[str, str]] = {
    ("top", "services"): ("map", "service"), ("top", "networks"): ("map", "network"),
    ("top", "volumes"): ("map", "volume"), ("top", "configs"): ("map", "config"), ("top", "secrets"): ("map", "secret"),
    ("top", "include"): ("list", "include"),
    ("service", "build"): ("one", "build"), ("service", "deploy"): ("one", "deploy"),
    ("deploy", "resources"): ("one", "resources"), ("resources", "limits"): ("one", "limits"),
    ("resources", "reservations"): ("one", "limits"), ("limits", "devices"): ("list", "device"),
    ("deploy", "restart_policy"): ("one", "restart_policy"), ("deploy", "update_config"): ("one", "update_config"),
    ("deploy", "rollback_config"): ("one", "update_config"), ("deploy", "placement"): ("one", "placement"),
    ("service", "healthcheck"): ("one", "healthcheck"), ("service", "logging"): ("one", "logging"),
    ("network", "ipam"): ("one", "ipam"), ("ipam", "config"): ("list", "ipam_config"),
    ("service", "volumes"): ("list", "svc_volume"), ("svc_volume", "bind"): ("one", "bind"),
    ("svc_volume", "volume"): ("one", "volume_opts"), ("svc_volume", "tmpfs"): ("one", "tmpfs_opts"),
    ("service", "networks"): ("map", "svc_network"), ("service", "configs"): ("list", "file_ref"),
    ("service", "secrets"): ("list", "file_ref"), ("service", "depends_on"): ("map", "depends_on"),
    ("service", "ports"): ("list", "port"), ("service", "env_file"): ("list", "env_file"),
    ("service", "develop"): ("one", "develop"), ("develop", "watch"): ("list", "watch"),
    ("service", "post_start"): ("list", "hook"), ("service", "pre_stop"): ("list", "hook"),
    ("service", "extends"): ("one", "extends"), ("service", "gpus"): ("list", "device"),
    ("service", "ulimits"): ("map", "ulimit"), ("build", "ulimits"): ("map", "ulimit"),
}

#: Keys that exist only in a file as written (Docker's resolved file has them resolved away).
WRITTEN_ONLY = frozenset({("top", "include"), ("service", "extends")})
_LOG_DRIVERS = frozenset({"json-file", "local", "none", ""})
_BUILD_NETWORKS = frozenset({"default", "none", ""})
_VOLUME_TYPES = frozenset({"bind", "volume", "tmpfs", ""})
#: The Docker engine's socket or pipe (``docker_wall._SOCK``): a floor item there, never refused here.
_ENGINE = re.compile(r"(?i)docker\.sock\b|[\\/]{2}\.[\\/]pipe[\\/]docker_engine")


def keys_problems(model: Any, *, written: bool = False) -> tuple[list[str], list[str]]:
    """``(unknown, refused)`` for a compose model: every key on no list (named by where it is), and every ``no`` key
    and every value the rules here refuse (logging driver, Docker's own labels, a privileged hook, a build network,
    a volume type, ``cgroup: host``). *written*: a file as written (``include`` and ``extends`` may be there)."""
    unknown: list[str] = []
    refused: list[str] = []

    def walk(section: str, block: Any, where: str) -> None:
        if not isinstance(block, dict):
            return
        table = TABLE[section]
        for key, value in block.items():
            k = str(key)
            at = f"{where}{k}" if where else k
            if k.startswith("x-"):
                continue
            row = table.get(k)
            if row is None or (not written and (section, k) in WRITTEN_ONLY):
                unknown.append(at)
                continue
            if row[0] == NO:
                refused.append(at)
                continue
            child = CHILD.get((section, k))
            if child is None:
                continue
            shape, sub = child
            if shape == "one":
                walk(sub, value, at + ".")
            elif shape == "list":
                for i, item in enumerate(value if isinstance(value, list) else []):
                    walk(sub, item, f"{at}[{i}].")
            elif shape == "map" and isinstance(value, dict):
                for name, item in value.items():         # a service is named by its own name (web: build.network)
                    walk(sub, item, f"{name}: " if (section, k) == ("top", "services") else f"{at}.{name}.")
    walk("top", model, "")
    services = model.get("services") if isinstance(model, dict) and isinstance(model.get("services"), dict) else {}
    for name, svc in services.items():
        if not isinstance(svc, dict):
            continue
        log = svc.get("logging")
        if isinstance(log, dict) and str(log.get("driver") or "") not in _LOG_DRIVERS:
            refused.append(f"{name}: logging driver {str(log.get('driver'))[:30]}")
        for where, block in (("labels", svc), ("build.labels", svc["build"] if isinstance(svc.get("build"), dict) else {}),
                             ("deploy.labels", svc.get("deploy") if isinstance(svc.get("deploy"), dict) else {})):
            bad = _owned_labels(block.get("labels"))
            if bad:
                refused.append(f"{name}: {where} {bad[0][:60]}")
        for hook in ("post_start", "pre_stop"):
            for item in svc.get(hook) or [] if isinstance(svc.get(hook), list) else []:
                if isinstance(item, dict) and item.get("privileged") not in (None, False, "false"):
                    refused.append(f"{name}: {hook} privileged")
        build = svc.get("build")
        if isinstance(build, dict) and str(build.get("network") or "") not in _BUILD_NETWORKS \
                and str(build.get("network")) != "host":            # host: the wall's own sentence
            refused.append(f"{name}: build network {str(build.get('network'))[:30]}")
        for v in svc.get("volumes") or [] if isinstance(svc.get("volumes"), list) else []:
            kind = str(v.get("type") or "") if isinstance(v, dict) else ""
            if kind == "npipe" and _ENGINE.search(str(v.get("source") or "")):
                continue                                 # the Docker engine: refused by the wall's own engine rule
            if isinstance(v, dict) and kind not in _VOLUME_TYPES:
                refused.append(f"{name}: volume type {kind[:20]}")
        sys = svc.get("sysctls")                         # D217 (round nine): net.* only
        names = sys.keys() if isinstance(sys, dict) else [str(x).split("=", 1)[0] for x in sys] \
            if isinstance(sys, list) else ([] if not sys else ["?"])
        for n in names:
            if not str(n).strip().startswith("net."):
                refused.append(f"{name}: sysctls {str(n)[:40]}")
        if str(svc.get("cgroup") or "private") != "private":
            refused.append(f"{name}: cgroup {str(svc.get('cgroup'))[:20]}")
        # D217 (round seven): the rest of the closed list's value rules
        for key, ok in (("pid", ("", "private")), ("ipc", ("", "private", "shareable", "none")),
                        ("uts", ("", "private")), ("userns_mode", ("", "private"))):
            if str(svc.get(key) or "") not in ok:
                refused.append(f"{name}: {key} {str(svc.get(key))[:40]}")
        for where, block in (("", svc), ("build.", build if isinstance(build, dict) else {})):
            if str(block.get("isolation") or "default") != "default":
                refused.append(f"{name}: {where}isolation {str(block.get('isolation'))[:20]}")
        try:
            if svc.get("oom_score_adj") is not None and int(svc["oom_score_adj"]) < 0:
                refused.append(f"{name}: oom_score_adj {svc['oom_score_adj']}")
        except (TypeError, ValueError):
            refused.append(f"{name}: oom_score_adj {str(svc.get('oom_score_adj'))[:20]}")
        sec = svc.get("security_opt")
        for opt in (sec if isinstance(sec, list) else [sec] if sec else []):
            if not _NO_NEW.match(str(opt).strip()):
                refused.append(f"{name}: security_opt {str(opt)[:40]}")
        tm = svc.get("tmpfs")
        for entry in ([tm] if isinstance(tm, str) else tm if isinstance(tm, list) else []):
            _path, _sep, opts = str(entry).partition(":")
            for o in (x.strip() for x in opts.split(",") if x.strip()):
                if o.split("=", 1)[0].lower() not in _TMPFS_OPTS:
                    refused.append(f"{name}: tmpfs option {o[:30]}")
        for v in svc.get("volumes") or [] if isinstance(svc.get("volumes"), list) else []:
            if isinstance(v, str):                       # the short form's mode: SOURCE:TARGET:MODE
                m = re.match(r"^(?:[A-Za-z]:[\\/][^:]*|[^:]*):[^:]*:(.+)$", v)
                for o in (m.group(1).split(",") if m else []):
                    if o.strip().lower() in ("shared", "rshared", "slave", "rslave"):
                        refused.append(f"{name}: bind propagation {o.strip()[:20]}")
                continue
            if not isinstance(v, dict):
                continue
            prop = str((v.get("bind") or {}).get("propagation") or "") if isinstance(v.get("bind"), dict) else ""
            if prop not in ("", "private", "rprivate"):
                refused.append(f"{name}: bind propagation {prop[:20]}")
            sub = str((v.get("volume") or {}).get("subpath") or "") if isinstance(v.get("volume"), dict) else ""
            if sub and (sub.startswith(("/", "\\")) or ".." in re.split(r"[\\/]", sub)):
                refused.append(f"{name}: volume subpath {sub[:40]}")
            topts = v.get("tmpfs") if isinstance(v.get("tmpfs"), dict) else {}
            for k in topts:
                if str(k) not in ("size", "mode"):
                    refused.append(f"{name}: tmpfs {k}")
        nets = svc.get("networks")
        for n in (nets if isinstance(nets, (dict, list)) else []):
            if str(n).startswith("pp-"):
                refused.append(f"{name}: network {str(n)[:40]} (a name the wall keeps for its own)")
        for dev in svc.get("devices") or [] if isinstance(svc.get("devices"), list) else []:
            src = str(dev.get("source") or "") if isinstance(dev, dict) else str(dev).split(":", 1)[0]
            if not src.startswith("/dev/") or _DISK.match(src):
                refused.append(f"{name}: device {src[:40]}")
    for key in (model.get("networks") or {}) if isinstance(model, dict) and isinstance(model.get("networks"), dict) else {}:
        if str(key).startswith("pp-"):
            refused.append(f"network {str(key)[:40]} (a name the wall keeps for its own)")
    for top in ("volumes", "networks", "configs", "secrets"):     # D217 (round eight): their labels too
        block = model.get(top) if isinstance(model, dict) and isinstance(model.get(top), dict) else {}
        for key, item in block.items():
            bad = _owned_labels(item.get("labels")) if isinstance(item, dict) else []
            if bad:
                refused.append(f"{top} {key}: labels {bad[0][:60]}")
    return unknown, list(dict.fromkeys(refused))


#: D217 (round eight): label keys an app may never set in any labels map: Docker Compose's own project marks and
#: BuildBot's (the wall writes BuildBot's itself).
OWNED_LABELS = ("com.docker.compose.", "com.puffpai.")


def _owned_labels(labels: Any) -> list[str]:
    names = labels.keys() if isinstance(labels, dict) else (
        [str(x).split("=", 1)[0] for x in labels] if isinstance(labels, list) else [])
    return [str(n).strip() for n in names if str(n).strip().lower().startswith(OWNED_LABELS)]


def image_key(ref: Any) -> str:
    """D217 (round eight): an image reference as Docker reads it, so two spellings of one image compare equal:
    ``myapp``, ``myapp:latest``, ``docker.io/library/myapp:latest`` are one."""
    r = str(ref or "").strip().lower()
    if not r:
        return ""
    for pre in ("docker.io/", "index.docker.io/", "registry-1.docker.io/"):
        if r.startswith(pre):
            r = r[len(pre):]
            break
    if r.startswith("library/") and r.count("/") == 1:
        r = r[len("library/"):]
    if "@" not in r and ":" not in r.rsplit("/", 1)[-1]:
        r += ":latest"
    return r


def _build_def(build: Any) -> str:
    """A build definition compared as Docker resolved it (a string is its context)."""
    import json
    b = {"context": build} if isinstance(build, str) else dict(build) if isinstance(build, dict) else {}
    b.setdefault("dockerfile", "Dockerfile")
    return json.dumps(b, sort_keys=True, default=str)


def shared_images(model: Any) -> tuple[dict[str, str], list[str]]:
    """D217 (rounds eight, nine): ``({service: the built service whose image it runs}, problems)``. The first service
    (by name) with both ``build`` and ``image`` builds that image (the wall names it BuildBot's way); every OTHER
    service whose ``image`` is the same image (:func:`image_key`) runs what that one built, under BuildBot's name: a
    service with no ``build``, and a second builder whose build is the SAME as the first's (no second build). A second
    builder whose build differs keeps its own build and its own name (the shared name is simply not used). Nothing
    is refused here (*problems* stays empty, kept for callers)."""
    services = model.get("services") if isinstance(model, dict) and isinstance(model.get("services"), dict) else {}
    built: dict[str, str] = {}
    uses: dict[str, str] = {}
    for name, svc in sorted(services.items()):
        if isinstance(svc, dict) and svc.get("build") and svc.get("image"):
            key = image_key(svc["image"])
            first = built.setdefault(key, name)
            if first != name and _build_def(svc["build"]) == _build_def(services[first].get("build")):
                uses[name] = first
    for name, svc in sorted(services.items()):
        if isinstance(svc, dict) and not svc.get("build") and svc.get("image") and image_key(svc["image"]) in built:
            uses[name] = built[image_key(svc["image"])]
    return uses, []


#: D217 (rounds nine, twelve): the only build program a try's or an app's build may name: Docker's own
#: ``docker/dockerfile`` (or ``docker.io/docker/dockerfile``), with a tag or a digest. BuildKit resolves a build program
#: from this computer's own images even when pulling is forced (seen on Docker Desktop 11-13), so any other name could
#: run an image of hers.
#: (round thirteen: ``docker/dockerfile-upstream`` is Docker's own too.)
_FRONTEND_OK = re.compile(r"^(?:docker\.io/)?docker/dockerfile(?:-upstream)?(?::\w[\w.-]{0,127})?"
                          r"(?:@sha256:[0-9a-f]{64})?$")
FRONTEND_TRY = ("This app's Dockerfile asks for its own build program ({name}) instead of Docker's own, so it was not "
                "tried.")
FRONTEND_APP = ("This app's Dockerfile asks for its own build program ({name}) instead of Docker's own, so it was not "
                "started.")
#: D217 (round twelve): a build BuildBot can't fully check is not run.
BUILD_UNCHECKED_TRY = "This app's build can't be checked ({what}), so it was not tried."
BUILD_UNCHECKED_APP = "This app's build can't be checked ({what}), so it was not started."
#: D217 (round twelve): a Dockerfile (or ``dockerfile_inline``) larger than this is refused, never half-read.
DOCKERFILE_LIMIT = 1_000_000
#: D217 (round twelve): the most files and folders one build context may hold for its links to be checked.
CONTEXT_LIMIT = 20_000
_BOM_BYTES = (b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")
#: Bytes some readers take as a line break and BuildKit does not (it breaks at LF only), and NUL.
_ODD_BYTES = re.compile(rb"[\x00\x0b\x0c\x1c-\x1e]|\xc2\x85|\xe2\x80[\xa8\xa9]|\r(?!\n)")
_SYNTAX_EQ = re.compile(rb"(?i)syntax[ \t]*=")
_SYNTAX_KEY = re.compile(rb'(?i)"syntax"\s*:\s*')
_JSON_STR = re.compile(rb'"([^"\\]*)"')


def dockerfile_problems(data: bytes) -> tuple[list[str], list[str]]:
    """D217 (round twelve): ``(names, unchecked)`` for a Dockerfile's whole bytes. Not a model of BuildKit's reader: a
    fail-closed scan. *unchecked*: larger than :data:`DOCKERFILE_LIMIT`, a byte-order mark, a byte some reader takes as
    a line break (VT, FF, NEL, FS-RS, U+2028/2029, a CR not before LF) or NUL, or a file written as JSON. *names*:
    every value after ``syntax=`` on any line with ``#`` or ``//`` before it (anywhere in the file),
    and after every ``"syntax":`` anywhere, that is not Docker's own ``docker/dockerfile``. Over-refusal is accepted."""
    if len(data) > DOCKERFILE_LIMIT:
        return [], ["its Dockerfile is larger than 1 MB"]
    if data.startswith(_BOM_BYTES):
        return [], ["its Dockerfile starts with a byte-order mark"]
    odd = _ODD_BYTES.search(data)
    if odd:
        return [], [f"its Dockerfile has a hidden control character ({odd.group(0).hex()})"]
    body = data.split(b"\n", 1)[1] if data.lstrip().startswith(b"#!") and b"\n" in data else data
    if body.lstrip().startswith(b"{"):
        return [], ["its Dockerfile is written as JSON"]
    values: list[bytes] = []
    for line in data.split(b"\n"):                  # wider than a directive: # or // anywhere before it
        values += [line[m.end():].strip(b" \t\r") for m in _SYNTAX_EQ.finditer(line)
                   if b"#" in line[:m.start()] or b"//" in line[:m.start()]]
    for m in _SYNTAX_KEY.finditer(data):
        s = _JSON_STR.match(data, m.end())
        values.append(s.group(1) if s else data[m.end():m.end() + 60])
    names = []
    for v in values:
        text = v.decode("utf-8", errors="replace").strip("\"'")
        if not _FRONTEND_OK.match(text):
            names.append(text[:80] or "(nothing)")
    return list(dict.fromkeys(names)), []


def _build_args(b: dict) -> list[str]:
    args = b.get("args")
    names = args.keys() if isinstance(args, dict) else (
        [str(x).split("=", 1)[0] for x in args] if isinstance(args, list) else ([] if not args else ["?"]))
    return [str(n).strip() for n in names]


def _abs(path: str, base: str | None) -> str:
    return path if os.path.isabs(path) or re.match(r"^[A-Za-z]:", path) or base is None else os.path.join(base, path)


def _builds(model: Any, folder: Path | str | None, inside: Callable[[str, Any], bool]):
    """``(service, build, Dockerfile bytes or None, Dockerfile path or None, [local context paths inside])`` for every
    built service. A Dockerfile or context outside the folder is never read here (the build rule refuses it)."""
    services = model.get("services") if isinstance(model, dict) and isinstance(model.get("services"), dict) else {}
    for name, svc in sorted(services.items()):
        b = svc.get("build") if isinstance(svc, dict) else None
        if not b:
            continue
        b = {"context": b} if isinstance(b, str) else b if isinstance(b, dict) else {}
        ctx = _abs(str(b.get("context") or "."), None if folder is None else str(folder))
        contexts = [ctx] if "://" not in ctx and inside(ctx, folder) else []
        extra = b.get("additional_contexts") or {}
        for v in (extra.values() if isinstance(extra, dict) else [str(x).split("=", 1)[-1] for x in extra]):
            v = str(v)
            if "://" not in v and not v.startswith(("service:", "git@")):     # a folder, not an image or a URL
                p = _abs(v, None if folder is None else str(folder))
                if inside(p, folder):
                    contexts.append(p)
        data: bytes | None = None
        path: str | None = None
        if isinstance(b.get("dockerfile_inline"), str):
            data = b["dockerfile_inline"].encode("utf-8", errors="surrogatepass")
        else:
            path = _abs(str(b.get("dockerfile") or "Dockerfile"), ctx)
            if inside(path, folder):
                try:
                    with open(path, "rb") as fh:
                        data = fh.read(DOCKERFILE_LIMIT + 1)        # the whole file, never half-read
                except OSError:
                    data = None
            else:
                path = None
        yield name, b, data, path, contexts


def frontends(model: Any, folder: Path | str | None, *, inside: Callable[[str, Any], bool]) -> list[str]:
    """D217 (rounds nine, eleven, twelve): every build program a built service names that is not Docker's own
    ``docker/dockerfile`` (:func:`dockerfile_problems`), and any ``BUILDKIT_*`` build arg (``BUILDKIT_SYNTAX`` picks
    the build program; none is needed by an ordinary app)."""
    out: list[str] = []
    for name, b, data, _path, _ctx in _builds(model, folder, inside):
        for arg in _build_args(b):
            if arg.upper().startswith("BUILDKIT_") or arg == "?":
                out.append(f"{name}: build arg {arg[:60]}")
        if data is not None:
            out += [f"{name}: {n}" for n in dockerfile_problems(data)[0]]
    return out


def _context_links(root: str, limit: int = CONTEXT_LIMIT) -> tuple[list[str], bool]:
    """``(linked files, over the limit)`` in one build context, walked without following any link."""
    found: list[str] = []
    seen = 0
    todo = [root]
    while todo:
        here = todo.pop()
        try:
            entries = list(os.scandir(here))
        except OSError:
            continue
        for e in entries:
            seen += 1
            if seen > limit:
                return found, True
            if linked(e.path):
                found.append(os.path.relpath(e.path, root))
            elif e.is_dir(follow_symlinks=False):
                todo.append(e.path)
    return found, False


def build_refusals(model: Any, folder: Path | str | None, *, inside: Callable[[str, Any], bool],
                   trying: bool) -> list[str]:
    """D217 (round twelve): every sentence a build is refused with before anything runs, for the wall, the zone check
    and Steward alike: a build program not Docker's own; a Dockerfile that can't be checked; a Dockerfile, or any file
    or folder in a build context, that is a link (symbolic, junction or other reparse point, or a hard link); a build
    context with more than :data:`CONTEXT_LIMIT` entries."""
    names: list[str] = []
    unchecked: list[str] = []
    links: list[str] = []
    for name, b, data, path, contexts in _builds(model, folder, inside):
        for arg in _build_args(b):
            if arg.upper().startswith("BUILDKIT_") or arg == "?":
                names.append(f"{name}: build arg {arg[:60]}")
        if data is not None:
            got, odd = dockerfile_problems(data)
            names += [f"{name}: {n}" for n in got]
            unchecked += [f"{name}: {o}" for o in odd]
        if path is not None and linked(path):
            links.append(f"{name}: Dockerfile {os.path.basename(path)} (a link to another file)")
        for ctx in contexts:
            found, over = _context_links(ctx, CONTEXT_LIMIT)
            if over:
                unchecked.append(f"{name}: its build folder has more than {CONTEXT_LIMIT:,} files and folders")
            df = os.path.normcase(os.path.abspath(path)) if path else ""
            found = [f for f in found if os.path.normcase(os.path.abspath(os.path.join(ctx, f))) != df]
            links += [f"{name}: build file {f} (a link to another file)" for f in found[:3]]
    out = [(FRONTEND_TRY if trying else FRONTEND_APP).format(name=n) for n in names]
    out += [(BUILD_UNCHECKED_TRY if trying else BUILD_UNCHECKED_APP).format(what="; ".join(unchecked)[:300])] \
        if unchecked else []
    out += [(FILE_OUTSIDE_TRY if trying else FILE_OUTSIDE_APP).format(what="; ".join(links)[:300])] if links else []
    return out


def checked_dockerfiles(model: Any, folder: Path | str | None, *,
                        inside: Callable[[str, Any], bool]) -> dict[str, str | None]:
    """D217 (round thirteen): ``{service: the Dockerfile text a try builds from}``, read once here (right after the
    check) and handed to Docker by the Core's own override as ``dockerfile_inline``, with its ``syntax`` directive
    lines taken out, so every try build runs BuildKit's built-in Dockerfile reader on exactly what was checked.

    Why: any other build program, Docker's own ``docker/dockerfile`` included (named by a ``# syntax=`` line or by
    ``BUILDKIT_SYNTAX``), reads ``FROM`` and ``COPY --from`` from this computer's own images even when pulling is
    forced (seen 11-14, Docker 29.6.2): round twelve's pin did exactly that. ``None``: a Dockerfile that is not UTF-8
    text (the try is refused)."""
    out: dict[str, str | None] = {}
    for name, _b, data, _path, _ctx in _builds(model, folder, inside):
        if data is None:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            out[name] = None
            continue
        lines = text.split("\n")
        drop: set[int] = set()
        for i, line in enumerate(lines):
            head = line.strip()
            if head and not head.startswith(("#", "//")):
                break                                   # the directives come before the first instruction
            if _SYNTAX_EQ.search(line.encode("utf-8")):
                drop.add(i)                             # taken out whole, so an escape= or check= after it still counts
        text = "\n".join(ln for i, ln in enumerate(lines) if i not in drop)
        # D217 (round fourteen): as Compose will read it. A Dockerfile from disk has every $ doubled once (Compose
        # puts in ${...} itself); an app's own dockerfile_inline comes from Docker's resolved model, already in that
        # form, so it is never doubled again
        out[name] = text if isinstance(_b.get("dockerfile_inline"), str) else text.replace("$", "$$")
    return out


#: D217 (round fourteen): a try's build with no Dockerfile text holding a FROM is refused (Compose drops an empty
#: dockerfile_inline and would read the file on disk at build time, after the check).
DOCKERFILE_MISSING_TRY = "This app's Dockerfile is missing or empty, so it was not tried."
#: D217 (round fourteen): a try's build may not name any image by digest (Docker uses its own copy of a digest it
#: already has, even with every image fetched again). A raw scan, no reading of the Dockerfile's grammar.
DIGEST_TRY = ("This app names an image by an exact fingerprint. BuildBot can't be sure that comes from the registry, "
              "so it was not tried.")
_HAS_FROM = re.compile(r"(?im)^[ \t]*FROM[ \t]")
#: ``sha256:`` / ``sha512:`` anywhere (round fifteen: with or without an ``@`` before it), and ``@$`` (a digest put
#: in by a setting, ``FROM x@${D}``).
_DIGEST_ANY = re.compile(r"(?i)sha(?:256|512):|@\$")
#: D217 (round fifteen): a try's Dockerfile may not change its escape character (BuildKit and BuildBot's own reading
#: of it would disagree on which lines join).
ESCAPE_TRY = "This app's Dockerfile changes its escape character, which BuildBot does not read, so it was not tried."
_ESCAPE_LINE = re.compile(r"(?im)^[ \t]*#[ \t]*escape[ \t]*=")


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def try_build_refusals(model: Any, inlines: dict) -> list[str]:
    """D217 (round fourteen): for a try, every built service must have Dockerfile text (*inlines*, from
    :func:`checked_dockerfiles`) that is not empty and holds a ``FROM`` line; and no built service may name an image by
    digest anywhere: in that text, or in any string of its resolved ``build`` section or its ``image``. Raw scans
    only. A service that runs an image as it is (no build) is not judged here (its forced pull fetches a digest from
    the registry: seen live, round fourteen)."""
    services = model.get("services") if isinstance(model, dict) and isinstance(model.get("services"), dict) else {}
    missing, digest, escape = False, False, False
    for name, svc in services.items():
        if not isinstance(svc, dict) or not svc.get("build"):
            continue
        text = inlines.get(name)
        if not isinstance(text, str) or not text.strip() or not _HAS_FROM.search(text):
            missing = True
            continue
        if _DIGEST_ANY.search(text) or any(_DIGEST_ANY.search(s) for s in _strings(svc.get("build"))) \
                or _DIGEST_ANY.search(str(svc.get("image") or "")):
            digest = True
        if _ESCAPE_LINE.search(text):
            escape = True
    return ([DOCKERFILE_MISSING_TRY] if missing else []) + ([ESCAPE_TRY] if escape else []) + \
        ([DIGEST_TRY] if digest else [])


_DOTENV_KEY = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_.-]*)\s*=\s*(.*)$")
_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?:(:?[-?+])([^{}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)")
_DOLLAR = "\x00D217DOLLAR\x00"


def interpolate(text: Any, env: dict) -> Any:
    """D217 (round nine): Compose's own ``${VAR}``, ``${VAR:-d}``, ``${VAR-d}``, ``${VAR:+a}``, ``${VAR+a}``,
    ``${VAR:?e}``, ``${VAR?e}``, ``$VAR`` and ``$$`` against *env*, innermost first. A name *env* does not hold is
    LEFT AS WRITTEN (Compose would put in nothing), so what the check can't resolve stays refused."""
    if not isinstance(text, str) or "$" not in text:
        return text
    s = text.replace("$$", _DOLLAR)

    def one(m: re.Match) -> str:
        name = m.group(1) or m.group(4)
        op, arg = m.group(2), m.group(3) or ""
        have = name in env
        val = str(env.get(name, ""))
        if op is None:
            return val if have else m.group(0)
        if op == ":-":
            return val if have and val else arg
        if op == "-":
            return val if have else arg
        if op == ":+":
            return arg if have and val else ""
        if op == "+":
            return arg if have else ""
        return val if have and (val or op == "?") else m.group(0)        # :? and ?: refused unless set
    for _ in range(8):                                  # nested ${A:-${B}}: inside out, a few levels at most
        t = _VAR.sub(one, s)
        if t == s:
            break
        s = t
    return s.replace(_DOLLAR, "$")


def interpolate_tree(obj: Any, env: dict) -> Any:
    """Every string value of a compose model put in by :func:`interpolate` (keys are names, never put in)."""
    if isinstance(obj, dict):
        return {k: interpolate_tree(v, env) for k, v in obj.items()}
    if isinstance(obj, list):
        return [interpolate_tree(v, env) for v in obj]
    return interpolate(obj, env)


def read_dotenv(folder: Path | str, base: dict | None = None) -> dict:
    """D217 (round nine): the app's own ``.env`` beside its compose file, read by a small strict reader: ``KEY=VALUE``,
    an optional ``export``, single quotes taken as written, double quotes and bare values put in from what came before
    (as Compose does), ``#`` comments; never a command. Only a plain file inside *folder*, never a link; anything else
    gives nothing."""
    path = os.path.join(str(folder), ".env")
    if linked(path) or not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            raw = fh.read(200_000)
    except OSError:
        return {}
    out: dict = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = _DOTENV_KEY.match(line)
        if not m:
            continue
        key, value = m.group(1), m.group(2).strip()
        if value[:1] == "'" and "'" in value[1:]:
            value = value[1:value.index("'", 1)]
        else:
            if value[:1] == '"' and '"' in value[1:]:
                value = value[1:value.index('"', 1)].replace("\\n", "\n")
            else:
                value = re.split(r"\s+#", value, 1)[0].strip()
            value = interpolate(value, {**(base or {}), **out})
        out[key] = value
    return out


def compose_env(folder: Path | str, extra: dict | None = None) -> dict:
    """What a compose file's ``${...}`` is put in from, as the Core gives docker: the app's own ``.env`` (inside its
    folder), then the minimal environment the docker process has (it wins over ``.env``, as a shell does), then the
    Core's own explicit values (*extra*)."""
    from .compose_volumes import minimal_env
    system = minimal_env(dict(os.environ))
    return {**read_dotenv(folder, system), **system, **(extra or {})}


#: D217 (round nine): the two read-only time-zone files every linuxserver-style and Home Assistant file binds. On
#: Docker Desktop they are Docker's own machine's files, on Linux this computer's; neither holds her data.
TIME_FILES = ("/etc/localtime", "/etc/timezone")


def time_file(src: Any) -> bool:
    return str(src or "").replace("\\", "/") in TIME_FILES


#: D217 (round eight): YAML the checks read: one document, no duplicate key (Docker refuses one; PyYAML would keep
#: the last), at most this many aliases (an alias bomb is refused before anything walks it).
ALIAS_LIMIT = 200
#: ... and what they expand to, at most this many nodes.
EXPANDED_LIMIT = 100_000


class _Duplicate(ValueError):
    pass


def strict_load(text: str) -> Any:
    """The YAML of a compose file, read the way the checks may: raises ``ValueError`` for a duplicate key, more than
    :data:`ALIAS_LIMIT` aliases, or more than one document; YAML errors propagate as ``ValueError`` too."""
    import yaml

    class Loader(yaml.SafeLoader):
        pass

    def mapping(loader, node, deep=False):
        seen = set()
        for k, _v in node.value:
            if isinstance(k, yaml.ScalarNode) and k.value != "<<":
                if k.value in seen:
                    raise _Duplicate(f"the setting {k.value[:40]} is written twice")
                seen.add(k.value)
        return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)
    Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mapping)
    try:
        aliases = docs = 0
        for ev in yaml.parse(text, Loader=yaml.SafeLoader):
            if isinstance(ev, yaml.AliasEvent):
                aliases += 1
                if aliases > ALIAS_LIMIT:
                    raise ValueError(f"more than {ALIAS_LIMIT} aliases")
            elif isinstance(ev, yaml.DocumentStartEvent):
                docs += 1
                if docs > 1:
                    raise ValueError("more than one document")
        if aliases:                      # what the aliases expand to, counted on the node graph without expanding it
            memo: dict[int, int] = {}

            def size(node) -> int:
                if id(node) in memo:
                    return memo[id(node)]
                memo[id(node)] = 1                      # a cycle counts once
                kids = node.value if isinstance(node, yaml.SequenceNode) else \
                    [x for pair in node.value for x in pair] if isinstance(node, yaml.MappingNode) else []
                total = 1 + sum(size(k) for k in kids)
                memo[id(node)] = total
                if total > EXPANDED_LIMIT:
                    raise ValueError("its aliases expand too far")
                return total
            size(yaml.compose(text, Loader=yaml.SafeLoader))
        return yaml.load(text, Loader=Loader)
    except yaml.YAMLError as exc:
        raise ValueError(str(exc).splitlines()[0][:120] if str(exc) else "not YAML") from None


def caps_refused(model: Any) -> list[str]:
    """D217 (round seven): every ``cap_add`` entry not on :data:`CAPS_OK` (any case, with or without ``CAP_``)."""
    out: list[str] = []
    services = model.get("services") if isinstance(model, dict) and isinstance(model.get("services"), dict) else {}
    for name, svc in services.items():
        caps = svc.get("cap_add") if isinstance(svc, dict) else None
        for c in (caps if isinstance(caps, list) else [caps] if caps else []):
            cap = str(c).strip().upper()
            cap = cap[4:] if cap.startswith("CAP_") else cap
            if cap not in CAPS_OK:
                out.append(f"{name}: cap_add {str(c)[:30]}")
    return out


def _windows() -> bool:
    return os.name == "nt"


def vm_sources(model: Any) -> list[str]:
    """D217 (round seven): every source that is a place inside Docker Desktop's own machine or the kernel's
    (:data:`VM_PREFIXES`), and on Windows every Linux-style absolute source (``/x``: Docker Desktop reads it in its own
    machine, never her folder). Bind sources in both forms, and a top-level volume's device or options. Refused, never
    offered the floor Yes."""
    out: list[str] = []
    services = model.get("services") if isinstance(model, dict) and isinstance(model.get("services"), dict) else {}

    def bad(src: str) -> bool:
        s = src.replace("\\", "/")
        one = "/" + s.lstrip("/") if s.startswith("/") else s      # //host_mnt/c is /host_mnt/c to Docker
        if any(one == p or one.startswith(p + "/") for p in VM_PREFIXES):
            return True
        # D217 (round eight): on Windows every source starting with a slash or two (/x, //c/x, //host_mnt/x,
        # //localhost/C$/x, a share) is Docker's own machine or a share, never her folder: refused, no floor Yes
        return _windows() and s.startswith("/")
    for name, svc in services.items():
        if not isinstance(svc, dict):
            continue
        for v in svc.get("volumes") or [] if isinstance(svc.get("volumes"), list) else []:
            if isinstance(v, dict):
                src = str(v.get("source") or "") if str(v.get("type") or "bind") == "bind" else ""
            else:
                m = re.match(r"^([A-Za-z]:[\\/][^:]*|[^:]*):", str(v))
                src = m.group(1) if m else ""
            if src and bad(src) and not time_file(src):    # D217 (round nine): the time-zone files, read-only
                out.append(f"{name}: {src[:60]} (a place inside Docker's own machine)")
    return out


def _paths(value: Any) -> list[str]:
    """``env_file`` / ``label_file`` in every form: a string, a list of strings, a list of ``{path: ...}``."""
    items = value if isinstance(value, list) else [value] if value else []
    out = []
    for item in items:
        p = item.get("path") if isinstance(item, dict) else item
        if p:
            out.append(str(p))
    return out


def files_outside(model: Any, folder: Path | str | None, *, inside: Callable[[str, Any], bool],
                  fill: Callable[[str], str] | None = None, written: bool = False) -> list[str]:
    """Every file the model reads that is not inside the app's own *folder*: ``env_file`` (both forms) and
    ``label_file`` of each service, and (*written*) ``include`` paths and their ``env_file`` and
    ``project_directory``, and ``extends.file``. A path with ``$`` left in it can't be judged, so it counts as
    outside. *inside* is ``compose_volumes._inside``. (``configs``/``secrets`` ``file``: ``compose_volumes.reaches_out``.)"""
    fill = fill or (lambda s: s)
    out: list[str] = []

    def judge(what: str, path: str) -> None:
        p = str(fill(str(path)))
        if "$" in p or not inside(p, folder):
            out.append(f"{what} {p[:80]}")
    if not isinstance(model, dict):
        return out
    services = model.get("services") if isinstance(model.get("services"), dict) else {}
    for name, svc in services.items():
        if not isinstance(svc, dict):
            continue
        for key in ("env_file", "label_file"):
            for p in _paths(svc.get(key)):
                judge(f"{name}: {key}", p)
        ext = svc.get("extends")
        if written and isinstance(ext, dict) and ext.get("file"):
            judge(f"{name}: extends", str(ext["file"]))
    if written:
        for item in model.get("include") or [] if isinstance(model.get("include"), list) else []:
            if isinstance(item, str):
                judge("include", item)
            elif isinstance(item, dict):
                for p in item.get("path") if isinstance(item.get("path"), list) else [item.get("path")]:
                    if p:
                        judge("include", str(p))
                for p in _paths(item.get("env_file")):
                    judge("include env_file", p)
                if item.get("project_directory"):
                    judge("include project_directory", str(item["project_directory"]))
    return out


_REMOTE_REF = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*://|git@)")


def linked(path: Path | str) -> bool:
    """D217 (round eleven): is this file a link to another one: a symbolic link, a junction or any other reparse point
    (Windows), or a file with more than one name (a hard link, whose real path looks inside while its bytes are an
    outside file's)? A file that is not there is not a link (nothing is read)."""
    import stat
    try:
        st = os.lstat(str(path))
    except (OSError, ValueError):
        return False
    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:   # FILE_ATTRIBUTE_REPARSE_POINT
        return True
    return stat.S_ISREG(st.st_mode) and st.st_nlink > 1
CHAIN_LIMIT = 64
#: D217 (round eight): a compose file larger than this is refused before it is read (both checks).
SIZE_LIMIT = 500_000


def chain_outside(folder: Path | str, *, inside: Callable[[str, Any], bool], start: Path | str | None = None,
                  data: Any = None, base: Path | str | None = None,
                  fill: Callable[[str], str] | None = None, build_args: list | None = None) -> list[str]:
    """D217 (round seven): follow ``include`` and ``extends.file`` through EVERY file they name, as Docker would, and
    give each reference that is not a local file inside the app's own *folder* (a URL, git, a path with ``$`` left in
    it, or a path outside), with the ``env_file``/``label_file`` and ``project_directory`` the files on the way name.
    Docker's resolved file has no trace of an include, so a chain is judged here, never left to one view. *start*: the
    compose file; or *data* (already read) with *base*, its folder. More than :data:`CHAIN_LIMIT` files is refused."""
    fill = fill or (lambda s: s)
    out: list[str] = []
    todo: list[tuple[Path, Any]] = [(Path(start) if start is not None else Path(base or folder) / "compose.yaml", data)]
    seen: set[str] = set()
    while todo:
        if len(seen) >= CHAIN_LIMIT:
            out.append(f"more than {CHAIN_LIMIT} files")
            break
        f, got = todo.pop()
        key = os.path.normcase(os.path.realpath(str(f)))
        if key in seen:
            continue
        seen.add(key)
        # D217 (round eleven): Docker reads each file on the way and the .env beside it; none may be a link
        for what, p in ((f.name, f), (f"{f.name}'s .env", f.parent / ".env")):
            if linked(p):
                out.append(f"{what} (a link to another file)")
        if got is None:
            try:
                raw = f.read_text(encoding="utf-8", errors="replace")
                if len(raw) > SIZE_LIMIT:
                    raise ValueError("too large")
                got = strict_load(raw)
            except (OSError, ValueError):
                if len(seen) > 1:                       # a file on the way (the first: Docker's own read refuses)
                    out.append(f"{f.name} (can't be read)")
                continue
        if not isinstance(got, dict):
            continue
        here = str(f.parent)

        def ref(what: str, raw: Any, follow: bool) -> None:
            p = str(fill(str(raw)))
            if "$" in p or _REMOTE_REF.match(p):
                out.append(f"{what} {p[:80]}")
                return
            full = p if os.path.isabs(p) or re.match(r"^[A-Za-z]:", p) else os.path.join(here, p)
            if not inside(full, folder):
                out.append(f"{what} {p[:80]}")
            elif linked(full) or (what == "include project_directory" and linked(os.path.join(full, ".env"))):
                out.append(f"{what} {p[:80]} (a link to another file)")
            elif follow:
                todo.append((Path(full), None))
        inc = got.get("include")
        for item in (inc if isinstance(inc, list) else [inc] if inc else []):
            if isinstance(item, dict):
                paths = item.get("path")
                for p in (paths if isinstance(paths, list) else [paths] if paths else []):
                    ref("include", p, True)
                for p in _paths(item.get("env_file")):
                    ref("include env_file", p, False)
                if item.get("project_directory"):
                    ref("include project_directory", item["project_directory"], False)
            else:
                ref("include", item, True)
        services = got.get("services") if isinstance(got.get("services"), dict) else {}
        for name, svc in services.items():
            if not isinstance(svc, dict):
                continue
            ext = svc.get("extends")
            if isinstance(ext, dict) and ext.get("file"):
                ref(f"{name}: extends", ext["file"], True)
            for key in ("env_file", "label_file"):
                for p in _paths(svc.get(key)):
                    ref(f"{name}: {key}", p, False)
            b = svc.get("build")
            if build_args is not None and isinstance(b, dict):     # D217 (round thirteen): in every file on the way
                build_args += [f"{name}: build arg {a[:60]}" for a in _build_args(b)
                               if a.upper().startswith("BUILDKIT_") or a == "?"]
    return list(dict.fromkeys(out))


def table_rows() -> Iterable[tuple[str, str, str, str]]:
    """``(section, key, kind, note)`` for the D217 row and the report."""
    for section, rows in TABLE.items():
        for key, (kind, note) in rows.items():
            yield section, key, kind, note
