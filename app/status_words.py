"""Every status word and problem sentence the live surfaces show (UX redesign,
"Shared vocabulary"). The overlay's panel, its pill and its problem cards all
read from here, so two surfaces can never word the same fact differently.
The results home (phase 4) and the phone page's resting texts join later.

Plain data, no imports from the app: anything may import this.
"""
from __future__ import annotations

from typing import Optional

# --- the health line and the pill: one short word for the worst thing -----
WORD_LIVE = "live"
WORD_BEHIND = "falling behind"
WORD_CANT_HEAR_THEM = "can't hear them"
WORD_CANT_HEAR_YOU = "can't hear you"
WORD_NOT_WRITING = "not transcribing"
WORD_COACH_DOWN = "coach not answering"
WORD_STOPPED = "transcription stopped"
WORD_SWITCHED = "device switched"
WORD_MIC_OFF = "mic off"

# --- problem cards, keyed "<reason>:<side>" --------------------------------
# (what happened, the remedy the code knows, the fix link, the dismiss link).
# The remedy repeats what today's status lines already say; a card never
# guesses a cause the code does not know. `None` means "no such link".
PICK_CALL_AUDIO = "pick call audio \u203a"
PICK_MICROPHONE = "pick microphone \u203a"
DISMISS_QUIET = "They're just quiet"
DISMISS_HIDE = "Hide"

CARDS: "dict[str, tuple[str, Optional[str], Optional[str], Optional[str]]]" = {
    "no-audio:interviewee": (
        "Nothing from the call.", "Are they still unmuted?", PICK_CALL_AUDIO, DISMISS_QUIET),
    "no-audio:interviewer": (
        "Nothing from your microphone.", "Check it is unmuted.", PICK_MICROPHONE, DISMISS_HIDE),
    "no-transcript:interviewee": (
        "Sound from the call, but nothing written down.",
        "Check you are capturing the output the call plays through.", PICK_CALL_AUDIO, DISMISS_HIDE),
    "no-transcript:interviewer": (
        "Sound from your microphone, but nothing written down.",
        "Check the right microphone is selected.", PICK_MICROPHONE, DISMISS_HIDE),
    "lagging:-": ("The transcript is falling behind.", None, None, DISMISS_HIDE),
    "coach-failure:coach": (
        "The coach is not answering. The recording continues.", None, None, DISMISS_HIDE),
    "stream-failure:-": ("Transcription stopped on the laptop.", None, None, None),
}

# --- the older one-line status texts (moved from app/overlay/model.py) ------
# Still drawn where the panel shows a single line; `app.overlay.model`
# re-exports them under the same names.
STATUS_NO_AUDIO_THEIRS_TEXT = "no audio from the call -- are they still unmuted?"
STATUS_NO_AUDIO_MINE_TEXT = "no audio from your microphone -- check it is unmuted"
STATUS_LAGGING_TEXT = "audio is arriving late -- the transcript is behind"
STATUS_NO_TRANSCRIPT_THEIRS_TEXT = (
    "nothing transcribed from the call -- check you are capturing the output it plays through")
STATUS_NO_TRANSCRIPT_MINE_TEXT = "nothing transcribed from your microphone -- check the right one is selected"
STATUS_COACH_DOWN_TEXT = "suggestions unavailable -- the recording continues"
STATUS_STREAM_DOWN_TEXT = "transcription stopped on the laptop"
