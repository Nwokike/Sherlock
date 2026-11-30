"""Settings rows must stack their trailing controls on narrow viewports."""

from __future__ import annotations

import flet as ft

from core.state import state
from screens.settings_screen import _setting_row


def _row(trailing):
    return _setting_row(ft.Icons.SETTINGS, "Title", "Subtitle", trailing)


def test_trailing_control_moves_under_text_when_narrow():
    state.viewport_width = 400
    row = _row(ft.Switch(value=True))
    assert isinstance(row.content, ft.Column)
    # Second line contains the control, not the side-by-side Row.
    second_line = row.content.controls[1]
    assert isinstance(second_line, ft.Row)


def test_trailing_control_sits_beside_on_wide_viewport():
    state.viewport_width = 1000
    row = _row(ft.Switch(value=True))
    assert isinstance(row.content, ft.Row)


def test_segmented_control_also_stacks():
    state.viewport_width = 380
    segmented = ft.SegmentedButton(
        segments=[ft.Segment(value="a", label=ft.Text("A"))],
        selected=["a"],
    )
    row = _row(segmented)
    assert isinstance(row.content, ft.Column)
