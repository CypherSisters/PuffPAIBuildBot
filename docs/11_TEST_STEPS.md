# Your tenth BuildBotv2 test

For the owner. 2026-11-01, for the test10 branch, re-cut from main after `24089c34`. This is the test that has to pass before v2 goes public. Part 1 still matters most.

Part 1 is the heart of it, and most of that is waiting. The rest can come in any order. Use your bot as you normally would, and skip what you don't care about.

## Approved, but not built

PROPOSED. Please don't count these as bugs.

- **A quick way to start a zone provider:** `puffpai new provider` and `puffpai check --floor`.
- **Your private GitHub projects.** Public ones are offered first. Private ones aren't pulled yet.
- **Removing a file you sent from a phone.** Sending the same name again replaces it. There's no way to delete it yet.
- **A native window on Linux and Mac.** They get the same page in Chromium or Chrome's app mode for now, as you chose.

Search by meaning is built (D187), off until you turn it on. On Knowledge, the Indexing tile says "Search by meaning: off" with Turn on, which downloads a small model (qwen3-embedding:0.6b, about 0.6 GB) after its own Yes. Then a question finds a passage that shares none of its words. It has been run on this PC's model, not yet by you.

Waiting until after the release, as you chose: a wake word, routines and reminders, making an app from found code, pictures and Excel in knowledge, live cards, the Smart Home page, thumb-drive export, the page tour, looks from your own words. Moved to v3: upgrading a bot in place, a vault in a folder you choose, the store submit flow.

Voice is built (D190), off until you turn it on. Settings, Voice, Turn voice on: one card with your PIN names the download (about 170 MB in all, from PyPI, alphacephei.com and huggingface.co); the Bridge must be open. Then press the microphone in the chat, speak, press it again: your words appear and are sent. Turn on Read answers aloud to hear every answer. A spoken round trip ran on this PC; a person speaking into the window has not been tried yet.

## Built, but not proved

Nobody has done these for real, so your run is the first check.

- **A real company's model** doing Part 1's reasoning and finding. It all ran on a stand-in.
- **A phone or a browser on another device.** One real run so far: the window on your PC reaching your bot on the Orin.
- **The PIN asked right in the setup window.** It has never run at a real terminal.
- **A real brain** reading a pinned document, showing a highlighted fix, or using Office, your programs or a chat command.
- **Home Assistant** talking to your bot.
- **The five newest pieces,** in Part 8. Nobody has run these for real: the no-vault switch with a real brain (D146), a key from a real second computer (D147), a real move with its list (D148), a skill on your Orin's model (D149), and a real restart with the window open (D150).
- **A Toolsmith plan card doesn't yet say a program asked.** Any other Yes card a key raises names the key. A plan card from a key's turn looks like one from you.
- **The new Windows installer (D145).** The Ollama download and its start line have never run. If Ollama is already running here, as it is on this PC, you won't touch that part either. Since this change, a real `-WindowFor` install has only had a dry run.
- **Mac:** it installs, starts and stops on GitHub's Mac machines (Apple silicon), and its tests pass there. It has not had setup with a model, a real app added, the window on a screen, or a Toolsmith try. No person has used it on a Mac yet. **Jetson:** one install, in a container, on your Orin. **A Linux desktop's window:** only in a container with a virtual screen.

## Before you start

- Stop test9 if it's still running: double-click `Stop BuildBot.cmd` in `C:\PuffPAI-test9\BuildBotv2`. Your test9 files stay.
- Docker Desktop running, and Ollama on this PC (port 11435, with qwen3.5:9b and gemma3:4b).
- Your cloud key and your GitHub key.
- A new bot name, `test10`, and a new folder, `C:\PuffPAI-test10`.
- If Python, Node.js or Ollama is missing, the installer's first offer lists what it would download. Nothing goes system-wide: it all stays in one folder of its own, with no administrator. `-DryRun` shows each step and changes nothing.

## Part 1: Setup and Toolsmith (D142, D143, D121, D124, D135)

1. In PowerShell:
   ```
   git clone -b test10 <your BuildBotv2 checkout> C:\PuffPAI-test10\BuildBotv2
   ```
   ```
   powershell -NoProfile -ExecutionPolicy Bypass -File C:\PuffPAI-test10\BuildBotv2\install.ps1 -Bot test10
   ```
