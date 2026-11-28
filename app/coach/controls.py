"""What the interview does with the overlay's coach and survey commands.

The overlay writes one line per command on the interview's stdin
(`app/control.py`). These two handlers apply them: the coach verbs move the
`SuggestionPipeline`'s mode, and the survey verbs skip or unskip a question in
the `SkipLedger`. They live here rather than inside `app/main.py`'s run
function so the whole path can be tested without opening an audio device.

**The record comes first, the screen second.** Every action is a durable
event before anything is broadcast or printed, and a broadcast that fails
never undoes the action: the panel may lag, the transcript may not.

**The overlay is told what HAPPENED.** After a coach verb the handler prints
the mode the pipeline actually reached (`[coach-state] ...`); after a skip the
survey is re-broadcast from the ledger's real state. The overlay draws those,
never just what it asked for -- the mic toggle's lesson.
"""

from __future__ import annotations

import logging
from typing import Callable, Optional

from app.coach.pipeline import EVENT_COACH_HIDDEN, SPEAKER_INTERVIEWEE, SuggestionPipeline
from app.coach.skips import SkipLedger
from app.control import COACH_MODE_MUTED, COACH_MODE_OFF, COACH_MODE_ON, coach_state_line
from app.session.store import SessionStore
from app.web.survey_hold import SurveyDisplayHold

logger = logging.getLogger(__name__)

# Each coach verb's target mode. `hide` is absent: it clears one card and
# leaves the mode alone.
_MODE_FOR_ACTION = {
    "mute": COACH_MODE_MUTED,
    "unmute": COACH_MODE_ON,
    "off": COACH_MODE_OFF,
    "on": COACH_MODE_ON,
}


def make_control_handlers(
    *,
    store: SessionStore,
    pipeline: "Optional[SuggestionPipeline]",
    skip_ledger: "Optional[SkipLedger]",
    hold: "Optional[SurveyDisplayHold]",
    broadcast: "Callable[[frozenset[str], frozenset[str]], None]",
    emit: "Callable[[str], None]",
) -> "tuple[Callable[[str], None], Callable[[str, str], None]]":
    """Returns `(on_coach, on_survey)` for `ControlChannel`.

    `broadcast(asked, skipped)` sends the next-question panel; `emit` prints a
    state line on stdout for the overlay. `pipeline`/`skip_ledger`/`hold` are
    `None` in a run with no coach, and then every command is a logged no-op."""

    def on_coach(action: str) -> None:
        if pipeline is None:
            logger.info("coach command ignored: this interview has no coach")
            return
        if action == "hide":
            store.append_event(event=EVENT_COACH_HIDDEN, speaker=SPEAKER_INTERVIEWEE, detail={})
        else:
            mode = _MODE_FOR_ACTION.get(action)
            if mode is None:
                logger.info("coach command ignored: unknown action")
                return
            pipeline.set_mode(mode)
        emit(coach_state_line(pipeline.mode))

    def on_survey(action: str, question_id: str) -> None:
        if skip_ledger is None or hold is None:
            logger.info("survey command ignored: this interview has no coach")
            return
        if action == "skip":
            changed = skip_ledger.skip(question_id)
        elif action == "unskip":
            changed = skip_ledger.unskip(question_id)
        else:
            changed = False
        if not changed:
            return
        try:
            broadcast(hold.asked_for_display(), skip_ledger.skipped)
        except Exception as exc:  # noqa: BLE001 -- the skip is recorded; only the panel lags
            logger.warning("survey broadcast after a skip failed error_type=%s", type(exc).__name__)

    return on_coach, on_survey
