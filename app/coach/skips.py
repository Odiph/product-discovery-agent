"""The operator moving past a script question that was already answered.

`CoverageDetector` (`app/coach/coverage.py`) marks a question ASKED when it
hears the interviewer ask it. When the interviewee volunteers the answer first,
nothing is ever asked, so the next-question panel sat on that question and the
coach kept pushing it -- 12 minutes on one question in the first real coached
interview on the public build (2026-11-25). The operator now skips it.

**A skip is never an ask.** It is written as its own event and kept in its own
set, so every post-call reader can report "skipped by you" apart from "asked":
a coverage report that counted skips as asked would claim questions the
interviewer never put. `CoverageDetector` and its `coverage-asked` events are
untouched, and if the interviewer later asks a skipped question it becomes
asked in the ordinary way; the readers then count it once, as asked.

**State is replayed from the transcript alone**, exactly as coverage is: a
resumed session keeps its skips, and there is no second file to drift from it.
Unskip is the undo, and it is an event too, so the record shows both.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Iterable, Mapping, Sequence

from app.coach.context import SurveyItem
from app.session.reader import read_session
from app.session.store import SessionStore

logger = logging.getLogger(__name__)

EVENT_COVERAGE_SKIPPED = "coverage-skipped"
EVENT_COVERAGE_UNSKIPPED = "coverage-unskipped"

# The operator's action, so it is filed under the operator's side.
SPEAKER_INTERVIEWER = "interviewer"


def skipped_question_ids(records: "Iterable[Mapping[str, Any]]") -> "tuple[str, ...]":
    """The question ids skipped and not since unskipped, in skip order, once
    each. Pure: the same fold the ledger replays and the reports read."""
    order: "list[str]" = []
    for record in records:
        if record.get("kind") != "event":
            continue
        event = record.get("event")
        if event not in (EVENT_COVERAGE_SKIPPED, EVENT_COVERAGE_UNSKIPPED):
            continue
        question_id = (record.get("detail") or {}).get("question_id")
        if not isinstance(question_id, str):
            continue
        if question_id in order:
            order.remove(question_id)
        if event == EVENT_COVERAGE_SKIPPED:
            order.append(question_id)
    return tuple(order)


class SkipLedger:
    """The live skip set for one interview. Thread-safe: the control channel
    writes from its own thread, broadcasts and the coach read from theirs."""

    def __init__(self, store: SessionStore, survey: "Sequence[SurveyItem]") -> None:
        self._store = store
        self._valid_ids = frozenset(item.id for item in survey)
        self._lock = threading.Lock()
        replayed = skipped_question_ids(read_session(store.session_dir).records)
        self._skipped = frozenset(q for q in replayed if q in self._valid_ids)

    @property
    def skipped(self) -> "frozenset[str]":
        with self._lock:
            return self._skipped

    def skip(self, question_id: str) -> bool:
        """Records the skip. False, with no event, for an id this survey does
        not have or one already skipped."""
        with self._lock:
            if question_id not in self._valid_ids or question_id in self._skipped:
                logger.info("skip refused (unknown or already skipped)")
                return False
            # The durable event first, then the state: the record is what a
            # resumed session rebuilds from.
            self._store.append_event(
                event=EVENT_COVERAGE_SKIPPED, speaker=SPEAKER_INTERVIEWER,
                detail={"question_id": question_id},
            )
            self._skipped = self._skipped | {question_id}
            return True

    def unskip(self, question_id: str) -> bool:
        """The undo. False, with no event, if the question was not skipped."""
        with self._lock:
            if question_id not in self._skipped:
                return False
            self._store.append_event(
                event=EVENT_COVERAGE_UNSKIPPED, speaker=SPEAKER_INTERVIEWER,
                detail={"question_id": question_id},
            )
            self._skipped = self._skipped - {question_id}
            return True
