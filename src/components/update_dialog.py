"""Update dialog — always available from the header version chip and the
Settings version row.

Two modes:
- Up to date: current version's bundled changelog (works offline) plus a
  Check for Updates button that re-checks live.
- Update available (server build newer): server release notes as Markdown
  with launch buttons — Android gets Play Store + Direct APK, every other
  platform gets the GitHub release only.

Delivery is deliberately browser-based: URLs launch externally; there is
no in-app APK download or install.
"""

from __future__ import annotations

import logging

import flet as ft

from core import tokens
from core.changelog import notes_for
from core.constants import (
    ERR_OPEN_URL,
    GITHUB_RELEASES_URL,
    PLAY_STORE_URL,
)
from core.platform_services import url_launcher
from core.state import state
from core.theme import AppColors

logger = logging.getLogger("UpdateDialog")


def _notes_rows(text: str) -> list[ft.Control]:
    """Render notes as readable rows: headings, bullets, and plain lines."""
    rows: list[ft.Control] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            title = line.lstrip("#").strip()
            if title:
                rows.append(
                    ft.Container(
                        content=ft.Text(
                            title,
                            size=tokens.FONT_SM,
                            weight=ft.FontWeight.W_700,
                            color=AppColors.PRIMARY,
                        ),
                        padding=ft.Padding(0, tokens.SPACE_SM, 0, 0),
                    )
                )
            continue
        if line[:1] in ("•", "-", "*"):
            line = line[1:].strip()
            if not line:
                continue
            rows.append(
                ft.Row(
                    controls=[
                        ft.Container(
                            width=6,
                            height=6,
                            border_radius=3,
                            bgcolor=AppColors.PRIMARY,
                            margin=ft.Margin(0, 7, 0, 0),
                        ),
                        ft.Text(
                            line,
                            size=tokens.FONT_SM,
                            color=ft.Colors.ON_SURFACE,
                            expand=True,
                            selectable=True,
                        ),
                    ],
                    spacing=tokens.SPACE_SM,
                    vertical_alignment=ft.CrossAxisAlignment.START,
                )
            )
            continue
        rows.append(
            ft.Text(
                line,
                size=tokens.FONT_SM,
                color=ft.Colors.ON_SURFACE,
                selectable=True,
            )
        )
    return rows


def _changelog_rows(version: str) -> list[ft.Control]:
    """One readable row per bundled changelog note, Proot-style."""
    return _notes_rows(notes_for(version))


def _launch(page: ft.Page, url: str):
    async def _run():
        try:
            await url_launcher().launch_url(url)
        except Exception as ex:
            logger.debug("Update URL launch failed: %s", ex)
            from core.notify import show_snack

            show_snack(page, ERR_OPEN_URL, bgcolor=AppColors.ERROR)

    page.run_task(_run)


def _pop_and_launch(page: ft.Page, url: str):
    """Legacy path: dismiss the dialog, then hand the URL to the browser
    via Python. Used only when the client-side action couldn't bind
    (no live page context — see core.actions.open_url_action)."""
    try:
        page.pop_dialog()
    except Exception:
        logger.exception("Failed to close update dialog")
    _launch(page, url)


async def check_from_dialog(page: ft.Page):
    """Live re-check from the up-to-date dialog; morphs it to update mode
    if the server now reports a newer build."""
    from services.update_service import UpdateService

    try:
        page.pop_dialog()
    except Exception:
        logger.exception("Suppressed exception")
    result = await UpdateService().check_for_update()
    if result:
        state.update_available = True
        state.update_data = result
        state.progress_version += 1
        show_update_dialog(page, result)
    else:
        from core.notify import show_snack

        show_snack(page, f"Sherlock v{state.app_version} is up to date!")


