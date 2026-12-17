"""The overlay's palette, fonts and sizes.

Shared by `window.py` and `picker_view.py`; moved out of `window.py` (UX
redesign phase 1) so the picker can be drawn in its own module without an
import cycle. Values unchanged.
"""

# 0.85, not lower. Below about 0.8 the white text starts picking up whatever
# is behind it and the panel stops being readable at a glance, which is the
# only thing this surface is for.
WINDOW_ALPHA = 0.85

# The greys are WARM (a red-ish channel bias), not the neutral near-blacks
# they replaced. Over a video call -- which is what is behind this window --
# a neutral grey at 0.85 alpha picks up the blue of a screen-lit face and
# reads slightly cold and clinical; the warm steps sit against skin tones
# instead of competing with them.
BG = "#1f1e1d"
BG_PANEL = "#2b2a28"
# One step lighter than the panels, so the only control on the idle surface
# reads as raised rather than as another region of text.
BG_BUTTON = "#3d3c39"
FG = "#faf9f5"
FG_DIM = "#a8a49b"

# THREE accents, three meanings, and they must not be confusable at a glance
# on a translucent surface. The split is the same one this file has always
# made; only the values moved.
ACCENT = "#e5484d"      # the recording dot, and only that
# Clay. The coach's own colour, and the one thing on this surface that is
# meant to look like it comes from somewhere.
ACCENT_COACH = "#d97757"
# Hints are instructions, not errors. This used to be amber, which sat close
# enough to the clay above that a hint and a coach line could be taken for
# each other on a translucent panel at arm's length -- so it is pushed toward
# gold, away from the clay's red, while staying clearly not-red.
ACCENT_HINT = "#e3b341"
# The floater's "all healthy" light. The only green on this surface, and only on the
# pill: the full panel draws nothing at all when things are fine.
ACCENT_OK = "#46a758"
# The live panel's captions (UX redesign phase 2, mockup live-health.html):
# a darker well, YOU in blue, THEM in the coach's orange.
BG_CAPTIONS = "#171716"
CAPTION_YOU = "#7aa2d6"
CAPTION_THEM = ACCENT_COACH
FONT_CAPTION = ("Segoe UI", 9)

# The floater (2026-12-06). The control that folds the panel into it, and the
# name its spot is remembered under.
FOLD_GLYPH = "\u2581"
FLOATER_NAME = "floater"
# At most 8 cells, 3px each: the bar sits in the NEXT QUESTION header beside
# skip, undo and asked, and must not be what widens the panel (review 2026-12-06).
COVERAGE_CELLS = 8

# What "bigger" means. 1.6 rather than a timid 1.25: the reason to enlarge
# this window is that a suggestion could not be read at a glance mid-sentence,
# and a size bump too small to fix that is worse than none -- it costs the
# screen space without buying the legibility.
EXPANDED_SCALE = 1.6

FONT_LABEL = ("Segoe UI", 8, "bold")
FONT_BODY = ("Segoe UI", 13)
FONT_QUESTION = ("Segoe UI", 15, "bold")
FONT_TIMER = ("Consolas", 12, "bold")
# The idle control carries the whole surface; letter-spacing is not available
# in tkinter, so weight and size do the work instead. Consolas bold since the
# arcade look (2026-12-06): it is the banner's type.
FONT_RECORD = ("Consolas", 12, "bold")
# Section titles and the controls' own words (REC, STOP, NEXT QUESTION, COACH):
# the banner's Consolas bold. Only titles: every sentence read mid-call (the
# question, the coach line, hints, status) stays Segoe UI, which reads faster.
FONT_TITLE = ("Consolas", 9, "bold")
# The chrome glyphs (fold, size) are in neither Segoe UI nor Consolas, and Tk
# does not fall back for them: they drew as boxes with an X (2026-12-06).
FONT_GLYPH = ("Segoe UI Symbol", 9)
# The picker's call-type switch (UX redesign phase 1): a choice, not a title.
FONT_SWITCH = ("Segoe UI", 10, "bold")
# The panel's frame, the banner's own.
FRAME_PX = 2

PAD = 12
WRAP_PX = 380
IDLE_WIDTH = 260
RECORDING_WIDTH = 420
# The NEW CALL picker and the new-project form, as in the mockups.
PICKER_WIDTH = 300
# How often a held control's bar is redrawn while it fills.
HOLD_TICK_MS = 50
# A release sooner than this was a click, not a hold that gave up: it gets
# the "hold the button" hint. Later releases were deliberate and stay quiet.
HOLD_HINT_BEFORE_S = 0.25
