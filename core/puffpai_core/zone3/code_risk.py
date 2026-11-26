"""Drawbridge's code-risk scan (D197): shapes that real malicious Python and JavaScript packages use.

Rules only, no model, never runs or imports what it reads. Python is parsed with :mod:`ast` (a regex fallback
for a file that does not parse, such as Python 2 code); JavaScript, TypeScript and HTML get careful regex rules
on the text with its comments blanked out. Each rule looks for a COMBINATION, never one common call: plain
``eval``, ``subprocess``, ``requests`` or ``fetch`` alone never flag, since they are everywhere.

Rules (``RULES``: id, level, the plain sentence on her card):

- ``decode_exec`` (hold): base64, hex, zlib, marshal, ``atob``, ``Buffer.from(.., "base64")`` or rot13 text fed
  to ``exec``/``eval``/``compile``/``Function``/``vm.runIn*``, to a program start, or used as an address it
  reaches, at any size. Encoded code hides what it does, so the sink it would show is not asked for.
- ``download_exec`` (hold): fetched bytes or a fetched file run as code or as a program; or a command it runs
  that downloads and runs in one go (``curl .. | sh``, ``powershell -enc``, ``IEX .. DownloadString``,
  ``certutil -urlcache``, ``bitsadmin /transfer``, ``mshta http..``).
- ``secret_send`` (hold): it reads where logins are kept (browser login and cookie stores, crypto wallets,
  Discord or Telegram token folders), or one of the places tools keep keys in the home folder (``~/.ssh``,
  ``~/.aws/credentials``, ``~/.env``, ``~/.npmrc``, ``~/.pypirc``, ``~/.netrc``, ``~/.git-credentials``, docker,
  kube, gcloud and azure configs), and sends to anything not provably this computer (an http client, a socket,
  a WebSocket, a drop point) in the same file; or it passes the whole environment (``os.environ``,
  ``dict(os.environ)``, ``process.env``, a name holding it) into a send. The place counts where a read gets it
  (``open``, ``read_text``, ``readFileSync``, ``glob``, ``shutil.copy`` ..), however it is built (``Path.home()``,
  ``expanduser``, ``os.path.join``, ``/``, ``os.homedir()``, ``process.env.HOME``, f-strings, ``+``). A file that
  both reads one key place and sends out holds even when it is an honest client of that service (an AWS or ssh
  tool in one file): her Yes passes it.
- ``exfil_endpoint`` (hold): a drop point (a Discord webhook, the Telegram bot API, a paste or file-drop site, a
  request catcher, a bare public IP address) in code that also gathers who she is or what this computer is.
- ``miner`` (hold): a ``stratum+tcp://`` address, a known mining pool, or a known miner program with a pool,
  wallet or program start.
- ``persistence`` (hold): it writes itself into a place that starts with the computer (a Run registry key, the
  Startup folder, cron, systemd user units, Mac LaunchAgents, a scheduled task, a shell start-up file).
- ``tamper`` (hold): it turns off Defender or the firewall, or wipes restore points.
- ``startup_code`` (hold): a ``.pth`` line Python runs at every start (``import ...``) right in a ``site-packages``
  folder that is not exactly one known to be safe (:func:`pth_known`), or a ``sitecustomize.py``/``usercustomize.py``
  there. A path line never holds.
- ``bytecode`` (hold, the dependency rescan only): a ``.pyc`` with no ``.py`` beside it. One right in a package folder
  is imported as that module; one in ``__pycache__`` with its ``.py`` missing has no honest reason to be there. (A
  ``.pyc`` in ``__pycache__`` beside its ``.py`` is never read by what the Core starts: ``PYTHONPYCACHEPREFIX``.)
- ``install_hook`` (warn): ``package.json`` scripts ``preinstall``/``install``/``postinstall`` (the script line is
  named), or a ``setup.py`` that starts programs, reaches the network, runs code it did not read from its own
  files, or brings a custom install command.

The honest limit: rules catch known shapes, not a clever new backdoor. A payload split across files, built
from pieces at run time, fetched later, or written in a way these patterns do not know passes.
"""

from __future__ import annotations

import ast
import bisect
import json
import os
import re
import stat
import time
from dataclasses import dataclass, field
from typing import Any, Iterable

HOLD, WARN = "hold", "warn"

#: rule id -> (level, the plain sentence on her card)
RULES: dict[str, tuple[str, str]] = {
    "decode_exec": (HOLD, "it unpacks hidden (encoded) text and runs it as code, starts a program with it, or reaches "
                          "the internet with it"),
    "download_exec": (HOLD, "it downloads code or a program and runs it"),
    "secret_send": (HOLD, "it reads places where keys, passwords or logins are kept, and sends data out"),
    "exfil_endpoint": (HOLD, "it gathers who you are or what this computer is, and names a drop point to send it to"),
    "miner": (HOLD, "it has the signs of a coin miner"),
    "persistence": (HOLD, "it sets something to start by itself with your computer"),
    "tamper": (HOLD, "it can turn off your antivirus or firewall"),
    "install_hook": (WARN, "it runs its own steps when it is installed"),
    "startup_code": (HOLD, "it adds code that Python runs every time it starts (a .pth or sitecustomize file)"),
    "bytecode": (HOLD, "it has compiled Python with no source file beside it, so Drawbridge can't read what it does"),
}

PY_EXTS = frozenset({".py", ".pyw"})
JS_EXTS = frozenset({".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".tsx", ".jsx", ".html", ".htm", ".xhtml",
                     ".vue", ".svelte"})
SCRIPT_EXTS = frozenset({".sh", ".bash", ".zsh", ".ps1", ".psm1", ".bat", ".cmd"})
#: Programs and libraries a dependency folder may hold (counted and named on the rescan, never judged).
NATIVE_EXTS = frozenset({".node", ".pyd", ".so", ".dll", ".dylib", ".exe", ".com", ".scr", ".msi", ".bin", ".elf"})
#: Compiled Python outside ``__pycache__``: Python imports a lone ``x.pyc`` as module ``x``, and it can't be read as
#: text, so it is listed with the programs (by name, never judged).
BYTECODE_EXTS = frozenset({".pyc", ".pyo"})
MAX_PER_FILE = 5

# -- shared patterns ----------------------------------------------------------------------------------------

#: A command line that downloads and runs in one go (inside a string that is run, or a script).
_RUN_DL = re.compile(
    r"\b(?:curl|wget)\b[^\n|;&]{0,300}\|\s*(?:sudo\s+)?(?:ba|z|k|da)?sh\b"
    r"|\b(?:curl|wget)\b[^\n|;&]{0,300}\|\s*(?:python[0-9.]*|node|perl|ruby|iex|invoke-expression)\b"
    r"|\b(?:curl|wget)\b[^\n]{0,300}(?:&&|;)\s*(?:chmod\s+\+x|\./|start\s|cmd\s*/c|powershell)"
    r"|\bpowershell(?:\.exe)?\b[^\n]{0,200}\s[-/](?:e|ec|en|enc|enco|encod|encode|encoded|encodedcommand)\s+"
    r"['\"]?[A-Za-z0-9+/=]{16,}"
    r"|\b(?:iex|invoke-expression)\b[^\n]{0,200}\b(?:downloadstring|downloaddata|downloadfile|invoke-webrequest|iwr|"
    r"irm|invoke-restmethod|net\.webclient)\b"
    r"|\b(?:downloadstring|invoke-webrequest|iwr|irm|invoke-restmethod)\b[^\n]{0,200}\|\s*(?:iex|invoke-expression)\b"
    r"|\bcertutil(?:\.exe)?\b[^\n]{0,100}[-/]urlcache\b"
    r"|\bbitsadmin(?:\.exe)?\b[^\n]{0,100}/transfer\b"
    r"|\bmshta(?:\.exe)?\s+['\"]?(?:https?|javascript|vbscript):"
    r"|\bregsvr32\b[^\n]{0,80}/i:\s*https?://", re.I)
#: A command that only downloads (counts as a send, not as a download-and-run).
_RUN_FETCH = re.compile(r"\b(?:curl|wget|invoke-webrequest|iwr|invoke-restmethod|irm|bitsadmin|certutil)\b", re.I)

#: Places logins are kept that ordinary tools do not read (each alone counts with a send).
_STEALER = {
    "browser": re.compile(r"(?:^|[\\/])(?:Login Data|Web Data)$|logins\.json|key4\.db|cookies\.sqlite|signons\.sqlite|"
                          r"User Data[\\/]+(?:Default|Profile)[^\n]{0,40}Cookies", re.I | re.M),
    "wallet": re.compile(r"wallet\.dat|exodus\.wallet|nkbihfbeogaeaoehlefnkodbefgpgknn|ejbalbakoplchlghecdalmeeeajnimhm|"
                         r"fhbohimaelbohpjbbldcngcnapndodjp|hnfanknocfeofbddgcijnmhnfnkdnaad|Ethereum[\\/]+keystore|"
                         r"(?:Exodus|Electrum|Atomic|Coinomi|Guarda|Jaxx|Armory)[\\/]+(?:wallets?|Local Storage|exodus)", re.I),
    "discord": re.compile(r"discord(?:canary|ptb|development)?[\\/]+Local Storage|"
                          r"\[\\w-\]\{24\}\\\.\[\\w-\]\{6\}\\\.\[\\w-\]\{2[57]\}|mfa\\\.\[\\w-\]\{84\}", re.I),
    "telegram": re.compile(r"Telegram Desktop[\\/]+tdata|[\\/]tdata[\\/]", re.I),
}
#: The same, when the place is built from separate pieces (``os.path.join(appdata, "discord", "Local Storage")``).
_STEALER_PAIRS = {
    "browser": (re.compile(r"^User Data$|[\\/]User Data$", re.I | re.M),
                re.compile(r"^(?:Cookies|Local State)$", re.I | re.M)),
    "discord": (re.compile(r"^discord(?:canary|ptb)?$", re.I | re.M), re.compile(r"^(?:Local Storage|leveldb)$", re.I | re.M)),
    "telegram": (re.compile(r"^Telegram Desktop$", re.I | re.M), re.compile(r"^tdata$", re.I | re.M)),
}
#: Places tools keep keys; legit clients read one of them (ssh, aws), so it takes two, or one with a drop point.
_TOOLKEYS = {
    "ssh": re.compile(r"(?:^|[\\/~])\.ssh(?:$|[\\/])|\bid_(?:rsa|dsa|ecdsa|ed25519)\b", re.M),
    "aws": re.compile(r"\.aws[\\/]+credentials|^\.aws$", re.M),
    "dotenv": re.compile(r"^(?:[\w.~\\/-]*[\\/])?\.env$", re.M),
    "pkgkeys": re.compile(r"(?:^|[\\/])(?:\.npmrc|\.pypirc|\.netrc|_netrc|\.git-credentials)$", re.M),
    "cloud": re.compile(r"\.docker[\\/]+config\.json|\.kube[\\/]+config\b|gcloud[\\/]+(?:credentials|"
                        r"application_default_credentials)|\.azure[\\/]+(?:accessTokens|msal_token_cache)"),
}
#: The cloud places when built from pieces (``os.path.join(home, ".docker", "config.json")``): the folder tied to the home
#: folder, the file read.
_TOOLKEY_PAIRS = tuple((re.compile(a, re.M), re.compile(b, re.M)) for a, b in (
    (r"^\.docker$", r"^config\.json$"), (r"^\.kube$", r"^config$"),
    (r"^gcloud$", r"^(?:credentials\.db|access_tokens\.db|application_default_credentials\.json)$"),
    (r"^\.azure$", r"^(?:accessTokens\.json|msal_token_cache\.(?:json|bin))$")))
#: Drop points: webhooks, paste and file-drop sites, request catchers, tunnels used as a catcher.
_ENDPOINT = re.compile(
    r"discord(?:app)?\.com/api/webhooks/|api\.telegram\.org/bot|hooks\.slack\.com/services/|"
    r"pastebin\.com/(?:api|raw)|hastebin\.|paste\.ee/|ghostbin\.|rentry\.co|dpaste\.|transfer\.sh|temp\.sh|0x0\.st|"
    r"file\.io\b|gofile\.io|anonfiles\.|webhook\.site|requestbin|pipedream\.net|\.oastify\.com|burpcollaborator\.net|"
    r"interact\.sh|\.oast\.(?:fun|me|pro|live|site|online)|canarytokens\.|beeceptor\.com|requestcatcher\.com|"
    r"ngrok(?:-free)?\.(?:io|app)", re.I)
_RAW_IP_URL = re.compile(r"://(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?=[:/\"'`\s]|$)")
#: Public address lookups (who is this computer, seen from outside).
_IP_LOOKUP = re.compile(r"api\.ipify\.org|ipinfo\.io|ifconfig\.me|icanhazip\.com|checkip\.amazonaws\.com|ip-api\.com|"
                        r"ipapi\.co|myexternalip\.com|wtfismyip\.com|ident\.me", re.I)
_MINER_URL = re.compile(r"\bstratum\d?\+(?:tcp|ssl|tls)://", re.I)
_MINER_POOL = re.compile(r"\b(?:pool\.)?(?:supportxmr|minexmr|moneroocean|nanopool|2miners|f2pool|hashvault|herominers|"
                         r"unmineable|c3pool|xmrpool|monerohash|minergate)\.(?:com|org|stream|pro|net|eu|io)\b", re.I)
_MINER_BIN = re.compile(r"\b(?:xmrig|xmr-stak|cpuminer|minerd|ethminer|nbminer|phoenixminer|lolminer|nanominer|"
                        r"ccminer|cgminer|bfgminer|teamredminer|srbminer)\b|--donate-level\b", re.I)
_WALLET = re.compile(r"\b4[0-9AB][1-9A-HJ-NP-Za-km-z]{93}\b")
_PERSIST = {
    "run_key": re.compile(r"CurrentVersion\\{1,2}Run(?:Once)?\b", re.I),
    "startup": re.compile(r"Start Menu\\{1,2}Programs\\{1,2}Startup|Start Menu/Programs/Startup|shell:startup|"
                          r"^Startup$", re.I | re.M),
    "cron": re.compile(r"\bcrontab\s+-|/etc/cron|/var/spool/cron|@reboot\b", re.I),
    "systemd": re.compile(r"\.config/systemd/user|systemctl\s+--user\s+enable", re.I),
    "launchd": re.compile(r"Library/LaunchAgents|Library/LaunchDaemons", re.I),
    "schtasks": re.compile(r"\bschtasks(?:\.exe)?\b[^\n]{0,40}/create\b|\bRegister-ScheduledTask\b", re.I),
    "profile": re.compile(r"(?:^|[\\/~])\.(?:bashrc|zshrc|bash_profile|zprofile|profile)$", re.M),
}
#: Persistence that is a command in itself (a writer is in the words).
_PERSIST_SELF = ("cron", "systemd", "schtasks")
_TAMPER = re.compile(
    r"Set-MpPreference\b[^\n]{0,80}-Disable|Add-MpPreference\b[^\n]{0,80}-Exclusion|DisableRealtimeMonitoring|"
    r"DisableAntiSpyware|\bnetsh\s+(?:advfirewall|firewall)\s+set\b[^\n]{0,80}\b(?:off|disable)\b|"
    r"\bsc(?:\.exe)?\s+(?:stop|config|delete)\s+WinDefend\b|\bvssadmin(?:\.exe)?\s+delete\s+shadows\b|"
    r"\bbcdedit\b[^\n]{0,60}recoveryenabled\s+no\b|\bwmic\s+shadowcopy\s+delete\b|\bufw\s+disable\b|"
    r"\bsetenforce\s+0\b|\bsystemctl\s+(?:stop|disable)\s+(?:firewalld|apparmor)\b", re.I)


# Plain substring screens on lower-cased text, in front of every pattern above: Python's ``re`` has no fast path for a
# long case-insensitive alternation (about 250 ns a character), and most files hold none of these words.
_T_RUN_DL = ("curl", "wget", "powershell", "iex", "invoke-expression", "downloadstring", "iwr", "irm",
             "invoke-webrequest", "invoke-restmethod", "certutil", "bitsadmin", "mshta", "regsvr32")
_T_DROP = ("/webhooks/", "webhook.site", "api.telegram.org", "hooks.slack.com", "pastebin", "hastebin", "paste.ee",
           "ghostbin", "rentry.co", "dpaste", "transfer.sh", "temp.sh", "0x0.st", "file.io", "gofile.io", "anonfiles",
           "requestbin", "pipedream", "oastify", "burpcollaborator", "interact.sh", ".oast.", "canarytokens",
           "beeceptor", "requestcatcher", "ngrok")
_T_SECRET = (".ssh", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", ".aws", "login data", "logins.json", "key4.db",
             "cookies.sqlite", "signons.sqlite", "web data", "user data", "wallet", "keystore", "exodus", "electrum",
             "nkbihfbeogaeaoehlefnkodbefgpgknn", "ejbalbakoplchlghecdalmeeeajnimhm", "fhbohimaelbohpjbbldcngcnapndodjp",
             "hnfanknocfeofbddgcijnmhnfnkdnaad", "local storage", "leveldb", "tdata", "telegram desktop", "discord",
             ".env", ".npmrc", ".pypirc", "netrc", ".git-credentials", ".docker", ".kube", "gcloud", ".azure", "{24}")
