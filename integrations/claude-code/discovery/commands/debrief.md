---
description: Turn one recorded call into a transcript, takeaways and a follow-up message
argument-hint: [<project>/<session id> | <session id>]
allowed-tools: Read, Glob, Write, Bash(powershell -NoProfile -Command "Get-Content -Raw -Encoding UTF8 -LiteralPath * | Set-Clipboard"), Bash(pbcopy < *)
---

Debrief one recorded call into files in THIS repository, and put a follow-up
message for the other person on the clipboard. Call, if given: $ARGUMENTS

This writes notes for the operator. It is not evidence: never present anything
from a transcript as a finding about customers, and never feed it to the
evidence commands.

**If the `discovery-copilot` server is missing or fails**, stop: do not look for
the call's files yourself. Tell the operator to set `DISCOVERY_COPILOT_HOME` to
their Product Discovery Agent checkout (for example
`setx DISCOVERY_COPILOT_HOME "C:\path\to\discovery-copilot"` on Windows; on
macOS, in `~/.zshrc`, export it and `DISCOVERY_COPILOT_PYTHON="bin/python"`),
then quit Claude Code and the terminal or editor it runs in completely, open
them again and run this command once more.

1. **Find the project.** Use the `<project>/` part of the argument if there is
   one. Otherwise read `.discovery-copilot.json` at this repository's root. If
   neither names a project, call `list_projects` and ask which one, listing the
   paths. Never pick one because its name looks like this repository.

2. **Find the call.** Call `get_transcript` with the project and no session id.
   Take the session id from the argument if one was given. Otherwise take the
   call with the newest `started_at`, but only after checking the list: if no
   call in it has `kind` `interview`, tell the operator that this project's
   interviews are not listed (it has not opted in, see step 3), so the newest
   call shown may not be the call they just recorded, and ask which call they
   mean. Say which call you took (its date, length and `kind`). If its `closed` is false, say the recording did not close cleanly and
   that the transcript's end may be missing, then go on.

3. **Read it.** Call `get_transcript` with the project and the session id. The
   turns are already in speech order: keep that order. Speakers are
   `interviewer` (the operator) and `interviewee` (everyone on the other end).
   An entry `{"marker": "★", "at_s": ...}` between turns is a moment the
   operator marked during the call as worth coming back to: keep it in the
   transcript as `**★ marked**` on its own line, and make sure the takeaways
   cover what was said around each marker.
   If the call is refused with "no transcript-only call with that id in this
   project", the call is an interview and the project has not opted in. Stop,
   and tell the operator that on the Product Discovery Agent side they can add
   `"agent_transcripts": true` to that project's `project.json` to let you read
   its interviews, and what that means: any agent that runs the server can then
   read every call in that project, both sides.

4. **Name the people.** If the transcript does not make clear who the other
   person is, ask once, in one question. Use the operator's first name if you
   know it, otherwise "Me". Mark any name that the transcript may have misheard
   as "(as transcribed)".

5. **Pick the folder and the format.** Use `discovery/` at this repository's
   root if it exists; otherwise ask where the files go. If that folder already
   has a `*-takeaways.md`, read the newest one and its `*-transcript-raw.md`
   pair, and follow their headings, header lines and tone exactly. Otherwise
   use the format below.

6. **Write the transcript** as `<YYYY-MM-DD>-<who>-transcript-raw.md`, where
   `<who>` is a short lowercase slug for the other person or company. A
   `# <What it was> with <who>, <date>, session <id>` title, then one line on
   the source (length, language, call kind, "merged by speaker", and that
   mid-word splits are transcription errors left as they are), then one line per
   turn: `**[mm:ss] <Name>:** <text>`. The time is the turn's position counted
   in the call, as best the turns allow; write the words exactly as returned.

7. **Write the takeaways** as `<YYYY-MM-DD>-<who>-takeaways.md`. With no file to
   follow, use these sections: a first paragraph on what the call was, who was
   on it, its length and language, and the transcript's file name; **Who**;
   **What was said**, by topic; **Commitments**, the operator's and theirs;
   **Open items**; **My reading**, your view, marked as yours. Never state
   something the transcript does not support. Keep quotes short and only where
   the exact words matter.

8. **Draft the follow-up message** to the other person, in the language the
   call was held in, as plain text that pastes into WhatsApp or email: a
   thank-you line, then `*What we agreed*`, `*On me*` and `*On you*`, each as
   short lines, then a closing line with the next meeting if one was set. Only
   what was actually agreed in the call. When the language is written right to
   left (Hebrew, Arabic), start every line that begins with a dash, a digit or
   a Latin word with U+200F (the right-to-left mark), so it lines up when
   pasted.

9. **Put it on the clipboard from a file, never from terminal text.** Terminals
   draw right-to-left text reversed, so text copied from one is reversed.
   Write the message to `<YYYY-MM-DD>-<who>-followup.txt` next to the
   takeaways, then load the clipboard from that file:
   - Windows: `powershell -NoProfile -Command "Get-Content -Raw -Encoding UTF8 -LiteralPath '<path>' | Set-Clipboard"`
     (the whole PowerShell script in double quotes: Claude Code's shell on
     Windows is Git Bash, which would otherwise take the `|` as its own pipe)
   - macOS: `pbcopy < '<path>'`

   Tell the operator the message is on the clipboard, ready to paste.

10. **End** with the three file paths and, in one line, anything in the call
    they should check (a name you were unsure of, a time or date said twice
    differently, a commitment that was left vague).
