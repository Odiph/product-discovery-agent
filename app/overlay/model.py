"""The overlay's state, with no tkinter in it.

Separated from the window so every rule below is testable without opening a
window, on a machine with no display -- the same reasoning that keeps
`app/web/hub.py`'s payload builders separate from the server.
"""

from __future__ import annotations

import textwrap
from dataclasses import dataclass, field, replace
from pathlib import PureWindowsPath
from typing import Any, Literal, Mapping, Optional

from app.control import COACH_STATE_ASKED_ALREADY, COACH_STATE_ASKED_CLOSED
from app.device_words import (
    DEVICE_CHARS_PER_LINE,
    DEVICE_CLASH_STAY_SHORT_TEXT,
    DEVICE_CLASH_STAY_TEXT,
    DEVICE_FAILED_SHORT_TEXT,
    DEVICE_FAILED_TEXT,
    DEVICE_HEARING_SUFFIX,
    DEVICE_LINE_MAX_CHARS,
    DEVICE_LISTENING_SUFFIX,
    DEVICE_NAME_MAX_CHARS,
    DEVICE_NO_DEVICE,
    DEVICE_NOTE_TEXTS,
    DEVICE_NOTICE_VISIBLE_S,
    DEVICE_SHORT_NAME_MAX_CHARS,
    DEVICE_SIDE_LABELS,
    DEVICE_SPEAK_AFTER_S,
    DEVICE_SPEAK_TEXT,
    DEVICE_SWITCH_NO_WHY_TEXT,
    DEVICE_SWITCH_TEXT,
    DEVICE_UNAVAILABLE_SHORT_TEXT,
    DEVICE_UNAVAILABLE_TEXT,
    DEVICE_WARNING_TEXTS,
    failed_why_words,
    shorten,
    why_words,
)
from app.overlay.session import CLEAN_EXIT_MESSAGE
from app.web.status import (
    FAILED_SIDE_COACH,
    REASON_LAGGING,
    REASON_NO_AUDIO,
    REASON_NO_TRANSCRIPT,
    STATUS_DEGRADED,
    STATUS_FAILED,
    STATUS_HEALTHY,
)

# Imported, never re-spelled. A local copy of the literal "degraded" would go
# on passing after the server renamed its tier, and this panel would fall
# through to the FAILURE branch -- telling the operator their recording died
# because a microphone was muted. `app/web/status.py` imports nothing but
# `dataclasses` and `typing`, so this costs the overlay no server dependency.

STATE_IDLE = "idle"
STATE_PICKING = "picking"
STATE_RECORDING = "recording"
STATE_STOPPING = "stopping"
# The new-project form, reached from the picker's "+ New project" row (UX
# redesign phase 1). Not a recording, so Escape may close the overlay from it.
STATE_NEW_PROJECT = "new-project"
# After a clean stop (UX redesign phase 3, revised 2026-12-15): the call-done
# card. Not a recording, so Escape closes it like Close.
STATE_CALL_DONE = "call-done"

# What the recording panel says when the coach has produced nothing yet. NOT
# "no suggestions" -- an empty coach region and a coach that has not answered
# yet are different situations, and Phase 4 criterion 6 turns on the operator
# being able to tell them apart at a glance.
COACH_RESTING_TEXT = "listening..."

# The next-question line before the first `survey` message lands. It says the
# survey is loading rather than that it is empty, for the same reason.
QUESTION_RESTING_TEXT = "loading the survey..."

# Shown when every survey question has been asked. A real state the server
# reports, not an absence.
QUESTION_EXHAUSTED_TEXT = "every survey question asked"
# The same end, reached with some questions SKIPPED (2026-11-30, issue #28).
# Not "asked": the progress line beside it says "0 of 3 asked, 3 skipped",
# and the two must not contradict each other.
QUESTION_DONE_TEXT = "no survey questions left"

# What an UNCOACHED recording says in place of the two panels.
#
# Not a third resting string. Both of the ones above assert something in
# flight -- the survey is loading, the coach is listening -- and in a run with
# no coach neither will ever resolve: no `survey` and no `suggestion` message
# is ever sent, because nothing is running that could send one. A panel that
# says "loading..." for a whole interview does not merely fail to inform, it
# teaches the operator that this surface lies.
UNCOACHED_TEXT = "recording only, no coach"

# What a run says when a coach WAS asked for and did not come up.
#
# A separate sentence from `UNCOACHED_TEXT`, not a reuse of it, and the
# distinction is the entire fix here. `--no-coach` is a choice the operator
# made and "recording only, no coach" tells them their choice took effect. A
# missing or rejected `ANTHROPIC_API_KEY` is a run that is quietly worth less
# than the operator thinks it is, on a filed project, with hypotheses loaded
# and nobody watching the terminal where the child printed "Coach disabled".
# Wording the two the same would hide the second inside the first.
#
# It names the remedy because nothing else on this surface does, and the
# operator is by definition looking at a screen and not at a terminal.
COACH_UNAVAILABLE_TEXT = "no coach on this run -- check ANTHROPIC_API_KEY"

# What the next-question panel says when there is no microphone to hear a
# question being asked.
#
# Coverage is computed from the INTERVIEWER stream and nothing else, so a
# loopback-only recording can never advance the survey: it would sit on
# question one for the whole recording while looking perfectly live. That is
# the same failure as `UNCOACHED_TEXT`'s -- a panel asserting something in
# flight that will never arrive -- so it gets the same treatment, a plain
# statement of what this recording IS.
# Not "on this run": the microphone can now be released and re-taken
# mid-interview, so this has to be true in both cases.
QUESTION_NO_MIC_TEXT = "no microphone open -- the survey cannot advance"

# The microphone control, worded as a STATE rather than as a verb.
#
# "MIC ON" tells the operator what is true; "mute" would tell them what
# pressing it does. Mid-conversation, glancing at a translucent panel, the
# first is read correctly and the second is read as a claim about the present.
# The sub-label carries the verb, where there is room to be unambiguous.
MIC_ON_TEXT = "MIC ON"
MIC_OFF_TEXT = "MIC OFF"
MIC_ON_HINT = "click to release the microphone"
# The live panel's `⋯` menu (UX redesign phase 2, `app/overlay/panel_menu.py`).
MENU_MIC_ON = "Microphone: on (click to release)"
MENU_MIC_OFF = "Microphone: off (click to re-open)"
MENU_SHARE_TAB = "Share the call's tab \u203a"
MENU_COACH_HIDE = "Hide this suggestion"
MENU_COACH_MUTE = "Mute coach"
MENU_COACH_OFF = "Turn coach off"
MENU_COACH_UNMUTE = "Unmute coach"
MENU_COACH_ON = "Turn coach on"
MENU_MARK = "\u2605 Mark this moment"
MENU_SOUND = "Sound settings \u203a"
MENU_SIZE = "Bigger / smaller"
# The live panel's body (UX redesign phase 2, mockup live-health.html).
NEXT_TEXT = "NEXT \u00b7 {k} of {n}"
NEXT_HEADING_TEXT = "NEXT"
COACH_SUGGESTS_TEXT = "COACH SUGGESTS"
CAPTIONS_TEXT = "CAPTIONS"
CAPTIONS_OPEN_GLYPH = "\u25be"
CAPTIONS_FOLDED_GLYPH = "\u25b8"
STAR_GLYPH = "\u2605"
MARK_BUTTON_TEXT = "Mark this moment"
NO_COACH_LIVE_TEXT = "No coach on this call \u00b7 nothing sent to the AI live"
CAPTION_LABELS = {"interviewer": "YOU", "interviewee": "THEM"}
MIC_OFF_HINT = "device released -- click to re-open"