_T_MINER = ("stratum", "xmrig", "xmr-stak", "cpuminer", "minerd", "ethminer", "nbminer", "phoenixminer", "lolminer",
            "nanominer", "ccminer", "cgminer", "bfgminer", "teamredminer", "srbminer", "donate-level", "supportxmr",
            "minexmr", "moneroocean", "nanopool", "2miners", "f2pool", "hashvault", "herominers", "unmineable", "c3pool",
            "xmrpool", "monerohash", "minergate")
_T_PERSIST = ("currentversion", "start menu", "startup", "crontab", "/etc/cron", "/var/spool/cron", "@reboot", "systemd",
              "launchagents", "launchdaemons", "schtasks", "scheduledtask", "bashrc", "zshrc", "bash_profile",
              "zprofile", ".profile")
_T_TAMPER = ("mppreference", "disablerealtime", "disableantispyware", "netsh", "windefend", "vssadmin", "bcdedit",
             "shadowcopy", "ufw", "setenforce", "firewalld", "apparmor")
_T_STRINGS = _T_DROP + _T_SECRET + _T_MINER + _T_PERSIST + _T_TAMPER
_IP_QUICK = re.compile(r"://\d")


def _any(low: str, tokens: tuple[str, ...]) -> bool:
    return any(t in low for t in tokens)


#: A lookup of the home folder: where tools keep their keys.
_HOME = re.compile(r"homedir\s*\(|expanduser|Path\s*\.\s*home\s*\(|USERPROFILE|\bHOME\b|APPDATA|getpwuid|"
                   r"os\.homedir|\$HOME|%USERPROFILE%")


def _home_lines(text: str) -> set[int]:
    """The lines within two of a home-folder lookup, or of a name that holds one (``home = os.homedir()`` far above
    ``readFileSync(path.join(home, '.npmrc'))``; two steps of names, as ``ssh = home / ".ssh"`` then ``ssh / "id_rsa"``)."""
    out: set[int] = set()
    if not _HOME.search(text):
        return out
    line_at = _LineIndex(text)
    for m in _HOME.finditer(text):
        line = line_at(m.start())
        out.update(range(line - 2, line + 3))
        if len(out) > 20000:
            return out
    lines = text.split("\n")
    names: set[str] = set()
    for _round in range(2):
        new = set()
        for i, ln in enumerate(lines, 1):
            m = _ASSIGNED.match(ln)
            if m and m.group(1) not in names and i in out and (
                    _HOME.search(ln) or any(re.search(r"(?<![\w$.])" + re.escape(n) + r"(?![\w$])", ln) for n in names)):
                new.add(m.group(1))
        if not new or len(names) > 40:
            break
        names |= new
        rx = re.compile(r"(?<![\w$.])(?:" + "|".join(re.escape(n) for n in sorted(names)) + r")(?![\w$])")
        for i, ln in enumerate(lines, 1):
            if rx.search(ln):
                out.update(range(i - 2, i + 3))
        if len(out) > 20000:
            break
    return out


# -- the action at a place's name (D197): a path word alone is not a finding --------------------------------------
#
# Security tools, backup tools, dotfile managers, linters and their tests name ``~/.aws/credentials`` or ``.zshrc``
# all the time (a list to protect, an assertion, a message). What counts is a call that reads or writes there: the
# place's string inside the call's own words (on its line or the two after, for a call over several lines), or in a
# name assigned on a line whose name such a call then gets.

#: Calls that read a file or list a folder (JavaScript and Python).
_READ_CALL = re.compile(
    r"\b(?:readFile|readFileSync|createReadStream|readdir|readdirSync|opendir|opendirSync|readJson|readJsonSync|"
    r"readJSON|glob|globSync|fastGlob|fg|copyFile|copyFileSync|cp|cpSync|open|openSync|read_text|read_bytes|iterdir|"
    r"listdir|scandir|walk|rglob|copy|copyfile|copy2|copytree|connect|readlines|loadtxt|ZipFile|make_archive|"
    r"addLocalFolder|addLocalFile)\s*\(")
#: Calls that write a file, change the registry, or make a link (JavaScript, Python, PowerShell in strings).
_WRITE_CALL = re.compile(
    r"\b(?:writeFile|writeFileSync|appendFile|appendFileSync|copyFile|copyFileSync|createWriteStream|rename|"
    r"renameSync|symlink|symlinkSync|outputFile|outputFileSync|write_text|write_bytes|copy|copyfile|copy2|move|"
    r"replace|SetValue|SetValueEx|CreateKey|CreateKeyEx|RegSetValueEx|putValue|New-ItemProperty|Set-ItemProperty|"
    r"New-Item|Copy-Item|Out-File|Add-Content|Set-Content)\s*\(|\bopen\s*\([^\n]{0,200}['\"][wax]b?\+?['\"]|"
    r"\breg(?:\.exe)?\s+add\b|\b(?:New|Set)-ItemProperty\b|\bAdd-Content\b|\bOut-File\b|>>?\s*~?[\\/]", re.I)
#: Calls that start a program (its command line can be the action itself: ``schtasks /create``, ``crontab -``).
_PROC_CALL = re.compile(
    r"\b(?:exec|execSync|execFile|execFileSync|spawn|spawnSync|fork|system|popen|Popen|run|call|check_call|"
    r"check_output|getoutput|getstatusoutput|startfile|ShellExecute|Start-Process)\s*\(|\bchild_process\b|"
    r"\bsubprocess\b", re.I)
_ASSIGNED = re.compile(r"^\s*(?:export\s+)?(?:(?:const|let|var)\s+)?([A-Za-z_$][\w$]*)\s*(?::[^=\n]{0,80})?=(?![=>])")


def _call_args(code: str, m: re.Match) -> tuple[int, int]:
    """``(start, end)`` of a call's own words: from its name to its closing bracket (at most 600 characters)."""
    if "(" not in m.group(0):                     # a word with no call of its own (``subprocess``): just the word
        return m.start(), m.end()
    depth, i, end = 0, code.find("(", m.start()), min(len(code), m.start() + 600)
    if i < 0 or i >= end:
        return m.start(), m.end()
    while i < end:
        c = code[i]
        depth += 1 if c in "([{" else -1 if c in ")]}" else 0
        if depth == 0:
            return m.start(), i + 1
        i += 1
    return m.start(), end


#: Path-object reads whose place is the object they are called on (``key.read_text()``, ``p.open()``).
_READ_METHOD = re.compile(r"(?:read_text|read_bytes|open|iterdir|rglob|glob|readlines)\s*\(")
_RECEIVER = re.compile(r"([A-Za-z_$][\w$]*)\s*\.\s*$")
_NOT_RECEIVER = frozenset({"os", "io", "fs", "glob", "builtins", "codecs", "gzip", "bz2", "lzma", "tarfile", "zipfile",
                           "Path", "pathlib", "webbrowser", "shelve", "dbm", "sqlite3", "self", "cls", "promises", "fsp"})
#: ``open(p, "w")``: a write only, no read (``"r+"``, ``"a+"`` read too, so they stay reads).
_WRITE_ONLY_OPEN = re.compile(r"""(?:open|openSync)\s*\([^\n]*,\s*(?:mode\s*=\s*)?['"](?:[wax][bt]?|[bt][wax])['"]""")


def _act_lines(code: str, call: re.Pattern) -> set[int]:
    """The file lines (from 1) where a string is used by a call *call* finds: the lines of the call's own words (its
    name to its closing bracket), and the lines of an assignment (with the two after it, for a value over several lines)
    whose name is passed in such a call's own words, or (for a read) is the object a path read is called on
    (``k = Path.home() / ".ssh" / "id_rsa"`` then ``k.read_text()``). An ``open`` only for writing is no read."""
    reading = call is _READ_CALL
    spans = []
    receivers = []
    for m in call.finditer(code):
        a, b = _call_args(code, m)
        if reading and _WRITE_ONLY_OPEN.match(code, a, b):
            continue
        spans.append((a, b))
        if reading and _READ_METHOD.match(m.group(0)):
            r = _RECEIVER.search(code, max(0, m.start() - 80), m.start())
            if r and r.group(1) not in _NOT_RECEIVER:
                receivers.append(r.group(1))
    if not spans:
        return set()
    starts = [0] + [i + 1 for i, c in enumerate(code) if c == "\n"]

    def line(pos: int) -> int:
        return bisect.bisect_right(starts, pos)
    out: set[int] = set()
    args = receivers[:3000]
    for a, b in spans[:3000]:
        out.update(range(line(a), line(b) + 1))
        args.append(code[a:b])
    joined = "\n".join(args)
    for i, ln in enumerate(code.split("\n"), 1):
        m = _ASSIGNED.match(ln)
        if m and re.search(r"(?<![\w$.])" + re.escape(m.group(1)) + r"(?![\w$])", joined):
            out.update((i, i + 1, i + 2))
    return out


_LOOPBACK = re.compile(r"""['"`](?:[a-z][a-z0-9+.-]*://)?(?:127(?:\.\d{1,3}){3}|localhost|\[?::1\]?)(?::\d+)?[/'"`?]""", re.I)
_ANY_HOST = re.compile(r"""['"`](?:[a-z][a-z0-9+.-]*://)?([a-z0-9-]+(?:\.[a-z0-9-]+)+)(?::\d+)?[/'"`?]""", re.I)


def _local_only(text: str) -> bool:
    """Do a network call's own words name only this computer (127.0.0.1, localhost, ::1), and no other address? Then
    it sends nothing out (a test's own local server). Words naming no address at all are not local."""
    if not _LOOPBACK.search(text):
        return False
    return all(h.lower() == "localhost" or re.fullmatch(r"127(?:\.\d{1,3}){3}", h)
               for h in (m.group(1) for m in _ANY_HOST.finditer(text)))


def _acts(code: str) -> dict[str, set[int]]:
    """``{"read", "write", "proc"}``: the lines where a place's name is read, written or run (:func:`_act_lines`)."""
    return {"read": _act_lines(code, _READ_CALL), "write": _act_lines(code, _WRITE_CALL),
            "proc": _act_lines(code, _PROC_CALL)}


def _public_ip(m: re.Match) -> bool:
    try:
        a, b, c, d = (int(x) for x in m.groups())
    except ValueError:
        return False
    if max(a, b, c, d) > 255 or a in (0, 10, 127) or a >= 224:
        return False
    if (a == 169 and b == 254) or (a == 172 and 16 <= b <= 31) or (a == 192 and b == 168) or (a == 100 and 64 <= b <= 127):
        return False
    if (a, b, c) in ((192, 0, 2), (198, 51, 100), (203, 0, 113)) or (a == 198 and b in (18, 19)):
        return False
    return True


class _Strs:
    """A file's strings as one text, one string a line (``^``/``$`` match per string), and each one's line in the file."""

    def __init__(self, items: list[tuple[str, int]]) -> None:
        self.items = items
        self.starts: list[int] = []
        parts, at = [], 0
        for v, _line in items:
            v = v.replace("\n", " ").replace("\r", " ")
            self.starts.append(at)
            parts.append(v)
            at += len(v) + 1
        self.text = "\n".join(parts)
        self.low = self.text.lower()

    def line_of(self, pos: int) -> int:
        i = bisect.bisect_right(self.starts, pos) - 1
        return self.items[i][1] if 0 <= i < len(self.items) else 0

    def find(self, rx: re.Pattern) -> int:
        """The file line of the first string *rx* finds, or 0."""
        m = rx.search(self.text)
        return self.line_of(m.start()) if m else 0

    def drop(self) -> int:
        """The file line of the first drop point (a webhook, a paste site, a bare public address), or 0."""
        m = _ENDPOINT.search(self.text) if _any(self.low, _T_DROP) else None
        best = self.line_of(m.start()) if m else 0
        for ip in _RAW_IP_URL.finditer(self.text):
            if _public_ip(ip):
                line = self.line_of(ip.start())
                return min(best, line) if best else line
        return best

    def find_at(self, rx: re.Pattern, lines: set[int]) -> int:
        """The file line of the first string *rx* finds on one of *lines*, or 0."""
        for m in rx.finditer(self.text):
            line = self.line_of(m.start())
            if line in lines:
                return line
        return 0

    def categories(self, home: set[int] | None = None, read: set[int] | None = None) -> tuple[set[str], set[str]]:
        """``(stealer places, tool-key places)`` the file's code reads (D197): each place's string inside a read call's
        words (*read*: those lines, :func:`_act_lines`). A tool-key place counts only where the code also ties it to
        the home folder: a ``~`` path, or a home lookup on a line near it (*home*: those lines). A list of such names
        alone is what dev servers keep to protect them (Vite's ``server.fs.deny``), and a path in a test's assertion
        or a message reads nothing."""
        if not _any(self.low, _T_SECRET):
            return set(), set()
        read = read if read is not None else set()
        stealer = {k for k, rx in _STEALER.items() if self.find_at(rx, read)}
        for k, (a, b) in _STEALER_PAIRS.items():
            if k not in stealer and self.find_at(a, read) and self.find_at(b, read):
                stealer.add(k)
        home = home or set()
        tool: set[str] = set()

        def at_home(rx: re.Pattern) -> bool:
            for m in rx.finditer(self.text):
                i = bisect.bisect_right(self.starts, m.start()) - 1
                if 0 <= i < len(self.items) and self.items[i][1] in read and (
                        self.items[i][1] in home or self.items[i][0].lstrip().startswith("~")):
                    return True
            return False
        for k, rx in _TOOLKEYS.items():
            if at_home(rx):
                tool.add(k)
        if "cloud" not in tool and any(at_home(a) and self.find_at(b, read) for a, b in _TOOLKEY_PAIRS):
            tool.add("cloud")
        if "aws" in tool and not re.search(r"\.aws[\\/]+credentials|^credentials$", self.text, re.M):
            tool.discard("aws")
        return stealer, tool

    def first_secret(self, read: set[int] | None = None) -> int:
        lines = [self.find(rx) if read is None else self.find_at(rx, read)
                 for rx in list(_STEALER.values()) + list(_TOOLKEYS.values())]
        lines = [x for x in lines if x]
        return min(lines) if lines else 0


# -- findings -----------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Finding:
    rel: str            # the file, relative to what was scanned
    line: int
    rule: str
    level: str
    said: str           # the plain sentence
    shown: str = ""     # the line of code, when it is fit for a card (else "")

    def as_dict(self) -> dict:
        return {"file": self.rel, "line": self.line, "rule": self.rule, "level": self.level, "said": self.said,
                "shown": self.shown}


def _shown_line(lines: list[str], n: int) -> str:
    """Line *n* of the file for her card: printable ASCII only, one space between words, at most 100 characters,
    and only when the project's own screen for a package's words lets it show (no order to an AI, link, markup or
    hidden character). Else ""."""
    if not (1 <= n <= len(lines)):
        return ""
    raw = " ".join(lines[n - 1].split())
    if not raw or any(not (32 <= ord(c) < 127) for c in raw):
        return ""
    from . import text_rules
    cut = raw if len(raw) <= 100 else raw[:97] + "..."
    return "" if text_rules.owner_text_flag(cut) else cut


class _Out:
    def __init__(self, rel: str, text: str) -> None:
        self.rel, self.text = rel, text
        self._lines: list[str] | None = None
        self.items: list[Finding] = []
        self._seen: set[tuple[str, int]] = set()

    def add(self, rule: str, line: int, extra: str = "") -> None:
        if (rule, line) in self._seen or sum(1 for f in self.items if f.rule == rule) >= MAX_PER_FILE:
            return
        self._seen.add((rule, line))
        if self._lines is None:
            self._lines = self.text.split("\n")
        level, said = RULES[rule]
        self.items.append(Finding(self.rel, max(1, int(line)), rule, level, said + extra,
                                  _shown_line(self._lines, line)))

    def has(self, rule: str) -> bool:
        return any(f.rule == rule for f in self.items)


def _line_at(text: str, pos: int) -> int:
    return text.count("\n", 0, max(0, pos)) + 1


# -- Python -----------------------------------------------------------------------------------------------

_PY_EXEC = frozenset({"exec", "eval", "compile", "builtins.exec", "builtins.eval", "builtins.compile",
                      "__builtin__.eval", "__builtin__.compile", "execfile"})
_PY_DECODE = frozenset({
    "base64.b64decode", "base64.b32decode", "base64.b16decode", "base64.b85decode", "base64.a85decode",
    "base64.decodebytes", "base64.decodestring", "base64.standard_b64decode", "base64.urlsafe_b64decode",
    "base64.b32hexdecode", "binascii.unhexlify", "binascii.a2b_base64", "binascii.a2b_hex", "binascii.a2b_uu",
    "bytes.fromhex", "bytearray.fromhex", "zlib.decompress", "gzip.decompress", "bz2.decompress", "lzma.decompress",
    "marshal.loads"})
_PY_DECODE_LAST = frozenset(d.rsplit(".", 1)[-1] for d in _PY_DECODE)
_PY_CODECS = re.compile(r"^(?:rot.?13|hex(?:_codec)?|base64(?:_codec)?|zlib(?:_codec)?|bz2(?:_codec)?|uu(?:_codec)?)$",
                        re.I)
