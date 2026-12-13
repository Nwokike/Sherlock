"""AI analysis dialog: spinner while working, Markdown when it lands.

The export used to fire a snackbar and then silently wait, so the only
feedback was a toast that disappeared. This dialog stays on screen with a
live status line, then turns into a readable, scrollable dossier with Save,
Copy and Close actions.
"""

from __future__ import annotations

import asyncio
import logging

import flet as ft

from core import tokens
from core.notify import show_snack
from core.platform_services import clipboard, file_picker, url_launcher
from core.state import state
from core.theme import AppColors
from services import ai_job

logger = logging.getLogger("AIAnalysisDialog")


def _launch(page: ft.Page, url: str) -> None:
    async def _go():
        try:
            await url_launcher().launch_url(url)
        except Exception as exc:
            logger.warning("Could not open %s: %s", url, exc)
            show_snack(page, f"Couldn't open {url}", bgcolor=AppColors.ERROR)

    try:
        asyncio.create_task(_go())
    except Exception as exc:
        logger.warning("Link dispatch failed: %s", exc)


def show_ai_analysis_dialog(
    page: ft.Page,
    *,
    markdown: str,
    candidates: list[str],
    base_url: str,
    username: str,
    refresh=None,
) -> None:
    """Open the analysis dialog and drive it to completion."""
    status = ft.Text(
        "Contacting the LM Router…",
        size=tokens.FONT_SM,
        color=ft.Colors.ON_SURFACE_VARIANT,
        text_align=ft.TextAlign.CENTER,
    )
    ring = ft.ProgressRing(
        width=28, height=28, stroke_width=3, color=AppColors.PRIMARY
    )
    working = ft.Column(
        [ring, status],
        spacing=tokens.SPACE_MD,
        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        alignment=ft.MainAxisAlignment.CENTER,
    )
    body = ft.Container(
        content=working,
        width=380,
        height=170,
        alignment=ft.Alignment.CENTER,
    )

    def _close(_e=None):
        state.ai_dialog_open = False
        state.pending_ai_result = False
        page.pop_dialog()

    backgrounded = {"value": False}

    def _background(_e=None):
        # Hide now; the process-global AI job keeps running and reopens this
        # dialog with the result (Proot's background install).
        backgrounded["value"] = True
        state.ai_dialog_open = False
        page.pop_dialog()

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Row(
            [
                ft.Icon(
                    ft.Icons.SMART_TOY_ROUNDED,
                    color=AppColors.PRIMARY,
                    size=tokens.ICON_MD,
                ),
                ft.Text(
                    "AI Analysis",
                    weight=ft.FontWeight.BOLD,
                    font_family="Outfit",
                ),
            ],
            spacing=tokens.SPACE_SM,
        ),
        content=body,
        actions=[
            ft.TextButton("Run in background", on_click=_background),
        ],
        actions_alignment=ft.MainAxisAlignment.END,
        on_dismiss=lambda _e: setattr(state, "ai_dialog_open", False),
    )
    state.ai_dialog_open = True
    page.show_dialog(dlg)
    page.update()

    async def _run():
        attempts = 0
        ring.visible = True
        status.value = "Contacting the LM Router…"
        status.color = ft.Colors.ON_SURFACE_VARIANT
        dlg.actions = [
            ft.TextButton("Run in background", on_click=_background),
        ]
        try:
            page.update()
        except Exception:
            pass

        def _attempt(model: str) -> None:
            nonlocal attempts
            attempts += 1
            status.value = (
                f"Analysing with {model}…"
                if attempts == 1
                else f"Trying {model} (attempt {attempts})…"
            )
            try:
                page.update()
            except Exception:
                pass

        try:
            from services.notification_service import center

            if center.service is not None and not await center.ensure_permission():
                show_snack(
                    page,
                    "Notifications are off — enable them to monitor AI "
                    "analysis outside the app.",
                    bgcolor=AppColors.WARNING,
                    duration=8000,
                )
            started = ai_job.start(
                markdown=markdown,
                candidates=candidates,
                base_url=base_url,
                username=username,
                refresh=refresh,
                on_attempt=_attempt,
            )
            if not started and not state.ai_job_running:
                raise RuntimeError("AI analysis could not start")
            analysis, served = await ai_job.wait()
            if state.ai_job_error:
                raise RuntimeError(state.ai_job_error)
            if not analysis:
                raise RuntimeError("AI analysis returned no text")
        except Exception as exc:
            logger.warning("AI analysis failed: %s", exc)
            ring.visible = False
            status.value = str(exc)
            status.color = AppColors.ERROR
            dlg.actions = [
                ft.TextButton(
                    "Retry",
                    icon=ft.Icons.REFRESH_ROUNDED,
                    on_click=lambda _e: page.run_task(_run),
                ),
                ft.TextButton("Close", on_click=_close),
            ]
            if backgrounded["value"]:
                # Leave the failure in process state; AppShell opens the error
                # dialog on the current/new page (the old page may be gone).
                state.ai_dialog_open = False
                state.pending_ai_result = True
                show_snack(
                    page,
                    "AI analysis failed",
                    bgcolor=AppColors.ERROR,
                )
            try:
                page.update()
            except Exception:
                pass
            return

        body.height = 440
        body.content = ft.Column(
            [
                ft.Text(
                    f"Analysed by {served}",
                    size=tokens.FONT_XS,
                    color=ft.Colors.with_opacity(
                        tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                    ),
                ),
                ft.Container(
                    content=ft.Markdown(
                        analysis,
                        selectable=True,
                        extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
                        on_tap_link=lambda e: _launch(page, e.data),
                    ),
                    expand=True,
                    padding=ft.Padding(0, tokens.SPACE_XS, 0, 0),
                ),
            ],
            spacing=tokens.SPACE_XS,
            expand=True,
            scroll=ft.ScrollMode.AUTO,
        )

        async def _save(_e=None):
            data = analysis.encode("utf-8")
            try:
                path = await file_picker().save_file(
                    file_name=f"sherlock_{username}_ai.md",
                    allowed_extensions=["md"],
                    dialog_title="Save AI analysis",
                    src_bytes=data,
                )
                if not path:
                    return
                is_mobile = (
                    page.platform.is_mobile()
                    if hasattr(page.platform, "is_mobile")
                    else False
                )
                if not is_mobile:
                    from pathlib import Path

                    await asyncio.to_thread(Path(path).write_bytes, data)
                show_snack(page, "AI analysis saved", bgcolor=AppColors.SUCCESS)
            except Exception as exc:
                logger.warning("Saving AI analysis failed: %s", exc)
                show_snack(
                    page,
                    f"Couldn't save: {exc}",
                    bgcolor=AppColors.ERROR,
                    duration=8000,
                )

        async def _copy(_e=None):
            try:
                await clipboard().set(analysis)
                show_snack(page, "AI analysis copied", bgcolor=AppColors.SUCCESS)
            except Exception as exc:
                logger.warning("Copying AI analysis failed: %s", exc)
                show_snack(page, "Couldn't copy", bgcolor=AppColors.ERROR)

        dlg.actions = [
            ft.TextButton(
                "Copy",
                icon=ft.Icons.CONTENT_COPY_ROUNDED,
                on_click=lambda _e: page.run_task(_copy),
            ),
            ft.FilledButton(
                "Save .md",
                icon=ft.Icons.DOWNLOAD_ROUNDED,
                on_click=lambda _e: page.run_task(_save),
            ),
            ft.TextButton("Close", on_click=_close),
        ]
        if backgrounded["value"]:
            # The page may be gone by now. Leave the result in process state;
            # AppShell opens the result dialog on the current/new page.
            state.ai_dialog_open = False
            show_snack(page, "AI analysis ready", bgcolor=AppColors.SUCCESS)
        else:
            state.pending_ai_result = False
        try:
            page.update()
        except Exception:
            pass

    page.run_task(_run)


