"""ActiveScanBanner — persistent banner shown when a scan is running in background."""

from __future__ import annotations

from collections.abc import Callable

import flet as ft
from flet import Control

from core import tokens
from core.constants import MODE_EMAIL, MODE_PHONE, MODE_USERNAME
from core.theme import AppColors
from state.app_state import AppStateCtx
from state.controller_ctx import ControllerMethodsCtx


def ActiveScanBanner(
    target_query: str,
    search_mode: str,
    checked: int = 0,
    total: int = 0,
    on_tap: Callable[[], None] | None = None,
    finishing: bool = False,
) -> Control:
    """Build a sticky floating notification banner indicating an active background scan."""
    is_email = search_mode == MODE_EMAIL
    is_phone = search_mode == MODE_PHONE
    icon_type = (
        ft.Icons.PHONE_IPHONE_ROUNDED
        if is_phone
        else (
            ft.Icons.ALTERNATE_EMAIL_ROUNDED
            if is_email
            else ft.Icons.PERSON_SEARCH_ROUNDED
        )
    )

    pct = int(checked / max(total, 1) * 100) if total > 0 else 0
    if finishing:
        # Counts are full but the engine hasn't returned (drains / final
        # reconciliation) — say that instead of a stuck 100%.
        progress_str = f"Finishing… {checked}/{total}"
    elif checked == 0:
        # Stay in Initializing until the first check completes (1/N) —
        # never show a frozen 0/N while waiting for the first result.
        progress_str = "Initializing..."
    else:
        progress_str = f"{checked}/{total} ({pct}%)"

    return ft.Container(
        content=ft.Row(
            controls=[
                ft.Container(
                    content=ft.Icon(
                        icon_type,
                        size=tokens.ICON_SM,
                        color=AppColors.PRIMARY,
                    ),
                    width=32,
                    height=32,
                    border_radius=16,
                    bgcolor=ft.Colors.with_opacity(0.15, AppColors.PRIMARY),
                    alignment=ft.Alignment.CENTER,
                ),
                ft.Column(
                    controls=[
                        ft.Row(
                            [
                                ft.Text(
                                    f"Scanning '{target_query}'",
                                    size=tokens.FONT_SM,
                                    weight=ft.FontWeight.W_600,
                                    color=AppColors.PRIMARY,
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                    expand=True,
                                ),
                                ft.Text(
                                    progress_str,
                                    size=tokens.FONT_XS,
                                    weight=ft.FontWeight.W_500,
                                    color=AppColors.PRIMARY,
                                ),
                            ],
                            spacing=tokens.SPACE_XS,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        ft.ProgressBar(
                            value=(checked / total)
                            if (total > 0 and checked > 0)
                            else None,
                            color=AppColors.PRIMARY,
                            bgcolor=ft.Colors.with_opacity(0.12, AppColors.PRIMARY),
                            height=3,
                        ),
                    ],
                    spacing=2,
                    expand=True,
                ),
                ft.TextButton(
                    content=ft.Text(
                        "View",
                        size=tokens.FONT_XS,
                        weight=ft.FontWeight.BOLD,
                        color=AppColors.PRIMARY,
                    ),
                    on_click=lambda e: on_tap() if on_tap else None,
                ),
            ],
            spacing=tokens.SPACE_MD,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding(
            tokens.SPACE_MD, tokens.SPACE_SM, tokens.SPACE_SM, tokens.SPACE_SM
        ),
        margin=ft.Margin(
            tokens.SPACE_LG, tokens.SPACE_XS, tokens.SPACE_LG, tokens.SPACE_XS
        ),
        border_radius=tokens.RADIUS_MD,
        bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST,
        border=ft.Border.all(1.2, ft.Colors.with_opacity(0.4, AppColors.PRIMARY)),
        ink=True,
        on_click=lambda e: on_tap() if on_tap else None,
    )


@ft.component
def ActiveScans() -> Control:
    """Stacked banners for every live mode; each updates independently.

    This component subscribes to `progress_version` itself, so the banner
    keeps moving even when the parent AppShell deliberately does not re-render
    on every scan tick.
    """
    state = ft.use_context(AppStateCtx)
    controller = ft.use_context(ControllerMethodsCtx)
    _ = state.progress_version

    rows: list[Control] = []
    specs = (
        (
            MODE_USERNAME,
            state.username_searching,
            state.username_progress,
            state.current_username,
            lambda: state.current_username,
        ),
        (
            MODE_EMAIL,
            state.email_searching,
            state.email_progress,
            state.email_current,
            lambda: getattr(state.email_progress, "email", ""),
        ),
        (
            MODE_PHONE,
            state.phone_searching,
            state.phone_progress,
            state.phone_current,
            lambda: getattr(state.phone_progress, "phone", ""),
        ),
    )
    for mode, running, progress, target, target_of in specs:
        if not running or progress is None:
            continue
        checked = (
            getattr(progress, "checked_sites", 0)
            or getattr(progress, "checked_modules", 0)
            or getattr(progress, "checked", 0)
        )
        total = (
            getattr(progress, "total_sites", 0)
            or getattr(progress, "total_modules", 0)
            or getattr(progress, "total", 0)
        )

        def _view(mode=mode):
            state.search_mode = mode
            if mode == MODE_EMAIL:
                state.search_progress = state.email_progress
            elif mode == MODE_PHONE:
                state.search_progress = state.phone_progress
            else:
                state.search_progress = state.username_progress
            controller.show_results()

        rows.append(
            ActiveScanBanner(
                target_query=target_of() or target,
                search_mode=mode,
                checked=checked,
                total=total,
                finishing=bool(total and checked >= total),
                on_tap=_view,
            )
        )

    if not rows:
        return ft.Container(width=0, height=0)
    return ft.Column(controls=rows, spacing=0, tight=True)