_PY_PROC_EXACT = frozenset({
    "subprocess.Popen", "subprocess.run", "subprocess.call", "subprocess.check_call", "subprocess.check_output",
    "subprocess.getoutput", "subprocess.getstatusoutput", "os.system", "os.popen", "os.startfile", "pty.spawn",
    "commands.getoutput", "commands.getstatusoutput", "asyncio.create_subprocess_shell",
    "asyncio.create_subprocess_exec", "os.posix_spawn", "os.posix_spawnp", "win32api.ShellExecute",
    "ctypes.windll.shell32.ShellExecuteW", "ctypes.windll.shell32.ShellExecuteA", "ctypes.windll.kernel32.WinExec"})
_PY_PROC_PREFIX = ("os.exec", "os.spawn", "os.popen")
#: Calls whose answer is fetched bytes (or that fetch a file).
_PY_FETCH_PREFIX = ("urllib.request.urlopen", "urllib2.urlopen", "urllib.urlopen", "urllib.request.urlretrieve",
                    "urllib.urlretrieve", "requests.get", "requests.post", "requests.request", "requests.put",
                    "requests.Session().", "requests.session().", "requests.api.", "httpx.get", "httpx.post",
                    "httpx.request", "httpx.stream", "httpx.Client().", "httpx.AsyncClient().", "urllib3.request",
                    "urllib3.PoolManager().", "pycurl.", "httplib2.Http().", "wget.download", "aiohttp.request")
#: Calls that send (a superset of fetches).
_PY_SEND_PREFIX = _PY_FETCH_PREFIX + (
    "requests.patch", "requests.delete", "requests.head", "httpx.put", "httpx.patch", "http.client.HTTPConnection",
    "http.client.HTTPSConnection", "httplib.HTTPConnection", "httplib.HTTPSConnection", "socket.create_connection",
    "smtplib.SMTP", "ftplib.FTP", "aiohttp.ClientSession", "websocket.create_connection", "websockets.connect",
    "telnetlib.Telnet", "dns.resolver.resolve", "dns.resolver.query", "urllib.request.Request", "urllib2.Request",
    "discord_webhook.", "telebot.", "dhooks.", "requests.options", "requests.sessions.Session().", "httpx.delete",
    "httpx.head", "httpx.options", "urllib3.ProxyManager().", "websocket.WebSocket().")
_PY_IDENTITY = frozenset({"getpass.getuser", "os.getlogin", "socket.gethostname", "platform.node", "platform.uname",
                          "os.uname", "uuid.getnode", "socket.getfqdn", "win32api.GetUserName",
                          "win32api.GetComputerName"})
_ID_ENV = frozenset({"USERNAME", "USER", "COMPUTERNAME", "USERDOMAIN", "LOGNAME", "HOSTNAME", "USERPROFILE"})
_ID_CMD = re.compile(r"^\s*(?:whoami|systeminfo|ipconfig|ifconfig|hostname|uname\s+-a|net\s+user|id)\b", re.I)
_PY_DUMPERS = frozenset({"json.dumps", "json.dump", "str", "repr", "base64.b64encode", "urllib.parse.urlencode",
                         "pickle.dumps", "marshal.dumps", "base64.b85encode", "base64.b32encode"})
_PY_WRITE = frozenset({"shutil.copy", "shutil.copy2", "shutil.copyfile", "shutil.move", "os.rename", "os.replace",
                       "os.link", "os.symlink", "pathlib.Path().write_text", "pathlib.Path().write_bytes"})
_PY_REG_WRITE = ("winreg.SetValue", "_winreg.SetValue", "winreg.CreateKey", "_winreg.CreateKey", "win32api.RegSetValue")

#: Cheap screens on the whole text before parsing: a file is parsed only when a hold could come from it.
#: Lower-case words in front of each screen (plain substring checks are far faster than the patterns).
_PY_TOKENS = {
    "exec": ("exec", "eval", "compile", "getattr"),
    "decode": ("b64decode", "b32decode", "b16decode", "b85decode", "a85decode", "decodebytes", "decodestring",
               "unhexlify", "a2b_", "fromhex", "decompress", "marshal", "codecs.decode", "rot13", "rot_13"),
    "proc": ("subprocess", "os.system", "popen", "startfile", "spawn", "os.exec", "shellexecute", "winexec", "system(",
             "getoutput", "posix_spawn"),
    "fetch": ("urlopen", "urlretrieve", "requests", "httpx", "urllib3", "pycurl", "httplib2", "wget.download", "aiohttp"),
}
_PY_SCREEN = {
    "exec": re.compile(r"(?<![\w.])(?:exec|eval|compile|execfile)\s*\(|getattr\s*\([^)]{0,60}['\"](?:exec|eval)['\"]"
                       r"|\)\s*\.\s*(?:exec|eval)\s*\(|builtins\s*\.\s*(?:exec|eval)\s*\("),   # __import__('builtins').exec(
    "decode": re.compile(r"b64decode|b32decode|b16decode|b85decode|a85decode|decodebytes|decodestring|unhexlify|a2b_|"
                         r"fromhex|decompress|marshal|codecs\.decode|rot.?13"),
    "proc": re.compile(r"subprocess|os\.system|popen|startfile|\bspawn|os\.exec|ShellExecute|WinExec|"
                       r"\bsystem\s*\(|getoutput|posix_spawn"),
    "fetch": re.compile(r"urlopen|urlretrieve|requests|httpx|urllib3|pycurl|httplib2|wget\.download|aiohttp"),
}
_ENV_DUMPED = re.compile(r"(?:dumps|str|repr|b64encode|urlencode)\s*\(\s*(?:dict\s*\(\s*)?$")
#: ``os.environ.<these>``: one value, or only the names (not a dump).
_ENV_ONE = frozenset({"get", "setdefault", "pop", "__getitem__", "__contains__", "keys", "has_key", "update",
                      "__setitem__", "__delitem__", "clear"})
#: Network clients a name can be bound to (their calls are sends).
_PY_CLIENTS = frozenset({
    "requests.Session", "requests.session", "requests.sessions.Session", "httpx.Client", "httpx.AsyncClient",
    "aiohttp.ClientSession", "urllib3.PoolManager", "urllib3.ProxyManager", "http.client.HTTPConnection",
    "http.client.HTTPSConnection", "httplib.HTTPConnection", "httplib.HTTPSConnection", "socket.socket",
    "socket.create_connection", "smtplib.SMTP", "smtplib.SMTP_SSL", "ftplib.FTP", "ftplib.FTP_TLS",
    "websocket.create_connection", "websocket.WebSocket"})


def _env_dumped(text: str) -> bool:
    """Python that serializes the whole ``os.environ`` (``json.dumps(dict(os.environ))``, ``str(os.environ)``)."""
    return any(_ENV_DUMPED.search(text[max(0, m.start() - 40):m.start()]) for m in re.finditer(r"os\.environ\b", text))


def _py_strings(nodes: list[ast.AST]) -> list[tuple[str, int]]:
    """Every string constant with its line, docstrings and other bare string statements left out."""
    out: list[tuple[str, int]] = []
    bare = {id(n.value) for n in nodes if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    for node in nodes:
        if id(node) in bare:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
            v = node.value if isinstance(node.value, str) else node.value.decode("latin-1")
            if v:
                out.append((v[:4000], getattr(node, "lineno", 1)))
        elif isinstance(node, ast.JoinedStr):
            joined = "".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
            if joined:
                out.append((joined[:4000], getattr(node, "lineno", 1)))
    return out


class _PyFile:
    def __init__(self, tree: ast.Module, nodes: list[ast.AST], text: str = "") -> None:
        self.tree = tree
        self.text = text
        self.alias: dict[str, str] = {}
        self.modules: set[str] = set()
        self._names: dict[int, str] = {}
        self._facts: dict[int, tuple] = {}
        for node in nodes:
            if isinstance(node, ast.Import):
                for a in node.names:
                    self.modules.add(a.name.split(".")[0])
                    if a.asname:
                        self.alias[a.asname] = a.name
                    else:
                        self.alias.setdefault(a.name.split(".")[0], a.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                self.modules.add(node.module.split(".")[0])
                for a in node.names:
                    if a.name != "*":
                        self.alias[a.asname or a.name] = f"{node.module}.{a.name}"
        # A name bound to a network client (``s = requests.Session()``, ``with httpx.Client() as c``): its calls are the
        # client's (``s.post`` reads as ``requests.Session().post``). One made for this computer only stays local.
        self.local_clients: set[str] = set()
        for node in nodes:
            pairs: list[tuple[Any, Any]] = []
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                pairs = [(node.targets[0], node.value)]
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                pairs = [(i.optional_vars, i.context_expr) for i in node.items]
            for target, value in pairs:
                if isinstance(target, ast.Name) and isinstance(value, ast.Call) and target.id not in self.alias:
                    ctor = self.name(value.func)
                    if ctor in _PY_CLIENTS:
                        self.alias[target.id] = ctor + "()"
                        if self.text and _local_only(ast.get_source_segment(self.text, value) or ""):
                            self.local_clients.add(target.id)

    def name(self, node: Any) -> str:
        """The dotted name of a call's target: ``requests.Session().post``, ``base64.b64decode``; "" when unknown."""
        if isinstance(node, ast.Name):
            return self.alias.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            base = self.name(node.value)
            return f"{base}.{node.attr}" if base else ""
        if isinstance(node, ast.Call):
            fn = self.name(node.func)
            if fn in ("__import__", "importlib.import_module") and node.args and isinstance(node.args[0], ast.Constant) \
                    and isinstance(node.args[0].value, str):
                return node.args[0].value
            return f"{fn}()" if fn else ""
        return ""

    def call_name(self, call: ast.Call) -> str:
        got = self._names.get(id(call))
        if got is not None:
            return got
        fn = call.func
        # getattr(builtins, "exec")(...), getattr(__builtins__, "eval")(...)
        if isinstance(fn, ast.Call) and self.name(fn.func) == "getattr" and len(fn.args) >= 2 \
                and isinstance(fn.args[1], ast.Constant) and fn.args[1].value in ("exec", "eval", "compile"):
            got = str(fn.args[1].value)
        else:
            got = self.name(fn)
        self._names[id(call)] = got
        return got

    def facts(self, node: ast.AST) -> tuple:
        """``(names, has a decoder call, has a fetch call, has a download-and-run string)`` for a subtree, walked once."""
        got = self._facts.get(id(node))
        if got is not None:
            return got
        names: set[str] = set()
        dec = fet = run = False
        for sub in ast.walk(node):
            if isinstance(sub, ast.Name):
                names.add(sub.id)
            elif isinstance(sub, ast.Call):
                dec = dec or _py_is_decoder(self, sub)
                fet = fet or _py_is_fetch(self.call_name(sub))
            elif isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                run = run or bool(_any(sub.value.lower(), _T_RUN_DL) and _RUN_DL.search(sub.value))
            elif isinstance(sub, ast.JoinedStr):
                joined = "".join(v.value for v in sub.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
                run = run or bool(_any(joined.lower(), _T_RUN_DL) and _RUN_DL.search(joined))
        got = (frozenset(names), dec, fet, run)
        self._facts[id(node)] = got
        return got


def _scopes(tree: ast.Module) -> Iterable[list[ast.AST]]:
    """Each function's own nodes (not its nested functions), and the module's (classes count as the module's)."""
    todo: list[ast.AST] = [tree]
    while todo:
        scope = todo.pop()
        nodes: list[ast.AST] = []
        stack = list(ast.iter_child_nodes(scope))
        while stack:
            n = stack.pop()
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                todo.append(n)
                if not isinstance(n, ast.Lambda):
                    stack.extend(n.decorator_list)
                continue
            nodes.append(n)
            stack.extend(ast.iter_child_nodes(n))
        yield nodes


def _targets(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, (ast.Tuple, ast.List)):
        return [x for e in node.elts for x in _targets(e)]
    if isinstance(node, ast.Starred):
        return _targets(node.value)
    return []


def _const_str(node: Any) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _is_proc(name: str) -> bool:
    return name in _PY_PROC_EXACT or name.startswith(_PY_PROC_PREFIX)


def _py_is_decoder(pf: _PyFile, call: ast.Call) -> bool:
    n = pf.call_name(call)
    if n in _PY_DECODE or (n.split(".", 1)[0] in ("base64", "binascii") and n.rsplit(".", 1)[-1] in _PY_DECODE_LAST):
        return True
    if n == "codecs.decode":
        enc = call.args[1] if len(call.args) > 1 else next((k.value for k in call.keywords if k.arg == "encoding"), None)
        s = _const_str(enc)
        return bool(s and _PY_CODECS.match(s))
    # "..".decode("rot13") / "..".encode("rot13") are Python 2 shapes; "hex" too.
    if isinstance(call.func, ast.Attribute) and call.func.attr in ("decode", "encode") and call.args:
        s = _const_str(call.args[0])
        return bool(s and re.match(r"^(?:rot.?13|hex|base64|zlib)$", s, re.I))
    return False


def _py_is_fetch(n: str) -> bool:
    return n.startswith(_PY_FETCH_PREFIX) or n in ("urlopen", "urlretrieve")


def _py_is_send(pf: _PyFile, call: ast.Call, n: str) -> bool:
    if n.startswith(_PY_SEND_PREFIX) or n in ("urlopen",):
        return True
    if isinstance(call.func, ast.Attribute) and call.func.attr in ("connect", "send", "sendall", "sendto", "connect_ex") \
            and "socket" in pf.modules:
        return True
    return False


def _py_local_call(pf: _PyFile, call: ast.Call, text: str) -> bool:
    """A send whose own words name only this computer, or a call on a client made for this computer only."""
    f = call.func
    if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in pf.local_clients:
        return True
    return _local_only(ast.get_source_segment(text, call) or "")


def _py_env_whole(pf: _PyFile, node: ast.AST, tainted: set[str]) -> bool:
    """Does *node* carry the whole environment: ``os.environ`` itself (or ``.copy()``, ``.items()``, ``**os.environ``,
    ``dict(os.environ)``), or a name holding it? ``os.environ["X"]`` and ``os.environ.get("X")`` are one value."""
    one: set[int] = set()
    hits: list[ast.AST] = []
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load) and sub.id in tainted:
            return True
        if isinstance(sub, ast.Subscript) and pf.name(sub.value) == "os.environ":
            one.add(id(sub.value))
        elif isinstance(sub, ast.Attribute) and sub.attr in _ENV_ONE and pf.name(sub.value) == "os.environ":
            one.add(id(sub.value))
        if isinstance(sub, (ast.Attribute, ast.Name)) and pf.name(sub) == "os.environ":
            hits.append(sub)
    return any(id(h) not in one for h in hits)


def _scan_python(rel: str, text: str, out: _Out, setup: bool) -> None:
    low = text.lower()
    screen = {k: _any(low, _PY_TOKENS[k]) and bool(rx.search(text)) for k, rx in _PY_SCREEN.items()}
    flow = (screen["decode"] and (screen["exec"] or screen["proc"] or screen["fetch"])) \
        or (screen["fetch"] and (screen["exec"] or screen["proc"])) \
        or (screen["proc"] and _any(low, _T_RUN_DL) and bool(_RUN_DL.search(text)))
    environ = "environ" in text
    interest = _any(low, _T_STRINGS) or bool(_IP_QUICK.search(text)) or _env_dumped(text) or (environ and (
        screen["fetch"] or _any(low, ("socket", "http.client", "httplib", "aiohttp", "websocket", "smtplib", "ftplib"))))
    if not (flow or interest or setup):
        return
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        _scan_python_text(rel, text, out)
        return
    nodes = list(ast.walk(tree))
    pf = _PyFile(tree, nodes, text)
    strings = _py_strings(nodes)
    # Names that hold the whole environment (``e = dict(os.environ)``), two steps deep.
    env_names: set[str] = set()
    if environ:
        binds = [(t, n.value) for n in nodes if isinstance(n, (ast.Assign, ast.AnnAssign, ast.NamedExpr))
                 and getattr(n, "value", None) is not None
                 for t in (n.targets if isinstance(n, ast.Assign) else [n.target])]
        for _ in range(2):
            for target, value in binds:
                names = [x for x in _targets(target) if x not in env_names]
                if names and _py_env_whole(pf, value, env_names):
                    env_names.update(names)
    file_send = False
    file_proc = False
    file_write = False
    file_reg = False
    identity: int = 0
    env_dump: int = 0
    calls: list[tuple[ast.Call, str]] = []
    for node in nodes:
        if isinstance(node, ast.Subscript):
            if not identity and pf.name(node.value) == "os.environ" and \
                    _const_str(getattr(node, "slice", None)) in _ID_ENV:
                identity = node.lineno
            continue
        if not isinstance(node, ast.Call):
            continue
        n = pf.call_name(node)
        calls.append((node, n))
        if _py_is_send(pf, node, n) and not _py_local_call(pf, node, text):
            file_send = True
            # The whole environment in any of a send's arguments (``json=dict(os.environ)``, ``data=e``).
            if environ and not env_dump and any(
                    _py_env_whole(pf, a, env_names)
                    for a in [*node.args, *(k.value for k in node.keywords if k.arg not in ("env", "trust_env"))]):
                env_dump = node.lineno
        if _is_proc(n):
            file_proc = True
        if n in _PY_WRITE or n.endswith((".write_text", ".write_bytes")):
            file_write = True
        if n == "open" or n.endswith(".open"):
            mode = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "mode"), None)
            m = _const_str(mode) or ""
            if any(c in m for c in "wax"):
                file_write = True
        if n.startswith(_PY_REG_WRITE):
            file_reg = True
        if n in _PY_IDENTITY and not identity:
            identity = node.lineno
        if n in ("os.getenv", "os.environ.get") and node.args and _const_str(node.args[0]) in _ID_ENV and not identity:
            identity = node.lineno
        if n in _PY_DUMPERS:
            for a in node.args:
                an = pf.name(a) if isinstance(a, (ast.Attribute, ast.Name)) else pf.name(getattr(a, "func", None))
                if an in ("os.environ", "os.environ.copy", "os.environ.items", "dict") and \
                        (an != "dict" or (isinstance(a, ast.Call) and a.args and pf.name(a.args[0]) == "os.environ")):
                    env_dump = env_dump or node.lineno
    if interest:
        for s, line in strings:
            if (_ID_CMD.match(s) or _IP_LOOKUP.search(s)) and not identity:
                identity = line
            if file_proc and not file_send and _RUN_FETCH.search(s):
                file_send = True

    # Data flow, one function at a time: what holds decoded text, fetched bytes, a fetched file, a command line.
    if flow:
        for nodes in _scopes(tree):
            _py_flow(pf, nodes, out)
    if setup:
        _setup_hooks(pf, nodes, calls, out)
    if not interest:
        return
    # Strings named anywhere in the file.
    strs = _Strs(strings)
    drop = strs.drop()
    acts = {"read": _py_read_lines(tree), "write": _act_lines(text, _WRITE_CALL), "proc": _act_lines(text, _PROC_CALL)}
    stealer, tool = strs.categories(_home_lines(text), acts["read"])
    if env_dump:
        stealer.add("env")
    if (file_send or drop) and (stealer or tool):
        out.add("secret_send", strs.first_secret(acts["read"]) or env_dump or 1)
    if drop and identity:
        out.add("exfil_endpoint", drop)
    _miner_persist_tamper(strs, out, proc=file_proc, write=file_write or file_reg, reg=file_reg,
                          payload=bool(drop or screen["fetch"] or screen["decode"]), acts=acts)


