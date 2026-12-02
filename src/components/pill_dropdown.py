"""House pill dropdown — Proot/CollabShell's `pill_dropdown` pattern.

A `PopupMenuButton` whose face is a compact pill (icon + elided label +
chevron), not the generic Material rectangle. Used for scan depth, DB-health
sample size and any other enum-like choice.
"""

from __future__ import annotations

import flet as ft

from core import tokens
from core.theme import AppColors

__all__ = ["pill_dropdown"]


def pill_dropdown(
    label: str,
    icon: ft.IconData,
    options: list[str],
    value: str,
    on_select,
    tooltip: str = "",
    labels: dict[str, str] | None = None,
) -> ft.Control:
    """Compact pill dropdown; `labels` maps a value to its face text."""
    text_for = labels or {}

    def _text(option: str) -> str:
        return text_for.get(option, option)

    return ft.PopupMenuButton(
        content=ft.Container(
            content=ft.Row(
                controls=[
                    ft.Icon(icon, size=tokens.ICON_SM, color=AppColors.PRIMARY),
                    ft.Text(
                        (
                            text_for.get(value, value)
                            if value
                            else text_for.get("", label)
                        ),
                        size=tokens.FONT_XS,
                        weight=ft.FontWeight.W_600,
                        color=AppColors.PRIMARY,
                        no_wrap=True,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                    ft.Icon(
                        ft.Icons.EXPAND_MORE_ROUNDED,
                        size=tokens.ICON_XS,
                        color=AppColors.PRIMARY,
                    ),
                ],
                spacing=tokens.SPACE_XXS,
                tight=True,
            ),
            padding=ft.Padding.symmetric(
                horizontal=tokens.SPACE_MD, vertical=tokens.SPACE_XS
            ),
            border_radius=tokens.RADIUS_FULL,
            bgcolor=ft.Colors.with_opacity(0.12, AppColors.PRIMARY),
        ),
        items=[
            ft.PopupMenuItem(
                content=ft.Row(
                    controls=[
                        ft.Text(
                            _text(option),
                            size=tokens.FONT_XS,
                            weight=(
                                ft.FontWeight.W_600
                                if option == value
                                else ft.FontWeight.W_400
                            ),
                            color=ft.Colors.ON_SURFACE,
                        ),
                        *(
                            [
                                ft.Icon(
                                    ft.Icons.CHECK_ROUNDED,
                                    size=tokens.ICON_XS,
                                    color=AppColors.PRIMARY,
                                )
                            ]
                            if option == value
                            else []
                        ),
                    ],
                    spacing=tokens.SPACE_XS,
                ),
                on_click=lambda _e, option=option: on_select(option),
            )
            for option in options
        ],
        menu_position=ft.PopupMenuPosition.UNDER,
        tooltip=tooltip or label,
    )
