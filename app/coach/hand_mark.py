"""When the operator may mark the question on screen ASKED by hand.

`asked ›` exists because the script tracker cannot hear a question asked while
the coach is OFF (2026-11-30, issue #28). Turning the coach back on did not end
that: off stretches are never shared (`app/coach/sharing.py`), and a segment's
start is not recorded, so EACH SPEAKER'S FIRST SEGMENT after the switch back
on is withheld from the tracker too. When the interviewer's first question
after the switch is the one on screen, the tracker never hears it and never
ticks it -- and `asked ›`, shown only while off, had already gone.

**The window.** A hand mark is allowed from the moment the coach goes off
until, with the coach back on (or muted), THE QUESTION ON SCREEN MOVES ON: the
tracker records an ask (a real match, on any question), or the operator skips
or hand-marks one (`question_moved`, `skipped`, `mark`). An UNSKIP is not a
move (the user, 2026-11-30): the undo of a skip puts the window back the way
that skip found it -- open again if that skip closed it and nothing (a match,
a hand mark, another skip) has changed it since, otherwise unchanged; a skip
made while off or with the window already closed closed nothing, so its undo
restores nothing (`unskipped`). A window an undo reopened is for the
unskipped question only (the audit, 2026-11-30): the undo's report and the
panel's return to that question reach the overlay by different roads, so for
a moment `asked ›` can show over the question the skip had moved on to, and a
click there must not tick it. Not on the first
interviewer segment the tracker is handed, which is where it closed first: on
the real 2026-11-25 call a third of the interviewer's segments were echo of
the interviewee, and an "mm-hm" or a question split in two closed it the same
way, within seconds (the user's decision, 2026-11-30). Off always allows a hand
mark, and a move made while off closes nothing: the window is for the question
on screen when the coach comes back. Every switch to off opens it again, so
off and on again while it is open keeps it open, and after it closed reopens
it for the question on screen then. Muted is not off and runs the tracker:
on <-> muted neither opens nor closes it, a match while muted closes it, and a
coach leaving off for muted withholds the same first segment, so it gets the
same window. A call never switched off never opens it.

**The overlay is told, never guesses.** Every change is reported on the
`[coach-state]` line the interview already prints (`coach_state_line(mode,
hand_mark=...)`), emitted under this class's lock so a switch, a match and a
skip cannot print their reports out of order.

**A refusal says why** (2026-11-30): the line that answers a refused
`asked ›` restates the window and ends in `asked-already` (the question was
already ticked, by the tracker or by hand: a second record of one fact) or
`asked-closed` (the question on screen had moved on), and the overlay shows a
short note for it. The already-ticked check comes first: a match is also what
closes the window, and "not recorded" would then hide that it WAS recorded.
Only in a call that was ever off, the only call whose overlay ever offers
`asked ›`; a never-off call prints nothing new.

**State is replayed from the session record alone**, like coverage, skips and
sharing (`window_state_in`): every move that closes the window live is a
durable event, so a resumed session reaches the same answer.
"""

from __future__ import annotations

import logging
import threading
from typing import AbstractSet, Any, Callable, Iterable, Optional

from app.coach.coverage import EVENT_COVERAGE_ASKED
from app.coach.mode_events import EVENT_COACH_OFF, EVENT_COACH_ON
from app.coach.skips import EVENT_COVERAGE_SKIPPED, EVENT_COVERAGE_UNSKIPPED
from app.control import (
    COACH_MODE_OFF,
    COACH_STATE_ASKED_ALREADY,
    COACH_STATE_ASKED_CLOSED,
    coach_state_line,
)

REFUSED_CLOSED = "the question on screen has moved on since the coach left off"
REFUSED_ALREADY_ASKED = "it is already ticked"
REFUSED_UNKNOWN = "unknown or already marked"

# The record of a question moving on: a match or a hand mark (both
# `coverage-asked`), a skip. NOT an unskip (the user, 2026-11-30): the undo of
# a skip puts the window back the way that skip found it (`unskipped`).
QUESTION_MOVED_EVENTS = frozenset({EVENT_COVERAGE_ASKED, EVENT_COVERAGE_SKIPPED})