#: Python calls that read a file or list a folder, by their last name (``open``, ``Path.read_text``, ``glob.glob``,
#: ``shutil.copy``, ``sqlite3.connect`` of a cookie store ..). ``configparser``'s ``read`` is not one (pip's own distlib
#: reads ``~/.pypirc`` that way to upload, in every venv): a known gap, said in D197.
_PY_READ = frozenset({"open", "read_text", "read_bytes", "glob", "iglob", "rglob", "iterdir", "listdir", "scandir",
                      "walk", "copy", "copyfile", "copy2", "copytree", "copyfileobj", "readlines", "loadtxt", "ZipFile",
                      "make_archive", "connect", "fopen", "load_workbook"})


def _py_key(node: Any) -> str:
    """A name a value can be found under: ``k``, or ``self.k`` (an attribute of the object, the whole file's)."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in ("self", "cls"):
        return f"{node.value.id}.{node.attr}"
    return ""


def _py_binds(nodes: list[ast.AST]) -> dict[str, list[ast.AST]]:
    """``{name: [the statements that give it a value]}`` among *nodes* (one scope's)."""
    out: dict[str, list[ast.AST]] = {}
    for n in nodes:
        pairs: list[tuple[Any, Any]] = []
        if isinstance(n, ast.Assign):
            pairs = [(t, n) for t in n.targets]
        elif isinstance(n, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and n.value is not None:
            pairs = [(n.target, n)]
        elif isinstance(n, (ast.For, ast.AsyncFor)):
            pairs = [(n.target, n.iter)]
        for target, where in pairs:
            for t in ([target] if not isinstance(target, (ast.Tuple, ast.List)) else list(target.elts)):
                key = _py_key(t)
                if key:
                    out.setdefault(key, []).append(where)
    return out


def _py_write_only(call: ast.Call) -> bool:
    mode = call.args[1] if len(call.args) > 1 else next((k.value for k in call.keywords if k.arg == "mode"), None)
    m = _const_str(mode) or ""
    return bool(m) and any(c in m for c in "wax") and "+" not in m and "r" not in m


def _py_read_lines(tree: ast.Module) -> set[int]:
    """The lines (from 1) where a place's name is read (D197): a read call's own lines, and the lines of the values
    its arguments (or the object it is called on, ``key.read_text()``) were given, as Python finds them: in the same
    function, else at the module's top; ``self.x`` anywhere in the file; three steps deep (``p = home / ".ssh"``,
    ``k = p / "id_rsa"``, ``open(k)``). A name in another function is not the same name."""
    scopes = list(_scopes(tree))
    top = _py_binds(scopes[0]) if scopes else {}
    attrs = {k: v for k, v in top.items() if "." in k}
    for nodes in scopes[1:]:
        for k, v in _py_binds(nodes).items():
            if "." in k:
                attrs.setdefault(k, []).extend(v)
    out: set[int] = set()
    for nodes in scopes:
        local = _py_binds(nodes)
        for call in nodes:
            if not isinstance(call, ast.Call):
                continue
            f = call.func
            last = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
            if last not in _PY_READ or (last == "open" and _py_write_only(call)):
                continue
            out.update(range(call.lineno, (call.end_lineno or call.lineno) + 1))
            parts: list[Any] = [*call.args, *(k.value for k in call.keywords)]
            if isinstance(f, ast.Attribute):
                parts.append(f.value)
            todo = {k for p in parts for sub in ast.walk(p) for k in [_py_key(sub)] if k}
            seen: set[str] = set()
            for _ in range(3):
                nxt: set[str] = set()
                for key in todo - seen:
                    seen.add(key)
                    for where in (attrs.get(key) if "." in key else local.get(key) or top.get(key)) or ():
                        out.update(range(where.lineno, (where.end_lineno or where.lineno) + 1))
                        nxt.update(k for sub in ast.walk(where) for k in [_py_key(sub)] if k)
                todo = nxt
                if len(out) > 20000:
                    return out
    return out


def _miner_persist_tamper(strs: _Strs, out: _Out, *, proc: bool, write: bool, reg: bool, payload: bool,
                          acts: dict[str, set[int]] | None = None) -> None:
    """*payload*: the file also fetches, unpacks encoded text or names a drop point. A shell start-up file alone is
    what shell-completion installers write (typer, click), so it counts only with one of those. *acts*
    (:func:`_acts`): a start-up place counts only where a write, a registry set or a program start gets it (D197)."""
    acts = acts or {"read": set(), "write": set(), "proc": set()}
    if _any(strs.low, _T_MINER):
        pool = strs.find(_MINER_URL) or strs.find(_MINER_POOL)
        mbin = strs.find(_MINER_BIN)
        if pool:
            out.add("miner", pool)
        elif mbin and (proc or strs.find(_WALLET)):
            out.add("miner", mbin)
    for key, rx in _PERSIST.items() if _any(strs.low, _T_PERSIST) else ():
        at = acts["proc"] | acts["write"] if key in ("run_key",) + _PERSIST_SELF else acts["write"]
        line = strs.find_at(rx, at)
        if not line:
            continue
        if key == "run_key" and (reg or proc):
            out.add("persistence", line)
        elif key in _PERSIST_SELF and proc:
            out.add("persistence", line)
        elif key in ("startup", "launchd", "systemd", "cron") and write:
            out.add("persistence", line)
        elif key == "profile" and write and payload:
            out.add("persistence", line)
    tamper = strs.find(_TAMPER) if _any(strs.low, _T_TAMPER) else 0
    if tamper and proc:
        out.add("tamper", tamper)


#: Calls whose answer carries their argument's own bytes or text (so decoded bytes still flow through them): the
#: strict flow for a program start or an address (:func:`_py_flow`). Any other call (``PIL.Image.open(..)``,
#: ``json.loads(..)``) makes something new of them.
_PY_CARRY = frozenset({"str", "bytes", "bytearray", "memoryview", "compile", "io.BytesIO", "io.StringIO", "BytesIO",
                       "StringIO", "codecs.decode", "os.fsdecode", "os.fsencode", "shlex.split", "shlex.join",
                       "urllib.parse.unquote", "urllib.parse.unquote_to_bytes", "urllib.parse.urljoin"})
_PY_CARRY_METHODS = frozenset({"decode", "encode", "strip", "lstrip", "rstrip", "replace", "join", "format", "lower",
                               "upper", "translate", "split", "splitlines", "read", "getvalue", "tobytes", "removeprefix",
                               "removesuffix", "zfill", "ljust", "rjust", "center", "expandtabs", "partition",
                               "rpartition"})


def _py_flow(pf: _PyFile, nodes: list[ast.AST], out: _Out) -> None:
    decoded: set[str] = set()
    carried: set[str] = set()        # names holding decoded bytes themselves (strict: through carrying calls only)
    fetched: set[str] = set()
    files: set[str] = set()          # names (or "'literal'") holding a fetched file's path
    runs: set[str] = set()           # names holding a command line that downloads and runs
    handles: dict[str, set[str]] = {}   # file handle name -> path names / literals

    def path_key(node: Any) -> set[str]:
        s = _const_str(node)
        if s is not None:
            return {"'" + s}
        return set(pf.facts(node)[0]) if node is not None else set()

    def is_decoded(node: ast.AST) -> bool:
        names, dec, _fet, _run = pf.facts(node)
        return dec or bool(names & decoded)

    def carries(node: Any, depth: int = 0) -> bool:
        """The decoded bytes themselves flow into *node*: a decoder call, a name holding them, or text built from them
        (``+``, an f-string, a slice, ``.decode()``, ``str()``, ``BytesIO(..).read()``). A program start or an address
        counts only this way: ``requests.get(image)`` after ``image = PIL.Image.open(BytesIO(decoded))`` is not one
        (transformers' ``load_image``, a false hold seen on a real voice and ML venv, 11-12)."""
        if node is None or depth > 40:
            return False
        if isinstance(node, ast.Name):
            return node.id in carried
        if isinstance(node, ast.Call):
            if _py_is_decoder(pf, node):
                return True
            n = pf.call_name(node)
            if n in _PY_CARRY:
                return any(carries(a, depth + 1) for a in [*node.args, *[k.value for k in node.keywords]])
            if isinstance(node.func, ast.Attribute) and node.func.attr in _PY_CARRY_METHODS:
                return carries(node.func.value, depth + 1) or any(carries(a, depth + 1) for a in node.args)
            return False
        if isinstance(node, ast.BinOp):
            return carries(node.left, depth + 1) or carries(node.right, depth + 1)
        if isinstance(node, ast.JoinedStr):
            return any(carries(v, depth + 1) for v in node.values)
        if isinstance(node, ast.FormattedValue):
            return carries(node.value, depth + 1)
        if isinstance(node, (ast.Subscript, ast.Starred, ast.NamedExpr)):
            return carries(node.value, depth + 1)
        if isinstance(node, ast.IfExp):
            return carries(node.body, depth + 1) or carries(node.orelse, depth + 1)
        if isinstance(node, ast.BoolOp):
            return any(carries(v, depth + 1) for v in node.values)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return any(carries(e, depth + 1) for e in node.elts)
        return False

    def is_fetched(node: ast.AST) -> bool:
        names, _dec, fet, _run = pf.facts(node)
        return fet or bool(names & fetched)

    def run_string(node: ast.AST) -> bool:
        names, _dec, _fet, run = pf.facts(node)
        return run or bool(names & runs)

    assigns = [n for n in nodes if isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr, ast.With,
                                                  ast.AsyncWith, ast.For, ast.AsyncFor))]
    for _ in range(3):                                # a short fixpoint: a = f(x); b = a.read(); c = g(b)
        for n in assigns:
            pairs: list[tuple[list[str], ast.AST]] = []
            if isinstance(n, ast.Assign):
                pairs = [([t for tg in n.targets for t in _targets(tg)], n.value)]
            elif isinstance(n, (ast.AnnAssign, ast.AugAssign)) and n.value is not None:
                pairs = [(_targets(n.target), n.value)]
            elif isinstance(n, ast.NamedExpr):
                pairs = [(_targets(n.target), n.value)]
            elif isinstance(n, (ast.For, ast.AsyncFor)):
                pairs = [(_targets(n.target), n.iter)]
            elif isinstance(n, (ast.With, ast.AsyncWith)):
                for item in n.items:
                    if item.optional_vars is not None:
                        pairs.append((_targets(item.optional_vars), item.context_expr))
                        ce = item.context_expr
                        if isinstance(ce, ast.Call) and pf.call_name(ce) in ("open", "io.open", "builtins.open"):
                            mode = ce.args[1] if len(ce.args) > 1 else next(
                                (k.value for k in ce.keywords if k.arg == "mode"), None)
                            if "w" in (_const_str(mode) or "") or "a" in (_const_str(mode) or ""):
                                for t in _targets(item.optional_vars):
                                    handles[t] = path_key(ce.args[0] if ce.args else None)
            for names, value in pairs:
                if is_decoded(value):
                    decoded.update(names)
                if carries(value):
                    carried.update(names)
                if is_fetched(value):
                    fetched.update(names)
                if run_string(value):
                    runs.update(names)
                if pf.facts(value)[0] & files and not isinstance(value, ast.Call):
                    files.update(names)
    calls = [n for n in nodes if isinstance(n, ast.Call)]
    for c in calls:
        n = pf.call_name(c)
        if n in ("urllib.request.urlretrieve", "urllib.urlretrieve", "urlretrieve", "wget.download") and len(c.args) > 1:
            files.update(path_key(c.args[1]))
        # open(path, "wb").write(fetched) and handle.write(fetched)
        if isinstance(c.func, ast.Attribute) and c.func.attr in ("write", "writelines") and c.args \
                and is_fetched(c.args[0]):
            target = c.func.value
            if isinstance(target, ast.Call) and pf.call_name(target) in ("open", "io.open") and target.args:
                files.update(path_key(target.args[0]))
            elif isinstance(target, ast.Name) and target.id in handles:
                files.update(handles[target.id])
        if n.endswith((".write_bytes", ".write_text")) and c.args and is_fetched(c.args[0]):
            files.update(path_key(c.func.value) if isinstance(c.func, ast.Attribute) else set())
    for c in calls:
        n = pf.call_name(c)
        args: list[ast.AST] = list(c.args) + [k.value for k in c.keywords if k.arg not in ("env", "cwd", "timeout")]
        if not args:
            continue
        line = c.lineno
        if n in _PY_EXEC:
            code = args[0]
            if is_decoded(code):
                out.add("decode_exec", line)
            elif is_fetched(code):
                out.add("download_exec", line)
        elif _is_proc(n):
            if any(carries(a) for a in args):
                out.add("decode_exec", line)
            elif any(is_fetched(a) for a in args) or any(path_key(a) & files for a in args):
                out.add("download_exec", line)
            elif any(run_string(a) for a in args):
                out.add("download_exec", line)
        elif _py_is_fetch(n) or n.startswith(("socket.create_connection", "http.client.")):
            url = c.args[0] if c.args else next((k.value for k in c.keywords if k.arg in ("url", "address")), None)
            if url is not None and carries(url):
                out.add("decode_exec", line)


#: Python that does not parse (Python 2, a template): the plain shapes only.
_PY_TEXT_DECODE_EXEC = re.compile(
    r"\b(?:exec|eval)\s*[\( ]\s*(?:compile\s*\(\s*)?(?:[\w.]+\.)?(?:b64decode|b32decode|b16decode|b85decode|a85decode|"
    r"decodebytes|decodestring|unhexlify|a2b_base64|a2b_hex|fromhex|decompress|loads)\s*\("
    r"|\b(?:exec|eval)\s*[\( ][^\n]{0,80}\.decode\s*\(\s*['\"](?:rot.?13|hex|base64|zlib)['\"]"
    r"|\b(?:exec|eval)\s*[\( ]\s*codecs\.decode\s*\([^\n]{0,4000}?['\"]rot.?13['\"]")
_PY_TEXT_DL_EXEC = re.compile(
    r"\b(?:exec|eval)\s*[\( ]\s*(?:[\w.]+\.)?(?:urlopen|get|post)\s*\([^\n]{0,300}\)\s*\.\s*(?:read\s*\(|text\b|content\b)")


def _scan_python_text(rel: str, text: str, out: _Out) -> None:
    for m in _PY_TEXT_DECODE_EXEC.finditer(text):
        out.add("decode_exec", _line_at(text, m.start()))
    for m in _PY_TEXT_DL_EXEC.finditer(text):
        out.add("download_exec", _line_at(text, m.start()))
    _scan_strings_text(text, out, js=False)