# --- what the capture is doing ---------------------------------------------
#
# Five situations, five sentences, and they must stay five DIFFERENT
# sentences -- gate 16 pins exactly this property on the phone surface's own
# copy, and for the reason that matters most here: `degraded` means capture is
# running and the audio reaching it is wrong, while `failed` means
# transcription has STOPPED. Wording that collapses those two sends the
# operator to restart a recording that is fine, mid-interview, with the
# customer still talking.
#
# Shorter than the phone's, because this panel is read in under a second over
# the top of a call window -- but never shorter in a way that drops the
# distinction.
# The texts live in `app/status_words.py` (UX redesign phase 2, one shared
# vocabulary) and are re-exported here under their old names.
from app.status_words import (  # noqa: E402 -- kept beside the reasoning above
    STATUS_COACH_DOWN_TEXT,
    STATUS_LAGGING_TEXT,
    STATUS_NO_AUDIO_MINE_TEXT,
    STATUS_NO_AUDIO_THEIRS_TEXT,
    STATUS_NO_TRANSCRIPT_MINE_TEXT,
    STATUS_NO_TRANSCRIPT_THEIRS_TEXT,
    STATUS_STREAM_DOWN_TEXT,
)
# Sound is arriving and none of it is becoming words, while the other side is
# fine. Worded as the cause rather than the symptom: "nothing transcribed" sends
# an operator hunting through the app, and the answer is almost always that the
# call is playing through a different output than the one being captured.

# --- deliberate gestures ---------------------------------------------------
#
# Starting and stopping a call are both HELD (UX redesign phase 1, replacing
# Ctrl+click; the rule is `app/overlay/hold.py`). The overlay floats over the
# call window, always on top, and a stray click lands on it rather than on
# whatever was behind it -- so a plain click must never begin or end a
# recording. Ending one is the expensive direction: the customer is
# mid-sentence and the capture simply stops.
#
# The plain short click is NOT swallowed silently. A dead control teaches the
# operator the overlay is broken; a control that says what it wants teaches
# them the gesture once. That is the whole reason these are strings rather
# than a bare `return`.
RECORD_HINT_TEXT = "hold the button to start"
STOP_HINT_TEXT = "hold the button to stop"
QUIT_WHILE_RECORDING_HINT_TEXT = "Ctrl+Escape to stop the interview and quit"
# The tray's Quit during a recording asks this first (the user, 2026-11-27:
# quitting stopped the recording and the overlay vanished with no word, which
# read as a crash). Ctrl+Escape, the deliberate key, does not ask.
QUIT_CONFIRM_TEXT = "Stop the recording and quit?"
QUIT_CONFIRM_YES = "stop and quit"
QUIT_CONFIRM_NO = "keep recording"

# How long a hint stays on screen. Long enough to read mid-conversation,
# short enough that it is gone before it becomes another thing to ignore.
HINT_VISIBLE_MS = 2600

# --- the operator's coach and script controls (2026-11-25) -----------------
#
# Muted and off are QUIET states, and each says which: "muted" still records
# every suggestion, "off" makes none. Both must read differently from
# "listening..." (the coach is on and has nothing yet) and from the two
# no-coach lines above, which is the standing rule for this region.
COACH_MUTED_TEXT = "coach muted -- still running, suggestions saved"
COACH_OFF_TEXT = "coach off -- nothing sent to the AI"
# Under the NEXT QUESTION while the coach is off (2026-11-30, issue #28). Off
# pauses the script tracker too -- it is the model that hears a question being
# asked -- so the panel no longer moves on by itself, and a question standing
# still would otherwise look like a tracker that is just slow. The line says
# who moves it now and with which control. No "...": nothing is on its way.
#
# Two controls, two meanings (2026-11-30): `asked \u203a` once you have asked it
# (recorded as asked, marked by hand), `skip \u203a` when the answer came up
# unasked (recorded as skipped, never asked). The line names both so the
# operator does not step a whole call with skip and report nothing asked.
SCRIPT_PAUSED_TEXT = "coach off: asked \u203a when you ask it, skip \u203a if answered anyway"
# The control that marks the question on screen asked: while off, and after
# the coach comes back on until the question on screen moves on.
MARK_ASKED_TEXT = "asked \u203a"
# What a REFUSED `asked ›` says (2026-11-30, the user: a click that did nothing
# must say so). Shown dim, in the place of `asked ›` itself, so the operator
# reads it where they clicked and no control moves under the cursor; only
# when the interview REPORTS the refusal (`[coach-state] ... asked-already` or
# `asked-closed`, `app/control.py`), never on the click.
#
# Already ticked: by the tracker or by an earlier hand mark. Nothing to do --
# and not "not recorded", which would send the operator to skip a question
# that IS counted asked.
ASKED_NOTE_ALREADY_TEXT = "already ticked"
# The window had closed (the question on screen moved on) while the click was
# on its way. The ask is NOT recorded; skip is the one control left to step
# past it, and a skip is honest: it says the question was reached, not asked.
ASKED_NOTE_CLOSED_TEXT = "not recorded: use skip \u203a"
ASKED_NOTE_TEXTS = {
    COACH_STATE_ASKED_ALREADY: ASKED_NOTE_ALREADY_TEXT,
    COACH_STATE_ASKED_CLOSED: ASKED_NOTE_CLOSED_TEXT,
}
# Seconds the note stays: long enough to read at a glance mid-sentence, short
# enough that it is gone before the next question. Timed by the overlay's own
# poll (`OverlayController.poll`), on the controller's clock.
ASKED_NOTE_VISIBLE_S = 3.0


