<h1 align="center"><img src="docs/images/arcade/hero.svg" alt="Product Discovery Agent" width="100%"></h1>

<p align="center"><b>Your discovery process, run by an agent:</b> prep before each customer interview,
the right follow-up question during it, and synthesis into one opportunity
solution tree after it.</p>

<p align="center">Free and open source (MIT). Windows, and macOS (experimental). English and Hebrew.</p>

<p align="center"><img src="docs/images/overlay.gif" alt="During the call, the coach suggests a follow-up question" width="100%"></p>

<h2><img src="docs/images/arcade/h-what-it-does.svg" alt="What it does" width="100%"></h2>

<p align="center"><img src="docs/images/arcade/levels.svg" alt="Level 1, before the call. Level 2, during it. Level 3, after it." width="100%"></p>

**LEVEL 1 · Before the call.** `prep` lists what you still don't know: hypotheses no
interview has settled, the holes in your opportunity tree, guide questions you
never get to, and topics people keep raising that you never asked about. Each
one comes with a question to ask.

**LEVEL 2 · During the call.** A small window sits on top of your video call. It shows
the next question in your guide and, when the interviewee says something worth
digging into, the follow-up to ask. A second pass drops any suggestion that
leads, pitches, or fishes for compliments (the Mom Test rules). Those
interviewing rules are built into the coach, so you don't need to add
interviewing guides yourself: what you add is about your product. You can skip a
guide question that already got answered, and hide, mute or turn off the coach
at any point; all of it shows up in the reports afterwards. What is said while the
coach is off never goes to the AI model during the call, not even after you turn
it back on (commands you run afterwards, such as `extract`, read the whole
transcript), and you step through the guide by hand: mark a
question asked, or skip it if it got answered anyway. After you turn it back
on, you can still mark the question on screen asked, until that question moves
on (the coach ticks a question, or you skip or mark one). Speech still goes to
the transcription service with the coach off. On the **NEW CALL** picker, the
**Just transcript** switch records a call that is not an interview (sales,
partner) with no coach, keeps it out of the research results, and lets Claude
Code read it through MCP `get_transcript`.
The panel shows whether both sides are heard (a **You** and a **Them** meter and
one word, **● live**, or the problem in plain words with what to do), and the last
lines of the transcript, so you never need a browser tab open during the call. On
a call that is not an interview, **★ Mark this moment** bookmarks a moment for
later. From the panel's **⋯** menu, **Share the call's tab ›** lets you share the
Meet or Zoom tab so the call keeps a still of it whenever the picture changes, for
Claude Code to look at later.