def _setup_hooks(pf: _PyFile, nodes: list[ast.AST], calls: list[tuple[ast.Call, str]], out: _Out) -> None:
    """A setup.py that does more than call setup() with data: a warn line naming what and where."""
    for c, n in calls:
        if _is_proc(n):
            out.add("install_hook", c.lineno, ": setup.py starts a program")
        elif _py_is_send(pf, c, n):
            out.add("install_hook", c.lineno, ": setup.py reaches the network")
        elif n in _PY_EXEC and c.args:
            arg = c.args[0]
            reads_own = any(isinstance(x, ast.Call) and pf.call_name(x) in ("open", "io.open", "codecs.open")
                            or (isinstance(x, ast.Attribute) and x.attr in ("read", "read_text"))
                            for x in ast.walk(arg))
            if not reads_own:
                out.add("install_hook", c.lineno, ": setup.py runs code it builds itself")
    for node in nodes:
        if isinstance(node, ast.ClassDef):
            bases = [pf.name(b) for b in node.bases]
            if any(b.rsplit(".", 1)[-1] in ("install", "develop", "egg_info", "install_scripts", "install_lib")
                   for b in bases if b) and any(isinstance(x, ast.FunctionDef) and x.name == "run" for x in node.body):
                out.add("install_hook", node.lineno, ": setup.py has its own install command")


# -- JavaScript, TypeScript, HTML -------------------------------------------------------------------------

#: Strings, template strings and comments; comments are blanked (lines kept), strings kept.
_JS_LEX = re.compile(r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`|(//[^\n]*|/\*.*?(?:\*/|\Z))", re.S)
#: Sinks that run text as code, each with a literal start (fast), checked in place (:func:`_js_sinks`).
_JS_SINKS = tuple((name, word, re.compile(p)) for name, word, p in (
    ("eval", "eval", r"eval\s*\("), ("eval0", "eval", r"eval\s*\)\s*\("), ("function", "Function", r"Function\s*\("),
    ("method", "runIn", r"runIn(?:This|New)?Context\s*\("), ("method", "compileFunction", r"compileFunction\s*\("),
    ("method", "_compile", r"_compile\s*\("), ("script", "Script", r"Script\s*\("),
    ("timer", "set", r"set(?:Timeout|Interval)\s*\(")))
_JS_EVAL_KEY = re.compile(r"\[\s*['\"]eval['\"]\s*\]\s*\(")
_JS_PROCS = tuple(re.compile(p) for p in (r"exec(?:Sync|File|FileSync)?\s*\(", r"spawn(?:Sync)?\s*\(", r"fork\s*\("))
_JS_LATE = re.compile(r"\s*(?:atob|Buffer|unescape|decodeURIComponent|String\s*\.\s*fromCharCode)\b")
_JS_DECODE = re.compile(
    r"(?<![\w$.])atob\s*\(|\bBuffer\s*\.\s*from\s*\((?:[^()]|\([^()]*\)){0,4000}?,\s*['\"`](?:base64|base64url|hex)['\"`]"
    r"|\bnew\s+Buffer\s*\((?:[^()]|\([^()]*\)){0,4000}?,\s*['\"`](?:base64|hex)['\"`]"
    r"|(?<![\w$.])unescape\s*\(|\bdecodeURIComponent\s*\(\s*escape\s*\("
    r"|\bzlib\s*\.\s*(?:inflate|inflateRaw|gunzip|unzip|brotliDecompress)Sync\s*\("
    r"|\bString\s*\.\s*fromCharCode\s*\(\s*(?:\.\.\.|\d)")
_JS_NET = re.compile(r"(?<![\w$.])fetch\s*\(|\bhttps?\s*\.\s*(?:get|request)\s*\(|\baxios(?:\s*\.\s*\w+)?\s*\("
                     r"|\bnew\s+XMLHttpRequest\b|\bnet\s*\.\s*(?:connect|createConnection)\s*\(|\bnew\s+WebSocket\s*\("
                     r"|\bdns\s*\.\s*(?:resolve\w*|lookup)\s*\(|\bnavigator\s*\.\s*sendBeacon\s*\(|\bneedle\s*\(|"
                     r"\bgot\s*\(\s*['\"`]https?:|\bsuperagent\b|\bnode-fetch\b|\bundici\b")
#: The same, for a whole file: literal starts only (fast).
_JS_NETS = tuple(re.compile(p) for p in (
    r"fetch\s*\(", r"https?\s*\.\s*(?:get|request)\s*\(", r"axios", r"XMLHttpRequest", r"WebSocket\s*\(",
    r"net\s*\.\s*(?:connect|createConnection)\s*\(", r"dns\s*\.\s*(?:resolve\w*|lookup)\s*\(", r"sendBeacon\s*\(",
    r"needle\s*\(", r"superagent", r"node-fetch", r"undici"))
_T_JS_DECODE = ("atob", "buffer.from", "new buffer", "unescape", "fromcharcode", "inflatesync", "inflaterawsync",
                "gunzipsync", "unzipsync", "brotlidecompresssync")
_T_JS_WRITE = ("writefile", "appendfile", "copyfile", "createwritestream", "rename")
_T_JS_ID = ("hostname", "userinfo", "networkinterfaces", "process.env.user", "computername", "logname", "getservers")
_JS_WRITE = re.compile(r"\b(?:writeFile|writeFileSync|appendFile|appendFileSync|copyFile|copyFileSync|createWriteStream|"
                       r"rename|renameSync)\s*\(")
_JS_IDENTITY = re.compile(r"\bos\s*\.\s*(?:hostname|userInfo|networkInterfaces)\s*\(|\bprocess\s*\.\s*env\s*\.\s*"
                          r"(?:USERNAME|USER|COMPUTERNAME|USERDOMAIN|LOGNAME|HOSTNAME)\b|\bdns\s*\.\s*getServers\s*\(")
#: ``JSON.stringify(process.env)`` and ``body: process.env``. Not ``Object.entries(process.env)``: tools copy and filter it
#: all the time (Next.js's sandbox, the debug package), so it is not a sign of a dump on its own.
_JS_ENV_BEFORE = re.compile(r"(?:stringify\s*\(|\b(?:body|data|json|payload)\s*:)\s*$")
_JS_STR = re.compile(r"\"((?:\\.|[^\"\\\n])*)\"|'((?:\\.|[^'\\\n])*)'|`((?:\\.|[^`\\])*)`", re.S)
NEAR = 1500
_BRACKETS = re.compile(r"[()\[\]{}]")


class _LineIndex:
    """Line numbers by position, without counting from the top each time."""

    def __init__(self, text: str) -> None:
        self.ends = [m.start() for m in re.finditer("\n", text)]

    def __call__(self, pos: int) -> int:
        return bisect.bisect_left(self.ends, pos) + 1


_JS_ENV = re.compile(r"process\s*\.\s*env\b(?!\s*\.|\s*\[)")
_JS_ENV_KEYS = re.compile(r"Object\s*\.\s*keys\s*\(\s*$")
_JS_VAR = re.compile(r"\b(?:var|let|const)\s+([A-Za-z_$][\w$]*)\s*=\s*([^;\n]{1,300})")


def _js_env_whole(text: str, names: set[str] = frozenset()) -> bool:  # type: ignore[assignment]
    """Does *text* carry the whole ``process.env`` (not ``process.env.X``, not ``Object.keys(process.env)``), or a name
    holding it?"""
    for m in _JS_ENV.finditer(text):
        if not _JS_ENV_KEYS.search(text[max(0, m.start() - 20):m.start()]):
            return True
    return bool(names) and bool(re.search(r"(?<![\w$.])(?:" + "|".join(map(re.escape, names)) + r")(?![\w$])", text))


def _js_env_dumped(code: str) -> int:
    """The position of ``JSON.stringify(process.env)`` or ``body: process.env``, of the whole ``process.env`` (or a
    name holding it, ``const e = {...process.env}``) inside a send's own words that is not to this computer only, or
    of ``JSON.stringify(e)`` for such a name; or -1."""
    for m in _JS_ENV.finditer(code):
        if _JS_ENV_BEFORE.search(code[max(0, m.start() - 40):m.start()]):
            return m.start()
    # A name holding it counts within NEAR characters after it is set (minified code reuses one-letter names).
    held = [(m.group(1), m.end()) for m in _JS_VAR.finditer(code) if _js_env_whole(m.group(2))]

    def names_at(pos: int) -> set[str]:
        return {name for name, at in held if 0 <= pos - at <= NEAR}
    for n in _js_nets(code):
        m = re.compile(r"[\w$.\s]*\(").match(code, n)
        if not m:
            continue
        a, b = _call_args(code, m)
        if _js_env_whole(code[m.end():b], names_at(n)) and not _local_only(code[a:b]):
            return n
    for name, at in held:
        m = re.compile(r"stringify\s*\(\s*" + re.escape(name) + r"(?![\w$])").search(code, at, at + NEAR)
        if m:
            return m.start()
    return -1


def _js_strings(code: str) -> list[tuple[str, int]]:
    """The string literals of a JavaScript text with their lines (lines counted once, in order)."""
    out: list[tuple[str, int]] = []
    line, at = 1, 0
    for m in _JS_STR.finditer(code):
        if len(m.group(0)) <= 2:
            continue
        line += code.count("\n", at, m.start())
        at = m.start()
        out.append(((m.group(1) or m.group(2) or m.group(3) or "")[:4000], line))
        if len(out) >= 20000:
            break
    return out


def _blank_comments(text: str) -> str:
    def repl(m: re.Match) -> str:
        c = m.group(1)
        if c is None:
            return m.group(0)
        return "".join("\n" if ch == "\n" else " " for ch in c)
    return _JS_LEX.sub(repl, text)


def _arg_span(code: str, open_at: int, cap: int = 2000) -> str:
    """The text inside the parenthesis that opens at *open_at* (a rough match: brackets counted, strings not)."""
    depth = 0
    end = min(len(code), open_at + cap)
    for m in _BRACKETS.finditer(code, open_at, end):
        if m.group(0) in "([{":
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return code[open_at + 1:m.start()]
    return code[open_at + 1:end]


def _js_sinks(code: str) -> list[tuple[int, int]]:
    """``(start, open paren)`` of each call that runs text as code: ``eval(``, ``(0, eval)(``, ``["eval"](``,
    ``Function(`` and ``new Function(``, ``vm.runIn*Context(``, ``vm.compileFunction(``, ``module._compile(``,
    ``new vm.Script(``, and ``setTimeout``/``setInterval`` handed decoded text."""
    out: list[tuple[int, int]] = []
    for name, word, rx in _JS_SINKS:
        if word not in code:
            continue
        for m in rx.finditer(code):
            i, before = m.start(), code[max(0, m.start() - 16):m.start()]
            prev = before[-1:] if before else ""
            if name in ("eval", "function"):
                if prev and (prev.isalnum() or prev in "_$."):
                    continue
            elif name == "eval0":
                if not re.search(r"\(\s*0\s*,\s*$", before):
                    continue
            elif name == "method":
                if not before.rstrip().endswith("."):
                    continue
            elif name == "script":
                if not re.search(r"new\s+vm\s*\.\s*$", before):
                    continue
            elif name == "timer":
                if prev and (prev.isalnum() or prev in "_$") or not _JS_LATE.match(code, m.end()):
                    continue
            out.append((i, m.end() - 1))
    if "eval" in code:
        out += [(m.start(), m.end() - 1) for m in _JS_EVAL_KEY.finditer(code)]
    return sorted(set(out))


def _js_procs(code: str) -> list[tuple[int, int]]:
    out = []
    for rx in _JS_PROCS:
        for m in rx.finditer(code):
            prev = code[m.start() - 1:m.start()]
            if prev and (prev.isalnum() or prev in "_$"):
                continue
            out.append((m.start(), m.end() - 1))
    return sorted(out)


_JS_NET_MODULE = r"""['"](?:node:)?(?:https?|net|tls|http2)['"]"""
_JS_NET_ALIAS = re.compile(r"(?:^|[\s,;(])([A-Za-z_$][\w$]*)\s*=\s*(?:await\s+)?(?:require|import)\s*\(\s*" + _JS_NET_MODULE
                           + r"\s*\)|\bimport\s+(?:\*\s+as\s+)?([A-Za-z_$][\w$]*)\s+from\s*" + _JS_NET_MODULE)
_JS_NET_PICK = re.compile(r"\{([^{}]{1,400})\}\s*(?:=\s*(?:await\s+)?(?:require|import)\s*\(\s*|from\s*)" + _JS_NET_MODULE)
_JS_NET_FUNCS = ("get", "request", "connect", "createConnection")


def _js_nets(code: str) -> list[int]:
    """Positions of the file's network calls: the usual names, and ``http``/``https``/``net``/``tls`` under another name
    (``const h = require('node:https')``, ``import * as h from 'https'``), picked out (``import { request } from
    'https'``, ``const { connect: c } = require('net')``) or called straight off ``require('https')``."""
    pats = list(_JS_NETS)
    if "require" in code or "import" in code:
        for m in _JS_NET_ALIAS.finditer(code):
            pats.append(re.compile(r"(?<![\w$.])" + re.escape(m.group(1) or m.group(2)) + r"\s*\.\s*(?:get|request|connect|"
                                   r"createConnection)\s*\("))
        for m in _JS_NET_PICK.finditer(code):
            for part in m.group(1).split(","):
                bits = re.split(r"\s*(?::|\bas\b)\s*", part.strip())
                if bits and bits[0] in _JS_NET_FUNCS:
                    local = bits[-1] if re.fullmatch(r"[A-Za-z_$][\w$]*", bits[-1] or "") else bits[0]
                    pats.append(re.compile(r"(?<![\w$.])" + re.escape(local) + r"\s*\("))
        pats.append(re.compile(r"(?:require|import)\s*\(\s*" + _JS_NET_MODULE + r"\s*\)\s*\.\s*(?:get|request|connect)\s*\("))
        pats.append(re.compile(r"\btls\s*\.\s*connect\s*\("))
    return sorted({m.start() for rx in pats for m in rx.finditer(code)})


def _sends_out(code: str, nets: list[int]) -> bool:
    """Is any of the file's network calls (at *nets*) one that may reach beyond this computer (:func:`_local_only`)?"""
    for n in nets:
        m = re.compile(r"[\w$.\s]*\(").match(code, n) or re.compile(r".").match(code, n)
        a, b = _call_args(code, m)
        if not _local_only(code[a:b]):
            return True
    return False


_JS_ASSIGN = re.compile(r"(?:\b(?:var|let|const)\s+|[,;{(\s])([A-Za-z_$][\w$]{0,40})\s*=(?![=>])\s*")
_JS_IDENT_ONLY = re.compile(r"^\s*(?:await\s+)?([A-Za-z_$][\w$]*)(?:\s*\.\s*[A-Za-z_$][\w$]*)*\s*(?:\(\s*\))?\s*(?:,|$)")


def _scan_js(rel: str, text: str, out: _Out) -> None:
    code = _blank_comments(text)
    low = code.lower()
    line_at = _LineIndex(code)
    child = "child_process" in code or "Bun.spawn" in code or "Deno.run" in code or "Deno.Command" in code
    has_decode = _any(low, _T_JS_DECODE)
    sinks = _js_sinks(code)
    procs = _js_procs(code) if child else []
    nets: list[int] | None = None

    def get_nets() -> list[int]:
        nonlocal nets
        if nets is None:
            nets = _js_nets(code)
        return nets

    # 1. code runners and program starts fed by decoded or fetched text
    for (start, paren), is_proc in [(x, False) for x in sinks] + [(x, True) for x in procs]:
        arg = _arg_span(code, paren)
        line = line_at(start)
        if has_decode and _JS_DECODE.search(arg):
            out.add("decode_exec", line)
            continue
        if not is_proc and _JS_NET.search(arg):
            out.add("download_exec", line)
            continue
        if is_proc and _any(arg.lower(), _T_RUN_DL) and _RUN_DL.search(arg):
            out.add("download_exec", line)
            continue
        ident = _JS_IDENT_ONLY.match(arg)
        if not ident:
            continue
        name = ident.group(1)
        before = code[max(0, start - NEAR):start]
        hit = False
        for a in _JS_ASSIGN.finditer(before):
            if a.group(1) != name:
                continue
            rhs = before[a.end():a.end() + 600].split(";", 1)[0].split("\n", 1)[0]
            if has_decode and _JS_DECODE.search(rhs):
                out.add("decode_exec", line)
                hit = True
                break
            if not is_proc and _JS_NET.search(rhs):
                out.add("download_exec", line)
                hit = True
                break
        # The fetched-then-run shape across a callback: res.on("end", () => eval(d)) shortly after https.get(..).
        if not hit and not is_proc and re.match(r"\s*[A-Za-z_$][\w$]*\s*$", arg) \
                and any(0 < start - n <= NEAR for n in get_nets()) \
                and re.search(r"\bon\s*\(\s*['\"]end['\"]|\.text\s*\(\s*\)|\.data\b|\bresponseText\b|\bbody\b", before):
            out.add("download_exec", line)
    # 2. an address it reaches that is decoded first
    if has_decode:
        for n in get_nets():
            m = re.compile(r"[^(]{0,40}\(").match(code, n)
            if m:
                first = _arg_span(code, m.end() - 1).split(",", 1)[0]
                if first and _JS_DECODE.search(first):
                    out.add("decode_exec", line_at(n))
    # 3. a command it runs that downloads and runs in one go
    strings: list[tuple[str, int]] | None = None
    if child and _any(low, _T_RUN_DL):
        strings = _js_strings(code)
        for s, line in strings:
            if _RUN_DL.search(s):
                out.add("download_exec", line)
    # 4. the strings it names
    env_at = _js_env_dumped(code) if "process" in code else -1
    if _any(low, _T_STRINGS) or _IP_QUICK.search(code) or env_at >= 0:
        _scan_strings_text(code, out, js=True, child=child, nets=_sends_out(code, get_nets()), strings=strings,
                           env_at=env_at,
                           low=low, has_decode=has_decode)


