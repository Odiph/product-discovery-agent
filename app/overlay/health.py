"""The live panel's health line and problem cards (UX redesign phase 2).

Mockup: docs/superpowers/specs/2026-12-13-ux-redesign-mockups/live-health.html
screens A and B. Decided here from an `OverlayState`, headless; the window
only draws. Every word comes from `app/status_words.py`.

The worst thing wins, in this order: transcription stopped, a side not heard
or not written down, falling behind, a device warning, the coach not
answering, a device switch, the microphone released, and otherwise live.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

from app import status_words as words
from app.overlay.model import OverlayState, level_bars  # noqa: F401 -- level_bars re-exported
from app.web.status import (
    FAILED_SIDE_COACH,
    REASON_LAGGING,
    REASON_NO_AUDIO,
    REASON_NO_TRANSCRIPT,
    STATUS_DEGRADED,
    STATUS_FAILED,
)

Tone = Literal["ok", "warn", "bad", "dim"]

# The wire's speaker for each meter, and the device follower's side for it.
_DEVICE_SIDE = {"interviewer": "mic", "interviewee": "call"}


@dataclass(frozen=True)
class HealthView:
    you_bars: "Optional[int]"
    them_bars: int
    you_warn: bool
    them_warn: bool
    word: str
    tone: Tone


def _server_word(state: OverlayState) -> "Optional[tuple[str, Tone, Optional[str]]]":
    """(word, tone, warned speaker) from the server's report, or `None`."""
    if state.status == STATUS_FAILED:
        if state.status_side == FAILED_SIDE_COACH:
            return None
        return words.WORD_STOPPED, "bad", None
    if state.status != STATUS_DEGRADED:
        return None
    if state.status_reason == REASON_LAGGING:
        return words.WORD_BEHIND, "warn", None
    if state.status_reason == REASON_NO_AUDIO:
        mine = state.status_side == "interviewer"
        return (words.WORD_CANT_HEAR_YOU if mine else words.WORD_CANT_HEAR_THEM), "warn", state.status_side
    if state.status_reason == REASON_NO_TRANSCRIPT:
        return words.WORD_NOT_WRITING, "warn", state.status_side
    return None


def _word(state: OverlayState) -> "tuple[str, Tone, Optional[str]]":
    server = _server_word(state)
    if server is not None:
        return server
    for speaker in ("interviewee", "interviewer"):
        item = state.device_item(_DEVICE_SIDE[speaker])
        if item is not None and item[0] == "warning":
            mine = speaker == "interviewer"
            return (words.WORD_CANT_HEAR_YOU if mine else words.WORD_CANT_HEAR_THEM), "warn", speaker
    if state.status == STATUS_FAILED:
        return words.WORD_COACH_DOWN, "warn", None
    if any(state.device_item(side) and state.device_item(side)[0] == "notice" for side in ("call", "mic")):
        return words.WORD_SWITCHED, "warn", None
    if not state.mic_on and not state.loopback_only:
        return words.WORD_MIC_OFF, "dim", None
    return words.WORD_LIVE, "ok", None


def health_view(state: OverlayState) -> HealthView:
    word, tone, warned = _word(state)
    if state.loopback_only and not state.mic_on:
        you_bars: "Optional[int]" = None
    else:
        you_bars = state.level_you if state.mic_on else 0
    return HealthView(
        you_bars=you_bars, them_bars=state.level_them,
        you_warn=warned == "interviewer", them_warn=warned == "interviewee",
        word=word, tone=tone,
    )


@dataclass(frozen=True)
class Card:
    key: str
    what: str
    cause: "Optional[str]"
    action: "Optional[str]"
    action_side: "Optional[str]"
    dismiss: "Optional[str]"
    tone: Literal["warn", "bad", "info"]


def _card_for(state: OverlayState, key: str) -> "Optional[Card]":
    if key in words.CARDS:
        what, cause, action, dismiss = words.CARDS[key]
        side = key.split(":")[1]
        return Card(key=key, what=what, cause=cause, action=action,
                    action_side=_DEVICE_SIDE.get(side) if action else None, dismiss=dismiss,
                    tone="bad" if key == "stream-failure:-" else "warn")
    kind, side = key.split(":")[:2]
    item = state.device_item(side)
    if item is None:
        return None
    if kind == "notice":
        return Card(key=key, what=item[1], cause=None, action=None, action_side=None,
                    dismiss=None, tone="info")
    action = words.PICK_CALL_AUDIO if side == "call" else words.PICK_MICROPHONE
    return Card(key=key, what=item[1], cause=None, action=action, action_side=side,
                dismiss=words.DISMISS_HIDE, tone="warn")


def problem_card(state: OverlayState) -> "Optional[Card]":
    """The one card the panel shows under the health line, or `None`. A card
    the operator dismissed stays away while its key holds; a card with no
    dismiss link (transcription stopped) cannot be dismissed."""
    key = state.problem_key
    if key is None:
        return None
    card = _card_for(state, key)
    if card is not None and card.dismiss is not None and state.dismissed_card == key:
        return None
    return card
