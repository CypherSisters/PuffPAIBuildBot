# __NAME__

A connector: it lets your bot list and read (and, if you turn it on, change) the text files in one folder of yours.
Started with `puffpai new connector __ID__ --way files`.

## PuffPAI

Fill in `connector.json` only. `server.py` and `connector.py` are the same in every files connector; never edit them.

- `folder`: `""` for the bot's own folder in My files, or the full path of a folder you linked (Knowledge page, "Add a whole
  folder").
- `types`: the kinds of text file it may touch, like `[".txt", ".md"]`. `max_kb`: the largest file, 1 to 1024.
- `write`: `true` adds the `write` ability, which replaces the text of a file that is already there. Then
  `needs.owner_files` is `"write"` and `abilities.changes` is `["write"]` in `puffpai.json`; else `"read"` and `[]`.

Every file goes through BuildBot's one rule for your files (`GET /v1/owner-files`), so a file it does not call yours is
never touched. Changing a file needs "changing your documents" on in Settings, and asks your Yes for any file the bot did
not make. A file in a linked folder has its original kept beside it first. With `"write"`, BuildBot answers "turned
off" for every file, reading too, while that setting is off.

`python server.py --check` says whether the two files agree. Then `puffpai check .` and `puffpai add .`.