#: A line longer than this (a minified bundle is often one line) is judged a statement at a time (:func:`_statements`).
LONG_LINE = 1000


def _statements(code: str) -> tuple[str, list[int] | None]:
    """``(text, line map)``: each line longer than :data:`LONG_LINE` cut after each ``;`` outside a string, so "the
    same line" means the same statement in a minified bundle (one line of 2 MB holds a ``.env``, a home lookup and a
    read somewhere). The map gives each cut line's real line. ``(code, None)`` when no line is that long."""
    lines = code.split("\n")
    if all(len(ln) <= LONG_LINE for ln in lines):
        return code, None
    parts: list[str] = []
    where: list[int] = []
    for n, ln in enumerate(lines, 1):
        if len(ln) <= LONG_LINE:
            parts.append(ln)
            where.append(n)
            continue
        spans = [(m.start(), m.end()) for m in _JS_STR.finditer(ln)]
        prev, j = 0, 0
        for m in re.finditer(";", ln):
            p = m.start()
            while j < len(spans) and spans[j][1] <= p:
                j += 1
            if j < len(spans) and spans[j][0] <= p:
                continue
            parts.append(ln[prev:p + 1])
            where.append(n)
            prev = p + 1
        parts.append(ln[prev:])
        where.append(n)
    return "\n".join(parts), where


class _MappedOut:
    """An :class:`_Out` that takes statement lines (:func:`_statements`) and records the real line."""

    def __init__(self, out: _Out, where: list[int]) -> None:
        self.out, self.where = out, where

    def add(self, rule: str, line: int, extra: str = "") -> None:
        self.out.add(rule, self.where[line - 1] if 1 <= line <= len(self.where) else 1, extra)

    def has(self, rule: str) -> bool:
        return self.out.has(rule)


def _scan_strings_text(code: str, out: _Out, *, js: bool, child: bool = False, nets: bool = False,
                       strings: list | None = None, env_at: int = -1, low: str | None = None,
                       has_decode: bool = False) -> None:
    """The rules on strings named anywhere in the file (JavaScript, and Python that does not parse)."""
    env_line = _line_at(code, env_at) if env_at >= 0 else 0
    real_out = out
    if js:
        cut, where = _statements(code)
        if where is not None:
            code, strings, out = cut, None, _MappedOut(out, where)     # type: ignore[assignment]
    strings = strings if strings is not None else _js_strings(code)
    strs = _Strs(strings)
    low = low if low is not None else code.lower()
    if not js:
        child = bool(_PY_SCREEN["proc"].search(code))
        nets = bool(_PY_SCREEN["fetch"].search(code) or re.search(r"socket|smtplib|http\.client|httplib", code))
        has_decode = bool(_PY_SCREEN["decode"].search(code))
    send = nets or (child and _any(strs.low, _T_RUN_DL) and any(_RUN_FETCH.search(s) for s, _l in strings))
    drop = strs.drop()
    acts = _acts(code)
    stealer, tool = strs.categories(_home_lines(code), acts["read"])
    if env_at >= 0:
        stealer.add("env")
    if (send or drop) and (stealer or tool):
        first = strs.first_secret(acts["read"])
        if first:
            out.add("secret_send", first)
        else:
            real_out.add("secret_send", env_line or 1)
    if drop:
        if js:
            ident = _any(low, _T_JS_ID) and bool(_JS_IDENTITY.search(code))
        else:
            ident = bool(re.search(r"getuser|getlogin|gethostname|platform\.node|uname", code))
        ident = ident or any(_ID_CMD.match(s) or _IP_LOOKUP.search(s) for s, _l in strings)
        if ident:
            out.add("exfil_endpoint", drop)
    if js:
        write = _any(low, _T_JS_WRITE) and bool(_JS_WRITE.search(code))
    else:
        write = bool(re.search(r"open\s*\([^\n]{0,200}['\"][wa]b?['\"]|shutil\.copy", code))
    reg = _any(low, ("reg add", "reg.exe", "setvalue", "itemproperty", "regedit")) and bool(
        re.search(r"\breg(?:\.exe)?\s+add\b|SetValue|New-ItemProperty|Set-ItemProperty|regedit", code, re.I))
    _miner_persist_tamper(strs, out, proc=child, write=write or reg, reg=reg, payload=bool(drop or nets or has_decode),
                          acts=acts)


def _scan_script(rel: str, text: str, out: _Out) -> None:
    """A shell, PowerShell or batch file is itself run: the download-and-run shapes of Windows' own programs, a miner
    and tampering. (``curl .. | sh`` in an install script is common and stays a README matter, not a hold.)"""
    for m in re.finditer(r"[^\n]+", text):
        s = m.group(0)
        if s.lstrip().startswith(("#", "REM ", "rem ", "::")):
            continue
        line = _line_at(text, m.start())
        dl = _RUN_DL.search(s)
        if dl and not re.match(r"\b(?:curl|wget)\b", dl.group(0), re.I):
            out.add("download_exec", line)
        if _TAMPER.search(s):
            out.add("tamper", line)
        if _MINER_URL.search(s) or _MINER_POOL.search(s) or (_MINER_BIN.search(s) and _WALLET.search(text)):
            out.add("miner", line)
        if _PERSIST["run_key"].search(s) and re.search(r"\breg(?:\.exe)?\s+add\b|New-ItemProperty|Set-ItemProperty", s, re.I):
            out.add("persistence", line)
        if _PERSIST["schtasks"].search(s):
            out.add("persistence", line)


def _scan_package_json(rel: str, text: str, out: _Out) -> None:
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if not isinstance(scripts, dict):
        return
    for key in ("preinstall", "install", "postinstall"):
        cmd = scripts.get(key)
        if not isinstance(cmd, str) or not cmd.strip():
            continue
        m = re.search(r'"%s"\s*:' % key, text)
        line = _line_at(text, m.start()) if m else 1
        shown = " ".join(cmd.split())
        shown = "".join(c for c in shown if 32 <= ord(c) < 127)
        shown = shown if len(shown) <= 80 else shown[:77] + "..."
        from . import text_rules
        named = f' "{shown}"' if shown and not text_rules.owner_text_flag(shown) else ""
        out.add("install_hook", line, f": package.json runs{named} at {key}")
        if _RUN_DL.search(cmd):
            out.add("download_exec", line)


# -- the entry points ---------------------------------------------------------------------------------------

#: Lines of a ``.pth`` file that Python runs at every start and that are known to be safe, exactly as their makers write
#: them (read 11-12 from the wheels of setuptools 49.6 to 84.2, pywin32 312, coverage 7.17, and virtualenv's and uv's
#: ``_virtualenv.pth``). Anything else that runs holds; a plain path line never does.
PTH_KNOWN = frozenset({
    "import _virtualenv",
    "import pywin32_bootstrap",
    "import os; enabled = os.environ.get('SETUPTOOLS_USE_DISTUTILS') == 'local'; enabled and "
    "__import__('_distutils_hack').add_shim();",
    "import os; var = 'SETUPTOOLS_USE_DISTUTILS'; enabled = os.environ.get(var, 'stdlib') == 'local'; enabled and "
    "__import__('_distutils_hack').add_shim();",
    "import os; var = 'SETUPTOOLS_USE_DISTUTILS'; enabled = os.environ.get(var, 'local') == 'local'; enabled and "
    "__import__('_distutils_hack').add_shim();",
    "import sys; exec('import os\\n\\nif os.getenv(\"COVERAGE_PROCESS_START\") or os.getenv(\"COVERAGE_PROCESS_CONFIG\")"
    ":\\n try:\\n  import coverage\\n except:\\n  pass\\n else:\\n  coverage.process_startup(slug=\"pth\")')",
})
#: setuptools' editable install (``__editable__.<name>.pth``): its own finder module, which is scanned like any file.
_PTH_EDITABLE = re.compile(r"import (__editable___[A-Za-z0-9_]{1,200}_finder); \1\.install\(\)")
#: setuptools' namespace package line (``*-nspkg.pth``), both of its templates (to 68 and from 69), rebuilt exactly for
#: the package the line names.
_NSPKG = (("import sys, types, os", "has_mfs = sys.version_info > (3, 5)", "p = os.path.join(%(root)s, *%(pth)r)",
           "importlib = has_mfs and __import__('importlib.util')", "has_mfs and __import__('importlib.machinery')",
           "m = has_mfs and sys.modules.setdefault(%(pkg)r, importlib.util.module_from_spec("
           "importlib.machinery.PathFinder.find_spec(%(pkg)r, [os.path.dirname(p)])))",
           "m = m or sys.modules.setdefault(%(pkg)r, types.ModuleType(%(pkg)r))",
           "mp = (m or []) and m.__dict__.setdefault('__path__',[])", "(p not in mp) and mp.append(p)"),
          ("import sys, types, os", "p = os.path.join(%(root)s, *%(pth)r)", "importlib = __import__('importlib.util')",
           "__import__('importlib.machinery')",
           "m = sys.modules.setdefault(%(pkg)r, importlib.util.module_from_spec("
           "importlib.machinery.PathFinder.find_spec(%(pkg)r, [os.path.dirname(p)])))",
           "m = m or sys.modules.setdefault(%(pkg)r, types.ModuleType(%(pkg)r))",
           "mp = (m or []) and m.__dict__.setdefault('__path__',[])", "(p not in mp) and mp.append(p)"))
_NSPKG_PTH = re.compile(r"p = os\.path\.join\(sys\._getframe\(1\)\.f_locals\['sitedir'\], \*(\('[A-Za-z0-9_]{1,80}'"
                        r"(?:, '[A-Za-z0-9_]{1,80}'){0,8},?\))\)")
_PTH_LINES = re.compile(r"\r\n|\r|\n")                 # Python reads a .pth with universal newlines


def pth_known(line: str) -> bool:
    """Is this ``import`` line of a ``.pth`` file one known to be safe (:data:`PTH_KNOWN`, setuptools' editable finder,
    or setuptools' namespace line rebuilt exactly)?"""
    s = line.rstrip()
    if s in PTH_KNOWN or _PTH_EDITABLE.fullmatch(s):
        return True
    m = _NSPKG_PTH.search(s)
    if not m:
        return False
    try:
        pth = ast.literal_eval(m.group(1))
    except (ValueError, SyntaxError):
        return False
    pkg = ".".join(pth)
    parent, _sep, child = pkg.rpartition(".")
    root = "sys._getframe(1).f_locals['sitedir']"
    for tmpl in _NSPKG:
        lines = tmpl + (("m and setattr(sys.modules[%(parent)r], %(child)r, m)",) if parent else ())
        if s == ";".join(lines) % {"root": root, "pth": pth, "pkg": pkg, "parent": parent, "child": child}:
            return True
    return False


def runs_at_start(rel: str) -> bool:
    """Does Python run this file at every start: a ``.pth`` file, or ``sitecustomize.py``/``usercustomize.py``, right
    in a ``site-packages`` folder (or the Python's own ``lib``)? In a package's own folder they are inert data."""
    parts = rel.replace("\\", "/").split("/")
    base, parent = parts[-1].lower(), (parts[-2].lower() if len(parts) > 1 else "")
    if not (base.endswith(".pth") or base in ("sitecustomize.py", "usercustomize.py")):
        return False
    return parent == "site-packages" or (base.endswith(".py") and (parent == "lib" or bool(re.fullmatch(
        r"python\d+(?:\.\d+)?t?", parent))))


# -- what a known .pth line imports (D197) -------------------------------------------------------------------------
#
# A known ``.pth`` line (``import _virtualenv``, ``import pywin32_bootstrap``, setuptools' distutils line, setuptools'
# editable finder) is only as safe as the module it imports, and that module is found by name: a file dropped next
# to the line runs at every Python start. So a known line counts only when the module Python would import for it is
# what its project ships: the same text as a release read from that project's own wheels (PTH_MODULE_PINS), or for
# the editable finder (its text is made per install) exactly setuptools' own template with only its three values
# filled in (EDITABLE_FINDER_SHAPES), and it passes the Python rules. Anything else holds, with the line shown. A
# release newer than the ones read here holds too until it is added (fail closed); said in D197.

