"""Pill dropdown face labels: partial label maps must not hide the value."""

from __future__ import annotations

import flet as ft

from components.pill_dropdown import pill_dropdown


def _face_text(control) -> str:
    return control.content.content.controls[1].value


def test_partial_labels_fall_back_to_the_selected_value():
    control = pill_dropdown(
        "Sample",
        ft.Icons.SCIENCE_ROUNDED,
        ["25", "100", "500", "All"],
        "25",
        lambda _value: None,
        labels={"All": "All sites"},
    )
    assert _face_text(control) == "25"


def test_empty_value_uses_its_explicit_auto_label():
    control = pill_dropdown(
        "Region",
        ft.Icons.PUBLIC_ROUNDED,
        ["", "NG"],
        "",
        lambda _value: None,
        labels={"": "Auto (country code required)", "NG": "NG · Nigeria"},
    )
    assert _face_text(control) == "Auto (country code required)"
