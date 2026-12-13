"""Tappable multi-select field with a searchable bottom sheet.

Email categories and validator scopes are sets, not free text. This keeps the
settings honest: the user sees every real option, taps to toggle it, and the
summary always says what will run (empty = all).
"""

from __future__ import annotations

import flet as ft

from core import tokens

__all__ = ["multi_select_field"]


def multi_select_field(
    *,
    title: str,
    options: list[str],
    selected: list[str],
    on_apply,
    helper: str = "",
    searchable: bool = False,
    empty_label: str = "All",
) -> ft.TextField:
    """Read-only field; tapping opens a checkbox sheet with Apply."""
    chosen = {str(value) for value in selected if str(value).strip()}

    def _summary(values: set[str]) -> str:
        if not values:
            return empty_label
        names = sorted(values)
        head = ", ".join(names[:3])
        extra = f" +{len(names) - 3}" if len(names) > 3 else ""
        return f"{len(names)} selected · {head}{extra}"

    def _open(event):
        page = event.page
        if page is None:
            return
        local = set(chosen)
        search = ft.TextField(
            hint_text="Search…",
            prefix_icon=ft.Icons.SEARCH_ROUNDED,
            text_size=tokens.FONT_SM,
            content_padding=tokens.SPACE_SM,
            bgcolor=ft.Colors.SURFACE,
            filled=True,
            visible=searchable,
            on_change=lambda _e: _refresh(),
        )
        rows = ft.ListView(spacing=0, expand=True)

        def _visible() -> list[str]:
            query = (search.value or "").strip().lower()
            if not query:
                return list(options)
            return [option for option in options if query in option.lower()]

        def _toggle(option: str, checked: bool):
            if checked:
                local.add(option)
            else:
                local.discard(option)

        def _refresh():
            rows.controls = [
                ft.Checkbox(
                    label=option,
                    value=option in local,
                    on_change=lambda e, option=option: _toggle(
                        option, bool(e.control.value)
                    ),
                )
                for option in _visible()
            ]
            try:
                rows.update()
            except Exception:
                pass

        def _select_visible():
            local.update(_visible())
            _refresh()

        def _reset():
            local.clear()
            _refresh()

        def _done(_e=None):
            page.pop_dialog()
            on_apply(sorted(local))

        _refresh()
        body = ft.Column(
            [
                ft.Row(
                    [
                        ft.Text(
                            title,
                            size=tokens.FONT_MD,
                            weight=ft.FontWeight.BOLD,
                            expand=True,
                        ),
                        ft.TextButton("Select all", on_click=lambda _e: _select_visible()),
                        ft.TextButton("Reset", on_click=lambda _e: _reset()),
                    ],
                    spacing=tokens.SPACE_XS,
                ),
                ft.Text(
                    "Empty means every option. Tap to toggle.",
                    size=tokens.FONT_XS,
                    color=ft.Colors.ON_SURFACE_VARIANT,
                ),
                *([search] if searchable else []),
                ft.Container(content=rows, expand=True),
                ft.FilledButton(
                    "Done",
                    icon=ft.Icons.CHECK_ROUNDED,
                    on_click=_done,
                ),
            ],
            spacing=tokens.SPACE_SM,
            expand=True,
        )
        sheet = ft.BottomSheet(
            content=ft.Container(
                content=body,
                height=520,
                padding=ft.Padding(
                    tokens.SPACE_LG,
                    tokens.SPACE_MD,
                    tokens.SPACE_LG,
                    tokens.SPACE_MD,
                ),
            ),
            show_drag_handle=True,
            scrollable=True,
        )
        page.show_dialog(sheet)

    return ft.TextField(
        read_only=True,
        value=_summary(chosen),
        label=title,
        helper=helper,
        prefix_icon=ft.Icons.CHECKLIST_ROUNDED,
        suffix_icon=ft.Icons.EDIT_ROUNDED,
        text_size=tokens.FONT_SM,
        content_padding=tokens.SPACE_SM,
        bgcolor=ft.Colors.SURFACE,
        filled=True,
        on_click=_open,
    )