def show_ai_result_dialog(page: ft.Page, username: str | None = None) -> bool:
    """Reopen a finished analysis (or its failure) after page recreation."""
    analysis = state.ai_job_result
    error = state.ai_job_error
    if not analysis and not error:
        return False
    served = state.ai_job_served or "the router"
    username = username or state.ai_job_username or "target"

    def _close(_e=None):
        state.ai_dialog_open = False
        state.pending_ai_result = False
        page.pop_dialog()

    if not analysis:
        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("AI Analysis", weight=ft.FontWeight.BOLD),
            content=ft.Text(
                str(error),
                size=tokens.FONT_SM,
                color=AppColors.ERROR,
                selectable=True,
            ),
            actions=[ft.TextButton("Close", on_click=_close)],
            actions_alignment=ft.MainAxisAlignment.END,
            on_dismiss=lambda _e: setattr(state, "ai_dialog_open", False),
        )
        state.ai_dialog_open = True
        state.pending_ai_result = False
        try:
            page.show_dialog(dlg)
            page.update()
        except Exception as exc:
            state.ai_dialog_open = False
            logger.debug("AI error dialog could not open: %s", exc)
            return False
        return True

    body = ft.Container(
        content=ft.Column(
            [
                ft.Text(
                    f"Analysed by {served}",
                    size=tokens.FONT_XS,
                    color=ft.Colors.with_opacity(
                        tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                    ),
                ),
                ft.Container(
                    content=ft.Markdown(
                        analysis,
                        selectable=True,
                        extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
                        on_tap_link=lambda e: _launch(page, e.data),
                    ),
                    expand=True,
                    padding=ft.Padding(0, tokens.SPACE_XS, 0, 0),
                ),
            ],
            spacing=tokens.SPACE_XS,
            expand=True,
            scroll=ft.ScrollMode.AUTO,
        ),
        width=380,
        height=440,
    )

    async def _save(_e=None):
        data = analysis.encode("utf-8")
        try:
            path = await file_picker().save_file(
                file_name=f"sherlock_{username}_ai.md",
                allowed_extensions=["md"],
                dialog_title="Save AI analysis",
                src_bytes=data,
            )
            if not path:
                return
            is_mobile = (
                page.platform.is_mobile()
                if hasattr(page.platform, "is_mobile")
                else False
            )
            if not is_mobile:
                from pathlib import Path

                await asyncio.to_thread(Path(path).write_bytes, data)
            show_snack(page, "AI analysis saved", bgcolor=AppColors.SUCCESS)
        except Exception as exc:
            logger.warning("Saving AI analysis failed: %s", exc)
            show_snack(
                page,
                f"Couldn't save: {exc}",
                bgcolor=AppColors.ERROR,
                duration=8000,
            )

    async def _copy(_e=None):
        try:
            await clipboard().set(analysis)
            show_snack(page, "AI analysis copied", bgcolor=AppColors.SUCCESS)
        except Exception as exc:
            logger.warning("Copying AI analysis failed: %s", exc)
            show_snack(page, "Couldn't copy", bgcolor=AppColors.ERROR)

    dlg = ft.AlertDialog(
        modal=True,
        title=ft.Row(
            [
                ft.Icon(
                    ft.Icons.SMART_TOY_ROUNDED,
                    color=AppColors.PRIMARY,
                    size=tokens.ICON_MD,
                ),
                ft.Text(
                    "AI Analysis",
                    weight=ft.FontWeight.BOLD,
                    font_family="Outfit",
                ),
            ],
            spacing=tokens.SPACE_SM,
        ),
        content=body,
        actions=[
            ft.TextButton(
                "Copy",
                icon=ft.Icons.CONTENT_COPY_ROUNDED,
                on_click=lambda _e: page.run_task(_copy),
            ),
            ft.FilledButton(
                "Save .md",
                icon=ft.Icons.DOWNLOAD_ROUNDED,
                on_click=lambda _e: page.run_task(_save),
            ),
            ft.TextButton("Close", on_click=_close),
        ],
        actions_alignment=ft.MainAxisAlignment.END,
        on_dismiss=lambda _e: setattr(state, "ai_dialog_open", False),
    )
    state.ai_dialog_open = True
    state.pending_ai_result = False
    try:
        page.show_dialog(dlg)
        page.update()
    except Exception as exc:
        state.ai_dialog_open = False
        logger.debug("AI result dialog could not open: %s", exc)
        return False
    return True