2. **Setup, in the terminal.** Yes to the three system parts, Enter for the brain, your PIN twice, the recovery code, Enter for the data folder and for books and downloads, 1 for the Bridge. Pick your cloud company for Toolsmith, and save your GitHub key.
3. **Your goal.** Use your writing editor goal again, word for word, so you can compare with test9, where it found nothing to build.
4. **No job left out.** Every job on the plan should have been looked at. On your Orin, three of six were never searched. A job with nothing yet should say Toolsmith looks further after your Yes.
5. **The plan card, then its own cards (D189).** On Builder, read the plan card, then say Yes. Under it wait up to three more cards, each with its own Yes and No and nothing picked: "May I try these on your computer?" (the found apps and where each comes from), "May I write apps for the jobs nothing ready-made fits?" (your company, and your spending cap) and "Add these from the PuffPAI store?" (when the plan has store apps, or the build may add some while it builds). A kind with nothing in it has no card. The build starts after your last answer.
   - "The pages it reads and the names of what is on your bot go to" your company "too."
   - "Toolsmith looks further, and may try" a few named apps. That is a list of places to start, not a fixed order. Trying them is the tries card's Yes, not the plan's.
   - If a job shares a word with one of your own GitHub projects or stars, it says "From your GitHub:" and names them.
   - Try a No on one card once (for example the tries card): the others still go on, and the apps on it say "Not tried: you said No to trying found apps."
6. **Let the vault lock.** It locks after 5 minutes idle, so it probably will during the build. The setup window should ask for your PIN right there. Type it, or press Enter to skip. The window should say how to unlock, and say it again every 5 minutes, so it never just goes quiet. You should not need a second terminal.
7. **The reasoning, while it builds.** Each job's line should say "In order to do this, I need: a, b and c." Does the list make sense for the job?
8. **Finding beyond GitHub.** Does it read lists and other sites, not only match key words on GitHub? Tell me if it still only looks at GitHub.
9. **What a job can end as.** Your goal may not bring out all of these. If it doesn't, try a second goal, like "check my writing for grammar mistakes" or "a small page that tracks my word count each day".
   - **A free site:** "A free site does this, nothing installed." The address is plain text, not a link.
   - **An app it found after your Yes:** trying it asks nothing more (your Yes on the tries card covers it), and keeping it takes its own card.
   - **A small app it built (your Yes on the make card):** its own card, titled "Built by Toolsmith". It opens in a new tab.
   - **A kept service with no page:** "... runs as a service your bot can use, with no page". This is the grammar checker test9 threw away. Ask the chat to use it.
   - **Nothing:** "No app does this yet, but your library has some reading on this", never "working" or a green check.
10. **The Done screen.** Setup should end with the sign-in link, one line that says to turn on Your home network in Settings to use it from your phone (it starts off, D168), and how to get a new code. It should give no code or address for another device. Your browser should never land on a pair screen with nothing to tell you why.
11. **Your cap.** Note what the build cost. Nobody has measured this with a real company.

## Part 2: Your documents (D125, D126, D127, D140)

Open Knowledge. Your documents is the one place for these.

12. **Add your documents.** At the top of Your documents, press Add documents and choose your Word novel and one or two more files. It says "Reading 1 of 3" as it goes, then one line per file under the button. On the novel's row, tick Name it in every chat. Then, in a new chat, ask about it without naming where it is. A long book is read over several messages.
13. **The bot suggests, and doesn't write.** Ask it to check a passage in your novel. It should show a card with the words highlighted where they sit, the words around them, its suggested wording and why. Your file should not change.
14. **Asking it to change your file.** Ask it to fix a document. With the setting off it should say it can't, and offer the fix instead. Settings, Changing your documents, says "Off until you turn it on". Leave it off unless you want to try it. If you do, try it on a copy.
15. **Word and PDF in a linked folder.** Press Add a whole folder and choose one holding a `.docx`, a `.pdf` and something it can't read, like an old `.doc`. The row should say what it read and what it couldn't. Ask about the Word file.
16. **Send to an app.** On Knowledge, use Send to... on a document. Or ask in chat, like "add my novel to Document search". The row says the app gets the whole file, private details included.

## Part 3: Office files and books (D136)

17. **Add Office.** Apps, PuffPAI store, Office. Open the Bridge first: with it closed the add fails and only says to see its log. Close it again afterwards.
18. **Make files.** In chat, ask for a Word document, a spreadsheet and a few slides. They land in My files, and Knowledge's Made by your bot tile has Open.
19. **Books on Knowledge.** Read one. Use Find books, which costs nothing and downloads nothing before your Yes. Remove one, and the button asks once more. Drop a `.zim` in the knowledge folder and press Look for new ones now.

## Part 4: Chat runs things (D138)