**LEVEL 3 · After the call.** Each interview becomes short claims, each tied to the
moment it was said. Across interviews they build one opportunity solution tree
(Teresa Torres's method): your outcome at the top, the needs you heard under
it, the solutions under those. Code counts how many interviews back each node;
the model only proposes the structure.

![The opportunity tree in the hub](docs/images/tree.gif)

The hub marks what each interview changed on the tree: ▲ stronger, ▼ weaker,
◆ mixed. Click a node for the claims behind it and the next story to ask for.

![A node's details: why it is stronger, and what to ask next](docs/images/tree-card.png)

<h2><img src="docs/images/arcade/h-install.svg" alt="Install" width="100%"></h2>

It runs on Windows and macOS. They are not identical yet: the table after
the two installs lists what differs on a Mac.

**Windows** 10 or 11, with **Python 3.12** (newer versions are untested; get it
from python.org).

```
git clone https://github.com/Odiph/product-discovery-agent C:\src\pda
cd C:\src\pda
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m app setup
```

`setup` checks the install and adds a desktop and Start-menu icon that opens
the overlay.

**macOS** (experimental: the microphone and a virtual call device are
tested, a full recorded interview and BlackHole itself not yet), with Python
3.12 from python.org, or Homebrew's with `python-tk@3.12`:

```
git clone https://github.com/Odiph/product-discovery-agent ~/pda
cd ~/pda
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m app setup
```

`setup` checks the install, Tk included, and points you to
`start-overlay.command`.

**What differs on a Mac**

| | Windows | macOS |
|---|---|---|
| Commands | `.venv\Scripts\python.exe -m app <command>` | `.venv/bin/python -m app <command>` |
| Opening the overlay | the desktop or Start-menu icon `setup` adds, or `start-overlay.bat` | double-click `start-overlay.command` in Finder (drag it to the Dock); its Terminal window is the log |
| Between calls | the overlay waits in the tray | no tray icon yet: Escape quits the overlay |
| The other side of the call | recorded from what your speakers play, nothing to set up | needs the free BlackHole audio driver and a one-time Multi-Output Device: three steps in [the guide's macOS section](docs/GUIDE.md#macos) |
| Microphone | works as is | the first recording asks permission for the app you started it from; refused, it records silence, not an error |
| Claude Code plugin | yes | not yet: the plugin starts its server from the Windows `.venv\Scripts` path |

**After updating** (`git pull`), run
`.venv\Scripts\python.exe -m pip install -r requirements.txt` again
(`.venv/bin/python -m pip install -r requirements.txt` on a Mac): a new
version can need a new package (the tray icon does).

<h2><img src="docs/images/arcade/h-use.svg" alt="Use it" width="100%"></h2>

Run each command as `.venv\Scripts\python.exe -m app <command>`
(`.venv/bin/python -m app <command>` on a Mac).

Try it first on mock data: `demo --yes` loads 12 invented interviews for
Shmuber Eats, a fictional grocery delivery app, already processed. It needs no
key and makes no API call. Then `missed --project shmuber-eats-demo --group model`
shows what the interviewer kept walking past, and `prep --project shmuber-eats-demo`
what to ask next time.

1. Copy `.env.example` to `.env` and add `SONIOX_API_KEY` (speech to text)
   and `ANTHROPIC_API_KEY` (the coach).
2. `author`: write the interview's brief, your question guide,
   and your hypotheses. A hypothesis can't be saved without what would prove
   it wrong.
3. `precheck`: confirm both sides of the call have sound.
4. Double-click the **Product Discovery Agent** desktop icon `setup` adds (it
   opens with a short loading banner, no console window), click **NEW CALL**,
   pick a project (or **+ New project**), and hold **● HOLD TO START** until the
   bar fills; stop by holding **■ HOLD TO STOP**. The call-done card that follows
   can file the call under another project and copy a `/discovery:debrief`
   command for Claude Code, which writes the call's transcript, takeaways and a
   follow-up message. `start-overlay.bat` does the same with a visible console.
   The overlay stays in the Windows tray between calls. On a Mac, double-click
   `start-overlay.command`; there is no tray, so Escape quits. While recording, `▁`
   folds it into a small pill that shows the timer and one health light.
5. Afterwards: `extract --all --yes` pulls the claims,
   `synthesize --yes` rebuilds the tree (run it without `--yes` first to see the cost;
   `extract` ends by naming this step, and `standing` and the hub say when the tree
   leaves out newer interviews), and `hub` opens the review page.

Already have recordings or transcripts? `import <file-or-folder>`; for a
transcript, add `--me <your speaker name>`. A recording needs the voiceprint
model first (`fetch-voiceprint-model`, once): without it `import` refuses
before uploading anything, unless you pass `--no-voiceprint`. Then
`confirm-speakers <session>` shows who said what. If a stretch is the wrong
way round, fix it with `--swap-range mm:ss-mm:ss`, `--set-turn
<seq>=interviewer|interviewee` or `--interviewer-label <label>`, and confirm with
`--confirm`. Confirming deletes the audio, unless you add `--keep-audio`. While
the audio is kept, `--undo` takes the confirmation back, and
`--delete-audio` deletes it once the roles are right (`extract`, `standing` and
`prep` remind you of every session still holding its recording). Facts
extracted from a session whose confirmation was undone, or re-confirmed with
other roles, are hidden everywhere until `extract <session>` replaces them;
`standing`, the hub and MCP `list_projects` say which, and the command. The
[guide](docs/GUIDE.md#importing-past-interviews) has the details.

<h2><img src="docs/images/arcade/h-cost.svg" alt="What it costs" width="100%"></h2>

You pay the two services with your own keys; this tool charges nothing.

- **Transcription (Soniox)** is billed by the minute of audio: for the whole
  of every recording, whatever the coach is doing, even with it off. Also for
  `import` of a recording, `diarize-after` and `precheck`.
- **The live coach (Anthropic, or another provider you point it at)** is
  billed while it is on or muted (muted still runs it): a suggestion cycle
  after the interviewee speaks, and a check of each of your own turns against
  the script. **Off** sends nothing to the model. A recording starts the way
  you last left the coach; unfiled ones start off until you first turn it on.
- **After the call**, these call the model: `extract`, `synthesize`,
  `coverage`, `critique-questions`, `kb` digest, `prep --draft`, and
  `missed` / `themes` with `--group model`. Most show what they would send and
  run only with `--yes`; check a command's `--help` before running it.
- Free (local files only): `demo`, `hub`, `tree`, `render`, `export`,
  `forget`, and `prep` / `missed` without the options above.

The guide has the measured per-interview cost of each coach model
([Pointing the coach at a different model](docs/GUIDE.md#pointing-the-coach-at-a-different-model)).

<h2><img src="docs/images/arcade/h-claude.svg" alt="From Claude Code" width="100%"></h2>

The `discovery` plugin lets Claude Code, in your product's own repository,
answer questions from the interviews with citations, draft hypotheses and
interview questions, and rebuild the tree. Windows only for now: on a Mac
its server would not start, because it is launched from the Windows
`.venv\Scripts` path.

```
setx DISCOVERY_COPILOT_HOME "C:\src\pda"
claude plugin marketplace add "C:\src\pda\integrations\claude-code"
claude plugin install discovery@discovery-copilot-local
```

Restart Claude Code, then run `/discovery:link-discovery <project>` in your
product repository. After that: `/discovery:evidence <question>`,
`/discovery:interview-gap`, `/discovery:synthesize`.

<h2><img src="docs/images/arcade/h-privacy.svg" alt="Privacy" width="100%"></h2>

You are recording other people. Get their consent before you start. Call audio
goes to Soniox for transcription; transcript text goes to Anthropic, or to a
model you host yourself. Everything else stays in this folder on your machine.
The full list of what is sent where is in the
[guide](docs/GUIDE.md#privacy-consent-and-data-flows).

<h2><img src="docs/images/arcade/h-v0.svg" alt="Not ready to install?" width="100%"></h2>

[Version 0](docs/version-0.md) is the same process as one prompt and a
checklist.

<h2><img src="docs/images/arcade/h-more.svg" alt="More" width="100%"></h2>

- [The full guide](docs/GUIDE.md): every command, setup, importing recordings,
  troubleshooting.
- Every command has `--help`.
- [Security](SECURITY.md) · [License: MIT](LICENSE)

<p align="center"><a href="https://github.com/Odiph/product-discovery-agent/stargazers"><img src="docs/images/arcade/footer.svg" alt="Game over? Star the repo to continue" width="100%"></a></p>
