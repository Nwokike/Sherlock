"""Responsive rules shared by screens — the same breakpoints as Proot/Asase.

One definition, so a tablet never stacks on one screen and not another.
"""

from __future__ import annotations

NARROW_BREAKPOINT = 600
MOBILE_BREAKPOINT = 650
DIALOG_GUTTER = 48


def _int_attr(page, name: str) -> int:
    try:
        return int(getattr(page, name, 0) or 0)
    except (TypeError, ValueError):
        return 0


def page_width(page) -> int:
    # The live viewport width recorded from resize events wins: `page.width`
    # is unset on the first render and can lag a frame.
    try:
        from core.state import state

        if state.viewport_width:
            return int(state.viewport_width)
    except Exception:
        pass
    return _int_attr(page, "width")


def page_height(page) -> int:
    return _int_attr(page, "height")


def is_narrow(page, width_limit: int = NARROW_BREAKPOINT) -> bool:
    """True when rows must stack their trailing controls under the text."""
    width = page_width(page)
    return bool(width and width < width_limit)


def dialog_width(page, max_width: int = 420) -> int:
    """A dialog that never exceeds the page (48 px gutter) or its own cap."""
    width = page_width(page)
    if not width:
        return max_width
    return min(max_width, max(280, width - DIALOG_GUTTER))
