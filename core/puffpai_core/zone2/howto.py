"""D235: everything on the Developer page, from chat. Chat either does it, or says exactly how to do it by hand.

The owner's words (11-16): "everything in the developer page should be able to be done via chat. If I ask for
soemthing, the chat should either be able to do, or tell me exactly how to do it. all fo the instructions re there,
shouldn't take too much brain power!"

So the brain needs no skill here. :data:`THINGS` is ONE table: one entry per thing on the Developer page and its Vault,
Brain and Bridge pages (and Toolsmith's model, which the Developer row sends to Settings). Each entry has:

- ``name``: the row or tile as the screen names it;
- ``asks``: plain ways she might ask for it;
- ``steps``: what to do by hand, in order, in short plain sentences. Every word in double quotes is written exactly as
  the page shows it, and a test checks each one is in the page files, so the steps can't drift from the screen;
- ``tool``: the chat tool that does it today, or "" when chat can only tell her (``chat`` says how to ask for it);
- ``page_only``: why it is done on the page by design (a key or a PIN is never typed into chat).

``how_do_i`` (the Concierge's tool) picks the entry from HER words in code (:func:`match`: shared words, rarer words
count more, a whole ask she used counts most), never from the model's choice, and answers with a finished line
(:func:`answer`). Nothing here reads or changes anything: it only says.

A new Developer row adds its entry here; ``tests/test_d235_howto.py`` checks it against the page files.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

TOOL = "how_do_i"
WORDS = ("Say how to do something on the Developer page (Connect, A program on this computer, GitHub, the Vault, Brain "
         "and Bridge pages, the command line and more): it gives the exact steps, and says when you can do it here.")
SCHEMA = {"type": "object", "properties": {"what": {
    "type": "string", "description": "What she wants to do, in her words, like connect Word."}},
    "required": [], "additionalProperties": False}

KEY_LINE = "This needs a key, so you do it on the page. Never paste a key into chat."
PIN_LINE = "This needs your PIN, so you do it on the page. Never type your PIN into chat."
NEXT = "Tell the owner this as it is. Start nothing else for this ask."
KNOWN = "I can tell you how to do these, from the Developer page: {names}. Ask me about one by its name."
DEV = 'Open "Developer" in the menu.'
#: Words that never pick a thing alone: they are in every ask, or say nothing about which thing.
_SKIP = frozenset(
    "a about an and are as at be bot bots by can could developer do does done for from get go have how i if in is it its "
    "let make me my of on or our page please put see set should show tell that the then there this to up use want we "
    "what when where which who why will with would you your".split())
_WORD = re.compile(r"[a-z0-9]+")
#: Words that name a Developer thing: on a turn with one, ``how_do_i`` is offered even with no how or where in it.
NAMES = frozenset({"developer", "vault", "bridge", "github", "audit", "drawbridge", "terminal", "powershell", "brave",
                   "marginalia"})
#: Her words that ask how or where: then ``how_do_i`` is offered.
HOW = re.compile(r"(?i)\b(?:how|where|steps?|instructions?|walk me through|which page|what page)\b")


@dataclass(frozen=True)
class Thing:
    id: str
    name: str
    asks: tuple
    steps: tuple
    tool: str = ""
    chat: str = ""
    page_only: str = ""


THINGS: tuple = (
    Thing("connect", "Connect",
          ("connect", "connect something i already have", "connect an app i use", "connect comfyui", "integrate an app",
           "plug in my app", "hook up my app", "link an app running on this computer"),
          (DEV,
           'Under "Connect what you already have", open the row "Connect".',
           'In "What do you want to connect?", type its name, like ComfyUI.',
           'Pick how it runs. For a program you open at an address, type "Its port", the number after the colon in '
           'its address.',
           'For a tool server you start with a command, pick "A program I run by name" and type its command. For a '
           'folder you linked, pick "A folder of files" and give its whole path.',
           'Press "Connect".',
           'Answer each Yes card, then press "Go on" for the next step.'),
          tool="connect_thing",
          chat="I can do this here too: say connect and its name, like connect my ComfyUI. Each step asks your Yes "
               "on its own card."),
    Thing("own-programs", "A program on this computer",
          ("connect a program", "add a program", "a program on this computer", "use a program i have",
           "connect word", "connect excel", "connect powerpoint", "open my files in word", "add a desktop app",
           "add a command line tool", "let my bot use ffmpeg", "programs my bot may use"),
          (DEV,
           'Under "Connect what you already have", open the row "A program on this computer".',
           "Type the program's name or its full path in the box, like ffmpeg.",
           'Pick "Has a window" for a program like Word or Excel, or "Command line" for a tool you type commands '
           'into.',
           'Press "Add".',
           'Or press "Look at this computer", tick the ones you want, and press "Add the ticked ones".',
           "After that, your bot can open a program with a window, and open your files in it. It asks you the "
           "first time it opens a file.",
           "For a command line tool, your bot reads its help and asks you before each run.")),
    Thing("own-folder", "A folder of your code",
          ("add my own code", "a folder of my code", "run code i wrote", "add a folder of code", "my project folder",
           "add my script", "my own app folder"),
          (DEV,
           'Under "Connect what you already have", open the row "A folder of your code".',
           "Type the folder's whole path, like C:\\Users\\you\\code\\my-app.",
           'Press "Add this folder".',
           "Your bot checks it and shows its Yes card first. It runs right there in your folder, never copied.")),
    Thing("github-link", "Link your GitHub",
          ("add my github", "link my github", "connect my github account", "github key", "github token",
           "sign in to github", "my github account"),
          (DEV,
           'Under "Connect what you already have", open the row "GitHub".',
           'Under "Link your GitHub", press "Make a read-only key on GitHub" and make the key there.',
           "Make it read-only, for public projects only.",
           'Paste the key in the key box on that row, and press "Link".',
           'If the row says "Set up the vault", do that first: the key is kept in your vault.'),
          page_only=KEY_LINE),
    Thing("github-code", "Add code from GitHub",
          ("add code from github", "add a github project", "install from github", "github address", "github repo",
           "add a project from github"),
          (DEV,
           'Under "Connect what you already have", open the row "GitHub".',
           'Under "Add code from GitHub", paste the project\'s address, like https://github.com/owner/project.',
           'Press "Add as a new app".',
           "Your bot fetches the project and checks it, then asks on its own card: Add <name>? Nothing is added "
           "before your Yes.",
           "A project with no puffpai.json is not a BuildBot package: it is not added, and you are told what you can "
           "do."),
          tool="ask_toolsmith",
          chat="I can do this here too: paste the project's github.com address, like add github.com/owner/project. "
               "Your bot fetches and checks it, and asks your Yes on its own card first."),
    Thing("search-keys", "Your own search key",
          ("my search key", "search key", "brave key", "use brave search", "marginalia", "marginalia key",
           "let toolsmith search with my key"),
          (DEV,
           'Under "Connect what you already have", open the row "Your own search key".',
           'Find "Brave Search" or "Marginalia Search".',
           'Press "Get a key from Brave" or "How to ask Marginalia for a key", and get your key there.',
           'Paste the key in its box and press "Link".',
           "Say Yes on its card. Toolsmith then sends only search words to that one place.",
           "Brave charges you for each search. Marginalia sends its free key by email."),
          page_only=KEY_LINE),
    Thing("add-api", "Another search service",
          ("another search service", "add a search api", "my own search engine", "add a search service", "searxng",
           "search api", "add a search website"),
          (DEV,
           'Under "Connect what you already have", open the row "Another search service".',
           'Under "Add one", type a "Name" and its search address. It starts with https:// and has {q} where the '
           'search words go.',
           'Tick "It needs no key" if it needs none. Else type the name its key goes under, like X-Api-Key.',
           'Press "Add".',
           'If it has a key, paste it in its box, press "Save the key", and say Yes on its card.',
           'Type a word and press "Test". It stays off until a test reads results.'),
          page_only=KEY_LINE),
    Thing("vault", "Vault",
          ("lock my vault", "open my vault", "unlock the vault", "change my pin", "recovery code", "vault",
           "where are my keys kept", "lock it now"),
          (DEV,
           'Under "Under the hood", press "Vault".',
           'To lock it, press "Lock it now".',
           'To open it, type your PIN in "Your PIN" on that page and press "Open it".',
           'To change your PIN or make a new recovery code, press "Vault page".'),
          page_only=PIN_LINE),
    Thing("folders", "Your folders",
          ("linked folders", "link a folder", "which folders does my bot read", "data folder", "stop reading a folder",
           "my folders", "remove a linked folder"),
          (DEV,
           'Under "Under the hood", press "Vault".',
           'The tile "Your folders" shows your data folder and the folders your bot reads.',
           'Press "Remove" next to a linked folder to stop reading it.',
           'To link a new one, press "Add a folder on Knowledge".')),
    Thing("models", "Models",
          ("change the model", "download a model", "add a model", "which model", "use a bigger model", "brain model",
           "switch model", "models"),
          (DEV,
           'Under "Under the hood", press "Brain".',
           'In "Models", find the job, like chat or coding.',
           'Press "Add" on a model to download it. Its Yes card comes first.',
           'Press "Use for" and the job to use it. For chat, press "Yes, use it".')),
    Thing("tool-servers", "Add my own tool",
          ("add my own tool", "add a tool server", "mcp server", "add an mcp", "my own tools", "remove a tool server",
           "list my tool servers"),
          (DEV,
           'Under "Under the hood", press "Brain".',
           'In "Add my own tool", pick "A web address", "A program on this computer" or "Paste a config".',
           'For a web address, type a short name and its address, like http://127.0.0.1:8000/mcp, and press "Add '
           'this tool server".',
           'For a program, type its name and the program, one argument per line, and press "Add this program".',
           'For a config, paste it, press "Show the servers in it", tick the ones you want, and press "Add the '
           'ticked ones".',
           "A password goes in its box on that page, never in chat."),
          tool="add_tool_server",
          chat="I can do this here too: say add my tool server at its address, like add my tool server at "
               "http://127.0.0.1:8000/mcp. It asks your Yes first."),
    Thing("bridge", "Bridge",
          ("open the bridge", "close the bridge", "turn off the internet", "let my bot go online", "bridge",
           "block the internet"),
          (DEV,
           'Under "Under the hood", press "Bridge".',
           'Press "Open the Bridge" or "Close the Bridge".',
           "Closing it happens at once.")),
    Thing("toolsmith-search", "Toolsmith's search",
          ("let toolsmith search", "toolsmith search", "turn off searching", "stop toolsmith searching the internet",
           "toolsmith search the web"),
          (DEV,
           'Under "Under the hood", press "Bridge".',
           'Press "Let Toolsmith search while it builds" to turn it on, and say Yes on its card.',
           'Press "Turn off Toolsmith\'s search" to turn it off. That happens at once.')),
    Thing("ledger", "What left your computer",
          ("what did my bot send out", "what my bot sent out", "what left my computer", "what went out",
           "what was sent", "outside log", "what was sent online"),
          (DEV,
           'Under "Under the hood", press "Bridge".',
           'The tile "What left your computer" shows the newest five.',
           'Press "All of it" to see every one.')),
    Thing("addresses", "Addresses you allowed for packages",
          ("allow an address", "let an app reach my home network", "allow a port", "addresses allowed",
           "let an app reach a website", "allow home assistant address"),
          (DEV,
           'Under "Under the hood", press "Bridge".',
           'In "Addresses you allowed for packages", pick the app, and type its address and port, like '
           '192.168.1.20:8123.',
           'Press "Allow this address and port", and say Yes on its card.',
           'Press "Remove" next to one to take it away.')),
    Thing("drawbridge", "Drawbridge's checks",
          ("drawbridge", "drawbridge checks", "files drawbridge can't read", "locked down", "security checks"),
          (DEV,
           'Under "Under the hood", press "Bridge".',
           'In "Drawbridge\'s checks", under "Files Drawbridge can\'t read", pick Normal or Locked down.',
           "Its newest checks are listed below that. Its rules are not changed from here.")),
    Thing("toolsmith-model", "Toolsmith's model",
          ("toolsmith's model", "toolsmith model", "cloud model", "use claude for toolsmith", "anthropic key",
           "openai key", "cost cap", "change toolsmith's company"),
          (DEV,
           'Under "Under the hood", press "Toolsmith\'s cloud model". It opens "Settings", at "Toolsmith\'s model".',
           'Pick a company, or "This computer".',
           "Pick its model and the most it may spend per build.",
           'Tick "Yes to that", to say Yes to what Toolsmith sends.',
           'Paste its key in the key box and press "Save".'),
          page_only=KEY_LINE),
    Thing("terminal", "Command line",
          ("command line", "terminal", "powershell", "run a command", "open a terminal", "type commands"),
          (DEV,
           'Under "For builders", open the row "Command line".',
           'Pick a shell and press "New terminal".',
           'Type a command and press "Run".',
           'Press "Ctrl+C" to stop it, or "Close" to end the terminal.'),
          tool="run_command",
          chat="I can do this here too, one command at a time: ask me to run it. I show you the exact command and run "
               "it only after your Yes, each time."),
    Thing("program-key", "A key for another program",
          ("key for another program", "let another program use my bot", "home assistant", "openai compatible",
           "api key for my bot", "connect home assistant", "use my bot as the ai"),
          (DEV,
           'Under "For builders", open the row "A key for another program".',
           "Type the command that row shows into a command line on the computer running your bot.",
           "Copy the key it shows. It is shown once.",
           "Put that key in the other program, like Home Assistant."),
          page_only="The key is shown once, in the command line. Never paste it into chat, and do not ask me to run "
                    "that command: the key would show here."),
    Thing("audit", "Audit log",
          ("audit log", "what did my bot do", "history of what my bot did", "log of actions", "audit"),
          (DEV,
           'Under "For builders", open the row "Audit log".',
           "It shows what your bot did, newest first, and whether the log is whole.")),
    Thing("parts", "Parts an app can replace",
          ("parts an app can replace", "provider", "replace a part", "swap the detector", "zone provider"),
          (DEV,
           'Under "For builders", open the row "Parts an app can replace".',
           "Each part shows what fills it now.",
           'Pick an app for a part and press "Use", or press "Turn on" or "Turn off" for one. Each change shows a Yes '
           'card.')),
)


def words(text: object) -> set:
    """The words that can pick a thing: lower case, each plural also without its s, never :data:`_SKIP`."""
    found = set(_WORD.findall(str(text or "").lower().replace("'", "")))
    found |= {w[:-1] for w in found if w.endswith("s") and len(w) > 3}
    return {w for w in found if w not in _SKIP and len(w) > 1}


def _keys(t: Thing) -> set:
    return words(t.name) | {w for a in t.asks for w in words(a)}


def _weights(things: Iterable[Thing]) -> dict:
    """Each word's weight: 1 over how many things carry it, so a word one thing has counts most."""
    count: dict = {}
    for t in things:
        for w in _keys(t):
            count[w] = count.get(w, 0) + 1
    return {w: 1.0 / n for w, n in count.items()}