logger = logging.getLogger(__name__)

_REPORTED_REFUSALS = {REFUSED_ALREADY_ASKED: COACH_STATE_ASKED_ALREADY, REFUSED_CLOSED: COACH_STATE_ASKED_CLOSED}


def _get(record: Any, key: str) -> Any:
    if isinstance(record, dict):
        return record.get(key)
    return getattr(record, key, None)


def _question_id(record: Any) -> "Optional[str]":
    detail = _get(record, "detail")
    return detail.get("question_id") if isinstance(detail, dict) else None


def _replay(records: "Iterable[Any]") -> "tuple[bool, bool, Optional[str], Optional[str]]":
    """(open, ever off, the question whose skip closed the window and whose
    undo would reopen it, the question an undo reopened it for) -- the same
    state machine `HandMarkWindow` runs live, over the durable events alone."""
    open_ = False
    ever_off = False
    off = False
    closed_by_skip: "Optional[str]" = None
    reopened_for: "Optional[str]" = None
    for record in records:
        if _get(record, "kind") != "event":
            continue
        event = _get(record, "event")
        if event == EVENT_COACH_OFF:
            open_, ever_off, off, closed_by_skip, reopened_for = True, True, True, None, None
        elif event == EVENT_COACH_ON:
            off = False
        elif off:
            continue  # a move while off closes nothing, and an undo then restores nothing
        elif event == EVENT_COVERAGE_SKIPPED:
            closed_by_skip = _question_id(record) if open_ else None
            open_, reopened_for = False, None
        elif event == EVENT_COVERAGE_ASKED:
            open_, closed_by_skip, reopened_for = False, None, None
        elif event == EVENT_COVERAGE_UNSKIPPED and closed_by_skip is not None \
                and _question_id(record) == closed_by_skip:
            open_, closed_by_skip, reopened_for = True, None, closed_by_skip
    return open_, ever_off, closed_by_skip, reopened_for


def window_state_in(records: "Iterable[Any]") -> "tuple[bool, bool]":
    """(whether the record leaves the window open, whether the coach was ever
    off). Open from a `coach-off` until a question moves on with the coach no
    longer off; a `coach-on` (to on or to muted) ends the off stretch; the
    undo of the skip that closed it reopens it."""
    open_, ever_off, _closed_by_skip, _reopened_for = _replay(records)
    return open_, ever_off


def window_open_in(records: "Iterable[Any]") -> bool:
    return window_state_in(records)[0]


