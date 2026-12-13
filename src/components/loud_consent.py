"""Consent gate for UserScanner loud validators.

Loud checks can make a third-party site send a reset email or notification to
the address being checked. Enabling them is a deliberate action, so both the
Home quick chip and Settings route through this dialog.
"""

from __future__ import annotations

import flet as ft

from core import tokens
from core.theme import AppColors

__all__ = ["confirm_loud_checks"]


def confirm_loud_checks(page: ft.Page, on_enable, on_cancel=None) -> None:
    """Show the consent dialog; call exactly one callback once."""
    finished = {"value": False}

    def _finish(callback=None, *, pop: bool = True):
        if finished["value"]:
            return
        finished["value"] = True
        if pop:
            page.pop_dialog()
        if callback is not None:
            callback()

    dialog = ft.AlertDialog(
        modal=True,
        icon=ft.Icon(
            ft.Icons.NOTIFICATIONS_ACTIVE_ROUNDED,
            color=AppColors.WARNING,
            size=tokens.ICON_LG,
        ),
        title=ft.Text(
            "Enable loud checks?",
            weight=ft.FontWeight.BOLD,
            font_family="Outfit",
        ),
        content=ft.Text(
            "Loud checks can make a site send a password-reset email or "
            "notification to the address. Only enable them if you own the "
            "address or have permission to test it.",
            size=tokens.FONT_SM,
        ),
        actions=[
            ft.TextButton("Cancel", on_click=lambda _e: _finish(on_cancel)),
            ft.FilledButton(
                "Enable",
                style=ft.ButtonStyle(
                    bgcolor=ft.Colors.ERROR,
                    color=ft.Colors.WHITE,
                ),
                on_click=lambda _e: _finish(on_enable),
            ),
        ],
        actions_alignment=ft.MainAxisAlignment.END,
        on_dismiss=lambda _e: _finish(on_cancel, pop=False),
    )
    page.show_dialog(dialog)