#: The least a thing must score to be the answer: one word only it has, or two shared by a few.
ENOUGH = 0.5


def match(said: object, things: Iterable[Thing] = THINGS) -> list:
    """The things her words ask about, best first: at most two, and two only when they tie. [] when none fits.

    Code only, never the model: each shared word counts 1 over how many things have it; each of a thing's asks whose
    words are all in hers adds 1."""
    things = list(things)
    mine = words(" ".join(sorted(said)) if isinstance(said, (set, frozenset)) else said)
    if not mine:
        return []
    weight = _weights(things)
    scored = []
    for t in things:
        s = sum(weight[w] for w in mine & _keys(t))
        s += sum(1.0 for a in t.asks if words(a) and words(a) <= mine)
        if s >= ENOUGH:
            scored.append((s, t))
    scored.sort(key=lambda x: -x[0])
    if not scored:
        return []
    return [t for s, t in scored[:2] if s == scored[0][0]]


def find(thing_id: str) -> Optional[Thing]:
    return next((t for t in THINGS if t.id == thing_id), None)


def line(t: Thing, can: Callable[[str], bool]) -> str:
    """One thing as she reads it: its name, its steps numbered, and when chat can do it (*can* says the tool is here)."""
    out = [f"{t.name}, by hand:"] + [f"{i}. {s}" for i, s in enumerate(t.steps, 1)]
    if t.page_only:
        out.append(t.page_only)
    if t.tool and can(t.tool):
        out.append(t.chat)
    return "\n".join(out)


def answer(found: list, can: Callable[[str], bool]) -> dict:
    """``how_do_i``'s finished answer: the steps for what she asked, or the names of the things it knows."""
    if not found:
        return {"ok": True, "found": False, "said": KNOWN.format(names=", ".join(t.name for t in THINGS)), "next": NEXT}
    tools = [t.tool for t in found if t.tool and can(t.tool)]
    return {"ok": True, "found": True, "things": [t.name for t in found], "said": "\n\n".join(line(t, can) for t in found),
            **({"tool": tools[0]} if tools else {}), "next": NEXT}


__all__ = ["HOW", "KEY_LINE", "KNOWN", "NAMES", "NEXT", "PIN_LINE", "SCHEMA", "THINGS", "TOOL", "Thing", "WORDS", "answer",
           "find", "line", "match", "words"]
