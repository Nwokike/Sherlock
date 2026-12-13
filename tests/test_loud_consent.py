"""Loud-check consent gate."""

from __future__ import annotations

import flet as ft

from components.loud_consent import confirm_loud_checks


class _Page:
    def __init__(self):
        self.dialog = None
        self.popped = 0

    def show_dialog(self, dialog):
        self.dialog = dialog

    def pop_dialog(self):
        self.popped += 1
        self.dialog = None


def _buttons(dialog):
    return [
        button
        for button in dialog.actions
        if isinstance(button, (ft.TextButton, ft.FilledButton))
        and isinstance(button.content, str)
    ]


def test_loud_consent_does_nothing_until_enabled():
    events: list[str] = []
    page = _Page()
    confirm_loud_checks(
        page,
        on_enable=lambda: events.append("enable"),
        on_cancel=lambda: events.append("cancel"),
    )
    assert page.dialog is not None
    assert events == []

    cancel = next(button for button in _buttons(page.dialog) if button.content == "Cancel")
    cancel.on_click(None)
    assert events == ["cancel"]
    assert page.dialog is None


def test_loud_consent_enables_only_on_confirmation():
    events: list[str] = []
    page = _Page()
    confirm_loud_checks(
        page,
        on_enable=lambda: events.append("enable"),
        on_cancel=lambda: events.append("cancel"),
    )
    enable = next(button for button in _buttons(page.dialog) if button.content == "Enable")
    enable.on_click(None)
    assert events == ["enable"]
    assert page.dialog is None


def test_loud_consent_dismiss_counts_as_cancel():
    events: list[str] = []
    page = _Page()
    confirm_loud_checks(
        page,
        on_enable=lambda: events.append("enable"),
        on_cancel=lambda: events.append("cancel"),
    )
    page.dialog.on_dismiss(None)
    assert events == ["cancel"]
    # The Flutter route already popped the dialog; do not pop a second one.
    assert page.popped == 0