# --- the new-call picker and the new-project form (UX redesign phase 1) ---------
#
# Exact copy approved in the mockups (docs/superpowers/specs/
# 2026-12-13-ux-redesign-mockups/flow-b.html, screens 1-2). The call type is
# ONE switch for the whole picker, not a link per row: the per-row "record
# only" / "transcript only" links leave the picker, and switching the coach
# off lives in the live panel.
PICKER_HEADING = "NEW CALL"
PICKER_RECENT = "RECENT"
NEW_PROJECT_ROW = "+ New project"
CALL_INTERVIEW_TEXT = "Interview"
CALL_INTERVIEW_SUB = "coach helps you"
CALL_TRANSCRIPT_TEXT = "Just transcript"
CALL_TRANSCRIPT_SUB = "sales, partners"
HOLD_TO_START_TEXT = "\u25cf HOLD TO START"
HOLD_TO_STOP_TEXT = "\u25a0 HOLD TO STOP"
SHOW_DEMOS_TEXT = "Show demo projects"
HIDE_DEMOS_TEXT = "Hide demo projects"
CANCEL_TEXT = "Cancel"
NEW_PROJECT_HEADING = "NEW PROJECT"
NEW_PROJECT_NAME_LABEL = "Name"
NEW_PROJECT_OUTCOME_LABEL = "What are you trying to learn? (one line, optional)"
NEW_PROJECT_CREATE = "CREATE"
NEW_PROJECT_FOOTNOTE = "You can write the brief and survey later"
# The call-done card (UX redesign phase 3, revised 2026-12-15).
CALL_DONE_HEADING = "CALL DONE \u00b7 {length} \u00b7 SAVED"
FILED_UNDER_TEXT = "Filed under {label}"
COVERED_TEXT = "Covered {k} of {n} questions"
MARKS_DONE_TEXT = "{n} marked moments"
COPY_DEBRIEF_TEXT = "COPY DEBRIEF COMMAND"
FILE_UNDER_TEXT = "File under \u203a"
NEW_CALL_TEXT = "New call"
CLOSE_TEXT = "Close"
COPIED_TEXT = "Copied. Paste it into Claude Code."
FILE_UNDER_HEADING = "FILE UNDER"
FILE_HERE_TEXT = "FILE HERE"
DEBRIEF_COMMAND = "/discovery:debrief"


def format_length(seconds: int) -> str:
    """`m:ss` under an hour, `h:mm:ss` from an hour."""
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def debrief_command(project: str, session_dir: str) -> str:
    """What the card copies: the plugin command naming this call. The folder
    name is the session id. `PureWindowsPath` splits on either slash, so a
    POSIX path (macOS) and a Windows one both give it."""
    return f"{DEBRIEF_COMMAND} {project}/{PureWindowsPath(session_dir).name}"

# A GENERAL coach (an unfiled recording, 2026-11-27): no brief or survey behind
# it. The header says so, and switched off it says what turning on would give.
COACH_GENERAL_TAG = "general"
COACH_GENERAL_OFF_HINT = "no project brief here: turning on gives general interviewing advice"

# How long `undo` stays beside `skip` after a skip. Long enough to notice a
# misclick mid-sentence, short enough not to become one more control to read.
UNDO_VISIBLE_S = 8


# The live panel's captions (UX redesign phase 2): how many of the newest lines
# the state keeps (a Just-transcript call shows them all), and how long one
# line may be before it is cut to its tail.
CAPTION_KEEP = 5
CAPTION_MAX_CHARS = 52
CAPTION_SPEAKERS = frozenset({"interviewer", "interviewee"})

BodyKind = Literal["scripted", "general", "transcript", "uncoached"]


@dataclass(frozen=True)
class Caption:
    """One transcribed line, as the panel shows it."""

    seq: int
    speaker: str
    text: str
    audio_end_s: float


def cut_caption(text: str, limit: int = CAPTION_MAX_CHARS) -> str:
    """The last `limit` characters behind a leading ellipsis: the newest words
    are the ones that prove it is hearing. A plain slice of the string, so
    nothing is reordered -- Hebrew and mixed lines stay exactly as spoken."""
    if len(text) <= limit:
        return text
    tail = text[-limit:]
    # Start at a word when one begins inside the tail, so it never opens
    # mid-word ("...y used it once"). Still a plain slice of the original.
    space = tail.find(" ")
    if 0 <= space < len(tail) - 1:
        tail = tail[space + 1:]
    return "\u2026" + tail


def level_bars(dbfs: "Optional[float]") -> int:
    """0-4 lit bars for one side: the thresholds `app/capture/levels.py`
    already judges a feed by. `None` (not measured) is 0, never a guess."""
    from app.capture.levels import GOOD_MAX_DBFS, GOOD_MIN_DBFS, SILENCE_MAX_DBFS, TOO_QUIET_MAX_DBFS

    if dbfs is None or dbfs <= SILENCE_MAX_DBFS:
        return 0
    for bars, ceiling in ((1, TOO_QUIET_MAX_DBFS), (2, GOOD_MIN_DBFS), (3, GOOD_MAX_DBFS)):
        if dbfs <= ceiling:
            return bars
    return 4


