"""What leads to `synthesize` (issue #30): nothing used to, so a project could
have every interview extracted and no tree, or a tree that left the newest
interviews out, with no command saying so.

`after_extract` prints `Next: python -m app synthesize ...` after a
successful `extract`, with what that call would cost (the same estimate the
`synthesize` preview prints). `currency` is the one line `standing`, `summary` and `tree` print when the
cached tree is missing or out of date, and nothing when it is fresh. Neither
calls a model: they read `context/synthesis.json` and the claims, never a
quote.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from app.coach import ost as ost_mod
from app.coach import reasoning_client, token_estimate
from app.coach import synthesis as syn
from app.coach import synthesis_store as store
from app.coach import synthesis_view
from app.coach.corpus import CorpusValidationError


def command(project: str) -> str:
    """The preview command, without `--yes`: it shows the cost and spends nothing."""
    return "python -m app synthesize" + (f" --project {project}" if project else "")


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def currency(context_dir: Path, *, project: str, refs: Sequence[Any],
             hypotheses: Sequence[Any]) -> Optional[str]:
    """Why the cached tree does not cover these claims, or None when it does
    (or there are no claims to build one from)."""
    context_dir = Path(context_dir)
    items = syn.claim_items(refs)
    run = command(project)
    if not items:
        # A tree with no claims left to stand on (every interview's facts
        # hidden or forgotten) is the most out of date of all: never silent.
        # `synthesize` with no claims builds nothing and leaves the old tree,
        # so the way forward is bringing the claims back, not rebuilding.
        flag = f" --project {project}" if project else ""
        return _gone_line(store.built_from(context_dir) or (), f"python -m app extract <session>{flag}")
    state = synthesis_view.load_fresh(context_dir, refs, hypotheses)
    if state.status == store.FRESH:
        return None
    if state.status == store.ABSENT:
        return f"No opportunity tree yet: run `{run}` to see what building one costs."
    if state.status == store.STALE:
        stored = store.built_from(context_dir)
        # Interviews the tree stands on whose claims no reader sees now: their
        # facts are hidden (`app/session/fact_visibility.py`) or were forgotten.
        gone = _gone_line(sorted(set(stored or ()) - {item.session_id for item in items}), run)
        if gone:
            return gone
        newer = sorted({item.session_id for item in items} - set(stored or ()))
        if stored is not None and newer:
            return (f"The tree doesn't include {_plural(len(newer), 'newer interview')} ({', '.join(newer)}): "
                    f"run `{run}`.")
        return f"The tree is out of date: {state.reason}. Run `{run}`."
    return f"The cached tree cannot be used: {state.reason}. Run `{run}`."


def _gone_line(gone: Sequence[str], run: str) -> Optional[str]:
    if not gone:
        return None
    return (f"The tree was built from claims of {_plural(len(gone), 'interview')} no longer shown "
            f"({', '.join(gone)}): their facts are hidden or were removed. Run `{run}`.")


def print_currency(context_dir: Path, *, project: str, refs: Sequence[Any], hypotheses: Sequence[Any]) -> None:
    line = currency(context_dir, project=project, refs=refs, hypotheses=hypotheses)
    if line:
        print()
        print(line)


def cost(context_dir: Path, items: "Sequence[syn.ClaimItem]", hyps: "Sequence[syn.HypothesisLine]",
         model: str) -> str:
    """What one `synthesize` call over these inputs would cost, in tokens."""
    outcome = syn.outcome_input(ost_mod.read_outcome(context_dir))
    request = syn.assemble_request(items, hyps, model=model, outcome=outcome, prior=store.previous(context_dir))
    return (f"one call to {model}, ~{syn.estimate_input_tokens(request):,} input tokens plus up to "
            f"{syn.DEFAULT_MAX_TOKENS:,} output tokens ({token_estimate.BASIS})")


def after_extract(cfg, project: str, read_corpus_refs: Callable[..., tuple]) -> None:
    """The `Next:` line after a successful `extract`. Says nothing when the
    claims cannot be read (extract has already reported what it wrote)."""
    context_dir = Path(cfg.context_dir)
    try:
        hypotheses, refs, _exists = read_corpus_refs(cfg, project_label=project)
    except (CorpusValidationError, OSError, ValueError):
        return
    items = syn.claim_items(refs)
    if not items:
        return
    if synthesis_view.load_fresh(context_dir, refs, hypotheses).status == store.FRESH:
        print(f"Next: python -m app tree{f' --project {project}' if project else ''} "
              "(the opportunity tree already covers these claims)")
        return
    model = reasoning_client.resolve_synthesize_model(context_dir)
    note = reasoning_client.pin_note(context_dir)
    estimate = cost(context_dir, items, syn.hypothesis_lines(hypotheses), model)
    print(f"Next: {command(project)}")
    print(f"  (rebuilds the opportunity tree from every interview: {estimate}{note}; without --yes it only "
          "shows what it would send)")
