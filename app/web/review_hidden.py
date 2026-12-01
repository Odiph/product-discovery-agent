"""Whether the interview on the hub's page has HIDDEN facts, and how to bring
them back (`app/session/fact_visibility.py` has the rule).

Without it an undone or re-roled import read "the corpus has no claims from
this interview", the sentence for a session never extracted or that yielded
nothing, while the paid facts sat on disk waiting for one command. The
wording and the commands are `session_reminders.hidden_session`'s, the code
`standing` prints them with. A count, a reason and commands: no fact text of
a hidden session ever reaches the payload.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from app import session_reminders
from app.coach import corpus as coach_corpus
from app.session import fact_visibility

logger = logging.getLogger(__name__)


def hidden_here(paths: Any, session_id: "Optional[str]") -> "Optional[dict[str, Any]]":
    """`session_reminders.hidden_session` for this interview, or None when it
    has nothing hidden (or none is selected, or the corpus will not read: the
    banner already says so)."""
    if session_id is None:
        return None
    try:
        # A missing corpus raises `CorpusValidationError` like a malformed one:
        # nothing to count either way.
        # Every row, to COUNT this session's: the gated read the page shows
        # leaves them out, which is the point.
        everything = coach_corpus.load_facts(paths.context_dir, sessions_root=None, include_hidden=True)
        counts = fact_visibility.hidden_fact_counts(
            (fact for fact in everything if fact.session_id == session_id),
            # The root the gated read looks under, so the two cannot disagree.
            fact_visibility.default_sessions_root(paths.context_dir),
        )
    except coach_corpus.CorpusValidationError:
        return None
    except Exception as exc:  # noqa: BLE001 -- a note never costs the page
        logger.warning("hub: the hidden-facts check failed (%s)", type(exc).__name__)
        return None
    if session_id not in counts:
        return None
    facts, why = counts[session_id]
    return session_reminders.hidden_session(session_id, facts, why, project=paths.path)