#: sha256 of each module's text (newlines as \n, no byte-order mark), read 11-12 from the wheels on PyPI: every
#: setuptools release from 49.0 to 84.2.1, every virtualenv from 20.20 to 21.15.6 and the newest of each minor
#: release before, pywin32 303 to 312, and the ``_virtualenv.py`` inside uv 0.6.17, 0.7 to 0.13.8 (the newest of
#: each minor release only: a uv patch release between them can hold, fail closed).
PTH_MODULE_PINS: dict[str, frozenset[str]] = {
    '_virtualenv': frozenset({
        '0bcafe3e55912a122234665d5391bec95c5a0b70c10132e8caada3375a6fab65',  # uv 0.10.12
        '83c89452bdd008267dd88284ca3a13a33e220210cfeaeaf94e7956ede6060a08',  # uv 0.11.33
        '9d386b9fb7bb146d9302c7a5ea51eaaf4d7ef8edce9ec925c0d3b3d8a62ea897',  # uv 0.12.24
        '5b69bb9103c4c1da103c5599774cd296413c54480e4dd5ee875617b603aeacf7',  # uv 0.13.8
        '6983cecea104fd0ca1c0e1af1390fabf82b0b235f8df7ae8f329abf827e17435',  # uv 0.6.17 to 0.9.30
        '684b8c07932ba4a84ac2e5ae9afe49ef04e92bac3d8d4191d455cf09d093e5fc',  # virtualenv 20.0.35 to 20.12.1
        'ce57d5e0d9b5d7356cb42da7450ba8f9359bdf693e335f4c921626943c77e64d',  # virtualenv 20.13.4 to 20.15.1
        'c9199315871b11b12df226f890a38e66e63191e1adbfb11a66e6861151b33fca',  # virtualenv 20.16.7 to 20.21.1
        'f4dfaeb9efc1614890cfa94ed15bbe9b2ee15fbe76d569ef5e435e93e4987dc7',  # virtualenv 20.22.0 to 20.23.0
        '119e4eb9c1a39e6ffd220840844bd326fa1bd3acf2f1c9fa0612949aedc228a5',  # virtualenv 20.23.1
        '0aeb86546345c1d0fada097536e35525714d5cdbcc2d8eb3f9912a955044fcff',  # virtualenv 20.24.0 to 20.25.0
        '0f20351ea7e90039c46d3fabdef991f28b1e3ff33eb13ee6f0d5cd21ea0e8b14',  # virtualenv 20.25.1 to 20.35.3
        'bec6155ff7bfc88f8e79e481f27fd7ee0a3b40eeca9bfeb41f4c4b997b2f8100',  # virtualenv 20.35.4 to 20.36.1
        '02943e192823d75212f206e1f2991ac572119882683a95dfbb7a1b913d7b14b5',  # virtualenv 20.38.0 to 21.0.0
        'e8c426ce260f866254ff35cefedc8b3efbd6d1446d99d7a4cdeb0095f98a8b8f',  # virtualenv 21.1.0 to 21.3.3
        'dd8e633ed8b9f4741a52379f6d95cb2bf71cdf7d48aa43858935335efdd273ed',  # virtualenv 21.15.1 to 21.15.6
        '460589e83387d4dfe5fd84d41c5f6979599f5cd080983d73c832549161c80435',  # virtualenv 21.4.0 to 21.6.1
        '0278334cdcfab4c746b4416fbd5c2b6e7da937c81e132397d62c361d404ebe0e',  # virtualenv 21.7.0 to 21.15.0
    }),
    'pywin32_bootstrap': frozenset({
        'e298ddcfcb0232257fcaa330844845a4e7807c4e2b5bd938929ed1791cd9d192',  # pywin32 303 to 308
        '3c7699bc337e66ef6e6a86acd3a6a5b8d7efd8bac4a4629c56131467f170a8f0',  # pywin32 309 to 312
    }),
    '_distutils_hack': frozenset({
        '03b38d1d8d6e9e14d4f12116683368d472a943c75ffe99986304b7b8bba0189c',  # setuptools 49.3.0
        '870c6f4869d409d7434c7ef7b99175568095b5541ac621538e5d8145fd01194f',  # setuptools 49.3.1 to 49.6.0
        '870913c1cb82e84d190b5b700c4cc71af16ace684b88e19b5f6149af7b833435',  # setuptools 50.0.0
        'e1d21987df00de20d4729c8afacee31bec8bcd6d799092908249a6e3d6a5e3b2',  # setuptools 50.0.1
        '9bc5b111a0a9cfbe403c5ca562f18a715571dfc12f7577a5123a4a32427112dc',  # setuptools 50.0.2 to 50.0.3
        'ccb3a83ef896531388f58fec08c15ee7998fa0a36b83196c374b74a7ca93022f',  # setuptools 50.1.0
        'c05b8045c9a51ed915db41df44195068c3d8ee1431f93104b670695decac8b02',  # setuptools 50.2.0 to 54.2.0
        '322f93bf23a7b8ccd421cfeeb68129e66dccfc363a40b2d2917aa0e9ef30848f',  # setuptools 56.0.0
        '5f7454880e8a04fa0499ca3f0a3002ca5b7241b15119552965101b4a43c6c0cb',  # setuptools 56.1.0 to 59.2.0
        '4c2531daa12158dcabb8bce3e03386640407dfd866d9f27fc0377dd2894d3a6a',  # setuptools 59.3.0 to 59.8.0
        '7688a23bb369b867ca503635e94c625981671c1e01adf621da6c59d2d07d5114',  # setuptools 60.0.0 to 60.0.2
        'f0016db17603c3430ca7a444e28b1577445d9da7f7f32f746ed6820c3442a07d',  # setuptools 60.0.3 to 60.0.5
        'a390f4d5ada584de84c5fed69fffd50fe43393401438d1615cdb9fd07e03c34a',  # setuptools 60.1.0
        'fcc99a0fb405120ec879fd8f8d35f974134d4c88e5ec814d42cbb06442b22f17',  # setuptools 60.1.1
        '600ff3472bad5c46ee6438a9516e844282c2e8fb946ef62c1b2060f9a2fe3c2b',  # setuptools 60.2.0
        '52c30c27c38334fa426ba8d8784f7bb5e15df8511387ec0d0fbca8772fa224c1',  # setuptools 60.3.1
        'e4a51d09fa11eb20b12a2861f82c5c5587ae4d3d096cf2d3246109b60991818d',  # setuptools 60.4.0
        '4513b154dbf2fa7776a1d0812e6d4396770a8e6f286000d30bf6694ff3294dd5',  # setuptools 60.5.0
        '06c27ded9e7642a2d5d5ea432989050e91987b2d00cfdc5c0477f23cffda06b4',  # setuptools 60.6.0 to 60.8.2
        '228181f268b46192561e7b9a3c57ff31483e10b2584f6494e5256feb86d5e674',  # setuptools 60.9.0 to 60.9.1
        '026d425507ed93f30700abdf25056940cc15c7796b01b2863e1288520c1ac036',  # setuptools 60.9.2 to 62.4.0
        '4d27a48545b57dd137ae35376fcf326d2064271084a487960686f8704b94de4a',  # setuptools 62.5.0 to 67.8.0
        '46849a60a7cc85189cf6b5ac62b3f135004862ce6a96540a81c95ef6fbc4dc3e',  # setuptools 68.0.0 to 69.0.3
        '4bf5b0bc8f8af7ce7096e96f7167cf4f776f2cc0983f5c8f876ca780b3a67781',  # setuptools 69.1.0 to 70.2.0
        '1542e30b6d07156f447ab4bcaec4a3a330feb93167d5dcaf548f6d6b2cdb852c',  # setuptools 70.3.0 to 72.2.0
        '9b737c2ccce2dad2e896acfb6285c708419121078c00231a5439a7647cdd72e4',  # setuptools 73.0.0 to 73.0.1
        'a325c4f62f92a19daaa558088e4339afd78e14df40c20a7d51c9dc3a714dc237',  # setuptools 74.0.0 to 75.3.4
        'df81e6bcba34ee3e3952f776551fb669143b9490fdd6c4caeb32609f97e985b4',  # setuptools 75.4.0 to 83.0.0
        'ced72e54431ecf2d8d7dbd8a1e27724f1b171af3ca1503c304bf11c59a7fe861',  # setuptools 84.0.0 to 84.2.1
    }),
    '_distutils_hack.override': frozenset({
        '12efecf8d17a5486780aa774b5b6c0e70b56932d8864f35df1eb7a18bb759b3a',  # setuptools 49.3.0 to 84.2.1
    }),
}
#: sha256 of setuptools' editable finder template (``setuptools/command/editable_wheel.py``) with ``__MAPPING__``,
#: ``__NAMESPACES__`` and ``__NAME__`` for its three values, from every setuptools that has one.
EDITABLE_FINDER_SHAPES: frozenset[str] = frozenset({
    'e02e6b22fc67680e7bc63ab85f89c5c5660cc71dba89a3795935e1013484601d',  # setuptools 64.0.0 to 65.1.0
    'db4bdc2a968bc7020bf85397e85688c6ce523daf287d0856cffb7cfc2b4e712f',  # setuptools 65.1.1 to 65.2.0
    '65a340d9934eabbd27368ed4fb936a9ef61a040140198d0fd4aa91aa4d0b736f',  # setuptools 65.3.0 to 68.0.0
    '46a710deee16e499a285110a748181472f80d4811c0874ee904a997d1948f9d4',  # setuptools 68.1.0
    'd77d182ab3e857e26022907bef2f39b9be4517a09cbd1eadc61fa50a7c639f69',  # setuptools 68.1.2
    '21ff634e59f9db762af8a72de71e822b521342af5d8f9721b04cb053652ff2ca',  # setuptools 68.2.0 to 69.5.1
    '68e66a63779a063572da3694885726a74311a42a5495136e810c662e7471f1bc',  # setuptools 70.0.0 to 70.3.0
    '634d8248d1218948ecdd72de5cf86eefdd7a7acbaeec6b4a6437a8cfaf49c784',  # setuptools 71.0.0 to 84.2.1
})
_PTH_SHIPPED_BY = {"_virtualenv": "virtualenv or uv", "pywin32_bootstrap": "pywin32", "_distutils_hack": "setuptools"}
_PYC_HEAD = 16


def _norm_text(raw: bytes) -> bytes:
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    return raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _sha(raw: bytes) -> str:
    import hashlib
    return hashlib.sha256(_norm_text(raw)).hexdigest()


def pth_imports(line: str) -> list[str]:
    """The module a known ``.pth`` line imports from the folders Python searches (none for setuptools' namespace
    lines, which import only Python's own modules, and coverage's, which runs only with its own setting)."""
    s = line.rstrip()
    if s in ("import _virtualenv", "import pywin32_bootstrap"):
        return [s.split()[1]]
    if "__import__('_distutils_hack')" in s and s in PTH_KNOWN:
        return ["_distutils_hack"]
    m = _PTH_EDITABLE.fullmatch(s)
    return [m.group(1)] if m else []


def finder_shape(text: str) -> str:
    """sha256 of an editable finder module with its three values (``MAPPING``, ``NAMESPACES``, the name in
    ``PATH_PLACEHOLDER``) put back as placeholders, when each is the literal setuptools writes; "" else."""
    raw = _norm_text(text.encode("utf-8", "surrogatepass"))
    try:
        tree = ast.parse(raw)
    except (SyntaxError, ValueError):
        return ""
    starts = [0]
    for ln in raw.split(b"\n")[:-1]:
        starts.append(starts[-1] + len(ln) + 1)
    spots: dict[str, tuple[int, int]] = {}
    for node in tree.body:
        if isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        else:
            continue
        name = getattr(target, "id", "")
        if name == "PATH_PLACEHOLDER" and isinstance(value, ast.BinOp):
            value = value.left
        if name not in ("MAPPING", "NAMESPACES", "PATH_PLACEHOLDER") or value is None or name in spots:
            if name in spots:
                return ""
            continue
        try:
            got = ast.literal_eval(value)
        except (ValueError, SyntaxError, TypeError):
            return ""
        ok = (isinstance(got, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in got.items())
              if name == "MAPPING" else
              isinstance(got, dict) and all(isinstance(k, str) and isinstance(v, list)
                                            and all(isinstance(x, str) for x in v) for k, v in got.items())
              if name == "NAMESPACES" else isinstance(got, str))
        if not ok:
            return ""
        spots[name] = (starts[value.lineno - 1] + value.col_offset, starts[value.end_lineno - 1] + value.end_col_offset)
    if set(spots) != {"MAPPING", "NAMESPACES", "PATH_PLACEHOLDER"}:
        return ""
    for name, (a, b) in sorted(spots.items(), key=lambda kv: -kv[1][0]):
        holder = {"MAPPING": b"__MAPPING__", "NAMESPACES": b"__NAMESPACES__", "PATH_PLACEHOLDER": b"__NAME__"}[name]
        raw = raw[:a] + holder + raw[b:]
    return _sha(raw)


def _pth_dirs(site: str, text: str, upto: int) -> list[str]:
    """The folders Python searches for a ``.pth`` line's import: the site folder, then each folder the path lines
    above it in the same file added (as ``site.addpackage`` does, relative to the site folder)."""
    out = [site]
    for line in _PTH_LINES.split(text.lstrip("﻿"))[:upto - 1]:
        if not line.strip() or line.startswith("#") or line.startswith(("import ", "import\t")):
            continue
        d = os.path.join(site, line.rstrip())
        if os.path.isdir(d):
            out.append(d)
    return out


def _module_file(dirs: list[str], module: str) -> tuple[str, str]:
    """``(kind, path)`` of what ``import <module>`` loads from *dirs*, in Python's own order: a package folder (with
    ``__init__``), an extension module, ``.py``, ``.pyw``, a lone ``.pyc``. ``("", "")`` when none is there."""
    for d in dirs:
        try:
            names = os.listdir(d)
        except OSError:
            continue
        pkg = os.path.join(d, module)
        if module in names and os.path.isdir(pkg) and any(n.startswith("__init__.") for n in os.listdir(pkg)):
            return "package", pkg
        for n in names:
            if n.startswith(module + ".") and n.lower().endswith((".pyd", ".so")):
                return "native", os.path.join(d, n)
        for ext, kind in ((".py", "py"), (".pyw", "pyw"), (".pyc", "pyc")):
            if module + ext in names:
                return kind, os.path.join(d, module + ext)
    return "", ""


def _hash_pyc(folder: str, stem: str) -> bool:
    """A ``__pycache__/<stem>.*.pyc`` beside the source made from a source hash: Python may run it without looking at
    the source at all (an unchecked one), so the source read here would not be what runs."""
    cache = os.path.join(folder, "__pycache__")
    try:
        names = [n for n in os.listdir(cache) if n.startswith(stem + ".") and n.endswith(".pyc")]
    except OSError:
        return False
    for n in names:
        try:
            with open(os.path.join(cache, n), "rb") as fh:
                head = fh.read(_PYC_HEAD)
        except OSError:
            return True
        if len(head) < 8 or int.from_bytes(head[4:8], "little") & 1:
            return True
    return False


def _finder_paths(text: str) -> list[str] | None:
    """Every folder an editable finder sends imports to: ``MAPPING``'s values and ``NAMESPACES``' lists (None when
    they can't be read as the literals setuptools writes)."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    out: list[str] = []
    for node in tree.body:
        target = node.target if isinstance(node, ast.AnnAssign) else (
            node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else None)
        name = getattr(target, "id", "")
        if name not in ("MAPPING", "NAMESPACES") or node.value is None:
            continue
        try:
            got = ast.literal_eval(node.value)
        except (ValueError, SyntaxError, TypeError):
            return None
        if not isinstance(got, dict):
            return None
        for v in got.values():
            items = v if isinstance(v, list) else [v]
            if not all(isinstance(x, str) for x in items):
                return None
            out += items
    return out


def _path_inside(path: str, root: str) -> bool:
    """Is *path* a folder inside *root* as Windows (and Linux) opens it: absolute, no UNC or ``\\\\?\\`` form, the
    same drive, inside after ``..`` is resolved and every link or junction is followed?"""
    if not path or not root or not os.path.isabs(path) or path.startswith(("\\\\", "//")) or ":" in path[2:]:
        return False
    try:
        real, top = os.path.realpath(os.path.normpath(path)), os.path.realpath(root)
        if os.path.splitdrive(real)[0].lower() != os.path.splitdrive(top)[0].lower():
            return False
        return os.path.normcase(os.path.commonpath([real, top])) == os.path.normcase(top)
    except (OSError, ValueError):
        return False


def _finder_outside(path: str, root: str) -> bool:
    """Is the editable finder at *path* setuptools' own, with a folder in it outside *root* (for her card's words)?"""
    try:
        with open(path, "rb") as fh:
            text = fh.read(MAX_DEP_READ).decode("utf-8", "replace")
    except OSError:
        return False
    paths = _finder_paths(text)
    return finder_shape(text) in EDITABLE_FINDER_SHAPES and paths is not None and not all(
        _path_inside(p, root) for p in paths)


def _try_root(site: str) -> str:
    """The app's (try's) folder of a venv's site-packages folder *site*: the folder holding ``.venv``/``venv``. "" when
    *site* is not in one."""
    p = os.path.abspath(site)
    while True:
        parent = os.path.dirname(p)
        if parent == p:
            return ""
        if os.path.basename(p).lower() in (".venv", "venv") and os.path.isfile(os.path.join(p, "pyvenv.cfg")):
            return parent
        p = parent


def _module_ok(module: str, kind: str, path: str, root: str = "") -> bool:
    """Is the module file what its project ships (and does it pass the Python rules)? An editable finder also sends
    every import only to a folder inside the app's folder *root* (else ``import x`` runs code no scan read)."""
    def read(p: str) -> bytes:
        with open(p, "rb") as fh:
            return fh.read(MAX_DEP_READ + 1)
    try:
        if kind == "package":
            if module != "_distutils_hack":
                return False
            names = sorted(n for n in os.listdir(path) if n != "__pycache__")
            if names not in (["__init__.py"], ["__init__.py", "override.py"]):
                return False
            if _hash_pyc(path, "__init__") or _hash_pyc(path, "override"):
                return False
            ok = _sha(read(os.path.join(path, "__init__.py"))) in PTH_MODULE_PINS.get("_distutils_hack", ())
            if "override.py" in names:
                ok = ok and _sha(read(os.path.join(path, "override.py"))) in PTH_MODULE_PINS.get(
                    "_distutils_hack.override", ())
            return ok
        if kind != "py" or module == "_distutils_hack":
            return False
        raw = read(path)
        if len(raw) > MAX_DEP_READ or _hash_pyc(os.path.dirname(path), module):
            return False
        if module in PTH_MODULE_PINS:
            shipped = _sha(raw) in PTH_MODULE_PINS[module]
        else:                                        # an editable finder: setuptools' own template, its values filled
            text = raw.decode("utf-8", "replace")
            paths = _finder_paths(text)
            shipped = finder_shape(text) in EDITABLE_FINDER_SHAPES and paths is not None and all(
                _path_inside(p, root) for p in paths)
        return shipped and not holds(scan_text(os.path.basename(path), raw.decode("utf-8", "replace"), "py"))
    except OSError:
        return False


def pth_module_files(site: str, text: str) -> list[str]:
    """The files the known lines of a ``.pth`` file in *site* lead Python to import (for a rescan's mark)."""
    out = []
    for n, line in enumerate(_PTH_LINES.split(text.lstrip("﻿")), 1):
        if line.startswith(("import ", "import\t")) and pth_known(line):
            for module in pth_imports(line):
                kind, path = _module_file(_pth_dirs(site, text, n), module)
                if path:
                    out.append(path)
    return out


def pth_module_holds(site: str, rel: str, text: str, root: str | None = None) -> list[Finding]:
    """The holds for the known lines of the ``.pth`` file *rel* (in the site folder *site*, of the app folder *root*;
    None finds it from *site*) whose module is not what its project ships (:func:`_module_ok`): ``startup_code``, the
    line shown."""
    out = _Out(rel, text.lstrip("﻿"))
    top = root if root is not None else _try_root(site)
    for n, line in enumerate(_PTH_LINES.split(text.lstrip("﻿")), 1):
        if not (line.startswith(("import ", "import\t")) and pth_known(line)):
            continue
        for module in pth_imports(line):
            kind, path = _module_file(_pth_dirs(site, text, n), module)
            if not _module_ok(module, kind, path, top):
                who = _PTH_SHIPPED_BY.get(module, "setuptools' editable install")
                what = "is not there" if not path else f"is not the file {who} ships"
                if kind == "py" and module not in _PTH_SHIPPED_BY and _finder_outside(path, top):
                    what = "sends imports to a folder outside the app's folder"
                out.add("startup_code", n, f": the module this line imports ({module[:60]}) {what}")
    return out.items


def _scan_pth(rel: str, text: str, out: _Out) -> None:
    """A ``.pth`` file: Python runs each line that starts with ``import`` (a space or tab after it) at every start, before
    anything else (``site.addpackage``), so those lines are code: the Python rules read them, and right in a
    ``site-packages`` folder each one that is not known to be safe (:func:`pth_known`) holds. A path line never holds."""
    code: list[str] = []
    start = runs_at_start(rel)
    for n, line in enumerate(_PTH_LINES.split(text.lstrip("﻿")), 1):
        if not line.startswith(("import ", "import\t")):
            code.append("")
            continue
        code.append(line)
        if start and not pth_known(line):
            out.add("startup_code", n)
    if any(code):
        _scan_python(rel, "\n".join(code), out, setup=False)