class HandMarkWindow:
    """Thread-safe: the control channel, the tracker's worker thread and the
    start of the run all call it from their own threads.

    `already_asked`: the questions already ticked, by the tracker AND by hand
    (a hand mark is never in the tracker's own state, D-04)."""

    def __init__(
        self,
        *,
        mode_provider: "Callable[[], str]",
        emit: "Callable[[str], None]",
        already_asked: "Callable[[], AbstractSet[str]]",
        open_: bool = False,
        ever_open: bool = False,
        closed_by_skip: "Optional[str]" = None,
        reopened_for: "Optional[str]" = None,
    ) -> None:
        self._mode = mode_provider
        self._emit = emit
        self._already_asked = already_asked
        self._open = open_
        self._ever_open = ever_open or open_
        # The question whose skip closed the window, while nothing else has
        # changed it since: its undo puts the window back open.
        self._closed_by_skip = closed_by_skip
        # The question an undo reopened the window for: until the next change,
        # the only one it accepts (with the coach not off).
        self._reopened_for = reopened_for
        self._lock = threading.Lock()

    @classmethod
    def replayed(
        cls,
        records: "Iterable[Any]",
        *,
        mode_provider: "Callable[[], str]",
        emit: "Callable[[str], None]",
        already_asked: "Callable[[], AbstractSet[str]]",
    ) -> "HandMarkWindow":
        open_, ever_off, closed_by_skip, reopened_for = _replay(records)
        return cls(mode_provider=mode_provider, emit=emit, already_asked=already_asked,
                   open_=open_, ever_open=ever_off, closed_by_skip=closed_by_skip,
                   reopened_for=reopened_for)

    def snapshot(self) -> "tuple[bool, Optional[str], Optional[str]]":
        """(open, the question whose undo would reopen it, the question an
        undo reopened it for): what a replay of the record must reach too."""
        with self._lock:
            return self._open, self._closed_by_skip, self._reopened_for

    def _say(self, line: str) -> None:
        """Prints a report. A failed print (the overlay's end of the pipe
        closing) is logged and never raised: the move or the mark it reports
        is already recorded, and the panel's broadcast after it must still run."""
        try:
            self._emit(line)
        except Exception as exc:  # noqa: BLE001 -- a report must never stop the action it reports
            logger.warning("coach-state report failed error_type=%s", type(exc).__name__)

    def _is_open(self, mode: str) -> bool:
        return mode == COACH_MODE_OFF or self._open

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._is_open(self._mode())

    def report(self) -> None:
        """Prints the coach mode reached and whether the window is open. Called
        after every coach command and once at the start of the run."""
        with self._lock:
            mode = self._mode()
            if mode == COACH_MODE_OFF:
                self._open = True
                self._ever_open = True
                self._closed_by_skip = None
                self._reopened_for = None
            self._say(coach_state_line(mode, hand_mark=self._is_open(mode)))

    def _close(self, mode: str) -> None:
        if mode == COACH_MODE_OFF:
            return
        self._closed_by_skip = None
        self._reopened_for = None
        if not self._open:
            return
        self._open = False
        self._say(coach_state_line(mode, hand_mark=False))

    def question_moved(self) -> None:
        """The question on screen moved on: the tracker recorded an ask.
        Closes the window, and reports it, unless the coach is off (a move
        while off closes nothing)."""
        with self._lock:
            self._close(self._mode())

    def skipped(self, question_id: str) -> None:
        """The operator skipped `question_id`: a move, so it closes the window
        like `question_moved`, and remembers whether THIS skip closed it, for
        its undo."""
        with self._lock:
            mode = self._mode()
            was_open = self._open and mode != COACH_MODE_OFF
            self._close(mode)
            if was_open:
                self._closed_by_skip = question_id

    def unskipped(self, question_id: str) -> None:
        """The operator undid the skip of `question_id` (2026-11-30, the user:
        undo restores the window to what it was before that skip). Not a move.
        Reopens the window only if that skip closed it and nothing has changed
        it since; otherwise changes nothing (a skip made while off, before the
        window opened, or with it already closed, closed nothing)."""
        with self._lock:
            mode = self._mode()
            if mode == COACH_MODE_OFF or self._closed_by_skip != question_id:
                return
            self._closed_by_skip = None
            self._open = True
            self._reopened_for = question_id
            self._say(coach_state_line(mode, hand_mark=True))

    def _refusal(self, question_id: str) -> "Optional[str]":
        if question_id in self._already_asked():
            return REFUSED_ALREADY_ASKED
        mode = self._mode()
        if not self._is_open(mode):
            return REFUSED_CLOSED
        if mode != COACH_MODE_OFF and self._reopened_for not in (None, question_id):
            # Reopened by an undo, for the unskipped question only.
            return REFUSED_CLOSED
        return None

    def allows(self, question_id: str) -> "Optional[str]":
        """None if a hand mark of `question_id` may be written now, else why not."""
        with self._lock:
            return self._refusal(question_id)

    def mark(self, question_id: str, write: "Callable[[], bool]") -> "Optional[str]":
        """Runs `write` (the ledger's mark) only if the window allows it, under
        the same lock a match takes, so the window cannot close between the
        check and the record. A mark is itself a move: with the coach not off
        it closes the window. A refusal is reported with its reason (in a call
        that was ever off). Returns why it was refused, or None."""
        with self._lock:
            mode = self._mode()
            reason = self._refusal(question_id)
            if reason is None:
                if not write():
                    return REFUSED_UNKNOWN
                self._close(mode)
                return None
            if self._ever_open:
                self._say(coach_state_line(mode, hand_mark=self._is_open(mode),
                                            refused=_REPORTED_REFUSALS[reason]))
            return reason
