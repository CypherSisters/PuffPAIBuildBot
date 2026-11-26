# __NAME__

A connector: it lets your bot use __NAME__, which answers calls at an address (a web API). Started with
`puffpai new connector __ID__ --way web-api`.

## PuffPAI

Fill in `connector.json` only. `server.py` and `connector.py` are the same in every web API connector; never edit them.

- `base`: the one address it may call, like `http://127.0.0.1:8188`. Nothing else is ever called.
- `health`: a harmless GET that proves the thing is running.
- `abilities` (8 at most): each is one call. `name`, a plain `does` sentence, `changes` (true when it changes
  anything; anything but GET must be true), `method`, `path`, `args` (name to `{"type", "does", "in"}`, where `in` is
  `query`, `path` (a `{name}` in the path) or `json`), and optionally `returns.keep` (the top-level keys to pass back)
  or a `body` whose `"{name}"` strings take that argument.
- `key` (only when it needs one): `{"env": "ITS_KEY", "header": "Authorization", "prefix": "Bearer "}`, with `ITS_KEY`
  in `needs.keys`. The key itself lives in your vault.

Every call goes through the Bridge proxy BuildBot gives it, a base on this computer too (D223), so it is in the outside log
and a closed Bridge stops it. Then make `puffpai.json` agree: `reach.address` is `base`; a base on this computer has its port in
`needs.local_services`, any other has its host in `needs.hosts`; `abilities.changes` lists exactly the abilities marked
`changes`. `python server.py --check` says whether the two files agree. Then `puffpai check .` and `puffpai add .`.