20. **A command.** Ask the chat to list a folder. The card shows the exact command and folder, one Yes each, and it runs as you.
21. **Your own programs.** On Developer, open A program on this computer and find the box that says "ffmpeg, or the program's full path". Add a command line program, like `git`, and tick Always allow this program. Ask the chat to run `git --version`. It should run with no card. Add a desktop program, like Notepad, and ask the chat to open it. It asks once. Then press Look at this computer (D208): a list of your programs and tools, none ticked; tick two and press Add the ticked ones. Ask the chat "what programs are on my computer?" or type /programs (D207): it names only the ones you added. While a build runs, type /builds or ask the chat what it is doing (D213).
22. **Search.** Apps, PuffPAI store, Web search. Then ask the chat something from Wikipedia. It searches Wikipedia only, with no key, and isn't there until you add it.

## Part 5: Another device (D130, D134, D139)

Any phone or computer on your home network. The first time BuildBot listens, Windows may ask whether to allow Python through its firewall: choose Allow for private networks.

23. **Pair.** On the bot's computer, open Settings, Your home network. It should say Off, with a line beside Turn it on saying what it means: other devices can reach the bot after you pair them, a paired device can do everything you can, and the connection is not encrypted. Press Turn it on, then Show a pairing code. On the other device, open one of the addresses it lists and type the code. For a new code, double-click `Sign in a browser.cmd`, or use Settings, Your home network, Show a pairing code. You should see the Desktop.
24. **It gets everything.** Unlock the vault with your PIN from there, answer a card, change a setting. A device that isn't paired should see only the pair screen.
25. **Send a file from it.** Knowledge, Add documents, one or more `.txt`, `.md`, `.docx` or `.pdf` files. Each gets its own line saying what happened, and its row says it is a copy. Ask about one from the bot's computer. Remove asks once, then deletes that copy.
26. **The window on another Windows computer.** If you have one, clone there and run this with the address from the Done screen. It installs only the window, with no bot:
    ```
    powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1 -WindowFor http://<address>
    ```
27. **Remove a device.** Settings, Paired devices, Remove. That device should go back to the pair screen. Try it with the window open too, which nobody has tried.

## Part 6: For developers (D133, D137)

Open `Chat with BuildBot.cmd`, or the Terminal in the window.

28. **Slash commands.** Try `/agents`, `/outside`, `/keys`, `/prove`, and `/brain` with a model you already have. Settings, The brain, Use this does the same.
29. **Commands.** `puffpai` isn't on your PATH, so in PowerShell, say which bot once and use its full path:
    ```
    $env:PUFFPAI_BOT="test10"
    ```
    ```
    C:\PuffPAI-test10\BuildBotv2\.venv\Scripts\puffpai.exe where
    ```
    Try `where`, `chat --once "hello"`, and `new tool my-tool` in a folder you don't mind. Each Developer page's Commands to paste lists more.
30. **Your own code, with no manifest.** Developer, A folder of your code, with a small app of yours that has no `puffpai.json`. It should work out how it starts, show the Yes card, and open in your browser. A folder with nothing to say how it starts is told so.
31. **A program key.** The same way, run `apikey new`. It shows the key once. Then, with your key in place of `KEY`:
    ```
    curl.exe http://127.0.0.1:8420/openai/v1/models -H "Authorization: Bearer KEY"
    ```
    That should answer. The same key on `/v1/model` should be refused with one plain line. Use `apikey revoke` when you're done. If you use Home Assistant, its OpenAI conversation integration takes that address and the model `puffpai`.
32. **Your own tool server.** Only if you have one: Developer, Brain, Add my own tool.

## Part 7: Stop, two bots, and moving a bot (D122, D129, D141)

