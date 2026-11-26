"""Lane t11-vfc: ``steward.npm_words`` reads npm's words as the real npm does (D194).

Compared with this computer's own npm (its ``nopt``, its option definitions, its ``cmd-list.js`` and the argument
rewrite of its ``npx-cli.js``, loaded by Node; no npm command runs, nothing is installed). Skipped when there is no
Node.js with npm 11 here.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from puffpai_core.steward import noshell
from puffpai_core.steward import npm_words as W

NODE = noshell.node_exe()
CLI = noshell.npm_cli(NODE, "npm") if NODE else None
NPM = CLI.parent.parent if CLI else None


def _npm_major() -> int:
    try:
        return int(json.loads((NPM / "package.json").read_text(encoding="utf-8"))["version"].split(".")[0])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return 0


pytestmark = pytest.mark.skipif(not NPM or _npm_major() != 11, reason="no Node.js with npm 11 on this computer")

READ_JS = r"""
const path = require('path')
const NPM = process.argv[2]
const { definitions, shorthands } = require(path.join(NPM, 'node_modules/@npmcli/config/lib/definitions'))
const nopt = require(path.join(NPM, 'node_modules/nopt'))
const { deref } = require(path.join(NPM, 'lib/utils/cmd-list.js'))
const types = {}
for (const [k, d] of Object.entries(definitions)) types[k] = d.type
nopt.invalidHandler = () => {}; nopt.unknownHandler = () => {}; nopt.abbrevHandler = () => {}
const KEYS = ['yes', 'ignore-scripts', 'global', 'location', 'call', 'package', 'script-shell', 'userconfig', 'versions']
let input = ''
process.stdin.on('data', (d) => { input += d })
process.stdin.on('end', () => {
  const out = []
  for (const args of JSON.parse(input)) {
    const conf = nopt(types, { ...shorthands }, ['node', 'npm', ...args], 2)
    const o = {}
    for (const k of KEYS) if (Object.prototype.hasOwnProperty.call(conf, k)) o[k] = conf[k]
    const typed = conf.argv.remain[0]
    out.push({ remain: conf.argv.remain, command: conf.versions ? 'version' : (typed ? (deref(typed) || '') : ''), opts: o })
  }
  console.log(JSON.stringify(out))
})
"""

NPX_JS = r"""
const fs = require('fs'), path = require('path'), Module = require('module')
const file = path.join(process.argv[2], 'bin/npx-cli.js')
const src = fs.readFileSync(file, 'utf8').split('\n').slice(1).join('\n')
let input = ''
process.stdin.on('data', (d) => { input += d })
process.stdin.on('end', () => {
  const out = []
  console.error = () => {}
  for (const args of JSON.parse(input)) {
    const p = { argv: ['node', file, ...args] }
    const m = new Module(file, module); m.filename = file; m.paths = Module._nodeModulePaths(path.dirname(file))
    const req = (id) => id === '../lib/cli.js' ? (() => {}) : m.require(id)
    req.resolve = (id) => path.join(path.dirname(file), id)
    new Function('require', 'process', 'module', 'exports', src)(req, p, m, m.exports)
    out.push(p.argv.slice(2))
  }
  process.stdout.write(JSON.stringify(out))
})
"""

LINES = [
    ["install", "x"], ["i", "--save-dev=install", "evil"], ["-p", "install", "run"], ["--description", "run", "install"],
    ["--tag", "run", "install", "evil"], ["exec", "evil", "--yes"], ["x", "-p", "cowsay", "cowsay", "hi"], ["--ig", "i"],
    ["--ignore-scripts", "false", "i"], ["--ignore-scripts=0", "i"], ["-gy", "i", "x"], ["--no-yes", "exec", "a"],
    ["exec", "--", "a", "--yes"], ["---", "install", "evil"], ["--browser", "--foo", "help"], ["--yes", "null", "exec"],
    ["installTest"], ["innit", "evil"], ["isntall", "evil"], ["install-c"], ["cre", "vite"], ["exe", "x"], ["--versions"],
    ["--foo", "install", "evil"], ["--foo=bar", "install"], ["-w", "a", "install"], ["--no-no-ignore-scripts", "i"],
    ["-yes", "exec", "a"], ["-y=false", "exec", "a"], ["--package", "a", "--package=b", "exec", "c"], ["--call", "-x", "exec"],
    ["--location=global", "i"], ["-L", "user", "i"], ["--glo", "i"], ["--global-s", "i"], ["-qq", "i"], ["--=x", "i"],
    ["it", "evil"], ["cit"], ["sit"], ["create", "@scope"], ["udpate"], ["hlep"], ["rum", "x"], ["verison"], ["dist-tags"],
] + [[w[:k], "pkg"] for w in (*W.COMMANDS, *W.ALIASES) for k in range(1, len(w) + 1)]


def _node(script: str, tmp_path: Path, data) -> list:
    js = tmp_path / "probe.js"
    js.write_text(script, encoding="utf-8")
    r = subprocess.run([NODE, str(js), str(NPM)], input=json.dumps(data), capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-500:]
    return json.loads(r.stdout)


def test_npm_words_reads_every_line_as_this_computers_npm(tmp_path):
    real = _node(READ_JS, tmp_path, LINES)
    for args, want in zip(LINES, real):
        line = W.read(args)
        opts, remain = W.nopt(args)
        assert (remain, line.command) == (want["remain"], want["command"]), args
        for k, v in want["opts"].items():
            mine = opts[k] if "A" in W.TYPES.get(k, ()) else opts[k][-1]
            if k not in ("prefix", "registry"):                          # npm makes paths and links whole; same word
                assert mine == v, (args, k, mine, v)


def test_npx_words_is_npx_clis_own_rewrite(tmp_path):
    lines = [["-y", "serve", "-l", "3000"], ["--foo", "evil", "real"], ["-p", "a", "b"], ["-p=a", "b"], ["--shell", "x", "y"],
             ["--no-install", "a"], ["-n", "x", "a"], ["--npm", "x", "a"], ["--always-spawn", "a"], ["-y=false", "a"],
             ["--registry", "http://x", "a"], ["--cache", "-y", "a"], ["--", "a", "-y"], ["-d", "a"], ["-gy", "a"],
             ["--node-arg=x", "a"], ["-c", "echo hi"], ["a"], [], ["-y"], ["--loglevel", "-x", "a"]]
    assert [W.npx_words(a) for a in lines] == _node(NPX_JS, tmp_path, lines)


def test_the_command_table_is_this_npms_own(tmp_path):
    js = r"""const c = require(require('path').join(process.argv[2], 'lib/utils/cmd-list.js'));
process.stdin.resume(); process.stdin.on('end', () => {});
console.log(JSON.stringify({commands: c.commands, aliases: c.aliases}))"""
    got = _node(js, tmp_path, [])
    assert sorted(got["commands"]) == sorted(W.COMMANDS) and got["aliases"] == W.ALIASES
