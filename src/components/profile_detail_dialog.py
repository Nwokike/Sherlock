"""ProfileDetailDialog — complete OSINT inspection modals.

Both dossiers render the *entire* upstream record through `core.fields`: no
fixed key list, no truncation. A hero row carries the inferred identity and
status; every other key the engine returned appears in its category section.
"""

from __future__ import annotations

import asyncio
import json
import logging

import flet as ft

from components.confidence_badge import confidence_notice
from components.field_section import render_sections
from core import tokens
from core.constants import ERR_OPEN_URL
from core.fields import build_sections, identity_preview
from core.platform_services import clipboard, url_launcher
from core.theme import AppColors

logger = logging.getLogger("ProfileDetailDialog")


def _stringify(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return ", ".join(_stringify(item) for item in value)
    return str(value)


def _json_safe(value):
    """Best-effort JSON value for the raw-data viewer (never raises)."""
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return _stringify(value)


async def _copy_text(page: ft.Page, text: str, label: str):
    try:
        await clipboard().set(text)
        from core.notify import show_snack

        show_snack(page, f"{label} copied to clipboard", bgcolor=AppColors.SUCCESS)
    except Exception as exc:
        logger.warning("Copy failed: %s", exc)


def _status_pill(status: str, *, label: str | None = None) -> ft.Control:
    claimed = status == "Claimed"
    available = status in ("Available", "Illegal")
    skipped = status == "Skipped"
    color = (
        AppColors.SUCCESS
        if claimed
        else (
            ft.Colors.with_opacity(tokens.OPACITY_DIM, ft.Colors.ON_SURFACE)
            if skipped
            else (AppColors.WARNING if available else AppColors.ERROR)
        )
    )
    status_label = (
        label
        if label is not None
        else (
            "Confirmed"
            if claimed
            else ("Not Registered" if available else ("Skipped" if skipped else status))
        )
    )
    return ft.Container(
        content=ft.Text(
            status_label,
            size=tokens.FONT_XS,
            weight=ft.FontWeight.W_700,
            color=color,
        ),
        padding=ft.Padding(
            tokens.SPACE_SM, tokens.SPACE_XS, tokens.SPACE_SM, tokens.SPACE_XS
        ),
        border_radius=tokens.RADIUS_SM,
        bgcolor=ft.Colors.with_opacity(0.12, color),
    )


def _hero(
    page: ft.Page,
    *,
    title: str,
    subtitle: str,
    status: str,
    avatar_url: str | None,
    verified: bool,
    status_label: str | None = None,
) -> ft.Control:
    leading: ft.Control
    if avatar_url and avatar_url.startswith("http"):
        leading = ft.Image(
            src=avatar_url,
            width=56,
            height=56,
            border_radius=28,
            fit=ft.BoxFit.COVER,
            error_content=ft.Icon(
                ft.Icons.PERSON_ROUNDED, size=28, color=AppColors.PRIMARY
            ),
        )
        try:
            asyncio.get_running_loop().create_task(_warm_avatar(avatar_url))
        except RuntimeError:
            # Built outside a running loop (tests / early preview) — the
            # Image still loads the remote URL.
            pass
    else:
        leading = ft.Container(
            content=ft.Icon(ft.Icons.PERSON_ROUNDED, size=28, color=AppColors.PRIMARY),
            width=56,
            height=56,
            border_radius=28,
            bgcolor=ft.Colors.with_opacity(0.10, AppColors.PRIMARY),
            alignment=ft.Alignment.CENTER,
        )
    return ft.Row(
        [
            leading,
            ft.Column(
                [
                    ft.Row(
                        [
                            ft.Text(
                                title,
                                size=tokens.FONT_MD,
                                weight=ft.FontWeight.BOLD,
                                font_family="Outfit",
                                selectable=True,
                            ),
                            ft.Icon(
                                ft.Icons.VERIFIED_ROUNDED,
                                size=16,
                                color=AppColors.SUCCESS,
                            )
                            if verified
                            else ft.Container(width=0),
                        ],
                        spacing=tokens.SPACE_XS,
                        wrap=True,
                    ),
                    ft.Text(
                        subtitle,
                        size=tokens.FONT_XS,
                        color=ft.Colors.with_opacity(
                            tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                        ),
                        selectable=True,
                    ),
                ],
                spacing=2,
                expand=True,
            ),
            _status_pill(status, label=status_label),
        ],
        spacing=tokens.SPACE_MD,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )


async def _warm_avatar(url: str) -> None:
    try:
        from services.cache_service import schedule_avatar_download

        await schedule_avatar_download(url)
    except Exception as exc:
        logger.debug("Avatar warm skipped: %s", exc)


def _raw_block(payload: dict) -> ft.Control:
    text = json.dumps(
        {key: _json_safe(value) for key, value in payload.items()},
        indent=2,
        ensure_ascii=False,
        default=str,
    )
    return ft.ExpansionTile(
        title=ft.Text(
            "All returned data (raw)",
            size=tokens.FONT_SM,
            weight=ft.FontWeight.W_600,
            color=AppColors.PRIMARY,
        ),
        leading=ft.Icon(ft.Icons.CODE_ROUNDED, size=16, color=AppColors.PRIMARY),
        controls=[
            ft.Container(
                content=ft.Column(
                    [
                        ft.Text(
                            text,
                            size=10,
                            font_family="Courier New",
                            color=AppColors.TERMINAL_GREEN,
                            selectable=True,
                        )
                    ],
                    scroll=ft.ScrollMode.AUTO,
                ),
                bgcolor=AppColors.TERMINAL_BG,
                border=ft.Border.all(
                    1, ft.Colors.with_opacity(tokens.OPACITY_LIGHT, ft.Colors.WHITE)
                ),
                border_radius=tokens.RADIUS_SM,
                padding=tokens.SPACE_SM,
                height=180,
            )
        ],
    )


def _dialog(
    page: ft.Page,
    *,
    title: str,
    hero: ft.Control,
    model: dict,
    actions: list[ft.Control],
    empty_hint: str,
    notice: ft.Control | None = None,
) -> None:
    sections = render_sections(build_sections(model), page)
    body: list[ft.Control] = [hero]
    if notice is not None:
        body.append(notice)
    if sections:
        body.extend(sections)
    else:
        body.append(
            ft.Text(
                empty_hint,
                size=tokens.FONT_SM,
                color=ft.Colors.ON_SURFACE_VARIANT,
                italic=True,
            )
        )
    body.append(_raw_block(model))

    width = 380
    try:
        if page.width:
            width = max(280, min(380, int(page.width) - 32))
    except Exception:
        pass

    dlg = ft.AlertDialog(
        modal=False,
        title=ft.Text(
            title,
            size=tokens.FONT_MD,
            weight=ft.FontWeight.BOLD,
            font_family="Outfit",
            color=AppColors.PRIMARY,
        ),
        content=ft.Container(
            content=ft.ListView(
                controls=body,
                spacing=tokens.SPACE_MD,
                expand=True,
                padding=0,
            ),
            width=width,
            height=460,
        ),
        actions=actions,
        actions_alignment=ft.MainAxisAlignment.END,
    )
    page.show_dialog(dlg)


def _email_dossier(
    page: ft.Page,
    site_name: str,
    status: str,
    target_query: str | None,
    url_main: str | None,
    query_time: float | None,
    email_recovery: str | None,
    phone_number: str | None,
    others: dict,
    method: str | None,
    rate_limit: bool,
    frequent_rate_limit: bool,
    on_recheck=None,
) -> None:
    platform_url = url_main or (
        f"https://{site_name.lower()}.com"
        if "." not in site_name
        else f"https://{site_name}"
    )
    if not platform_url.startswith("http"):
        platform_url = f"https://{platform_url}"

    from core.actions import open_url_action

    open_action = open_url_action(platform_url)

    media = others.get("media") or {}
    preview = identity_preview(media)
    display_name = _stringify(preview["name"] or site_name)

    model: dict = {
        "platform": site_name,
        "domain": others.get("domain") or _domain_of(platform_url),
        "checked_email": target_query,
        "detection_method": method,
        "masked_recovery_email": email_recovery,
        "recovery_phone": phone_number,
        "rate_limited": bool(rate_limit),
        "frequently_rate_limited": bool(frequent_rate_limit),
        "probe_response_seconds": round(query_time, 3) if query_time else None,
        "source_url": others.get("url") or url_main,
        "message": others.get("message"),
        "error": others.get("error"),
        "extra": others.get("extra"),
        "media": media,
    }
    model = {key: value for key, value in model.items() if value not in (None, "", {})}

    if rate_limit or frequent_rate_limit:
        model["notice"] = "This endpoint enforces strict rate limits."

    async def _launch():
        page.pop_dialog()
        try:
            await url_launcher().launch_url(platform_url)
        except Exception as exc:
            logger.warning("Failed to launch platform URL %s: %s", platform_url, exc)
            from core.notify import show_snack

            show_snack(page, ERR_OPEN_URL, bgcolor=AppColors.ERROR)

    actions = [
        ft.TextButton(
            "Copy Platform URL",
            icon=ft.Icons.LINK_ROUNDED,
            on_click=lambda e: asyncio.create_task(
                _copy_text(page, platform_url, "Platform website link")
            ),
        ),
        ft.FilledButton(
            content=ft.Text(
                "Visit Website", weight=ft.FontWeight.W_600, color=ft.Colors.WHITE
            ),
            icon=ft.Icons.OPEN_IN_BROWSER_ROUNDED,
            action=open_action,
            on_click=(
                (lambda e: page.pop_dialog())
                if open_action
                else lambda e: asyncio.create_task(_launch())
            ),
        ),
    ]
    if on_recheck is not None:
        actions.insert(
            0,
            ft.TextButton(
                "Re-check This Platform",
                icon=ft.Icons.REFRESH_ROUNDED,
                tooltip="Run only this validator again",
                on_click=lambda e: (page.pop_dialog(), on_recheck()),
            ),
        )
    actions.append(ft.TextButton("Close", on_click=lambda e: page.pop_dialog()))

    _dialog(
        page,
        title="Email Intelligence Dossier",
        hero=_hero(
            page,
            title=display_name,
            subtitle=platform_url,
            status=status,
            avatar_url=preview["avatar"],
            verified=bool(preview["verified"]),
        ),
        model=model,
        actions=actions,
        empty_hint="The validator returned no metadata beyond the status above.",
    )


def _phone_dossier(
    page: ft.Page,
    site_name: str,
    status: str,
    target_query: str | None,
    url_main: str | None,
    others: dict,
    phone_metadata=None,
) -> None:
    """Platform-reported registration check for one phone number."""
    platform_url = str(url_main or "").strip()
    if platform_url and not platform_url.startswith("http"):
        platform_url = f"https://{platform_url}"

    from core.actions import open_url_action

    open_action = open_url_action(platform_url) if platform_url else None
    media = others.get("media") or {}
    preview = identity_preview({**dict(others), **dict(media)})
    display_name = _stringify(preview["name"] or site_name)

    model: dict = {
        "platform": site_name,
        "checked_phone": target_query,
        "result": status,
        "category": others.get("category"),
        "reason": others.get("reason"),
        "source_url": platform_url or None,
        "media": media,
    }
    if phone_metadata is not None:
        model["phone_metadata"] = (
            phone_metadata.to_dict()
            if hasattr(phone_metadata, "to_dict")
            else phone_metadata
        )
    for key, value in others.items():
        if key in ("category", "reason", "media"):
            continue
        model.setdefault(key, value)
    model = {key: value for key, value in model.items() if value not in (None, "", {})}

    async def _launch():
        page.pop_dialog()
        try:
            await url_launcher().launch_url(platform_url)
        except Exception as exc:
            logger.warning("Failed to launch platform URL %s: %s", platform_url, exc)
            from core.notify import show_snack

            show_snack(page, ERR_OPEN_URL, bgcolor=AppColors.ERROR)

    actions: list[ft.Control] = []
    if platform_url:
        actions.extend(
            [
                ft.TextButton(
                    "Copy Platform URL",
                    icon=ft.Icons.LINK_ROUNDED,
                    on_click=lambda e: asyncio.create_task(
                        _copy_text(page, platform_url, "Platform website link")
                    ),
                ),
                ft.FilledButton(
                    content=ft.Text(
                        "Visit Platform",
                        weight=ft.FontWeight.W_600,
                        color=ft.Colors.WHITE,
                    ),
                    icon=ft.Icons.OPEN_IN_BROWSER_ROUNDED,
                    action=open_action,
                    on_click=(
                        (lambda e: page.pop_dialog())
                        if open_action
                        else lambda e: asyncio.create_task(_launch())
                    ),
                ),
            ]
        )
    actions.append(ft.TextButton("Close", on_click=lambda e: page.pop_dialog()))

    empty_hint = (
        "This platform reports the number as registered. "
        "Registration is not identity proof."
        if status == "Claimed"
        else (
            "This platform reports the number as not registered."
            if status in ("Available", "Illegal")
            else (
                "This check was skipped."
                if status == "Skipped"
                else "The platform check could not complete."
            )
        )
    )
    _dialog(
        page,
        title="Phone Check Dossier",
        hero=_hero(
            page,
            title=display_name,
            subtitle=f"Phone check · {target_query or 'unknown number'}",
            status=status,
            avatar_url=preview["avatar"],
            verified=bool(preview["verified"]),
            status_label="Registered" if status == "Claimed" else None,
        ),
        model=model,
        actions=actions,
        empty_hint=empty_hint,
    )


def _domain_of(url: str) -> str:
    try:
        from urllib.parse import urlparse

        return urlparse(url).netloc.removeprefix("www.")
    except Exception:
        return ""


def _username_dossier(
    page: ft.Page,
    site_name: str,
    status: str,
    target_query: str | None,
    url_user: str | None,
    url_main: str | None,
    query_time: float | None,
    others: dict,
    enrichment: dict,
    *,
    extra: dict | None = None,
    ids_data: dict | None = None,
    tags: list[str] | None = None,
    protection: list[str] | None = None,
    error_type: str | None = None,
    error_hint: str = "",
    context: str | None = None,
    keyword_hit: bool = False,
    confidence: str = "",
    http_status: str | None = None,
) -> None:
    profile_url = (
        url_user
        or url_main
        or (
            f"https://{site_name.lower()}.com"
            if "." not in site_name
            else f"https://{site_name}"
        )
    )
    if not str(profile_url).startswith("http"):
        profile_url = f"https://{profile_url}"

    from core.actions import open_url_action

    open_action = open_url_action(profile_url)

    merged: dict = dict(enrichment or {})
    if others:
        merged["other_metadata"] = others
    if ids_data:
        merged["extracted_ids"] = ids_data

    is_claimed = status == "Claimed"
    is_available = status in ("Available", "Illegal")

    metadata: dict = dict(extra or {})
    scan: dict = {}
    if http_status:
        scan["http_status"] = http_status
    if query_time is not None:
        scan["query_time_seconds"] = round(query_time, 3)
    if tags:
        scan["site_tags"] = list(tags)
    if protection:
        scan["site_protection"] = list(protection)
    if error_type:
        scan["error_type"] = error_type
    if error_hint:
        scan["error_hint"] = error_hint
    if context:
        scan["context"] = context
    if keyword_hit:
        scan["keyword_match"] = True
    confidence_control = None
    confidence_label = str(confidence or "").strip().lower()
    if confidence_label:
        metadata.pop("confidence", None)
        if is_claimed:
            confidence_control = confidence_notice(confidence_label)
    if scan:
        metadata["scan"] = {**metadata.get("scan", {}), **scan}
    if metadata:
        merged["scan_metadata"] = metadata

    preview = identity_preview(merged)
    display_name = _stringify(preview["name"] or target_query or site_name)
    title = (
        "Confirmed Profile Dossier"
        if is_claimed
        else ("Target Unregistered" if is_available else "Inspection Inconclusive")
    )

    async def _launch():
        page.pop_dialog()
        try:
            await url_launcher().launch_url(profile_url)
        except Exception as exc:
            logger.warning("Failed to launch profile URL %s: %s", profile_url, exc)
            from core.notify import show_snack

            show_snack(page, ERR_OPEN_URL, bgcolor=AppColors.ERROR)

    actions = [
        ft.TextButton(
            "Copy Profile Link" if is_claimed else "Copy Website Link",
            icon=ft.Icons.LINK_ROUNDED,
            on_click=lambda e: asyncio.create_task(
                _copy_text(page, profile_url, "Profile link")
            ),
        ),
        ft.FilledButton(
            content=ft.Text(
                "Open Profile" if is_claimed else "Visit Website",
                weight=ft.FontWeight.W_600,
                color=ft.Colors.WHITE,
            ),
            icon=(
                ft.Icons.OPEN_IN_BROWSER_ROUNDED
                if is_claimed
                else ft.Icons.LANGUAGE_ROUNDED
            ),
            action=open_action,
            on_click=(
                (lambda e: page.pop_dialog())
                if open_action
                else lambda e: asyncio.create_task(_launch())
            ),
        ),
        ft.TextButton("Close", on_click=lambda e: page.pop_dialog()),
    ]

    _dialog(
        page,
        title=title,
        hero=_hero(
            page,
            title=display_name,
            subtitle=f"{site_name} · {profile_url}",
            status=status,
            avatar_url=preview["avatar"],
            verified=bool(preview["verified"]),
        ),
        model=merged,
        actions=actions,
        notice=confidence_control,
        empty_hint=(
            "Profile confirmed on platform. Tap Open Profile to view."
            if is_claimed
            else (
                "Username is available or not registered on this platform."
                if is_available
                else "Verification was blocked by anti-bot challenge or a network error."
            )
        ),
    )


def show_profile_detail_dialog(
    page: ft.Page,
    site_name: str,
    status: str,
    mode: str = "username",
    target_query: str | None = None,
    url_user: str | None = None,
    url_main: str | None = None,
    query_time: float | None = None,
    email_recovery: str | None = None,
    phone_number: str | None = None,
    others: dict | None = None,
    method: str | None = None,
    rate_limit: bool = False,
    frequent_rate_limit: bool = False,
    enrichment: dict | None = None,
    *,
    extra: dict | None = None,
    ids_data: dict | None = None,
    tags: list[str] | None = None,
    protection: list[str] | None = None,
    error_type: str | None = None,
    error_hint: str = "",
    context: str | None = None,
    keyword_hit: bool = False,
    confidence: str = "",
    http_status: str | None = None,
    on_recheck=None,
    phone_metadata=None,
) -> None:
    """Display the complete intelligence dossier for a result."""
    if not page:
        return
    others = others or {}
    enrichment = enrichment or {}
    try:
        if mode == "email":
            _email_dossier(
                page,
                site_name,
                status,
                target_query,
                url_main,
                query_time,
                email_recovery,
                phone_number,
                others,
                method,
                rate_limit,
                frequent_rate_limit,
                on_recheck=on_recheck,
            )
        elif mode == "phone":
            _phone_dossier(
                page,
                site_name,
                status,
                target_query,
                url_main,
                others,
                phone_metadata=phone_metadata,
            )
        else:
            _username_dossier(
                page,
                site_name,
                status,
                target_query,
                url_user,
                url_main,
                query_time,
                others,
                enrichment,
                extra=extra,
                ids_data=ids_data,
                tags=tags,
                protection=protection,
                error_type=error_type,
                error_hint=error_hint,
                context=context,
                keyword_hit=keyword_hit,
                confidence=confidence,
                http_status=http_status,
            )
    except Exception:
        logger.exception(
            "Dossier dialog failed to build (mode=%s, site=%s)", mode, site_name
        )
        from core.notify import show_snack

        show_snack(
            page,
            "Couldn't open details. The error was logged.",
            bgcolor=AppColors.ERROR,
        )