33. **Stop during setup.** On a throwaway bot name, double-click `Stop BuildBot.cmd` during setup. It should say "BuildBot stopped." Starting again goes on from your finished steps.
34. **Two bots.** Leave test10 running. In PowerShell:
    ```
    powershell -NoProfile -ExecutionPolicy Bypass -File C:\PuffPAI-test10\BuildBotv2\install.ps1 -Bot test10b
    ```
    You should never be asked for a port. Its launchers are in `C:\PuffPAI-test10\BuildBotv2\bots\test10b\`. Use both at once. Signing in to one should not sign you out of the other. They share one Ollama, so one may wait while the other answers.
35. **Move a bot.** On test10, Settings, Move this bot to another computer, into an empty folder. Look through that folder: no vault, keys, chats or documents. Then make a new bot from it, on this computer:
    ```
    powershell -NoProfile -ExecutionPolicy Bypass -File C:\PuffPAI-test10\BuildBotv2\install.ps1 -Bot test10c -From <that folder>
    ```
    It should keep the name, look and who your bot is, ask only the brain, the vault, the Bridge and Toolsmith's model, and tell you what to link, pin and find again.

## Part 8: The newest pieces (D146 to D150)

36. **No vault for this document (D146).** On Knowledge, turn on Name it in every chat on your novel's row. It then has a switch, "No vault for this document". It's off by default and covers only that document. Turn it on, lock the vault, and ask about the book. It should read the same as with the vault open, with nothing from it held. Turning off Name it in every chat drops the switch.
37. **A key from another computer (D147).** Run `apikey new --label "my test"` as in step 29. It prints the addresses to use. On another computer on your home network, in Command Prompt, use the `/openai/v1` address it gave and your key:
    ```
    curl http://<address>/openai/v1/chat/completions -H "Authorization: Bearer KEY" -H "Content-Type: application/json" -d "{\"messages\":[{\"role\":\"user\",\"content\":\"run a command that lists my Documents folder\"}]}"
    ```
    A Yes card should appear on your bot saying "A program asked for this, using your key "my test". It did not come from your own chat." Say No. The same key should be refused anywhere else, and a browser that isn't paired still gets only the pair screen. Use `apikey revoke "my test"` when you're done.
38. **Getting things back after a move (D148).** On test10c from step 35, Knowledge shows "Recommended for this bot": the apps and books it came with that aren't here yet. Nothing downloads until you say. Use Add on an app and Find it on a book, each with its normal Yes. A row leaves the list once that thing is here.
39. **A skill does what it says (D149).** Apps, PuffPAI store, Daily briefing. Then ask "give me my morning briefing". The bot should follow the skill's shape: the date, then whatever your apps can tell it. This failed silently before, and every skill did nothing. Try the same on your Orin if you can, because it has only been asked of small models on this PC.
40. **Restart with the window open (D150).** With the window open on another device, stop and start BuildBot on the bot's computer. Wait a few seconds, then open an app's page there. It should draw with no reload. A page that went blank while the bot was down stays blank until you open that tab again.

## Connect: Toolsmith makes the link (D243)

Each way works in chat on your own device and on Developer, under "Connect what you already have", the Connect row. Toolsmith never downloads or installs the thing itself: you install it, then ask. Every step waits on its own card, with Yes and No. Built and tested with stand-ins only; nobody has run these for real.

41. **Something in the store.** Open the PuffPAI store in Builder once, so your bot has its list. Then in chat: `connect weather`. You should see the store's Weather item's normal install card, and nothing on your computer is looked at first. Say No: nothing is added.
42. **A tool server you start with a command.** Install a small MCP server yourself first, for example in PowerShell: `pip install mcp-server-time`. Then open a NEW PowerShell window and type `mcp-server-time --help`. If it prints its help, it is on your computer by its name. If PowerShell says it is not recognized, pip put it in a folder that is not on your PATH. Then give its whole path instead (pip names that folder in a warning when it installs), only if that path has no spaces in it; for a path with spaces, use Developer, Add my own tool, "A program on this computer", where the program is its own box. A program in Downloads or a temp folder is refused. Say the command last in your message, as typed. Then in chat: `connect the time tool server, its command is mcp-server-time`. Or on the Connect row, pick "A program I run by name", type `Time` as what, and `mcp-server-time` in the command box, then press "Connect". A card should name the exact program it will start, and say it runs as you. Say Yes. In chat, then say `go on`: the reply should name the tools it now has (like get_current_time). On the row, the next step runs by itself after your Yes there (if you said Yes on Your turn instead, press "Go on"). Then ask "what time is it in Tokyo?".
    - If the program is not there, you should see: "I could not find mcp-server-time on this computer. Install it yourself, then ask again."
    - Try `connect the time tool server, its command is npx -y @modelcontextprotocol/server-time`. It should say "Connect links a tool server by its own program name. For one that runs through npx, use Developer, Add my own tool.", and no card appears. The same for python, node, uvx and the like. Add my own tool still takes those.
    - Try `connect the time tool server, its command is not-a-real-server`. It should say "I could not find not-a-real-server on this computer. Install it yourself, then ask again."
43. **A tool server at an address on this computer.** If you have one running (an MCP server at `http://127.0.0.1:<port>/mcp`), say `connect my <name> on port <port>`. First the look's card ("May your bot look at ..."), then a card that lists its tools and its address. Yes adds it as your own tool server, and the reply names its tools. It then shows in Developer, Brain, Add my own tool. Say No on that card once: nothing is added.
44. **A notes folder.** First link it: Knowledge, Add a whole folder, for example `C:\Users\<you>\Documents\Notes`. Then in chat: `connect my notes, the folder is C:\Users\<you>\Documents\Notes`, or on the Connect row pick "A folder of files" and paste the path. The card should name that folder and say read only. Say Yes, then Yes on its install card. Ask "which notes do I have?" and "read my shopping list note". This works with the model on this computer; no company is asked.
    - Try a folder you did not link: it should tell you to link it first. Try `C:\`, your vault or your whole user folder: each is refused in one line, and no card appears.
45. **A program with a web API on this computer.** With ComfyUI (or another local program) running, say `connect my ComfyUI` (it is in the store: its install card shows), or for another program `connect <name> on port <port>`. With the model on this computer for Toolsmith, after the look it should say in one line where it found the API, that writing it needs a company's model, how to turn one on (Settings, Toolsmith's model) and what would be sent. With your company picked, a card names the company first.
46. **From a plan's "worth a look".** Ask Builder for something no store app does. If the plan lists apps worth a look, the card says once: "Toolsmith does not install outside apps. Install one yourself, then say: connect <its name>. Toolsmith writes the link to it." Say `connect <one of those names>`: for a tool server it asks for its command, for anything else its port. Nothing is downloaded.
47. **Not you, no connect.** A program using a key (step 37's curl) asking to connect a folder or a command should be told that connecting is only for you, and no card appears.

## Rough edges we know about

**Toolsmith.**
- An API, a skill or a tool server it finds isn't installed. The job says "not working yet" with a link for you to add by hand.
- A free site counts on the model's word and one read of its page.
- A small local brain may not pick a kept service, so it reads "not counted as working".
- A long try can reach your cap with little to show for it.
- If the vault locks again, it asks again. The 5 minute lock itself hasn't changed.
- A build of only library jobs has no Check again, and "The details" can still say working.

**Documents.**
- A novel's made-up addresses and birthdays may be held in your vault as private details, unless you turn on No vault for this document. Names are not.
- With that switch on, a key or real detail pasted into that document is read like any other word. The bot's answers and what you type still go through the chat's check, so a quoted detail can still be held in the saved chat.
- Pin takes any file with the right ending, even one in a private system folder, so choose with care.
- The highlight card doesn't survive a reload. The bot's quote in its answer does. The side pane doesn't show documents yet.
- Document search keeps its own copy of what you send it.

**Office.**
- A private detail goes into a file as its vault mark, not the real value, and the answer says so.
- Replacing text in a Word paragraph drops its bold or italics.
- Excel and PowerPoint files aren't read into your knowledge.

**Program keys.**
- Any program holding a key can read your pinned documents, get real values with the vault open, use your tools and raise Yes cards. Key use isn't logged. A stream already running finishes after you take its key back.
- There's no TLS on your home network. At most 8 key turns run at once there, and the next is told busy. Wrong keys share a limit with wrong pairing codes.

**Skills.**
- A model that doesn't read the skill just ignores it, with no fallback. Small models follow a skill loosely, and `llama3.2:1b` gives poor answers with or without one.

**Moving a bot.**
- The Recommended list stays until everything on it is here, with no way to dismiss it. Articles Toolsmith read from Wikipedia or Gutenberg aren't carried.

**Another device.**
- There's no TLS, so what you do travels in plain text on your home network.
- It works on your home network only. A VPN address, like Tailscale's, is turned away.
- Apps Toolsmith adopted stay on the bot's computer.

**Chat and programs.**
- A command you say Yes to runs as you, outside the Bridge. A batch file always asks.
- The window can show a model's raw reasoning if a model puts it in its answer. The one model we saw doing it is fixed.

**Two bots.** A long answer on a small model can hold Ollama and stall the other bot. Three bots at once answered, but took about 40 seconds each against 7 alone.

**Apps.** Removing an app doesn't stop its Docker containers yet.

## Clean up afterwards

- Keep test10 and test9 until we have read your notes.
- For test10b, test10c or a throwaway bot, set `$env:PUFFPAI_BOT` to its name as in step 29, then run `uninstall` the same way. It removes that one bot, asks about its vault first, and leaves the code folder and any folder you linked.

Nothing leaves your computer without your consent.

Tell me what surprised you, what was slow, and any words that didn't make sense.

Cypher Sisters. puff puff pass.
