"""Styled renderer for the dynamic field model (`core.fields`).

Every field the engines return is rendered — metrics as stat cards, links as
tappable rows, dates formatted, nested maps indented, lists as chips. Unknown
keys are not special-cased; they simply appear under "More Intelligence".
"""

from __future__ import annotations

import asyncio
import logging

import flet as ft

from core import tokens
from core.fields import Field, Section
from core.platform_services import clipboard, url_launcher
from core.theme import AppColors

logger = logging.getLogger("FieldSection")

_ICONS: dict[str, ft.IconData] = {
    "person": ft.Icons.PERSON_OUTLINE_ROUNDED,
    "notes": ft.Icons.SUBJECT_ROUNDED,
    "mail": ft.Icons.MAIL_OUTLINE_ROUNDED,
    "insights": ft.Icons.INSIGHTS_ROUNDED,
    "calendar": ft.Icons.CALENDAR_TODAY_ROUNDED,
    "link": ft.Icons.LINK_ROUNDED,
    "pin": ft.Icons.LOCATION_ON_OUTLINED,
    "image": ft.Icons.IMAGE_ROUNDED,
    "data": ft.Icons.DATA_OBJECT_ROUNDED,
    "phone": ft.Icons.PHONE_ANDROID_ROUNDED,
    "check": ft.Icons.CHECK_CIRCLE_OUTLINE_ROUNDED,
    "list": ft.Icons.FORMAT_LIST_BULLETED_ROUNDED,
}


def _icon(name: str) -> ft.IconData:
    return _ICONS.get(name, ft.Icons.DATA_OBJECT_ROUNDED)


async def _copy(page: ft.Page | None, text: str, label: str) -> None:
    try:
        await clipboard().set(text)
        if page:
            from core.notify import show_snack

            show_snack(page, f"{label} copied", bgcolor=AppColors.SUCCESS)
    except Exception as exc:
        logger.warning("Copy failed for %s: %s", label, exc)


def _copy_button(page: ft.Page | None, field: Field) -> ft.Control:
    if not field.copyable:
        return ft.Container(width=0)
    return ft.IconButton(
        icon=ft.Icons.CONTENT_COPY_ROUNDED,
        icon_size=16,
        tooltip=f"Copy {field.label}",
        on_click=lambda e: asyncio.create_task(
            _copy(page, field.display, field.label)
        ),
    )


def _open_link(page: ft.Page | None, url: str) -> None:
    async def _launch():
        try:
            from core.actions import open_url_action

            action = open_url_action(url)
            if action is not None:
                return  # client action fires from the same tap
            await url_launcher().launch_url(url)
        except Exception as exc:
            logger.warning("Opening %s failed: %s", url, exc)
            if page:
                from core.notify import show_snack

                show_snack(page, f"Couldn't open {url}", bgcolor=AppColors.ERROR)

    asyncio.create_task(_launch())


