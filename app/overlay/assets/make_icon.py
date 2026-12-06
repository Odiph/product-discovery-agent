"""The app icon, drawn as a 16x16 pixel grid: `python -m app.overlay.assets.make_icon`.

"PDA" in 3x5 block letters, cream with a 1px orange drop shadow (the loading
banner's title, in miniature) that falls only OUTSIDE each letter's box, so the
holes in P, D and A stay dark and the word still reads at 16px. Below it, a
small red record bar; behind it, the overlay's dark tile with its four corner
pixels cut away. Chosen by the user 2026-12-06
(mockup "option C").

Every size in `app.ico` is this same grid scaled up with nearest-neighbour
pixels. The 16px tray icon is therefore pixel-exact, and 256px looks like an
old game sprite rather than a blurred enlargement. To change the icon, edit
`GRID` and run this module: it rewrites `app.ico` next to it.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from app.overlay.window import ACCENT, ACCENT_COACH, BG, FG

ICO_PATH = Path(__file__).resolve().parent / "app.ico"
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)

# . transparent   K tile   W letter   O letter shadow   R record bar
GRID = (
    ".KKKKKKKKKKKKKK.",
    "KKKKKKKKKKKKKKKK",
    "KKKKKKKKKKKKKKKK",
    "KKKKKKKKKKKKKKKK",
    "KKKKKKKKKKKKKKKK",
    "KKWWWKWWKKKWKKKK",
    "KKWKWOWKWKWKWKKK",
    "KKWWWOWKWOWWWOKK",
    "KKWKKOWKWOWKWOKK",
    "KKWKKKWWKOWKWOKK",
    "KKKOKKKOOKKOKOKK",
    "KKKKKKKKKKKKKKKK",
    "KKRRRKKKKKKKKKKK",
    "KKKKKKKKKKKKKKKK",
    "KKKKKKKKKKKKKKKK",
    ".KKKKKKKKKKKKKK.",
)


def _rgba(hex_colour: str) -> "tuple[int, int, int, int]":
    value = hex_colour.lstrip("#")
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16), 255)


PALETTE = {
    ".": (0, 0, 0, 0),
    "K": _rgba(BG),
    "W": _rgba(FG),
    "O": _rgba(ACCENT_COACH),
    "R": _rgba(ACCENT),
}


def render(size: int) -> Image.Image:
    """The grid at `size` x `size`, every grid cell a solid block."""
    base = Image.new("RGBA", (16, 16))
    base.putdata([PALETTE[cell] for row in GRID for cell in row])
    return base if size == 16 else base.resize((size, size), Image.NEAREST)


def write_ico(path: Path = ICO_PATH) -> None:
    """Writes every size from its own render, so no size is resampled by the
    ICO encoder (which would blur the pixels)."""
    largest = render(max(ICO_SIZES))
    largest.save(
        path,
        format="ICO",
        sizes=[(s, s) for s in ICO_SIZES],
        append_images=[render(s) for s in ICO_SIZES if s != max(ICO_SIZES)],
    )


if __name__ == "__main__":
    write_ico()
    print(f"Wrote {ICO_PATH}")
