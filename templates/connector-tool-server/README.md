# A thing that already speaks MCP over HTTP

There is nothing to build and no package to write. Use **Add my own tool**: on the Developer page, under Brain, give a
name and its web address (like `http://127.0.0.1:8000/mcp`), and a password if it needs one. Or say in chat "add my
tool server at <address>". BuildBot connects first and keeps it only if it answers. Its tools show up for the brain,
and every call goes through the same review as a package's: one that says it only reads runs, any other asks first.
A password goes in your vault. One off this computer waits for your Yes on the Bridge page for that address.

## Why not a package

A package's MCP server is one BuildBot starts on the port it gives it, and BuildBot sends it the package's own key on
every call. A server you started yourself is not that: a package naming it would hand BuildBot's key for that package
to a program BuildBot did not start, and `puffpai check` would rightly fail it (it must refuse calls without that key).
So the honest way in is the one already built for it.

## PuffPAI

"Add my own tool" is `core/puffpai_core/tool_servers.py` (`POST /v1/tools/servers`). A tool server that only speaks
over a pipe (started with a command) is "A program on this computer" on the same page.

Connect (Developer, or "connect ..." in chat) does this for you (D243): after its look finds the tool server on this
computer, a card lists its tools, and your Yes adds it through Add my own tool. For one you start with a command, it uses
"A program on this computer"'s own path and card. It never installs the server for you.
