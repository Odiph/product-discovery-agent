"""The live panel's `⋯` menu (UX redesign phase 2, mockup screen 3), decided
from an `OverlayState`, headless. The microphone, the share page, the coach
modes, marking a moment on an interview, the sound settings and the panel
size move here so the body stays small; `window.py` only turns these items
into a `tk.Menu` and each action key into its callback.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.overlay import model
from app.overlay.model import OverlayState


@dataclass(frozen=True)
class MenuItem:
    label: str
    action: str
    enabled: bool = True


def _coach_items(state: OverlayState) -> "list[MenuItem]":
    """What can be done FROM the current coach mode, like the old COACH header."""
    if not state.shows_coach_controls or state.transcript_only:
        return []
    if state.coach_mode == "off":
        return [MenuItem(model.MENU_COACH_ON, "coach:on")]
    if state.coach_mode == "muted":
        return [MenuItem(model.MENU_COACH_UNMUTE, "coach:on"), MenuItem(model.MENU_COACH_OFF, "coach:off")]
    items = [MenuItem(model.MENU_COACH_MUTE, "coach:muted"), MenuItem(model.MENU_COACH_OFF, "coach:off")]
    if state.has_coach_line:
        items.insert(0, MenuItem(model.MENU_COACH_HIDE, "coach:hide"))
    return items


def panel_menu(state: OverlayState, *, sound_settings: bool) -> "tuple[MenuItem, ...]":
    """The menu, top to bottom. `sound_settings`: whether this OS can open
    its sound settings (`app/overlay/sound_settings.py`)."""
    items = [MenuItem(model.MENU_MIC_ON if state.mic_on else model.MENU_MIC_OFF, "mic")]
    if state.can_share_tab:
        items.append(MenuItem(model.MENU_SHARE_TAB, "share"))
    items.extend(_coach_items(state))
    if not state.transcript_only:
        # A Just-transcript call has the button in its body instead.
        items.append(MenuItem(model.MENU_MARK, "mark"))
    if sound_settings:
        items.append(MenuItem(model.MENU_SOUND, "sound"))
    items.append(MenuItem(model.MENU_SIZE, "size"))
    return tuple(items)
