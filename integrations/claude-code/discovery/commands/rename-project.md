---
description: Rename a Product Discovery Agent project everywhere it is named. Use when the operator says their company, product or project has a new name, or is no longer called what a discovery project is called
argument-hint: <current project path> <new name>
allowed-tools: Bash(printenv DISCOVERY_COPILOT_HOME)
---

A company, product or project has a new name: carry it through the Product
Discovery Agent. What the operator said, if given: $ARGUMENTS

1. **Find the project.** Call `list_projects` and find the one that has the old
   name. If more than one could be it, or none is, show the paths and ask. If
   they only mentioned the new name in passing, ask first whether they want the
   discovery project renamed too.

2. **Find the checkout.** Read `DISCOVERY_COPILOT_HOME` with the Bash tool, exactly
   `printenv DISCOVERY_COPILOT_HOME`, and use that folder. Only if it is not set, use
   the current folder when it has `app/rename_cli.py`. If neither applies,
   stop and say how to set it: `setx DISCOVERY_COPILOT_HOME "C:\path\to\discovery-copilot"`
   on Windows, or on macOS
   `export DISCOVERY_COPILOT_HOME="/path/to/discovery-copilot"` in `~/.zshrc`, then
   quit Claude Code and its terminal and open them again. If the folder has no
   `app/rename_cli.py`, the app there is too old: say so and stop. Stay in the current folder: with the
   Bash tool, and `<checkout>` replaced by that folder (forward slashes, quotes kept), every
   `python -m app` below is run as

   `PYTHONPATH="<checkout>" "<checkout>/.venv/Scripts/python.exe" -P -m app`

   (on macOS, `.venv/bin/python`). Keep the `-P`: without it, Python would run
   an `app` folder of the current repository instead.

3. **Show the plan.** Run `python -m app rename-project <project> "<new name>"`
   WITHOUT `--yes`. It changes nothing. Show the operator what it prints and ask
   for their OK. If the new name is not in Latin letters, ask for a short folder
   name and add `--folder <name>`. Ask them to close the Product Discovery Agent
   app, from the tray too, and not to be on a call: it refuses while the app runs.

4. **Rename.** Only on their OK in this conversation, run the same command with
   `--yes`. If it refuses, show the reason and stop. If it was interrupted, run it again: it
   finishes the job. Never move a project's
   folder or edit its files by hand instead: they hold real interviews, and the
   command puts everything back when a step fails.

5. **Update this repository's link.** If `.discovery-copilot.json` here names the
   old path or a project under it, change that part to the new path. The old name
   still works in other repositories, scripts and saved debrief messages, so
   nothing else has to change today.

6. **Check it.** Call `list_projects` again and confirm that the new path is there
   and the old one is not. Then say, in a line or two, what the project is called
   now, and that transcripts and past briefs keep the old name on purpose. If
   other files in THIS repository still use the old company name, offer to list
   them; do not change them unasked.
