"""Maigret confidence levels — wording, badge, dossier notice and help dialog.

Maigret 0.6.8 calls these *confidence levels* (high / medium / low), not a
numeric score. The copy below follows the upstream "Confidence levels" docs:
the level grades the evidence on the page, does not prove who the person is,
is not a probability, and ``low`` does not mean the profile is fake.
"""

from __future__ import annotations

from dataclasses import dataclass

import flet as ft

from core import tokens
from core.theme import AppColors

CONFIDENCE_CAVEAT = (
    "Confidence levels describe the evidence on the page, not who the person "
    "is. They are not probability scores, and Low does not mean fake."
)


@dataclass(frozen=True)
class ConfidenceLevelInfo:
    level: str
    label: str
    color: str
    summary: str
    meaning: str


CONFIDENCE_LEVELS: dict[str, ConfidenceLevelInfo] = {
    "high": ConfidenceLevelInfo(
        level="high",
        label="High",
        color=AppColors.SUCCESS,
        summary="Looks like a real profile",
        meaning=(
            "Profile data was extracted, or the page had the profile marker "
            "and no not-found marker."
        ),
    ),
    "medium": ConfidenceLevelInfo(
        level="medium",
        label="Medium",
        color=AppColors.PRIMARY,
        summary="Probably a real profile",
        meaning=(
            "A profile marker matched, or the page names the username. "
            "Open the profile to verify."
        ),
    ),
    "low": ConfidenceLevelInfo(
        level="low",
        label="Low",
        color=AppColors.WARNING,
        summary="Unverified — check manually",
        meaning=(
            "Only a status code, redirect, similar-name match, or error page "
            "was seen. Low does not mean fake."
        ),
    ),
}


def normalize_confidence(value: object) -> str:
    return str(value or "").strip().lower()


def confidence_info(value: object) -> ConfidenceLevelInfo | None:
    return CONFIDENCE_LEVELS.get(normalize_confidence(value))


def confidence_badge(confidence: str) -> ft.Control | None:
    """Compact labelled badge: CONFIDENCE above HIGH / MEDIUM / LOW."""
    info = confidence_info(confidence)
    if info is None:
        return None
    return ft.Container(
        content=ft.Column(
            controls=[
                ft.Text(
                    "CONFIDENCE",
                    size=9,
                    weight=ft.FontWeight.W_700,
                    color=ft.Colors.with_opacity(0.85, info.color),
                ),
                ft.Text(
                    info.label.upper(),
                    size=tokens.FONT_XS,
                    weight=ft.FontWeight.W_700,
                    color=info.color,
                ),
            ],
            spacing=0,
            tight=True,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding(tokens.SPACE_SM, 3, tokens.SPACE_SM, 3),
        border_radius=tokens.RADIUS_SM,
        bgcolor=ft.Colors.with_opacity(0.1, info.color),
        tooltip=f"{info.label} confidence — {info.summary}. {info.meaning}",
    )


def confidence_notice(confidence: str) -> ft.Control | None:
    """Callout for the profile dossier explaining the level in place."""
    info = confidence_info(confidence)
    if info is None:
        return None
    return ft.Container(
        content=ft.Row(
            controls=[
                ft.Icon(
                    ft.Icons.INSIGHTS_ROUNDED,
                    size=tokens.ICON_SM,
                    color=info.color,
                ),
                ft.Column(
                    controls=[
                        ft.Text(
                            f"Confidence: {info.label}",
                            size=tokens.FONT_SM,
                            weight=ft.FontWeight.W_700,
                            color=info.color,
                        ),
                        ft.Text(
                            f"{info.summary}. {info.meaning}",
                            size=tokens.FONT_XS,
                            color=ft.Colors.ON_SURFACE_VARIANT,
                        ),
                        ft.Text(
                            CONFIDENCE_CAVEAT,
                            size=tokens.FONT_XS,
                            color=ft.Colors.with_opacity(
                                tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                            ),
                            italic=True,
                        ),
                    ],
                    spacing=2,
                    expand=True,
                ),
            ],
            spacing=tokens.SPACE_SM,
            vertical_alignment=ft.CrossAxisAlignment.START,
        ),
        padding=ft.Padding(
            tokens.SPACE_MD, tokens.SPACE_SM, tokens.SPACE_MD, tokens.SPACE_SM
        ),
        border_radius=tokens.RADIUS_SM,
        bgcolor=ft.Colors.with_opacity(0.08, info.color),
    )


def _help_level_row(info: ConfidenceLevelInfo) -> ft.Control:
    return ft.Container(
        content=ft.Row(
            controls=[
                ft.Container(
                    content=ft.Text(
                        info.label.upper(),
                        size=tokens.FONT_XS,
                        weight=ft.FontWeight.W_700,
                        color=info.color,
                        text_align=ft.TextAlign.CENTER,
                    ),
                    width=72,
                    padding=ft.Padding(
                        tokens.SPACE_SM,
                        tokens.SPACE_XS,
                        tokens.SPACE_SM,
                        tokens.SPACE_XS,
                    ),
                    border_radius=tokens.RADIUS_SM,
                    bgcolor=ft.Colors.with_opacity(0.12, info.color),
                    alignment=ft.Alignment.CENTER,
                ),
                ft.Column(
                    controls=[
                        ft.Text(
                            info.summary,
                            size=tokens.FONT_SM,
                            weight=ft.FontWeight.W_600,
                        ),
                        ft.Text(
                            info.meaning,
                            size=tokens.FONT_XS,
                            color=ft.Colors.ON_SURFACE_VARIANT,
                        ),
                    ],
                    spacing=2,
                    expand=True,
                ),
            ],
            spacing=tokens.SPACE_SM,
            vertical_alignment=ft.CrossAxisAlignment.START,
        ),
    )


def confidence_help_dialog(page: ft.Page | None = None) -> ft.AlertDialog:
    """Explain what high / medium / low confidence mean."""
    width = 360
    try:
        page_width = int(getattr(page, "width", 0) or 0)
        if page_width:
            width = max(280, min(360, page_width - 48))
    except Exception:
        pass

    def _close(_e=None):
        if page is not None:
            page.pop_dialog()

    return ft.AlertDialog(
        scrollable=True,
        title=ft.Text(
            "Confidence levels",
            size=tokens.FONT_MD,
            weight=ft.FontWeight.BOLD,
            font_family="Outfit",
            color=AppColors.PRIMARY,
        ),
        content=ft.Container(
            content=ft.Column(
                controls=[
                    ft.Text(
                        "Maigret grades each found profile by the evidence "
                        "behind the check:",
                        size=tokens.FONT_SM,
                        color=ft.Colors.ON_SURFACE_VARIANT,
                    ),
                    *[
                        _help_level_row(CONFIDENCE_LEVELS[level])
                        for level in ("high", "medium", "low")
                    ],
                    ft.Text(
                        CONFIDENCE_CAVEAT,
                        size=tokens.FONT_XS,
                        color=ft.Colors.with_opacity(
                            tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                        ),
                        italic=True,
                    ),
                ],
                spacing=tokens.SPACE_SM,
            ),
            width=width,
        ),
        actions=[
            ft.TextButton("Close", on_click=_close),
        ],
        actions_alignment=ft.MainAxisAlignment.END,
    )


def show_confidence_help(page: ft.Page | None = None) -> None:
    """Open the confidence help dialog on the resolved page."""
    if page is None:
        try:
            from flet import context

            page = context.page
        except Exception:
            page = None
    if page is None:
        return
    page.show_dialog(confidence_help_dialog(page))
