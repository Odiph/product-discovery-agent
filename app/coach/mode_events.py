"""The coach-control event names, in a module with no dependencies.

Written by `app/coach/pipeline.py` (mute / off / on) and `app/coach/controls.py`
(hide); read by post-call readers such as `app/session/render.py`, which must
not pull in the pipeline (and the model SDK behind it) just to spell an event.
Pinned once here and imported everywhere, never respelled."""

EVENT_COACH_MUTED = "coach-muted"
EVENT_COACH_UNMUTED = "coach-unmuted"
EVENT_COACH_OFF = "coach-off"
EVENT_COACH_ON = "coach-on"
EVENT_COACH_HIDDEN = "coach-hidden"
# A muted cycle's count of suggestions that WOULD have been shown. Counts only.
EVENT_SUGGESTION_MUTED = "coach-suggestion-muted"
MODE_EVENTS = (EVENT_COACH_MUTED, EVENT_COACH_UNMUTED, EVENT_COACH_OFF, EVENT_COACH_ON)
