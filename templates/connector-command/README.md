# __NAME__

A connector: it lets your bot run the program __NAME__ on this computer. Started with
`puffpai new connector __ID__ --way command`.

## PuffPAI

Fill in `connector.json` only. `server.py` and `connector.py` are the same in every command connector; never edit them.

- `program`: the one program, a name on the PATH or a full path. It is found once, when the connector starts. Never a
  shell, a script host, or a `.bat` or `.cmd` file.
- `abilities` (8 at most): each is `name`, a plain `does` sentence, `changes` (true when it writes or changes
  anything), `run` (the fixed words, like `["convert", "{input}", "{output}"]`, where each `{name}` is a whole word)
  and `args` (each slot's `{"type", "does"}`). A value may not begin with `-` unless the ability says
  `"dash_ok": true`.

There is no shell: the words go to the program as a list. It runs in this connector's data folder, for at most 60
seconds, and its output is cut at 64 KB.

Then make `puffpai.json` agree: `reach.address` is `program`, and `abilities.changes` lists exactly the abilities marked
`changes`. `python server.py --check` says whether the two files agree. Then `puffpai check .` and `puffpai add .`.