def _build_update_buttons(page: ft.Page, data: dict) -> list[ft.Control]:
    """Platform rule: Android → Play Store + Direct APK; every other
    platform → GitHub release only."""
    buttons: list[ft.Control] = []
    is_android = page.platform == ft.PagePlatform.ANDROID
    github_url = data.get("github_url", GITHUB_RELEASES_URL)
    from core.actions import open_url_action

    if is_android:
        play_action = open_url_action(PLAY_STORE_URL)
        buttons.append(
            ft.FilledButton(
                content=ft.Text("Google Play", font_family="Outfit"),
                icon=ft.Icons.SHOP_ROUNDED,
                action=play_action,
                on_click=(
                    (lambda e: page.pop_dialog())
                    if play_action
                    else lambda e, u=PLAY_STORE_URL: _pop_and_launch(page, u)
                ),
            )
        )
        apk_action = open_url_action(github_url)
        buttons.append(
            ft.OutlinedButton(
                content=ft.Text("Direct APK (GitHub)", font_family="Outfit"),
                icon=ft.Icons.DOWNLOAD_ROUNDED,
                action=apk_action,
                on_click=(
                    (lambda e: page.pop_dialog())
                    if apk_action
                    else lambda e, u=github_url: _pop_and_launch(page, u)
                ),
            )
        )
    else:
        gh_action = open_url_action(github_url)
        buttons.append(
            ft.FilledButton(
                content=ft.Text("Download from GitHub", font_family="Outfit"),
                icon=ft.Icons.DOWNLOAD_ROUNDED,
                action=gh_action,
                on_click=(
                    (lambda e: page.pop_dialog())
                    if gh_action
                    else lambda e, u=github_url: _pop_and_launch(page, u)
                ),
            )
        )
    if not data.get("mandatory"):
        buttons.append(
            ft.TextButton(
                content=ft.Text("Later", font_family="Outfit"),
                on_click=lambda e: page.pop_dialog(),
            )
        )
    return buttons


def _build_current_buttons(page: ft.Page) -> list[ft.Control]:
    return [
        ft.OutlinedButton(
            content=ft.Text("Check for Updates", font_family="Outfit"),
            icon=ft.Icons.SYNC_ROUNDED,
            on_click=lambda e: page.run_task(check_from_dialog, page),
        ),
        ft.TextButton(
            content=ft.Text("Close", font_family="Outfit"),
            on_click=lambda e: page.pop_dialog(),
        ),
    ]


def show_update_dialog(page: ft.Page, update_data: dict | None = None):
    """Open the version dialog. Uses a fresh check result when given (the
    dialog's own Check button), else the observable state."""
    data = update_data if update_data is not None else state.update_data
    is_update = bool(data)

    if is_update:
        title_text = data.get("title") or (
            f"Version {data.get('version', '')} Available!"
        )
        icon = (
            ft.Icons.CAMPAIGN_ROUNDED
            if data.get("type") == "announcement"
            else ft.Icons.ROCKET_LAUNCH_ROUNDED
        )
        icon_color = (
            AppColors.ACCENT
            if data.get("type") == "announcement"
            else AppColors.PRIMARY
        )
        body = ft.Column(
            controls=[
                ft.Text(
                    f"Version {data.get('version', '')} is now available.", size=13
                ),
                ft.Text("What's New:", size=13, weight=ft.FontWeight.W_600),
                ft.Column(
                    controls=_notes_rows(data.get("release_notes", "")),
                    spacing=tokens.SPACE_SM,
                ),
            ],
            spacing=8,
            scroll=ft.ScrollMode.AUTO,
            tight=True,
        )
        actions = _build_update_buttons(page, data)
        modal = bool(data.get("mandatory"))
    else:
        title_text = "You're up to date"
        icon = ft.Icons.VERIFIED_ROUNDED
        icon_color = AppColors.PRIMARY
        body = ft.Column(
            controls=[
                ft.Text(f"✓ Latest version · v{state.app_version}", size=13),
                ft.Text("What's New:", size=13, weight=ft.FontWeight.W_600),
                ft.Column(
                    controls=_changelog_rows(state.app_version),
                    spacing=tokens.SPACE_SM,
                ),
            ],
            spacing=8,
            scroll=ft.ScrollMode.AUTO,
            tight=True,
        )
        actions = _build_current_buttons(page)
        modal = False

    dlg = ft.AlertDialog(
        modal=modal,
        title=ft.Row(
            controls=[
                ft.Icon(icon, color=icon_color, size=24),
                ft.Text(title_text, weight=ft.FontWeight.BOLD, font_family="Outfit"),
            ],
            spacing=8,
        ),
        content=ft.Container(content=body, width=380),
        actions=actions,
        actions_alignment=ft.MainAxisAlignment.END,
    )

    page.show_dialog(dlg)
