# Product Discovery Agent

Your discovery process, run by an agent: prep before each customer interview,
the right follow-up question during it, and synthesis into one opportunity
solution tree after it.

Free and open source (MIT). Windows. English and Hebrew.

![During the call, the coach suggests a follow-up question](docs/images/overlay.gif)

## What it does

**Before the call.** `prep` lists what you still don't know: hypotheses no
interview has settled, the holes in your opportunity tree, guide questions you
never get to, and topics people keep raising that you never asked about. Each
one comes with a question to ask.

**During the call.** A small window sits on top of your video call. It shows
the next question in your guide and, when the interviewee says something worth
digging into, the follow-up to ask. A second pass drops any suggestion that
leads, pitches, or fishes for compliments (the Mom Test rules). You can skip a
guide question that already got answered, and hide, mute or turn off the coach
at any point; all of it shows up in the reports afterwards. What is said while the
coach is off never goes to the AI model during the call, not even after you turn
it back on (commands you run afterwards, such as `extract`, read the whole
transcript), and you step through the guide by hand: mark a
question asked, or skip it if it got answered anyway. After you turn it back
on, you can still mark the question on screen asked, until that question moves
on (the coach ticks a question, or you skip or mark one). **record only** in the
project list starts a call that way from its first second. Speech still goes to
the transcription service with the coach off.

**After the call.** Each interview becomes short claims, each tied to the
moment it was said. Across interviews they build one opportunity solution tree
(Teresa Torres's method): your outcome at the top, the needs you heard under
it, the solutions under those. Code counts how many interviews back each node;
the model only proposes the structure.

![The opportunity tree in the hub](docs/images/tree.gif)

The hub marks what each interview changed on the tree: ▲ stronger, ▼ weaker,
◆ mixed. Click a node for the claims behind it and the next story to ask for.

![A node's details: why it is stronger, and what to ask next](docs/images/tree-card.png)

## Install

Windows 10 or 11, with **Python 3.12** (newer versions are untested; get it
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

**After updating** (`git pull`), run
`.venv\Scripts\python.exe -m pip install -r requirements.txt` again: a new
version can need a new package (the tray icon does).

## Use it

Run each command as `.venv\Scripts\python.exe -m app <command>`.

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
   opens with a short loading banner, no console window), pick a project, and
   record. `start-overlay.bat` does the same with a visible console. The
   overlay stays in the Windows tray between calls. While recording, `▁`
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

## What it costs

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

## From Claude Code

The `discovery` plugin lets Claude Code, in your product's own repository,
answer questions from the interviews with citations, draft hypotheses and
interview questions, and rebuild the tree.

```
setx DISCOVERY_COPILOT_HOME "C:\src\pda"
claude plugin marketplace add "C:\src\pda\integrations\claude-code"
claude plugin install discovery@discovery-copilot-local
```

Restart Claude Code, then run `/discovery:link-discovery <project>` in your
product repository. After that: `/discovery:evidence <question>`,
`/discovery:interview-gap`, `/discovery:synthesize`.

## Privacy

You are recording other people. Get their consent before you start. Call audio
goes to Soniox for transcription; transcript text goes to Anthropic, or to a
model you host yourself. Everything else stays in this folder on your machine.
The full list of what is sent where is in the
[guide](docs/GUIDE.md#privacy-consent-and-data-flows).

## Not ready to install?

[Version 0](docs/version-0.md) is the same process as one prompt and a
checklist.

## More

- [The full guide](docs/GUIDE.md): every command, setup, importing recordings,
  troubleshooting.
- Every command has `--help`.
- [Security](SECURITY.md) · [License: MIT](LICENSE)