def _value_control(field: Field, page: ft.Page | None) -> ft.Control:
    if field.kind == "bool":
        positive = field.value is True
        return ft.Row(
            [
                ft.Icon(
                    ft.Icons.CHECK_CIRCLE_ROUNDED
                    if positive
                    else ft.Icons.CANCEL_OUTLINED,
                    size=16,
                    color=AppColors.SUCCESS if positive else ft.Colors.ON_SURFACE_VARIANT,
                ),
                ft.Text(field.display, size=tokens.FONT_SM, selectable=True),
            ],
            spacing=tokens.SPACE_XS,
            tight=True,
        )
    if field.kind in ("link", "email", "phone"):
        controls: list[ft.Control] = [
            ft.Text(
                field.display,
                size=tokens.FONT_SM,
                weight=ft.FontWeight.W_500,
                selectable=True,
                no_wrap=False,
            )
        ]
        if field.kind == "link":
            from core.actions import open_url_action

            action = open_url_action(field.display)
            controls.append(
                ft.IconButton(
                    icon=ft.Icons.OPEN_IN_NEW_ROUNDED,
                    icon_size=16,
                    tooltip="Open link",
                    # A ClientAction only runs when assigned to `action`;
                    # calling it inside on_click does nothing.
                    action=action,
                    on_click=(
                        None
                        if action is not None
                        else lambda e: _open_link(page, field.display)
                    ),
                )
            )
        return ft.Row(
            controls,
            spacing=tokens.SPACE_XS,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
    if field.kind == "list":
        items = (
            list(field.value)
            if isinstance(field.value, (list, tuple, set))
            else []
        )
        chips = [
            ft.Container(
                content=ft.Text(
                    str(item),
                    size=tokens.FONT_XS,
                    color=ft.Colors.ON_SURFACE,
                ),
                padding=ft.Padding(
                    tokens.SPACE_SM, tokens.SPACE_XS, tokens.SPACE_SM, tokens.SPACE_XS
                ),
                border_radius=tokens.RADIUS_SM,
                bgcolor=ft.Colors.with_opacity(0.08, ft.Colors.ON_SURFACE),
            )
            for item in items
            if item is not None and str(item).strip()
        ]
        if chips:
            return ft.Column(
                [
                    ft.Text(field.display, size=tokens.FONT_XS, opacity=0.7),
                    ft.Row(chips, wrap=True, spacing=tokens.SPACE_XS),
                ],
                spacing=tokens.SPACE_XS,
            )
        return ft.Text(field.display or "—", size=tokens.FONT_SM, selectable=True)
    if field.kind == "mapping":
        return ft.Text(field.display, size=tokens.FONT_XS, opacity=0.7)
    return ft.Text(
        field.display,
        size=tokens.FONT_SM,
        weight=ft.FontWeight.W_500,
        color=ft.Colors.ON_SURFACE,
        selectable=True,
        no_wrap=False,
    )


def _metric_card(field: Field) -> ft.Control:
    return ft.Container(
        content=ft.Column(
            [
                ft.Text(
                    field.display,
                    size=tokens.FONT_MD,
                    weight=ft.FontWeight.BOLD,
                    color=AppColors.PRIMARY,
                    no_wrap=True,
                ),
                ft.Text(
                    field.label,
                    size=tokens.FONT_XS,
                    color=ft.Colors.ON_SURFACE_VARIANT,
                    max_lines=2,
                ),
            ],
            spacing=0,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding(
            tokens.SPACE_SM, tokens.SPACE_XS, tokens.SPACE_SM, tokens.SPACE_XS
        ),
        border_radius=tokens.RADIUS_SM,
        bgcolor=ft.Colors.with_opacity(0.06, AppColors.PRIMARY),
    )


def _field_row(field: Field, page: ft.Page | None) -> ft.Control:
    nested: list[ft.Control] = []
    if field.children:
        nested.append(
            ft.Container(
                content=ft.Column(
                    [_field_row(child, page) for child in field.children],
                    spacing=tokens.SPACE_XS,
                ),
                margin=ft.Margin(tokens.SPACE_LG, 0, 0, 0),
                padding=ft.Padding(tokens.SPACE_SM, 0, 0, 0),
                border=ft.Border.only(
                    left=ft.BorderSide(
                        1, ft.Colors.with_opacity(0.15, ft.Colors.OUTLINE)
                    )
                ),
            )
        )
    return ft.Column(
        [
            ft.Row(
                [
                    ft.Icon(_icon(field.icon), size=16, color=AppColors.PRIMARY),
                    ft.Column(
                        [
                            ft.Text(
                                field.label,
                                size=tokens.FONT_XS,
                                color=ft.Colors.ON_SURFACE_VARIANT,
                            ),
                            _value_control(field, page),
                        ],
                        spacing=0,
                        expand=True,
                    ),
                    _copy_button(page, field),
                ],
                spacing=tokens.SPACE_SM,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            *nested,
        ],
        spacing=tokens.SPACE_XS,
        tight=True,
    )


def _section(section: Section, page: ft.Page | None) -> ft.Control:
    metrics = [field for field in section.fields if field.kind == "number"]
    others = [field for field in section.fields if field.kind != "number"]
    blocks: list[ft.Control] = [
        ft.Row(
            [
                ft.Icon(_icon(section.icon), size=18, color=AppColors.PRIMARY),
                ft.Text(
                    section.title,
                    size=tokens.FONT_XS,
                    weight=ft.FontWeight.BOLD,
                    color=AppColors.PRIMARY,
                ),
                ft.Text(
                    f"{len(section.fields)}",
                    size=tokens.FONT_XS,
                    color=ft.Colors.with_opacity(0.6, ft.Colors.ON_SURFACE),
                ),
            ],
            spacing=tokens.SPACE_SM,
        )
    ]
    if metrics:
        blocks.append(
            ft.Row(
                [_metric_card(field) for field in metrics],
                wrap=True,
                spacing=tokens.SPACE_SM,
                run_spacing=tokens.SPACE_SM,
            )
        )
    blocks.extend(_field_row(field, page) for field in others)
    return ft.Container(
        content=ft.Column(blocks, spacing=tokens.SPACE_SM),
        padding=ft.Padding(
            tokens.SPACE_MD, tokens.SPACE_SM, tokens.SPACE_MD, tokens.SPACE_SM
        ),
        border_radius=tokens.RADIUS_MD,
        bgcolor=ft.Colors.with_opacity(0.03, ft.Colors.ON_SURFACE),
        border=ft.Border.all(
            1, ft.Colors.with_opacity(0.08, ft.Colors.ON_SURFACE)
        ),
    )


def render_sections(sections: tuple[Section, ...], page: ft.Page | None) -> list[ft.Control]:
    """Every section, in category order, with no field omitted."""
    return [_section(section, page) for section in sections]