def _bars(value: Any) -> int:
    """A `levels` value as meter bars: anything not a number is 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return level_bars(float(value))


def _caption(message: "Mapping[str, Any]") -> "Optional[Caption]":
    """A `segment` message as a caption, or `None` when it cannot be one."""
    seq, end, text = message.get("seq"), message.get("audio_end_s"), message.get("text")
    if isinstance(seq, bool) or not isinstance(seq, int):
        return None
    if isinstance(end, bool) or not isinstance(end, (int, float)):
        return None
    if message.get("speaker") not in CAPTION_SPEAKERS or not isinstance(text, str) or not text.strip():
        return None
    return Caption(seq=seq, speaker=message["speaker"], text=text.strip(), audio_end_s=float(end))


def quit_is_allowed(phase: str) -> bool:
    """Whether Escape alone may close the overlay.

    Escape is a reflex key -- far easier to hit by accident than the button
    the Ctrl guard protects -- and quitting mid-interview is not free: it
    stops a live recording. Guarding the click and leaving Escape open would
    defeat the point of guarding the click.

    A pure function, and here rather than in `window.py`, so the rule can be
    tested without a display: `window.py` needs a real tkinter root, and every
    test in `app/tests/test_overlay_model.py` runs headless."""
    return phase not in (STATE_RECORDING, STATE_STOPPING)


# The mic's statuses that still show while the panel reads MIC OFF.
_SHOWN_WITH_MIC_OFF = frozenset({"dead", "unavailable"})


def _warning_texts(label: str, full: str, small: str, status: str, failed: Any,
                   reason: Any) -> "Optional[tuple[str, str]]":
    """(long, short) standing warning for a report, or `None` when it is healthy."""
    if failed:
        name = shorten(str(failed), DEVICE_NAME_MAX_CHARS)
        small_name = shorten(str(failed), DEVICE_SHORT_NAME_MAX_CHARS)
        return (DEVICE_FAILED_TEXT.format(side=label, failed=name, why=failed_why_words(reason)),
                DEVICE_FAILED_SHORT_TEXT.format(side=label, failed=small_name))
    if status == "unavailable":
        return DEVICE_UNAVAILABLE_TEXT, DEVICE_UNAVAILABLE_SHORT_TEXT
    template = DEVICE_WARNING_TEXTS.get(status)
    if template is None:
        return None
    return template.format(side=label, device=full), template.format(side=label, device=small)


@dataclass(frozen=True)
class OverlayState:
    """Immutable. Every transition returns a new value, so a render can never
    observe a half-applied change."""

    phase: str = STATE_IDLE
    project: "Optional[str]" = None
    elapsed_s: int = 0
    next_question: "Optional[str]" = None
    asked_count: int = 0
    total_count: int = 0
    coach_primary: "Optional[str]" = None
    connected: bool = False
    error: "Optional[str]" = None

    status: str = STATUS_HEALTHY
    status_side: "Optional[str]" = None
    status_reason: "Optional[str]" = None
    """The last `server_status` the interview reported: the tier, which side
    it is about, and the reason class. Three plain fields rather than the
    `ServerStatus` value itself, so this module still folds a WIRE MESSAGE in
    and owns no server type."""

    coached: bool = True
    """Whether this interview has a coach at all.

    `True` for every ordinary run, so nothing that existed before this field
    changes. `False` for an unfiled recording (`--no-coach`), where there is
    no brief, no survey and no suggestion pipeline -- so no `survey` or
    `suggestion` message will ever arrive and the two panels below have
    nothing to say for the whole interview.

    **This is the operator's INTENT, and it is not evidence.** It is derived
    at `controller.py` from how the project is FILED, before the child process
    starts, so it can only ever report what was asked for. See
    `coach_confirmed` for what actually happened."""

    loopback_only: bool = False
    """Whether this recording opened the microphone at all.

    `False` for an ordinary interview: both sides are captured, the loopback
    as `interviewee` and the microphone as `interviewer`.

    `True` for a one-sided recording -- a podcast, a webinar, anything played
    rather than spoken to. Measured on 2026-08-12 and the reason this exists:
    a podcast played through SPEAKERS put the same speech on BOTH tracks, 15
    of 21 microphone segments near-duplicating a loopback segment ~0.35s
    earlier, so 71% of the "interviewer" track was the podcast. For a
    one-sided recording the microphone has nothing to contribute and
    everything to pollute.

    It is also why the survey cannot advance in this mode -- see
    `survey_can_advance`."""

    mic_on: bool = True
    """Whether the microphone is open RIGHT NOW.

    Distinct from `loopback_only`, which is how the run STARTED and never
    changes. This one moves: the operator can release the device mid-interview
    and take it back, and the panel has to show which it currently is.

    The two interact in one direction only: a run started with no microphone
    begins with this `False`, and turning it on mid-interview builds the
    interviewer pair on demand.

    That last clause was WRONG when first written -- it claimed the child could
    already honour the request because `--only interviewee` "decided which
    devices to OPEN, not which exist". It had not built the pair at all, so the
    control fell through in silence and the operator clicked twice for nothing.
    The only test of it drove this controller against a fake session. Fixed in
    `app/main.py::_set_microphone`, and tested against a REAL one-sided run."""

    coach_mode: str = "on"
    """The coach mode the interview REPORTED (`[coach-state]`): on, muted or
    off. Set optimistically on click, then corrected by the report, exactly
    like `mic_on`."""

    hand_mark_open: bool = False
    """Whether `asked ›` stays after the coach leaves OFF (2026-11-30, issue
    #28): the interview withholds the interviewer's first segment after the
    switch from the tracker, so the question asked in it is never ticked. It
    stays until the question on screen moves on; the interview reports that
    on its `[coach-state]` line (`app/coach/hand_mark.py`); off always allows
    a hand mark."""

    asked_note: "Optional[str]" = None
    asked_note_until_s: float = 0.0
    asked_note_question_id: "Optional[str]" = None
    """Why the interview refused the last `asked ›` (`ASKED_NOTE_TEXTS`), until
    when (seconds since the recording started) it is shown, and the question
    the refused click named. The note is about that question, so it goes as
    soon as another one is on screen: a double click's "already ticked" must
    never sit over the question the first click moved the panel on to."""

    device_notices: "Mapping[str, str]" = field(default_factory=dict)
    device_notice_until: "Mapping[str, float]" = field(default_factory=dict)
    device_notice_since: "Mapping[str, float]" = field(default_factory=dict)
    device_warnings: "Mapping[str, str]" = field(default_factory=dict)
    device_warning_since: "Mapping[str, float]" = field(default_factory=dict)
    device_notes: "Mapping[str, str]" = field(default_factory=dict)
    device_short: "Mapping[str, str]" = field(default_factory=dict)
    device_names: "Mapping[str, str]" = field(default_factory=dict)
    device_clash_seen: "Mapping[str, str]" = field(default_factory=dict)
    device_statuses: "Mapping[str, str]" = field(default_factory=dict)
    mic_listening_since_s: "Optional[float]" = None
    """What the device follower last said (`[device-state]`), PER SIDE (`mic`,
    `call`): a switch notice for `DEVICE_NOTICE_VISIBLE_S` (listening, then
    hearing), the standing warning (until that side's status recovers), a dim
    note, the single-line short form of each (keyed `notice:mic`,
    `warning:call`, `note:mic`), the device name, and since when the mic has
    only been listening. See `device_lines` for which one a side shows."""

    next_question_id: "Optional[str]" = None
    """The id of the question on the panel: the one a skip names."""

    skipped_count: int = 0
    undo_question_id: "Optional[str]" = None
    undo_expires_s: int = 0

    coach_general: bool = False
    """The coach has no grounding (`start --general-coach`): an unfiled
    recording. There is no survey, so no NEXT QUESTION panel."""

    quit_confirming: bool = False
    """The tray's Quit was chosen mid-recording and the overlay is asking
    whether to stop and quit. The recording carries on while it asks."""

    coach_confirmed: "Optional[bool]" = None
    """Whether a coach actually came up, as reported by the interview itself.

    `None` until `hello` arrives -- genuinely unknown, and deliberately not
    folded into `coached`, because "we have not heard yet" and "there is no
    coach" are different and the window words them differently.

    The defect this field exists to fix, found by the 2026-08-12 audit: with
    no `ANTHROPIC_API_KEY`, `app/main.py` prints "Coach disabled: ..." and
    runs the interview with no pipeline, while this surface showed the
    "Next question" and "Coach" panels resting and empty for the entire
    interview. The guard was already written -- `UNCOACHED_TEXT` and
    `shows_coaching` -- and was wired to the wrong signal. There is no known
    case of an operator being misled by it, because nobody has yet watched a
    full record-to-stop cycle; that is why it was found by reading rather than
    by using."""

    level_you: int = 0
    level_them: int = 0
    """The last `levels` reading per side, as the 0-4 bars the meters draw.
    Bars, not dBFS: a reading that leaves the meters where they were is then an
    EQUAL state, and the panel is not rebuilt for it (review, 2026-12-17)."""

    captions: "tuple[Caption, ...]" = ()
    """The newest `CAPTION_KEEP` lines, in SPEECH order (`audio_end_s`): the
    two streams' workers finish at different times, so arrival order is not
    the order things were said."""

    transcript_only: bool = False
    """A "Just transcript" call: no coach, the captions are the panel."""

    marks_count: int = 0
    """Marked moments, as the interview reported them (`[marks] N`)."""

    dismissed_card: "Optional[str]" = None
    """The problem card the operator dismissed, by key, until the key changes."""

    # The call-done card (STATE_CALL_DONE). Set together by `call_done`.
    done_session_dir: "Optional[str]" = None
    done_project: "Optional[str]" = None
    done_label: "Optional[str]" = None
    done_length_s: int = 0
    done_covered: "Optional[tuple[int, int]]" = None
    done_marks: int = 0
    done_note: "Optional[str]" = None
    """A line under the card's buttons: "Copied", or why a move was refused."""

    # --- transitions ------------------------------------------------------

    def picking(self) -> "OverlayState":
        return replace(self, phase=STATE_PICKING, error=None)

    @staticmethod
    def call_done(*, session_dir: str, project: str, label: str, length_s: int,
                  covered: "Optional[tuple[int, int]]", marks: int = 0) -> "OverlayState":
        """A fresh state for the card: nothing of the recording carries over
        but what the card shows."""
        return OverlayState(
            phase=STATE_CALL_DONE, done_session_dir=session_dir, done_project=project,
            done_label=label, done_length_s=int(length_s), done_covered=covered,
            done_marks=max(0, int(marks)),
        )

    def with_done_note(self, note: "Optional[str]") -> "OverlayState":
        return replace(self, done_note=note)

    def new_project(self) -> "OverlayState":
        """The new-project form, with no error left over from the picker."""
        return replace(self, phase=STATE_NEW_PROJECT, error=None)

    def new_project_failed(self, message: str) -> "OverlayState":
        """The form stays open with its reason (a duplicate name, a failed
        write): sending the operator back to the picker would lose what they
        typed."""
        return replace(self, phase=STATE_NEW_PROJECT, error=message)

    def cancelled(self) -> "OverlayState":
        """Backing out of the picker returns to idle and forgets everything
        chosen -- a half-made selection surviving a cancel is how the wrong
        customer's knowledge ends up grounding the next interview."""
        return OverlayState()

    def recording(
        self,
        project: str,
        *,
        coached: bool = True,
        loopback_only: bool = False,
        general: bool = False,
        coach_mode: str = "on",
        transcript_only: bool = False,
    ) -> "OverlayState":
        """A FRESH state, never a `replace` of this one -- see `cancelled()`
        for why a half-made selection must not survive into an interview.

        That construction is also why `coached` has to be threaded here
        explicitly: any field not named on this line is silently reset to its
        default, and the default is `True`. An uncoached run would then render
        the coached panel, with no test anywhere noticing."""
        return OverlayState(
            phase=STATE_RECORDING, project=project, coached=coached,
            loopback_only=loopback_only,
            # A one-sided run starts with the device already not open.
            mic_on=not loopback_only,
            # The mode the run was ASKED to start in; the interview's own
            # `[coach-state]` report corrects it if it reached another.
            coach_general=general,
            coach_mode=coach_mode,
            transcript_only=transcript_only,
        )

    def with_microphone(self, enabled: bool) -> "OverlayState":
        """The live toggle. `replace`, not a fresh state -- unlike
        `recording()`, this happens mid-interview and every other field
        (elapsed time, the coach line, the survey) must survive it.

        Off also stops the mic's "say something" clock: the device follower
        neither follows nor judges a mic that is off, and its next report
        after "mic on" starts the clock again (post-impl audit 2026-11-30).
        Off to on stops it too: a clock a stray report started while the mic
        was off must not fire the prompt at the next poll; the follower's
        report, or `device_notice_expired`, starts it afresh (re-audit
        2026-11-30). On while already on (the interview confirming a click)
        leaves it running."""
        if enabled:
            if self.mic_on:
                return self
            return replace(self, mic_on=True, mic_listening_since_s=None)
        return replace(self, mic_on=False, mic_listening_since_s=None)

    def with_marks(self, count: int) -> "OverlayState":
        return replace(self, marks_count=max(0, int(count)))

    def card_dismissed(self, key: str) -> "OverlayState":
        return replace(self, dismissed_card=key)

    def ticked(self, elapsed_s: int) -> "OverlayState":
        if self.undo_question_id is not None and elapsed_s >= self.undo_expires_s:
            return replace(self, elapsed_s=elapsed_s, undo_question_id=None)
        return replace(self, elapsed_s=elapsed_s)

    def with_coach_mode(self, mode: str, *, hand_mark: "Optional[bool]" = None) -> "OverlayState":
        """Any mode but `on` also clears the card: a muted coach must not leave
        its last suggestion standing on the panel.

        `hand_mark` is the interview's report of the hand-mark window. `None`
        (a click, before the report) guesses it the way the interview decides
        it: leaving off opens it, anything else keeps it, so `asked ›`
        does not vanish and come back while the report is on its way."""
        if hand_mark is None:
            hand_mark = self.hand_mark_open or (self.coach_mode == "off" and mode != "off")
        if mode == "on":
            return replace(self, coach_mode=mode, hand_mark_open=hand_mark)
        return replace(self, coach_mode=mode, coach_primary=None, hand_mark_open=hand_mark)

    def with_device_report(self, payload: "Mapping[str, Any]", now_s: float) -> "OverlayState":
        """One `[device-state]` report. A side's warning is REPLACED by its
        next one and cleared by a healthy status; a switch starts that side's
        own notice, which no other side's report can overwrite."""
        side = str(payload.get("side"))
        label = DEVICE_SIDE_LABELS.get(side)
        if label is None:
            return self
        status = str(payload.get("status"))
        reason = payload.get("reason")
        switched = bool(payload.get("switched"))
        clash_with = payload.get("clash_with") or ""
        full = shorten(str(payload.get("device") or DEVICE_NO_DEVICE), DEVICE_NAME_MAX_CHARS)
        small = shorten(str(payload.get("device") or DEVICE_NO_DEVICE), DEVICE_SHORT_NAME_MAX_CHARS)
        why = why_words(reason, clash_with)
        short = {k: v for k, v in self.device_short.items()
                 if not (k.endswith(":" + side) and not k.startswith("notice:"))}

        warnings = {k: v for k, v in self.device_warnings.items() if k != side}
        since = {k: v for k, v in self.device_warning_since.items() if k != side}
        texts = _warning_texts(label, full, small, status, payload.get("failed"), reason)
        if texts is None and self._keeps_speak_prompt(side, status, switched, full):
            warnings[side] = self.device_warnings[side]
            short["warning:" + side] = self.device_short["warning:" + side]
            since[side] = self.device_warning_since[side]
        elif texts is not None:
            warnings[side], short["warning:" + side], since[side] = texts[0], texts[1], now_s
        notes = {k: v for k, v in self.device_notes.items() if k != side}
        note = DEVICE_NOTE_TEXTS.get(status) if side == "mic" else None
        if note is not None:
            notes[side] = note.format(device=full)
            short["note:" + side] = note.format(device=small)

        notices = dict(self.device_notices)
        until, noticed = dict(self.device_notice_until), dict(self.device_notice_since)
        clash_seen = {k: v for k, v in self.device_clash_seen.items() if k != side}
        if switched:
            long_text = (DEVICE_SWITCH_TEXT.format(side=label, device=full, why=why) if why
                         else DEVICE_SWITCH_NO_WHY_TEXT.format(side=label, device=full))
            notices[side] = long_text + DEVICE_LISTENING_SUFFIX
            short["notice:" + side] = (
                DEVICE_SWITCH_NO_WHY_TEXT.format(side=label, device=small) + DEVICE_LISTENING_SUFFIX)
            until[side], noticed[side] = now_s + DEVICE_NOTICE_VISIBLE_S, now_s
        elif reason == "clash-kept" and clash_with:
            clash_seen[side] = clash_with
            if self.device_clash_seen.get(side) != clash_with:
                notices[side] = DEVICE_CLASH_STAY_TEXT.format(side=label, device=full, why=why)
                short["notice:" + side] = DEVICE_CLASH_STAY_SHORT_TEXT.format(side=label, device=small)
                until[side], noticed[side] = now_s + DEVICE_NOTICE_VISIBLE_S, now_s
        elif status == "hearing" and side in notices and notices[side].endswith(DEVICE_LISTENING_SUFFIX):
            notices[side] = notices[side][: -len(DEVICE_LISTENING_SUFFIX)] + DEVICE_HEARING_SUFFIX
            tail = short.get("notice:" + side, "")
            if tail.endswith(DEVICE_LISTENING_SUFFIX):
                short["notice:" + side] = tail[: -len(DEVICE_LISTENING_SUFFIX)] + DEVICE_HEARING_SUFFIX

        listening_since = self.mic_listening_since_s
        if side == "mic":
            if status != "listening":
                listening_since = None
            elif switched or listening_since is None:
                listening_since = now_s
        return replace(
            self, device_notices=notices, device_notice_until=until, device_notice_since=noticed,
            device_warnings=warnings, device_warning_since=since, device_notes=notes,
            device_short=short, device_names={**self.device_names, side: full},
            device_clash_seen=clash_seen, device_statuses={**self.device_statuses, side: status},
            mic_listening_since_s=listening_since)._settled()

    def _keeps_speak_prompt(self, side: str, status: str, switched: bool, device: str) -> bool:
        """A repeated `listening` report must not drop the "say something" prompt."""
        return (side == "mic" and status == "listening" and not switched
                and self.device_warnings.get(side) == DEVICE_SPEAK_TEXT.format(device=device))

    def device_notice_expired(self, now_s: float) -> "OverlayState":
        """On the poll's clock: fades each side's switch notice (its standing
        warning, if any, shows again), and asks the operator to speak once the
        mic has only listened for `DEVICE_SPEAK_AFTER_S`."""
        state = self
        gone = [s for s, t in state.device_notice_until.items() if now_s >= t]
        if gone:
            state = replace(
                state,
                device_notices={k: v for k, v in state.device_notices.items() if k not in gone},
                device_notice_until={k: v for k, v in state.device_notice_until.items() if k not in gone},
                device_notice_since={k: v for k, v in state.device_notice_since.items() if k not in gone},
                device_short={k: v for k, v in state.device_short.items()
                              if not (k.startswith("notice:") and k[7:] in gone)})
        since = state.mic_listening_since_s
        if state.mic_on and since is None and state.device_statuses.get("mic") == "listening":
            # Back on after `with_microphone(False)` stopped the clock, with no
            # new report: the follower de-duplicates an unchanged `listening`
            # when it never saw the mic off (an off and on inside one of its
            # ticks, or a refused off). Start the clock here (re-audit 2026-11-30).
            state = replace(state, mic_listening_since_s=now_s)
            since = now_s
        if (state.mic_on and since is not None and now_s - since >= DEVICE_SPEAK_AFTER_S
                and "mic" not in state.device_warnings):
            name = state.device_names.get("mic", DEVICE_NO_DEVICE)
            small = shorten(name, DEVICE_SHORT_NAME_MAX_CHARS)
            state = replace(
                state,
                device_warnings={**state.device_warnings, "mic": DEVICE_SPEAK_TEXT.format(device=name)},
                device_warning_since={**state.device_warning_since, "mic": now_s},
                device_short={**state.device_short, "warning:mic": DEVICE_SPEAK_TEXT.format(device=small)})
        return state._settled()

    def device_item(self, side: str) -> "Optional[tuple[str, str]]":
        """(kind, long text) for one side's device line: kind is `warning`,
        `notice` (a switch, fading) or `note` (dim). Same rules as
        `_segment`, which the older two-line area draws from."""
        segment = self._segment(side)
        if segment is None:
            return None
        long_text, _short, warning = segment
        if warning:
            return "warning", long_text
        if self.device_notices.get(side) == long_text:
            return "notice", long_text
        return "note", long_text

    @property
    def problem_key(self) -> "Optional[str]":
        """Which problem card is due, by key, before any dismissal: the
        server's report first (`<reason>:<side>`, the keys of
        `app.status_words.CARDS`), then a device warning
        (`device:<side>:<text>`), then a switch notice (`notice:<side>`)."""
        if self.status == STATUS_FAILED and self.status_side != FAILED_SIDE_COACH:
            return "stream-failure:-"
        if self.status == STATUS_DEGRADED:
            if self.status_reason == REASON_LAGGING:
                return "lagging:-"
            if self.status_reason in (REASON_NO_AUDIO, REASON_NO_TRANSCRIPT) and self.status_side in (
                    "interviewer", "interviewee"):
                return f"{self.status_reason}:{self.status_side}"
        # The same order as the health line (`app/overlay/health.py`): a
        # device warning, then the coach, then a switch notice.
        for side in ("call", "mic"):
            item = self.device_item(side)
            if item is not None and item[0] == "warning":
                return f"device:{side}:{item[1]}"
        if self.status == STATUS_FAILED:
            return "coach-failure:coach"
        for side in ("call", "mic"):
            item = self.device_item(side)
            if item is not None and item[0] == "notice":
                return f"notice:{side}"
        return None

    def _settled(self) -> "OverlayState":
        """A dismissal lasts only while its problem does: once the due card
        is another one (or none), the next time this problem comes back it
        shows again."""
        if self.dismissed_card is not None and self.problem_key != self.dismissed_card:
            return replace(self, dismissed_card=None)
        return self

    def _segment(self, side: str) -> "Optional[tuple[str, str, bool]]":
        """(long, short, is_warning) for one side. R18: its live switch notice
        if newer than its own standing warning, else the warning, else a note.

        A mic the operator has off shows nothing (the follower neither follows
        nor judges it), unless it is off because it DIED: then "stopped
        recording", or why it could not be restarted, is exactly what to show.
        The watch being unavailable is about the whole run and always shows."""
        if side == "mic" and not self.mic_on and self.device_statuses.get(side) not in _SHOWN_WITH_MIC_OFF:
            return None
        notice, warning = self.device_notices.get(side), self.device_warnings.get(side)
        if notice is not None and (
                warning is None
                or self.device_notice_since.get(side, 0.0) >= self.device_warning_since.get(side, 0.0)):
            return notice, self.device_short.get("notice:" + side, notice), False
        if warning is not None:
            return warning, self.device_short.get("warning:" + side, warning), True
        note = self.device_notes.get(side)
        if note is not None:
            return note, self.device_short.get("note:" + side, note), False
        return None

    @property
    def device_lines(self) -> "tuple[tuple[str, bool], ...]":
        """What the notice area shows, as (text, is_warning) per line (never
        more than two): nothing, one side's long form wrapped over its two
        lines, or both sides' one line each (short form). Every text is cut so it can never clip or widen the
        fixed area. Two sides saying the same thing (the watch being
        unavailable) say it once."""
        segments = [seg for seg in (self._segment("mic"), self._segment("call")) if seg is not None]
        if len(segments) == 2 and segments[0][0] == segments[1][0]:
            segments = segments[:1]
        if len(segments) == 1:
            long_text, short_text, warning = segments[0]
            # A long form that would clip falls back to the short one rather than lose its tail.
            wrapped = textwrap.wrap(long_text, DEVICE_CHARS_PER_LINE)
            if len(wrapped) > 2:
                wrapped = textwrap.wrap(shorten(short_text, DEVICE_LINE_MAX_CHARS), DEVICE_CHARS_PER_LINE)
            return tuple((line, warning) for line in wrapped[:2])
        return tuple((shorten(seg[1], DEVICE_CHARS_PER_LINE), seg[2]) for seg in segments)

    def with_asked_note(
        self, refused: str, *, now_s: float, question_id: "Optional[str]" = None,
    ) -> "OverlayState":
        """The interview refused an `asked ›` and said why. An unknown reason
        changes nothing: a note must never be a guess. `question_id` is the
        question the refused click named (`None`: the one on screen); a
        refusal about a question no longer on screen draws nothing."""
        text = ASKED_NOTE_TEXTS.get(refused)
        if question_id is None:
            question_id = self.next_question_id
        if text is None or question_id != self.next_question_id:
            return self
        return replace(self, asked_note=text, asked_note_until_s=now_s + ASKED_NOTE_VISIBLE_S,
                       asked_note_question_id=question_id)

    def asked_note_expired(self, now_s: float) -> "OverlayState":
        if self.asked_note is None or now_s < self.asked_note_until_s:
            return self
        return replace(self, asked_note=None)

    def coach_hidden(self) -> "OverlayState":
        return replace(self, coach_primary=None)

    def skipped(self, question_id: str) -> "OverlayState":
        return replace(
            self, undo_question_id=question_id, undo_expires_s=self.elapsed_s + UNDO_VISIBLE_S,
        )

    def undo_used(self) -> "OverlayState":
        return replace(self, undo_question_id=None)

    def asking_to_quit(self) -> "OverlayState":
        return replace(self, quit_confirming=True)

    def quit_declined(self) -> "OverlayState":
        return replace(self, quit_confirming=False)

    def stopping(self) -> "OverlayState":
        # A stop under way answers the question: nothing is left to ask.
        return replace(self, phase=STATE_STOPPING, quit_confirming=False)

    def failed(self, message: str) -> "OverlayState":
        return replace(self, phase=STATE_IDLE, error=message)

    # --- wire messages ----------------------------------------------------

    def applied(self, message: "dict[str, Any]") -> "OverlayState":
        """Folds one wire message in. Unknown types are IGNORED rather than
        raising: the phone surface and this one consume the same broadcast,
        and a message added for the phone must never take the overlay down
        mid-interview."""
        kind = message.get("type")
        if kind == "hello":
            # `coach_enabled` is read with an explicit `is None` test rather
            # than `bool(...)`: an older interview that does not send the key
            # leaves this UNKNOWN, and coercing a missing key to `False` would
            # make the overlay announce a broken coach on a run that has a
            # working one. Absent means unknown; only a real `false` means no.
            reported = message.get("coach_enabled")
            return replace(
                self,
                connected=True,
                project=message.get("project") or self.project,
                coach_confirmed=(None if reported is None else bool(reported)),
            )
        if kind == "survey":
            text = message.get("next_question_text")
            return replace(
                self,
                next_question=text,
                next_question_id=message.get("next_question_id"),
                # A refusal note is about the question it named: gone with it.
                asked_note=(self.asked_note
                            if message.get("next_question_id") == self.asked_note_question_id else None),
                skipped_count=int(message.get("skipped_count") or 0),
                asked_count=int(message.get("asked_count") or 0),
                total_count=int(message.get("total_count") or 0),
            )
        if kind == "suggestion":
            # The primary only. The phone shows ranked alternatives; this
            # surface is read in under a second while a customer is talking,
            # and a second option is a decision to make rather than a
            # question to ask.
            #
            # The key is `primary`, and it must stay whatever
            # `app/web/hub.py::suggestion_payload` actually emits --
            # `WIRE_SUGGESTION_KEYS` pins that to {type, primary,
            # alternatives}. This read said `candidates` from the day the
            # overlay was written, so the coach panel could never populate:
            # both suites passed because each built its own dict and neither
            # crossed the seam. `test_overlay_model.py` now feeds this the
            # REAL payload builder's output.
            primary = message.get("primary")
            if self.coach_mode != "on":
                # The interview sends nothing while muted or off, so this is a
                # broadcast already in flight when the operator clicked.
                return self
            return replace(self, coach_primary=primary or None)
        if kind == "levels":
            return replace(self, level_you=_bars(message.get("interviewer")),
                           level_them=_bars(message.get("interviewee")))
        if kind == "segment":
            caption = _caption(message)
            if caption is None or any(c.seq == caption.seq for c in self.captions):
                return self
            ordered = sorted((*self.captions, caption), key=lambda c: (c.audio_end_s, c.seq))
            return replace(self, captions=tuple(ordered[-CAPTION_KEEP:]))
        if kind == "server_status":
            # The one message about the CAPTURE, and it was dropped by the
            # catch-all below from the day this surface was written. The phone
            # page was the only client that rendered it -- so on an
            # overlay-run interview a muted customer stayed invisible, live.
            #
            # Keys per `app/web/status.py::status_message`, which is the only
            # function permitted to build this payload. A missing `status` is
            # read as healthy: a message this surface cannot understand must
            # not become a red banner over a working recording.
            return replace(
                self,
                status=message.get("status") or STATUS_HEALTHY,
                status_side=message.get("failed_side"),
                status_reason=message.get("reason"),
            )._settled()
        return self

    # --- what the window draws -------------------------------------------

    @property
    def error_is_failure(self) -> bool:
        """Whether the idle error is a real failure, drawn red. A cleanly
        stopped call reports `CLEAN_EXIT_MESSAGE`; drawn red, it read as a
        crash (UX redesign phase 1)."""
        return self.error is not None and self.error != CLEAN_EXIT_MESSAGE

    @property
    def body_kind(self) -> BodyKind:
        """Which body the live panel draws (spec phase 2, "Body by call type")."""
        if self.transcript_only:
            return "transcript"
        if not self.shows_coaching:
            return "uncoached"
        return "general" if self.coach_general else "scripted"

    @property
    def newest_caption_seq(self) -> "Optional[int]":
        return self.captions[-1].seq if self.captions else None

    @property
    def has_status_line(self) -> bool:
        """Whether there is anything to say about the capture at all.

        Healthy draws NOTHING. A permanently-present status line trains the
        eye to skip it -- the same argument this module already makes about
        the always-present empty coach box -- and this panel's whole job is
        being readable at a glance while someone is talking."""
        return self.status != STATUS_HEALTHY

    @property
    def status_is_failure(self) -> bool:
        """Whether the window should paint this as a failure rather than as
        something to look at.

        Degraded is deliberately NOT a failure: capture is running. Painting
        it red would be the false alarm in colour rather than in words."""
        return self.status == STATUS_FAILED

    @property
    def status_line(self) -> str:
        if self.status == STATUS_DEGRADED:
            if self.status_reason == REASON_NO_AUDIO:
                # Two remedies, not one: ask them to unmute, versus check your
                # own microphone. The operator cannot tell which from a
                # transcript that has simply stopped moving.
                return (
                    STATUS_NO_AUDIO_MINE_TEXT
                    if self.status_side == "interviewer"
                    else STATUS_NO_AUDIO_THEIRS_TEXT
                )
            if self.status_reason == REASON_NO_TRANSCRIPT:
                return (
                    STATUS_NO_TRANSCRIPT_MINE_TEXT
                    if self.status_side == "interviewer"
                    else STATUS_NO_TRANSCRIPT_THEIRS_TEXT
                )
            if self.status_reason == REASON_LAGGING:
                return STATUS_LAGGING_TEXT
        if self.status_side == FAILED_SIDE_COACH:
            # A dead reasoning layer is not a dead recording (OPS-05): the
            # transcript is fine and only the suggestions stopped.
            return STATUS_COACH_DOWN_TEXT
        return STATUS_STREAM_DOWN_TEXT

    @property
    def shows_coaching(self) -> bool:
        """Whether the window draws the next-question and coach regions at
        all.

        The rule lives here rather than in `window.py` for the reason
        `quit_is_allowed` does: the window needs a real tkinter root and
        cannot be constructed headless, so anything testable belongs in this
        module and the window's job is only to call it.

        Two signals, and the ORDER matters. `coached` is what the operator
        asked for and is known immediately; `coach_confirmed` is what the
        interview reported and arrives with `hello`. Either one saying no is
        enough to stop promising suggestions. `coach_confirmed is None` --
        the window between pressing record and the socket connecting -- keeps
        the panels up, because that gap is a second or two and blanking the
        surface for it would flicker on every single run."""
        return self.coached and self.coach_confirmed is not False

    @property
    def coaching_absence_line(self) -> str:
        """WHY there is no coaching panel, worded for the situation.

        Returned by the model rather than chosen in `window.py` so that the
        two situations cannot quietly collapse into one sentence at the point
        of drawing -- which is how the original defect stayed invisible."""
        if not self.coached:
            return UNCOACHED_TEXT
        return COACH_UNAVAILABLE_TEXT

    @property
    def question_line(self) -> str:
        if not self.survey_can_advance and self.coach_mode != "off":
            # With the coach off nothing advances the survey but the operator,
            # microphone or not, so the question itself is what they need.
            # Said BEFORE any of the resting states below, which all describe a
            # survey that is waiting for something. This one is not waiting.
            return QUESTION_NO_MIC_TEXT
        if self.next_question:
            return self.next_question
        if self.total_count and self.asked_count >= self.total_count:
            return QUESTION_EXHAUSTED_TEXT
        if self.script_is_done:
            # Skips count towards the end too: without this, skipping the last
            # questions fell through to "loading the survey...".
            return QUESTION_DONE_TEXT
        if self.total_count == 0 and self.connected:
            return QUESTION_EXHAUSTED_TEXT if self.asked_count else QUESTION_RESTING_TEXT
        return QUESTION_RESTING_TEXT

    @property
    def script_is_done(self) -> bool:
        """Every survey question is asked or skipped: nothing is left to show."""
        return bool(self.total_count) and self.asked_count + self.skipped_count >= self.total_count

    @property
    def mic_line(self) -> str:
        """What the microphone control says. The STATE, not the verb.

        "MIC ON" / "MIC OFF" reads as what is true now; "mute" would read as
        what will happen if pressed, and the two are read differently at a
        glance by someone mid-conversation. Every conferencing tool shows the
        state for the same reason."""
        return MIC_ON_TEXT if self.mic_on else MIC_OFF_TEXT

    @property
    def survey_can_advance(self) -> bool:
        """Whether the survey panel can ever move.

        `CoverageDetector` is fed the INTERVIEWER stream only -- a survey
        question is marked asked when the INTERVIEWER is heard asking it. A
        loopback-only recording never opens the microphone, so there is no
        interviewer stream and nothing can ever be detected. The panel would
        show question one for the whole recording and look live doing it.

        The coach itself is unaffected and stays on: suggestions are generated
        from the INTERVIEWEE stream, which is exactly the stream a one-sided
        recording does have."""
        return not self.loopback_only and self.mic_on

    @property
    def coach_line(self) -> str:
        if self.coach_mode == "muted":
            return COACH_MUTED_TEXT
        if self.coach_mode == "off":
            return COACH_OFF_TEXT
        return self.coach_primary or COACH_RESTING_TEXT

    @property
    def shows_question_panel(self) -> bool:
        """The NEXT QUESTION region: coaching, with a survey to advance. A
        general coach has none."""
        return self.shows_coaching and not self.coach_general

    @property
    def script_paused_line(self) -> "Optional[str]":
        """Said under the next question while the coach is OFF, and only while
        there is a question to move past. Muted still runs the tracker, so its
        script still moves and needs no such line."""
        if self.coach_mode != "off" or not self.shows_question_panel:
            return None
        if self.next_question is None or self.script_is_done:
            return None
        return SCRIPT_PAUSED_TEXT

    @property
    def shows_coach_controls(self) -> bool:
        """The hide / mute / off row and the skip control: exactly where the
        coaching regions are drawn, and nowhere else."""
        return self.shows_coaching

    @property
    def can_share_tab(self) -> bool:
        """`share tab` (2026-12-07): once the interview's server is up -- the
        socket said hello, so the token is known -- and until stop is pressed."""
        return self.phase == STATE_RECORDING and self.connected

    @property
    def can_skip(self) -> bool:
        return self.next_question_id is not None

    @property
    def can_mark_asked(self) -> bool:
        """`asked ›`: while the coach is OFF, and after it leaves off until
        the interview reports the question on screen has moved on
        (`hand_mark_open`). Otherwise the tracker hears the question being
        asked; a hand mark there would be a second, competing record of the
        same fact. With no microphone open and the coach not off, the panel
        shows `QUESTION_NO_MIC_TEXT` instead of the question, so nothing is
        offered: a hand mark must name a question the operator can see."""
        allowed = self.coach_mode == "off" or (self.hand_mark_open and self.survey_can_advance)
        return allowed and self.shows_question_panel and self.can_skip

    @property
    def shows_undo(self) -> bool:
        return self.undo_question_id is not None

    @property
    def has_coach_line(self) -> bool:
        return self.coach_primary is not None

    @property
    def progress_line(self) -> str:
        line = f"{self.asked_count} of {self.total_count} asked"
        if self.skipped_count:
            line += f", {self.skipped_count} skipped"
        return line


def format_elapsed(elapsed_s: int) -> str:
    """`MM:SS`, and `H:MM:SS` only once an hour has passed.

    Zero-padded minutes below an hour so the field does not change WIDTH as
    the interview runs -- a timer that reflows the panel beside it is
    movement in the operator's peripheral vision for no information."""
    elapsed_s = max(0, int(elapsed_s))
    hours, remainder = divmod(elapsed_s, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"