def kind_of(name: str, head: str = "") -> str:
    """``py``, ``setup``, ``js``, ``script``, ``pkgjson``, ``pth`` or "" for the lower-case file *name* (and its first
    text). A ``.pth`` that is not text (a PyTorch weights file has the same suffix) is not one."""
    base = name.rsplit("/", 1)[-1]
    if base == "package.json":
        return "pkgjson"
    if base == "setup.py":
        return "setup"
    if base.endswith(".pth"):
        return "" if "\x00" in head else "pth"
    ext = os.path.splitext(base)[1]
    if ext in PY_EXTS:
        return "py"
    if base.endswith((".d.ts", ".d.mts", ".d.cts")):
        return ""                                    # type declarations: nothing in them ever runs
    if ext in JS_EXTS:
        return "js"
    if ext in SCRIPT_EXTS:
        return "script"
    if not ext and head.startswith("#!"):
        first = head.split("\n", 1)[0].lower()
        if "python" in first:
            return "py"
        if "node" in first or "deno" in first or "bun" in first:
            return "js"
        if re.search(r"\b(?:ba|z|k|da)?sh\b|pwsh|powershell", first):
            return "script"
    return ""


def scan_text(rel: str, text: str, kind: str | None = None) -> list[Finding]:
    """Every finding in one file's text (never runs or imports it). *kind* as :func:`kind_of`; None works it out."""
    k = kind if kind is not None else kind_of(rel.lower(), text[:200].lstrip("\ufeff"))
    if not k or not text:
        return []
    out = _Out(rel, text)
    try:
        if k in ("py", "setup"):
            if k == "py" and runs_at_start(rel):
                out.add("startup_code", 1)       # sitecustomize.py runs at every start: rare in a package, so asked
            _scan_python(rel, text, out, setup=k == "setup")
        elif k == "pth":
            _scan_pth(rel, text, out)
        elif k == "js":
            _scan_js(rel, text, out)
        elif k == "script":
            _scan_script(rel, text, out)
        elif k == "pkgjson":
            _scan_package_json(rel, text, out)
    except RecursionError:
        pass                          # a file nested too deep for the parser: what was found stands
    return sorted(out.items, key=lambda f: (f.line, f.rule))


def holds(findings: Iterable[Finding]) -> list[Finding]:
    return [f for f in findings if f.level == HOLD]


# -- the card's words ---------------------------------------------------------------------------------------

def _card_file(rel: str) -> str:
    from .kinds import card_name
    return card_name(rel) or "a file"


def card_lines(findings: list[Finding], *, package_of=None, limit: int = 8) -> list[str]:
    """One plain line per held finding: package (when *package_of* names one), file, line, sentence, and the line
    of code when it is fit to show. Then how many more."""
    held = holds(findings)
    lines = []
    for f in held[:limit]:
        pkg = package_of(f.rel) if package_of else ""
        where = (f"{pkg}, " if pkg else "") + f"{_card_file(f.rel)} line {f.line}"
        said = f"{where}: {f.said}."
        if f.shown:
            said += f" The line: {f.shown}"
        lines.append(said[:400])
    if len(held) > limit:
        lines.append(f"And {len(held) - limit} more like these.")
    return lines


# -- the rescan of what install steps brought in (09 follow-up 9.2) -------------------------------------------

#: Where install steps put what they bring in, under a try's folder.
DEP_DIRS = ("node_modules", ".venv", "venv")
MAX_DEP_FILES = 20000                  # code files read per rescan (Drawbridge's own walk cap)
MAX_DEP_READ = 4 * 1024 * 1024         # bytes read of one file (Drawbridge's read limit); the rest is not scanned


def _is_link(st: os.stat_result) -> bool:
    attrs = getattr(st, "st_file_attributes", 0) or 0
    return stat.S_ISLNK(st.st_mode) or bool(attrs & 0x400)


def package_of(rel: str) -> str:
    """The dependency a file belongs to, from its path: ``node_modules/@scope/name/..`` or
    ``.venv/Lib/site-packages/name/..``. "" when it can't tell."""
    parts = rel.split("/")
    for i in range(len(parts) - 1, -1, -1):
        if parts[i] == "node_modules" and i + 1 < len(parts) - 1:
            name = parts[i + 1]
            if name.startswith("@") and i + 2 < len(parts) - 1:
                name += "/" + parts[i + 2]
            return name if re.fullmatch(r"[@A-Za-z0-9._/-]{1,80}", name) else ""
        if parts[i] == "site-packages" and i + 1 < len(parts) - 1:
            name = parts[i + 1]
            return name if re.fullmatch(r"[A-Za-z0-9._-]{1,80}", name) else ""
    return ""


@dataclass
class DepScan:
    """What one rescan saw. ``findings`` are only from files new or changed since the last rescan of this try."""
    findings: list[Finding] = field(default_factory=list)
    scanned: int = 0                   # code files read this time
    known: int = 0                     # code files unchanged since a scan before (not read again)
    skipped_big: list[str] = field(default_factory=list)     # read only up to the limit
    cut: int = 0                       # code files not read at all: the count cap was reached
    unreadable: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)            # links and junctions, never followed
    native: list[str] = field(default_factory=list)           # programs and libraries newly present
    seconds: float = 0.0

    def held(self) -> list[Finding]:
        return holds(self.findings)

    def unscanned_lines(self) -> list[str]:
        """What was not scanned, in plain words, for the card (never pretend)."""
        out = []
        if self.cut:
            out.append(f"{self.cut} code files were not scanned: Drawbridge reads at most {MAX_DEP_FILES} each time.")
        if self.skipped_big:
            n = len(self.skipped_big)
            out.append("1 code file over 4 MB was scanned only in its first 4 MB." if n == 1 else
                       f"{n} code files over 4 MB were scanned only in their first 4 MB.")
        if self.unreadable:
            out.append(f"{len(self.unreadable)} code files could not be opened.")
        if self.links:
            out.append(f"{len(self.links)} links were not followed.")
        return out

    def native_line(self) -> str:
        if not self.native:
            return ""
        names = sorted({n.rsplit("/", 1)[-1] for n in self.native})
        from .kinds import card_names
        shown = card_names(names)
        return (f"Its install steps brought {len(self.native)} program, library or compiled Python file"
                f"{'s' if len(self.native) != 1 else ''} (not read, not judged): {shown or 'names not shown'}.")


def _site_packages(venv: str) -> list[str]:
    """``Lib/site-packages`` (Windows) and ``lib/python3.x/site-packages`` (Linux, Mac) under a venv; no link followed."""
    out = [os.path.join(venv, "Lib", "site-packages")]
    lib = os.path.join(venv, "lib")
    try:
        out += [os.path.join(lib, d, "site-packages") for d in os.listdir(lib) if d.lower().startswith("python")]
    except OSError:
        pass
    return [p for p in out if os.path.isdir(p) and not _is_link(os.lstat(p))]


def dep_mark(folder: str | os.PathLike) -> tuple:
    """A cheap mark of what is installed under a try's *folder*: each entry (name, kind, change time) directly in its
    top ``node_modules`` (and its ``@scope`` folders) and in each venv's site-packages. Install steps that add, remove
    or replace a package change it; a file edited deep inside a package that stays does not (the next install step
    scans again anyway)."""
    root = os.fspath(folder)
    out: list[tuple] = []

    def listing(path: str, depth: int) -> None:
        try:
            with os.scandir(path) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    out.append((os.path.relpath(e.path, root), st.st_mtime_ns, st.st_size, e.is_dir(follow_symlinks=False)))
                    if depth and e.name.startswith("@") and e.is_dir(follow_symlinks=False):
                        listing(e.path, depth - 1)
        except OSError:
            out.append((os.path.relpath(path, root), -1, -1, False))
    for name in ("node_modules",):
        p = os.path.join(root, name)
        if os.path.isdir(p):
            listing(p, 1)
    for name in ("node_modules", ".venv", "venv"):
        p = os.path.join(root, name)
        try:
            out.append((name, os.lstat(p).st_mtime_ns, 0, True))
        except OSError:
            continue
        if name != "node_modules" and not _is_link(os.lstat(p)):
            for sp in _site_packages(p):
                listing(sp, 0)
    return tuple(sorted(out))


def _file_mark(path: str) -> tuple:
    """A cheap mark of one file (or a package folder's files): changes when it does."""
    try:
        folder = path if os.path.isdir(path) else os.path.dirname(path)
        paths = ([path] if not os.path.isdir(path) else sorted(
            os.path.join(path, n) for n in os.listdir(path) if n != "__pycache__"))
        paths += [c for c in [os.path.join(folder, "__pycache__")] if os.path.isdir(c)]   # a .pyc dropped there
        return tuple((p, os.stat(p).st_size, os.stat(p).st_mtime_ns) for p in paths)
    except OSError:
        return ((path, -1, -1),)


def startup_holds(folder: str | os.PathLike, seen: dict) -> list[Finding]:
    """The held findings in the files Python runs at every start (``.pth``, ``sitecustomize.py``,
    ``usercustomize.py``) right in the site-packages of a try's ``.venv``/``venv``, new or changed since *seen*
    (``{rel: (size, mtime_ns)}``, updated). Cheap (one folder listing each), so it runs before every program of a try:
    such a file runs at the next Python start, even the next ``python -m pip``. Never follows a link."""
    root = os.fspath(folder)
    out: list[Finding] = []
    for name in ("venv", ".venv"):
        p = os.path.join(root, name)
        try:
            if _is_link(os.lstat(p)):
                continue
        except OSError:
            continue
        for sp in _site_packages(p):
            try:
                entries = list(os.scandir(sp))
            except OSError:
                continue
            for e in entries:
                low = e.name.lower()
                if not (low.endswith(".pth") or low in ("sitecustomize.py", "usercustomize.py")):
                    continue
                rel = os.path.relpath(e.path, root).replace(os.sep, "/")
                try:
                    st = e.stat(follow_symlinks=False)
                    if _is_link(st) or not stat.S_ISREG(st.st_mode):
                        continue
                    with open(e.path, "rb") as fh:
                        raw = fh.read(MAX_DEP_READ)
                except OSError:
                    continue
                text = raw.decode("utf-8", "replace")
                pth = low.endswith(".pth") and b"\x00" not in raw[:4096]
                mark = (st.st_size, st.st_mtime_ns, *(_file_mark(f) for f in (pth_module_files(sp, text) if pth else [])))
                if seen.get(rel) == mark:
                    continue
                if b"\x00" not in raw[:4096]:
                    out += holds(scan_text(rel, text, "pth" if low.endswith(".pth") else "py"))
                    if pth:
                        out += pth_module_holds(sp, rel, text, root)
                seen[rel] = mark
    return out


def _has_source(names: list[str], pyc: str) -> bool:
    """Is there a ``.py`` (or ``.pyw``) for the compiled file *pyc* among the folder's file *names*? ``x.pyc`` and
    ``x.cpython-312.pyc`` both belong to ``x.py``; letter case as Windows compares it."""
    stem = pyc.split(".", 1)[0].lower()
    low = {n.lower() for n in names}
    return stem + ".py" in low or stem + ".pyw" in low


def _bytecode_finding(rel: str) -> Finding:
    level, said = RULES["bytecode"]
    return Finding(rel, 1, "bytecode", level, said, "")


def _cache_without_source(cache: str, names: list[str], root: str, got: "DepScan", seen: dict) -> None:
    """D197: each ``.pyc`` in the ``__pycache__`` folder *cache* whose ``.py`` is not among *names* (the files of the
    folder holding it) holds. One beside its ``.py`` is never read by what the Core starts (``PYTHONPYCACHEPREFIX``)."""
    try:
        entries = list(os.scandir(cache))
    except OSError:
        return
    for e in entries:
        if not e.name.lower().endswith((".pyc", ".pyo")) or _has_source(names, e.name):
            continue
        rel = os.path.relpath(e.path, root).replace(os.sep, "/")
        try:
            st = e.stat(follow_symlinks=False)
        except OSError:
            got.unreadable.append(rel)
            continue
        if _is_link(st):
            got.links.append(rel)
            continue
        mark = (st.st_size, st.st_mtime_ns, "no source")
        if seen.get(rel) != mark:
            got.findings.append(_bytecode_finding(rel))
            seen[rel] = mark


def scan_deps(folder: str | os.PathLike, seen: dict | None = None, *, nested: bool = True) -> DepScan:
    """Scan the dependency folders under a try's *folder* (``node_modules`` at any depth, ``.venv``/``venv`` site-packages)
    with the same rules. *seen* (``{rel: (size, mtime_ns)}``, kept by the caller between rescans) makes a rescan read
    only what is new or changed; it is updated in place. Never follows a link, never runs or imports anything."""
    t0 = time.monotonic()
    root = os.fspath(folder)
    seen = {} if seen is None else seen
    got = DepScan()
    read = 0
    starts = []
    for name in DEP_DIRS:
        p = os.path.join(root, name)
        try:
            st = os.lstat(p)
        except OSError:
            continue
        if _is_link(st):
            got.links.append(name)
            continue
        if stat.S_ISDIR(st.st_mode):
            starts.append(p)
    # node_modules nested under the app's own folders (a monorepo's packages/*/node_modules) count too.
    for dirpath, dirnames, _files in (os.walk(root, followlinks=False) if nested else ()):
        rel_dir = os.path.relpath(dirpath, root).replace(os.sep, "/")
        keep = []
        for d in dirnames:
            full = os.path.join(dirpath, d)
            if rel_dir == "." and d in DEP_DIRS or d in (".git", "__pycache__"):
                continue
            if d == "node_modules":
                try:
                    if not _is_link(os.lstat(full)):
                        starts.append(full)
                except OSError:
                    pass
                continue
            keep.append(d)
        dirnames[:] = keep if rel_dir.count("/") < 6 else []
    for start in starts:
        for dirpath, dirnames, filenames in os.walk(start, followlinks=False):
            keep = []
            for d in sorted(dirnames):
                full = os.path.join(dirpath, d)
                try:
                    st = os.lstat(full)
                except OSError:
                    continue
                if _is_link(st):
                    got.links.append(os.path.relpath(full, root).replace(os.sep, "/"))
                    continue
                if d == "__pycache__":
                    _cache_without_source(full, filenames, root, got, seen)
                    continue
                keep.append(d)
            dirnames[:] = keep
            for fn in sorted(filenames):
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                low = fn.lower()
                ext = os.path.splitext(low)[1]
                try:
                    st = os.lstat(full)
                except OSError:
                    got.unreadable.append(rel)
                    continue
                if _is_link(st):
                    got.links.append(rel)
                    continue
                if ext in BYTECODE_EXTS and not _has_source(filenames, fn):
                    mark = (st.st_size, st.st_mtime_ns, "no source")   # Python imports it as the module itself
                    if seen.get(rel) != mark:
                        got.findings.append(_bytecode_finding(rel))
                        if rel not in seen:
                            got.native.append(rel)
                        seen[rel] = mark
                    continue
                if ext in NATIVE_EXTS or ext in BYTECODE_EXTS:
                    if rel not in seen:
                        got.native.append(rel)
                        seen[rel] = (st.st_size, st.st_mtime_ns)
                    continue
                k = kind_of(low)
                if not k or (k == "pth" and not runs_at_start(rel)):
                    continue                     # a .pth inside a package is inert (often a PyTorch weights file)
                mark = (st.st_size, st.st_mtime_ns)
                if k == "pth" and seen.get(rel, (None, None))[:2] == mark:
                    try:
                        with open(full, "rb") as fh:
                            files = pth_module_files(dirpath, fh.read(MAX_DEP_READ).decode("utf-8", "replace"))
                    except OSError:
                        files = []
                    if seen.get(rel) == (*mark, *(_file_mark(f) for f in files)):
                        got.known += 1
                        continue
                elif seen.get(rel) == mark:
                    got.known += 1
                    continue
                if read >= MAX_DEP_FILES:
                    got.cut += 1
                    continue
                try:
                    with open(full, "rb") as fh:
                        raw = fh.read(MAX_DEP_READ)
                except OSError:
                    got.unreadable.append(rel)
                    continue
                read += 1
                if st.st_size > MAX_DEP_READ:
                    got.skipped_big.append(rel)
                if k == "pth" and b"\x00" in raw[:4096]:
                    seen[rel] = mark                 # not text: a weights file, never run by Python's start
                    continue
                got.findings.extend(scan_text(rel, raw.decode("utf-8", "replace"), k))
                if k == "pth":                       # a known line counts only with the module its project ships
                    got.findings.extend(pth_module_holds(dirpath, rel, raw.decode("utf-8", "replace"), root))
                    mark = (*mark, *(_file_mark(f) for f in pth_module_files(dirpath, raw.decode("utf-8", "replace"))))
                seen[rel] = mark
    got.scanned = read
    got.seconds = time.monotonic() - t0
    return got


__all__ = ["BYTECODE_EXTS", "DEP_DIRS", "DepScan", "EDITABLE_FINDER_SHAPES", "Finding", "HOLD", "MAX_DEP_FILES",
           "PTH_KNOWN", "PTH_MODULE_PINS", "RULES", "WARN", "finder_shape", "pth_imports", "pth_module_holds",
           "card_lines", "dep_mark", "holds", "kind_of", "package_of", "pth_known", "runs_at_start", "scan_deps",
           "scan_text", "startup_holds"]
