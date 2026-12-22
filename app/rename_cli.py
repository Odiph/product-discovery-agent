"""`python -m app rename-project <project> "<new name>"`: shows what would
change, and changes it only with `--yes` (app/project_rename.py)."""

from __future__ import annotations

import argparse

from app import project_rename, running_app


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser(
        "rename-project",
        help="Rename a project everywhere it is named; old names keep working (shows the plan; --yes to do it)",
    )
    parser.add_argument("old", metavar="project", help="The project's current path, e.g. acme or acme/onboarding")
    parser.add_argument("name", help="Its new name as people write it, e.g. \"Orchard Co\"")
    parser.add_argument("--folder", help="The new folder name, when the one made from the name does not suit")
    parser.add_argument("--yes", action="store_true", help="rename; without it nothing is touched")


def run(args: argparse.Namespace) -> int:
    try:
        plan = project_rename.interrupted()
        if plan is not None:
            if args.old not in (plan.old, plan.new) or not project_rename.same_name(args.name, plan.label):
                raise project_rename.RenameRefused(
                    "An earlier rename was interrupted and has to be finished first. Run: "
                    f"python -m app rename-project {plan.old} \"{plan.label}\" --yes")
            print("This rename was interrupted earlier; this finishes it.")
        else:
            plan = project_rename.plan_rename(args.old, args.name, folder=args.folder)
        print(f"{plan.old} -> {plan.new}, shown as \"{plan.label}\"")
        print(f"  {plan.calls} recorded call(s) go with it; {plan.documents} indexed document(s) get their new path")
        print("  Transcripts, briefs and claims keep the wording they have")
        if plan.moves:
            print(f"  {plan.old} keeps working as an old name for it")
        if not args.yes:
            print("Nothing was changed. Close the app, then add --yes to rename.")
            return 0
        running = running_app.processes()
        if running:
            raise project_rename.RenameRefused(
                "The Product Discovery Agent is still running (the app, its results page or a job after a "
                f"call; process {', '.join(running)}). Close it, from the tray too, then try again. Nothing was changed.")
        if running is None:
            print("NOTE: could not check whether the app is running; it has to be closed for this.")
        project_rename.apply_rename(plan)
    except project_rename.RenameRefused as exc:
        print(f"ERROR: {exc}")
        return 2
    print(f"Renamed. The project is now {plan.new}.")
    return 0
