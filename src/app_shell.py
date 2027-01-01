"""AppShell — top-level shell branching onboarding, results, sites vs dashboard.

Mirrors KTV's AppShell pattern: use_state for active_view + injected controller
closures + chrome sync via use_effect. Manages both appbar AND navigation_bar.
"""

import asyncio
import logging

import flet as ft
from flet import Control

from components.active_scan_banner import ActiveScans
from core.theme import AppColors
from state.app_state import AppStateCtx
from state.controller_ctx import ControllerMethodsCtx

logger = logging.getLogger("AppShell")

_TAB_NAMES = ("Home", "History", "Settings")
_TAB_ICONS = (
    ft.Icons.HOME_ROUNDED,
    ft.Icons.HISTORY_ROUNDED,
    ft.Icons.SETTINGS_ROUNDED,
)


def _should_show_onboarding(state) -> bool:
    """Mirror of the branch in AppShell — exported for tests."""
    return state.is_first_launch or not state.has_accepted_terms


def _back_action(
    active_view: str,
    active_tab: int,
    *,
    onboarding: bool,
    dialog_open: bool,
) -> str:
    """Resolve Android Back: dialog | back | home | exit.

    Pure so the single-view navigation contract is testable without a page.
    ``exit`` is the only outcome that lets the OS pop the root route.
    """
    if dialog_open:
        return "dialog"
    if onboarding:
        return "exit"
    if active_view != "dashboard":
        return "back"
    if active_tab != 0:
        return "home"
    return "exit"


def _email_export_bytes(format_type: str, app_state) -> bytes | None:
    """CSV/JSON/TXT/MD/HTML/PDF/XMind export for email-mode result rows.

    Returns None only when the format is unsupported or the generator is
    unavailable, so the caller can show visible guidance.
    """
    if format_type not in ("csv", "json", "txt", "md", "html", "pdf", "xmind"):
        return None
    rows = list(app_state.email_results or [])
    addr = app_state.email_results_address or "unknown"
    if not rows:
        return None
    if format_type in ("md", "html"):
        from services.report_service import (
            generate_email_html_report,
            generate_email_markdown_report,
        )

        fn = (
            generate_email_html_report
            if format_type == "html"
            else generate_email_markdown_report
        )
        return fn(addr, rows)

    if format_type == "pdf":
        from services.report_service import generate_email_pdf_report

        # Email reports are small and their recovery details can change
        # between scans without changing any status. Generate fresh rather
        # than risk serving a stale cached dossier.
        return generate_email_pdf_report(
            addr,
            rows,
            media=bool(getattr(app_state, "email_pdf_media", True)),
        )

    if format_type == "xmind":
        from pathlib import Path
        from uuid import uuid4

        from services.report_service import generate_email_xmind_case
        from services.storage_service import get_cache_dir

        # Unique per export inside the app cache (never /tmp, which may not
        # be writable on Android): two same-target exports must not race for
        # one deterministic cache filename.
        reports = Path(get_cache_dir()) / "reports"
        reports.mkdir(parents=True, exist_ok=True)
        name = reports / f"sherlock_email_{uuid4().hex}.xmind"
        try:
            path = generate_email_xmind_case(addr, rows, output_path=name)
            if not path or not Path(path).exists():
                return None
            return Path(path).read_bytes()
        finally:
            try:
                name.unlink(missing_ok=True)
            except OSError:
                pass

    def _status_of(r) -> str:
        if r.get("exists"):
            return "FOUND"
        if r.get("rateLimit"):
            return "RATE_LIMITED"
        if r.get("unavailable"):
            return "UNAVAILABLE"
        return "not found"

    if format_type == "csv":
        import csv
        import io
        import json

        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(
            ["email", "platform", "domain", "status", "message", "extra_json"]
        )
        for r in rows:
            others = r.get("others") or {}
            extra = others.get("extra") or {}
            writer.writerow(
                [
                    addr,
                    r.get("name", ""),
                    r.get("domain", ""),
                    _status_of(r),
                    others.get("message") or others.get("error") or "",
                    json.dumps(extra, ensure_ascii=False, default=str)
                    if extra
                    else "",
                ]
            )
        return out.getvalue().encode("utf-8")

    if format_type == "json":
        import json

        payload = {
            "email": addr,
            "found": sum(1 for r in rows if r.get("exists")),
            "results": rows,
        }
        return json.dumps(payload, indent=2, ensure_ascii=False, default=str).encode(
            "utf-8"
        )

    lines = [f"Sherlock email OSINT — {addr}", ""] + [
        f"{r.get('name', '?')} ({r.get('domain', '')}): {_status_of(r)}"
        for r in rows
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def _email_export_guard(app_state) -> str:
    """Explain why an email export cannot start, if it cannot.

    A live email scan keeps its rows in the progress object, not
    `email_results`; exporting then used to fall through to a misleading
    "format not available" error. Name the real state instead.
    """
    from core.constants import MODE_EMAIL

    if app_state.search_mode != MODE_EMAIL:
        return ""
    if getattr(app_state, "email_searching", False):
        return (
            "Email scan is still running — wait for it to finish before "
            "exporting."
        )
    if list(app_state.email_results or []):
        return ""
    return "No email results to export yet."


def _phone_export_bytes(format_type: str, app_state) -> bytes | None:
    """CSV/JSON/TXT/MD/HTML export for phonsint phone results."""
    if format_type not in ("csv", "json", "txt", "md", "html"):
        return None
    progress = app_state.phone_progress
    rows = list(getattr(progress, "results", []) or [])
    phone = getattr(progress, "phone", "") or app_state.phone_current or "unknown"
    metadata = getattr(progress, "metadata", None)
    meta = metadata.to_dict() if metadata is not None else {}

    def _csv_cell(value) -> str:
        """Neutralize spreadsheet formula triggers (e.g. the leading +)."""
        text = "" if value is None else str(value)
        if text.lstrip().startswith(("=", "+", "-", "@", "\t", "\r", "\n")):
            return "'" + text
        return text

    if format_type == "csv":
        import csv
        import io
        import json

        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(
            [
                "phone",
                "platform",
                "category",
                "status",
                "url",
                "reason",
                "extra",
                "media",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    _csv_cell(phone),
                    _csv_cell(row.platform),
                    _csv_cell(row.category),
                    _csv_cell(row.status),
                    _csv_cell(row.url),
                    _csv_cell(row.reason),
                    _csv_cell(
                        json.dumps(row.extra, ensure_ascii=False, default=str)
                        if row.extra
                        else ""
                    ),
                    _csv_cell(
                        json.dumps(row.media, ensure_ascii=False, default=str)
                        if row.media
                        else ""
                    ),
                ]
            )
        return out.getvalue().encode("utf-8")

    if format_type == "json":
        import json

        return json.dumps(
            {
                "phone": phone,
                "metadata": meta,
                "results": [row.to_dict() for row in rows],
            },
            indent=2,
            ensure_ascii=False,
            default=str,
        ).encode("utf-8")

    heading = (
        f"# Sherlock phone OSINT — {phone}"
        if format_type == "md"
        else f"Sherlock phone OSINT — {phone}"
    )
    lines = [heading, ""]
    if meta:
        lines.extend(
            [
                f"E.164: {meta.get('e164') or phone}",
                f"International: {meta.get('international') or '—'}",
                f"Region: {meta.get('region') or meta.get('region_code') or '—'}",
                f"Carrier: {meta.get('carrier') or '—'}",
                f"Line: {meta.get('number_type') or '—'}",
                f"Timezone: {', '.join(meta.get('timezones') or []) or '—'}",
                "",
            ]
        )
    for row in rows:
        lines.append(
            f"{row.platform} [{row.category or 'other'}]: {row.status}"
        )
        if row.url:
            lines.append(f"  URL: {row.url}")
        if row.reason:
            lines.append(f"  Reason: {row.reason}")
        for key, value in (row.extra or {}).items():
            lines.append(f"  {str(key).replace('_', ' ').title()}: {value}")
        for key, value in (row.media or {}).items():
            lines.append(f"  {str(key).replace('_', ' ').title()}: {value}")
    if format_type == "md":
        return ("\n".join(lines) + "\n").encode("utf-8")
    if format_type == "html":
        import html

        body = "<br/>".join(html.escape(line) for line in lines)
        return (
            "<!doctype html><meta charset='utf-8'><body><pre>"
            + body
            + "</pre></body>"
        ).encode("utf-8")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _report_enrichments(progress, enrichments) -> dict:
    """Merge each claimed result's scan metadata into the report payload.

    PDF, Markdown, HTML and XMind build their field tables from this map, so
    attaching the JSON-safe `extra` snapshot (and extracted ids) here makes
    every export carry the same complete record the on-screen dossier shows.
    """
    merged = {key: dict(value) for key, value in (enrichments or {}).items()}
    for result in getattr(progress, "found", None) or []:
        key = getattr(result, "url_user", None) or getattr(
            result, "url_main", None
        )
        if not key:
            continue
        data = dict(merged.get(key) or {})
        extra = getattr(result, "extra", None)
        scan_metadata = dict(extra) if isinstance(extra, dict) else {}
        confidence = str(
            getattr(result, "confidence", "")
            or scan_metadata.get("confidence", "")
            or ""
        ).strip().lower()
        if confidence:
            scan_metadata["confidence"] = confidence.title()
        if scan_metadata:
            data["scan_metadata"] = scan_metadata
        ids = getattr(result, "ids_data", None)
        if ids:
            data["extracted_ids"] = ids
        if data:
            merged[key] = data
    return merged


def _username_csv_bytes(progress) -> bytes:
    """CSV export of a username scan, including Maigret confidence."""
    import csv
    import io

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "username",
            "name",
            "url_main",
            "url_user",
            "exists",
            "confidence",
            "http_status",
            "response_time_s",
        ]
    )
    all_results = progress.found + progress.not_found + progress.errors
    for r in all_results:
        writer.writerow(
            [
                progress.username,
                r.site_name,
                r.url_main,
                r.url_user or r.url_main,
                r.status,
                getattr(r, "confidence", "") or "",
                r.http_status,
                f"{r.query_time:.2f}" if r.query_time else "",
            ]
        )
    return output.getvalue().encode("utf-8")


def _username_json_bytes(progress) -> bytes:
    """JSON export of a username scan, including Maigret confidence."""
    import json

    data = {
        "username": progress.username,
        "total_sites": progress.total_sites,
        "checked_sites": progress.checked_sites,
        "found": [
            {
                "name": r.site_name,
                "url_main": r.url_main,
                "url_user": r.url_user,
                "status": r.status,
                "confidence": getattr(r, "confidence", "") or "",
                "http_status": r.http_status,
                "response_time_s": r.query_time,
                "tags": getattr(r, "tags", []),
            }
            for r in progress.found
        ],
        "not_found": [
            {
                "name": r.site_name,
                "url_main": r.url_main,
                "url_user": r.url_user or r.url_main,
                "status": r.status,
            }
            for r in progress.not_found
        ],
        "errors": [
            {
                "name": r.site_name,
                "url_main": r.url_main,
                "url_user": r.url_user or r.url_main,
                "status": r.status,
                "context": getattr(r, "context", None),
            }
            for r in progress.errors
        ],
    }
    return json.dumps(data, indent=2).encode("utf-8")


def _dashboard_scaffold(body: Control) -> Control:
    """Build the dashboard body container."""
    return ft.Container(content=body, expand=True)


def _pivot_sheet(app_state, controller) -> ft.BottomSheet | None:
    """Review card for handles/addresses the email results exposed."""
    from services.pivots_service import build_review

    review = build_review(
        list(app_state.email_results or []),
        target=app_state.email_results_address or "",
        links=getattr(app_state, "email_cross_links", "all"),
        emails=getattr(app_state, "email_cross_emails", "verified"),
    )
    if review.empty:
        return None

    def _scan_username(username: str):
        from core.constants import MODE_USERNAME

        controller.close_dialog()
        app_state.search_mode = MODE_USERNAME
        app_state.search_progress = app_state.username_progress
        controller.show_results()
        asyncio.create_task(controller.start_search(username))

    def _scan_email(address: str):
        from core.constants import MODE_EMAIL

        controller.close_dialog()
        app_state.search_mode = MODE_EMAIL
        app_state.search_progress = app_state.email_progress
        controller.show_results()
        asyncio.create_task(controller.start_email_search(address))

    kind_labels = {
        "handle": "Reported handle",
        "verified": "Verified link",
        "link": "Profile link",
    }
    confidence_labels = {
        "confirmed": "Confirmed",
        "likely": "Likely",
        "candidate": "Candidate",
        "conflicting": "Conflicting",
    }
    rows: list[ft.Control] = [
        ft.Container(
            content=ft.Text(
                f"Pivots from {app_state.email_results_address or 'this scan'}",
                size=14,
                weight=ft.FontWeight.W_600,
            ),
            padding=ft.Padding(16, 8, 16, 4),
        ),
        ft.Container(
            content=ft.Text(
                "Accounts and addresses these profiles exposed. "
                "Scan any target with the app's existing engines.",
                size=11,
                color=ft.Colors.ON_SURFACE_VARIANT,
            ),
            padding=ft.Padding(16, 0, 16, 8),
        ),
    ]
    for handle in review.handles:
        sources = ", ".join(handle.sites[:3])
        if len(handle.sites) > 3:
            sources += f" +{len(handle.sites) - 3}"
        rows.append(
            ft.ListTile(
                leading=ft.Icon(ft.Icons.PERSON_SEARCH_ROUNDED, color=AppColors.PRIMARY),
                title=ft.Text(handle.username, weight=ft.FontWeight.W_600),
                subtitle=ft.Text(
                    f"{kind_labels.get(handle.kind, handle.kind)} · {sources}",
                    size=11,
                ),
                trailing=ft.TextButton(
                    "Scan username",
                    on_click=lambda _e, name=handle.username: _scan_username(name),
                ),
            )
        )
    for pivot in review.emails:
        sources = ", ".join(pivot.sources[:2])
        if len(pivot.sources) > 2:
            sources += f" +{len(pivot.sources) - 2}"
        rows.append(
            ft.ListTile(
                leading=ft.Icon(ft.Icons.ALTERNATE_EMAIL_ROUNDED, color=AppColors.PRIMARY),
                title=ft.Text(pivot.email, weight=ft.FontWeight.W_600),
                subtitle=ft.Text(
                    f"{confidence_labels.get(pivot.confidence, pivot.confidence)} · {sources}",
                    size=11,
                ),
                trailing=ft.TextButton(
                    "Scan email",
                    on_click=lambda _e, addr=pivot.email: _scan_email(addr),
                ),
            )
        )

    return ft.BottomSheet(
        content=ft.Container(
            content=ft.ListView(rows, spacing=0),
            height=460,
            padding=ft.Padding(0, 8, 0, 16),
        ),
        scrollable=True,
        show_drag_handle=True,
        on_dismiss=lambda _e: controller.close_dialog(),
    )


def _recursive_pivot_sheet(app_state, controller) -> ft.BottomSheet | None:
    """Review card for IDs discovered in claimed profiles (never auto-scanned)."""
    raw = list(getattr(app_state, "recursive_candidates", None) or [])
    if not raw:
        raw = [
            {"value": str(value), "id_type": "username"}
            for value in (getattr(app_state, "recursive_new_ids", None) or ())
            if str(value).strip()
        ]
    candidates: list[tuple[str, str]] = []
    for item in raw:
        if isinstance(item, dict):
            value = str(item.get("value") or "").strip()
            id_type = str(item.get("id_type") or "username")
        else:
            value = str(item).strip()
            id_type = "username"
        if value:
            candidates.append((value, id_type))
    if not candidates:
        return None

    def _scan_candidate(value: str, id_type: str):
        from core.constants import MODE_USERNAME

        controller.close_dialog()
        app_state.search_mode = MODE_USERNAME
        app_state.search_progress = app_state.username_progress
        controller.show_results()
        asyncio.create_task(controller.start_search(value, id_type=id_type))

    type_labels = {
        "username": "Username",
        "email": "Email",
        "phone": "Phone",
    }
    primary = (
        getattr(app_state, "last_results_username", "")
        or getattr(app_state, "current_username", "")
        or "this scan"
    )
    rows: list[ft.Control] = [
        ft.Container(
            content=ft.Text(
                f"Discovered IDs from {primary}",
                size=14,
                weight=ft.FontWeight.W_600,
            ),
            padding=ft.Padding(16, 8, 16, 4),
        ),
        ft.Container(
            content=ft.Text(
                "IDs found in the claimed profiles. Nothing is scanned "
                "automatically — choose a target to scan.",
                size=11,
                color=ft.Colors.ON_SURFACE_VARIANT,
            ),
            padding=ft.Padding(16, 0, 16, 8),
        ),
    ]
    for value, id_type in candidates:
        label = type_labels.get(id_type.lower(), id_type.replace("_", " ").title())
        rows.append(
            ft.ListTile(
                leading=ft.Icon(
                    ft.Icons.PERSON_SEARCH_ROUNDED, color=AppColors.PRIMARY
                ),
                title=ft.Text(value, weight=ft.FontWeight.W_600),
                subtitle=ft.Text(f"Identifier type: {label or 'Identifier'}", size=11),
                trailing=ft.TextButton(
                    "Scan",
                    on_click=lambda _e, item=value, kind=id_type: _scan_candidate(
                        item, kind
                    ),
                ),
            )
        )

    return ft.BottomSheet(
        content=ft.Container(
            content=ft.ListView(rows, spacing=0),
            height=460,
            padding=ft.Padding(0, 8, 0, 16),
        ),
        scrollable=True,
        show_drag_handle=True,
        on_dismiss=lambda _e: controller.close_dialog(),
    )


def _hudson_flow(app_state, controller) -> None:
    """Consent-gated Hudson Rock breach check for the current target."""
    from core import tokens
    from core.constants import MODE_EMAIL
    from core.notify import show_snack
    from services import hudson_service

    is_email = app_state.search_mode == MODE_EMAIL
    target = (
        (
            getattr(app_state, "email_current", "")
            or app_state.email_results_address
        )
        if is_email
        else (
            getattr(app_state, "current_username", "")
            or app_state.last_results_username
            or ""
        )
    ).strip()
    if not target:
        return

    def _query():
        controller.close_dialog()

        async def _run():
            page = None
            try:
                from flet import context

                page = context.page
            except Exception:
                pass
            if page is not None:
                show_snack(page, f"Querying Hudson Rock for {target}…")
            result = await hudson_service.search(target, is_email=is_email)
            try:
                controller.open_sheet(
                    _hudson_result_dialog(result, controller, tokens)
                )
            except Exception as exc:
                logger.warning("Hudson result dialog could not open: %s", exc)

        asyncio.create_task(_run())

    # A BottomSheet, like the export sheet it replaces: use_dialog can swap
    # same-type dialogs in place but would leave a different-type predecessor
    # open if both swapped inside one render.
    consent = ft.BottomSheet(
        content=ft.Container(
            content=ft.Column(
                [
                    ft.Text(
                        "Hudson Rock Breach Intelligence",
                        size=tokens.FONT_MD,
                        weight=ft.FontWeight.BOLD,
                    ),
                    ft.Text(
                        "Hudson Rock is a third-party breach-intelligence service.",
                        size=tokens.FONT_SM,
                    ),
                    ft.Text(
                        f"Pressing Query sends “{target}” to "
                        "cavalier.hudsonrock.com. They may log the query.",
                        size=tokens.FONT_SM,
                    ),
                    ft.Text(
                        "Results are shown once and are not cached or stored.",
                        size=tokens.FONT_XS,
                        color=ft.Colors.ON_SURFACE_VARIANT,
                    ),
                    ft.Row(
                        [
                            ft.TextButton(
                                "Cancel",
                                on_click=lambda _e: controller.close_dialog(),
                            ),
                            ft.FilledButton("Query", on_click=lambda _e: _query()),
                        ],
                        alignment=ft.MainAxisAlignment.END,
                    ),
                ],
                spacing=tokens.SPACE_SM,
                tight=True,
            ),
            padding=tokens.SPACE_LG,
        ),
        show_drag_handle=True,
        on_dismiss=lambda _e: controller.close_dialog(),
    )
    controller.open_sheet(consent)


def _hudson_result_dialog(result, controller, tokens) -> ft.AlertDialog:
    """Render one Hudson Rock response in a scrollable dialog."""
    cards: list[ft.Control] = []
    if result.error:
        cards.append(
            ft.Text(
                f"Query failed: {result.error}",
                size=tokens.FONT_SM,
                color=AppColors.ERROR,
                selectable=True,
            )
        )
    elif not result.found:
        cards.append(
            ft.Text(
                "No infostealer infections found for this target.",
                size=tokens.FONT_SM,
                color=AppColors.SUCCESS,
            )
        )
    else:
        cards.append(
            ft.Text(
                f"{len(result.stealers)} infostealer infection(s) found",
                size=tokens.FONT_SM,
                weight=ft.FontWeight.W_600,
                color=AppColors.ERROR,
            )
        )
        for index, stealer in enumerate(result.stealers, 1):
            facts = [
                ("Stealer family", stealer.get("stealer_family")),
                ("Date compromised", stealer.get("date_compromised")),
                ("Operating system", stealer.get("operating_system")),
                ("Computer name", stealer.get("computer_name")),
            ]
            antiviruses = stealer.get("antiviruses") or []
            if isinstance(antiviruses, list) and antiviruses:
                facts.append(("Antiviruses", ", ".join(str(a) for a in antiviruses)))
            logins = stealer.get("top_logins") or []
            if isinstance(logins, list) and logins:
                facts.append(
                    ("Sample logins", ", ".join(str(item) for item in logins[:5]))
                )
            rows = [
                ft.Row(
                    [
                        ft.Text(
                            f"{label}: ",
                            size=tokens.FONT_XS,
                            weight=ft.FontWeight.W_600,
                        ),
                        ft.Text(
                            str(value or "Unknown"),
                            size=tokens.FONT_XS,
                            selectable=True,
                            expand=True,
                        ),
                    ],
                    spacing=2,
                )
                for label, value in facts
            ]
            cards.append(
                ft.Container(
                    content=ft.Column(
                        [
                            ft.Text(
                                f"Infection #{index}",
                                size=tokens.FONT_XS,
                                weight=ft.FontWeight.BOLD,
                                color=AppColors.ERROR,
                            ),
                            *rows,
                        ],
                        spacing=2,
                        tight=True,
                    ),
                    padding=tokens.SPACE_SM,
                    border_radius=tokens.RADIUS_SM,
                    bgcolor=ft.Colors.with_opacity(
                        0.06, ft.Colors.ON_SURFACE
                    ),
                )
            )
    cards.append(
        ft.Text(
            result.attribution,
            size=tokens.FONT_XS,
            color=ft.Colors.ON_SURFACE_VARIANT,
            italic=True,
        )
    )
    return ft.AlertDialog(
        modal=True,
        scrollable=True,
        title=ft.Text("Hudson Rock Breach Intelligence"),
        content=ft.Container(
            content=ft.ListView(cards, spacing=tokens.SPACE_SM),
            width=360,
            height=420,
        ),
        actions=[
            ft.TextButton("Close", on_click=lambda _e: controller.close_dialog())
        ],
        actions_alignment=ft.MainAxisAlignment.END,
        on_dismiss=lambda _e: controller.close_dialog(),
    )


def _build_appbar(active_view: str, active_tab: int, controller) -> ft.AppBar:
    """Build the appropriate appbar for the current view/tab."""
    from core import tokens

    if active_view == "results":

        def _copy_urls(e):
            from core.platform_services import haptic

            try:
                asyncio.create_task(haptic().medium_impact())
            except Exception:
                pass

            async def _copy():
                from flet import context

                page = context.page
                from core.notify import show_snack
                from core.state import state as app_state

                if not (app_state.search_progress and app_state.search_progress.found):
                    return
                urls = [
                    r.url_user for r in app_state.search_progress.found if r.url_user
                ]
                try:
                    from core.platform_services import clipboard

                    await clipboard().set("\n".join(urls))
                    show_snack(
                        page,
                        f"{len(urls)} URL{'s' if len(urls) != 1 else ''} copied",
                        bgcolor=AppColors.SUCCESS,
                    )
                except Exception as ex:
                    logger.warning("Copy failed: %s", ex)
                    show_snack(
                        page, "Couldn't copy — try again.", bgcolor=AppColors.ERROR
                    )

            asyncio.create_task(_copy())

        def _share_urls(e):
            from core.platform_services import haptic

            try:
                asyncio.create_task(haptic().light_impact())
            except Exception:
                pass

            async def _share():
                from core.state import state as app_state

                if not (app_state.search_progress and app_state.search_progress.found):
                    return
                urls = [
                    r.url_user for r in app_state.search_progress.found if r.url_user
                ]
                if not urls:
                    return
                # Share every discovered URL — no artificial 20-item slice.
                share_text_content = "\n".join(urls)
                try:
                    from core.platform_services import share

                    await share().share_text(share_text_content)
                except Exception as ex:
                    logger.warning("Share failed: %s", ex)

            asyncio.create_task(_share())

        def _on_export_click(format_type: str):
            """Full export dialog — Excel, CSV, or Text (original Sherlock behavior)."""

            async def _do_export():
                from flet import context

                page = context.page
                from core.state import state as app_state
                from core.theme import AppColors

                guard = _email_export_guard(app_state)
                if guard:
                    from core.notify import show_snack

                    controller.close_dialog()
                    show_snack(
                        page, guard, bgcolor=AppColors.WARNING, duration=6000
                    )
                    return

                controller.close_dialog()
                progress = app_state.search_progress
                from core.constants import MODE_EMAIL as _MODE_EMAIL
                from core.constants import MODE_PHONE as _MODE_PHONE

                email_rows = (
                    list(app_state.email_results or [])
                    if app_state.search_mode == _MODE_EMAIL
                    else []
                )
                phone_rows = (
                    list(getattr(app_state.phone_progress, "results", []) or [])
                    if app_state.search_mode == _MODE_PHONE
                    else []
                )
                if not progress and not email_rows and not phone_rows:
                    return
                await controller.show_interstitial()
                is_phone = (
                    app_state.search_mode == _MODE_PHONE
                    or getattr(progress, "phone", None) is not None
                )
                is_email = (
                    app_state.search_mode == _MODE_EMAIL
                    or getattr(progress, "email", None) is not None
                )
                username = (
                    app_state.phone_current or "unknown"
                    if is_phone
                    else (
                        app_state.email_results_address or "unknown"
                        if is_email
                        else (app_state.last_results_username or "unknown")
                    )
                )
                report_enrichments = _report_enrichments(
                    progress, app_state.enrichments
                )

                try:
                    from services.cache_service import (
                        load_cached_report,
                        save_cached_report,
                    )

                    if format_type == "ai":
                        from services import router
                        from services.report_service import (
                            generate_email_markdown_report,
                            generate_markdown_report,
                        )

                        # Router-only: the LM Router runs for the whole
                        # session and accepts any bearer token.
                        ai_base = await router.router_base()
                        if not ai_base:
                            raise ValueError(
                                "The LM Router is not running yet — open "
                                "Settings → AI Analysis and retry."
                            )
                        app_state.ai_router_url = ai_base

                        if is_phone:
                            phone_md = _phone_export_bytes("md", app_state)
                            if not phone_md:
                                raise RuntimeError("No results to analyse")
                            markdown = phone_md.decode("utf-8")
                        elif is_email:
                            markdown = generate_email_markdown_report(
                                app_state.email_results_address or "unknown",
                                list(app_state.email_results or []),
                            )
                        else:
                            markdown = generate_markdown_report(
                                username=username,
                                found=list(progress.found),
                                not_found=list(progress.not_found),
                                errors=list(progress.errors),
                                enrichments=report_enrichments,
                                total_sites=progress.total_sites
                                or app_state.sites_total,
                                checked_sites=progress.checked_sites,
                            )
                        if not markdown:
                            raise RuntimeError("No results to analyse")

                        # Every active model is selectable; a rate-limited
                        # row does not belong in the picker. The fallback
                        # walk can still use the rest of the chat catalog
                        # after the active pool is exhausted.
                        from services.ai_catalog import (
                            fetch_fallback_models,
                            fetch_model_rows,
                        )

                        async def _read_catalog() -> list[str]:
                            rows = await fetch_model_rows("any", ai_base)
                            ids = [row["id"] for row in rows]
                            if ids:
                                app_state.ai_model_rows = rows
                                app_state.ai_models = ids
                            return ids

                        async def _read_fallback_catalog() -> list[str]:
                            return await fetch_fallback_models("any", ai_base)

                        model_ids = list(app_state.ai_models or [])
                        if not model_ids:
                            model_ids = await _read_catalog()
                        if not model_ids:
                            # No active model right now. The export can still
                            # try the router's other chat models; the picker
                            # stays empty rather than listing broken rows.
                            model_ids = await _read_fallback_catalog()
                        if not model_ids:
                            raise ValueError(
                                "The router reported no chat models — refresh "
                                "the model list in Settings → AI Analysis."
                            )
                        selected = (
                            app_state.ai_model
                            if app_state.ai_model in model_ids
                            else model_ids[0]
                        )
                        candidates = [
                            selected,
                            *[m for m in model_ids if m != selected],
                        ]

                        from components.ai_analysis_dialog import (
                            show_ai_analysis_dialog,
                        )

                        show_ai_analysis_dialog(
                            page,
                            markdown=markdown.decode("utf-8"),
                            candidates=candidates,
                            base_url=ai_base,
                            username=username,
                            refresh=_read_fallback_catalog,
                        )
                        return
                    elif is_phone:
                        report_bytes = _phone_export_bytes(format_type, app_state)
                        if report_bytes is None:
                            raise ValueError(
                                "PDF/XMind/graph reports are username-mode — "
                                "phone results export as CSV, JSON, TXT, "
                                "Markdown, or HTML"
                            )
                    elif is_email:
                        report_bytes = _email_export_bytes(format_type, app_state)
                        if report_bytes is None:
                            label = {
                                "pdf": "PDF",
                                "xmind": "XMind",
                            }.get(format_type, format_type.upper())
                            raise ValueError(
                                f"{label} export is not available for this "
                                "email result."
                            )
                    elif format_type == "pdf":
                        from services.report_service import generate_pdf_dossier

                        report_bytes = load_cached_report(
                            "pdf", username, list(progress.found), "pdf"
                        )
                        if report_bytes is None:
                            pdf_bytes = generate_pdf_dossier(
                                username=username,
                                found=list(progress.found),
                                not_found=list(progress.not_found),
                                errors=list(progress.errors),
                                enrichments=report_enrichments,
                                total_sites=progress.total_sites
                                or app_state.sites_total,
                                checked_sites=progress.checked_sites
                                or len(progress.found),
                            )
                            if not pdf_bytes:
                                raise RuntimeError(
                                    "PDF generation returned empty output"
                                )
                            report_bytes = pdf_bytes
                            save_cached_report(
                                "pdf", username, list(progress.found), "pdf", pdf_bytes
                            )

                    elif format_type == "xmind":
                        from services.report_service import generate_xmind_case

                        report_bytes = load_cached_report(
                            "xmind", username, list(progress.found), "xmind"
                        )
                        if report_bytes is None:
                            xmind_path = generate_xmind_case(
                                username=username,
                                found=list(progress.found),
                                enrichments=report_enrichments,
                            )
                            if not xmind_path or not xmind_path.exists():
                                raise RuntimeError(
                                    "XMind generation returned empty output"
                                )
                            report_bytes = xmind_path.read_bytes()
                            save_cached_report(
                                "xmind",
                                username,
                                list(progress.found),
                                "xmind",
                                report_bytes,
                            )

                    elif format_type == "csv":
                        report_bytes = _username_csv_bytes(progress)

                    elif format_type == "json":
                        report_bytes = _username_json_bytes(progress)

                    elif format_type in ("md", "html"):
                        from services.report_service import (
                            generate_html_report,
                            generate_markdown_report,
                        )

                        cached_text = load_cached_report(
                            format_type, username, list(progress.found), format_type
                        )
                        if cached_text is not None:
                            report_bytes = cached_text
                        else:
                            gen = (
                                generate_html_report
                                if format_type == "html"
                                else generate_markdown_report
                            )
                            report_bytes = gen(
                                username=username,
                                found=list(progress.found),
                                not_found=list(progress.not_found),
                                errors=list(progress.errors),
                                enrichments=report_enrichments,
                                total_sites=progress.total_sites
                                or app_state.sites_total,
                                checked_sites=progress.checked_sites
                                or len(progress.found),
                            )
                            if not report_bytes:
                                raise RuntimeError(
                                    f"{format_type.upper()} generation returned empty output"
                                )
                            save_cached_report(
                                format_type,
                                username,
                                list(progress.found),
                                format_type,
                                report_bytes,
                            )
                    else:
                        output = [
                            f"{r.url_user}\n"
                            for r in progress.found
                            if r.url_user
                        ]
                        output.append(f"Total Detected : {len(progress.found)}\n")
                        report_bytes = "".join(output).encode("utf-8")

                    ext = "md" if format_type == "ai" else format_type.lower()
                    # Self-registers on construction; a page.services append
                    # would pin it against Flet's service GC.
                    from core.platform_services import file_picker as shared_picker

                    file_picker = shared_picker()
                    path = await file_picker.save_file(
                        file_name=f"sherlock_{username}.{ext}",
                        allowed_extensions=[ext],
                        dialog_title=f"Save scan report as {format_type.upper()}",
                        src_bytes=report_bytes,
                    )
                    if not path:
                        return

                    is_mobile = (
                        page.platform.is_mobile()
                        if hasattr(page.platform, "is_mobile")
                        else False
                    )
                    if not is_mobile:

                        def _write_file():
                            with open(path, "wb") as f:
                                f.write(report_bytes)

                        await asyncio.to_thread(_write_file)

                    from core.notify import show_snack

                    show_snack(page, "Saved successfully!", bgcolor=AppColors.SUCCESS)
                except Exception as ex:
                    logger.exception("Export failed: %s", ex)
                    from core.notify import show_snack

                    show_snack(
                        page,
                        (
                            f"AI analysis failed: {ex!s}"
                            if format_type == "ai"
                            else f"Failed to save: {ex!s}"
                        ),
                        bgcolor=AppColors.ERROR,
                        duration=10000,
                    )

            asyncio.create_task(_do_export())

        async def _show_graph_analysis_dialog(progress, app_state):
            from flet import context

            page = context.page
            if not page:
                return

            await controller.show_interstitial()

            from services.graph_service import (
                build_identity_graph,
                export_cytoscape_json,
                get_graph_analytics,
            )

            is_email_graph = (
                app_state.search_mode == "email"
                or getattr(progress, "email", None) is not None
            )
            if is_email_graph:
                # EmailResult has no site_name/url_user; passing it as an
                # account list produced a bogus "Unknown" node.
                username = app_state.email_results_address or "email"
                found = []
                enrichments = {}
            else:
                username = app_state.last_results_username or getattr(
                    progress, "username", "target"
                )
                found = list(progress.found)
                enrichments = _report_enrichments(progress, app_state.enrichments)
            email_results = list(app_state.email_results or [])

            def _compute():
                graph = build_identity_graph(
                    username=username,
                    found_accounts=found,
                    enrichments=enrichments,
                    email_results=email_results,
                )
                return (
                    graph,
                    get_graph_analytics(graph),
                    export_cytoscape_json(graph),
                )

            try:
                G, analytics, cy_data = await asyncio.to_thread(_compute)
            except Exception as exc:
                logger.exception("Graph analysis failed")
                from core.notify import show_snack

                show_snack(
                    page,
                    f"Graph analysis failed: {exc}",
                    bgcolor=AppColors.ERROR,
                )
                return

            metric_row = ft.Row(
                controls=[
                    ft.Container(
                        content=ft.Column(
                            [
                                ft.Text(
                                    str(analytics["nodes"]),
                                    size=tokens.FONT_LG,
                                    weight=ft.FontWeight.BOLD,
                                    color=AppColors.PRIMARY,
                                ),
                                ft.Text(
                                    "Entities",
                                    size=tokens.FONT_XS,
                                    color=ft.Colors.ON_SURFACE_VARIANT,
                                ),
                            ],
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                            spacing=0,
                        ),
                        expand=True,
                    ),
                    ft.Container(
                        content=ft.Column(
                            [
                                ft.Text(
                                    str(analytics["edges"]),
                                    size=tokens.FONT_LG,
                                    weight=ft.FontWeight.BOLD,
                                    color=AppColors.PRIMARY,
                                ),
                                ft.Text(
                                    "Connections",
                                    size=tokens.FONT_XS,
                                    color=ft.Colors.ON_SURFACE_VARIANT,
                                ),
                            ],
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                            spacing=0,
                        ),
                        expand=True,
                    ),
                    ft.Container(
                        content=ft.Column(
                            [
                                ft.Text(
                                    str(analytics["components"]),
                                    size=tokens.FONT_LG,
                                    weight=ft.FontWeight.BOLD,
                                    color=AppColors.SUCCESS,
                                ),
                                ft.Text(
                                    "Clusters",
                                    size=tokens.FONT_XS,
                                    color=ft.Colors.ON_SURFACE_VARIANT,
                                ),
                            ],
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                            spacing=0,
                        ),
                        expand=True,
                    ),
                ],
                alignment=ft.MainAxisAlignment.SPACE_EVENLY,
            )

            hub_rows = [
                ft.Row(
                    [
                        ft.Icon(
                            ft.Icons.HUB_ROUNDED, size=14, color=AppColors.PRIMARY
                        ),
                        ft.Text(
                            item["label"],
                            size=tokens.FONT_SM,
                            weight=ft.FontWeight.W_500,
                            expand=True,
                        ),
                        ft.Text(
                            f"Rank: {item['centrality']}",
                            size=tokens.FONT_XS,
                            color=AppColors.PRIMARY,
                        ),
                    ],
                    spacing=tokens.SPACE_SM,
                )
                for item in analytics.get("top_canonical_nodes", [])
            ]

            async def _copy_cytoscape():
                import json

                try:
                    from core.platform_services import clipboard

                    if cy_data:
                        await clipboard().set(json.dumps(cy_data, indent=2))
                        from core.notify import show_snack

                        show_snack(
                            page,
                            "Cytoscape JSON copied to clipboard!",
                            bgcolor=AppColors.SUCCESS,
                        )
                except Exception as exc:
                    logger.warning("Failed to copy cytoscape json: %s", exc)

            async def _copy_cypher():
                try:
                    from services.graph_service import export_cypher

                    text = export_cypher(G)
                    if not text:
                        raise RuntimeError("empty Cypher export")
                    from core.platform_services import clipboard

                    await clipboard().set(text)
                    from core.notify import show_snack

                    show_snack(
                        page, "Cypher copied to clipboard!", bgcolor=AppColors.SUCCESS
                    )
                except Exception as exc:
                    logger.warning("Failed to copy Cypher: %s", exc)
                    from core.notify import show_snack

                    show_snack(page, f"Cypher copy failed: {exc}", bgcolor=AppColors.ERROR)

            async def _open_interactive_viewer():
                try:
                    from pathlib import Path as _Path

                    from services.graph_service import (
                        export_pyvis_html,
                        serve_graph_html,
                    )
                    from services.storage_service import get_cache_dir

                    saved = await asyncio.to_thread(
                        export_pyvis_html,
                        G,
                        _Path(get_cache_dir()) / "identity_graph.html",
                    )
                    if not saved:
                        raise RuntimeError("pyvis export unavailable")
                    url = await asyncio.to_thread(serve_graph_html, saved)
                    if not url:
                        raise RuntimeError("viewer server unavailable")
                    from core.platform_services import url_launcher

                    await url_launcher().launch_url(
                        url, mode=ft.LaunchMode.EXTERNAL_APPLICATION
                    )
                except Exception as exc:
                    logger.warning("Interactive viewer failed: %s", exc)
                    from core.notify import show_snack

                    show_snack(
                        page, f"Interactive viewer failed: {exc}", bgcolor=AppColors.ERROR
                    )

            communities = analytics.get("communities", [])
            dlg = ft.AlertDialog(
                modal=False,
                title=ft.Row(
                    [
                        ft.Icon(
                            ft.Icons.ACCOUNT_TREE_ROUNDED,
                            color=AppColors.PRIMARY,
                            size=tokens.ICON_MD,
                        ),
                        ft.Text(
                            "Identity Network Analysis",
                            size=tokens.FONT_MD,
                            weight=ft.FontWeight.BOLD,
                            font_family="Outfit",
                            color=AppColors.PRIMARY,
                        ),
                    ],
                    spacing=tokens.SPACE_SM,
                ),
                content=ft.Container(
                    content=ft.Column(
                        controls=[
                            ft.Text(
                                f"Graph clustering and canonical hubs for {username}",
                                size=tokens.FONT_XS,
                                color=ft.Colors.ON_SURFACE_VARIANT,
                            ),
                            ft.Container(height=tokens.SPACE_XS),
                            ft.Container(
                                content=metric_row,
                                padding=tokens.SPACE_MD,
                                border_radius=tokens.RADIUS_MD,
                                bgcolor=ft.Colors.with_opacity(0.08, AppColors.PRIMARY),
                            ),
                            ft.Container(height=tokens.SPACE_SM),
                            ft.Text(
                                "Top Canonical Accounts / Hubs",
                                size=tokens.FONT_XS,
                                weight=ft.FontWeight.BOLD,
                                color=AppColors.PRIMARY,
                            ),
                            ft.Container(
                                content=ft.Column(
                                    controls=hub_rows
                                    if hub_rows
                                    else [
                                        ft.Text(
                                            "No hubs identified.", size=tokens.FONT_XS
                                        )
                                    ],
                                    spacing=4,
                                ),
                                padding=ft.Padding(0, 4, 0, 4),
                            ),
                            ft.Container(height=tokens.SPACE_SM),
                            ft.Text(
                                "Evidence Communities",
                                size=tokens.FONT_XS,
                                weight=ft.FontWeight.BOLD,
                                color=AppColors.PRIMARY,
                            ),
                            ft.Column(
                                controls=[
                                    ft.Row(
                                        [
                                            ft.Text(
                                                f"{c['size']} linked",
                                                size=tokens.FONT_XS,
                                                weight=ft.FontWeight.W_600,
                                                color=AppColors.PRIMARY,
                                            ),
                                            ft.Text(
                                                ", ".join(
                                                    str(m) for m in c["members"]
                                                ),
                                                size=tokens.FONT_XS,
                                                color=ft.Colors.ON_SURFACE_VARIANT,
                                                max_lines=1,
                                                overflow=ft.TextOverflow.ELLIPSIS,
                                                expand=True,
                                            ),
                                        ],
                                        spacing=tokens.SPACE_SM,
                                    )
                                    for c in communities
                                ]
                                if communities
                                else [
                                    ft.Text(
                                        "No multi-node clusters yet.",
                                        size=tokens.FONT_XS,
                                        color=ft.Colors.with_opacity(
                                            tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                                        ),
                                    )
                                ],
                                spacing=2,
                            ),
                        ],
                        spacing=0,
                        scroll=ft.ScrollMode.AUTO,
                        expand=True,
                    ),
                    width=380,
                    height=440,
                    padding=ft.Padding(
                        tokens.SPACE_SM, 0, tokens.SPACE_SM, 0
                    ),
                ),
                actions=[
                    ft.TextButton(
                        "Copy Cytoscape JSON",
                        icon=ft.Icons.COPY_ROUNDED,
                        on_click=lambda e: asyncio.create_task(_copy_cytoscape()),
                    ),
                    ft.TextButton(
                        "Cypher",
                        icon=ft.Icons.DATA_OBJECT_ROUNDED,
                        on_click=lambda e: asyncio.create_task(_copy_cypher()),
                        tooltip="Copy Neo4j Cypher to clipboard",
                    ),
                    ft.TextButton(
                        "Viewer",
                        icon=ft.Icons.OPEN_IN_NEW_ROUNDED,
                        on_click=lambda e: asyncio.create_task(
                            _open_interactive_viewer()
                        ),
                        tooltip="Open interactive graph in your browser",
                    ),
                    ft.TextButton("Close", on_click=lambda e: controller.close_dialog()),
                ],
                actions_alignment=ft.MainAxisAlignment.END,
                on_dismiss=lambda e: controller.close_dialog(),
            )
            controller.open_sheet(dlg)

        def _show_export_dialog(e):
            from core.constants import MODE_EMAIL as _MODE_EMAIL
            from core.constants import MODE_PHONE as _MODE_PHONE
            from core.state import state as app_state

            guard = _email_export_guard(app_state)
            if guard:
                try:
                    from flet import context

                    from core.notify import show_snack

                    show_snack(
                        context.page,
                        guard,
                        bgcolor=AppColors.WARNING,
                        duration=6000,
                    )
                except Exception:
                    pass
                return

            email_rows = (
                list(app_state.email_results or [])
                if app_state.search_mode == _MODE_EMAIL
                else []
            )
            phone_rows = (
                list(getattr(app_state.phone_progress, "results", []) or [])
                if app_state.search_mode == _MODE_PHONE
                else []
            )
            if not app_state.search_progress and not email_rows and not phone_rows:
                return
            is_email_results = (
                app_state.search_mode == _MODE_EMAIL
                or getattr(app_state.search_progress, "email", None) is not None
            )
            is_phone_results = (
                app_state.search_mode == _MODE_PHONE
                or getattr(app_state.search_progress, "phone", None) is not None
            )
            sheet = ft.BottomSheet(
                content=ft.Container(
                    content=ft.ListView(
                        controls=[
                            ft.ListTile(
                                title=ft.Text(
                                    "Identity Network Analysis",
                                    weight=ft.FontWeight.W_600,
                                ),
                                subtitle=ft.Text("Graph clustering & hub analytics"),
                                leading=ft.Icon(
                                    ft.Icons.ACCOUNT_TREE_ROUNDED,
                                    color=AppColors.PRIMARY,
                                ),
                                visible=not (is_email_results or is_phone_results),
                                on_click=lambda e: (
                                    controller.close_dialog(),
                                    asyncio.create_task(
                                        _show_graph_analysis_dialog(
                                            app_state.search_progress, app_state
                                        )
                                    ),
                                ),
                            ),
                            ft.ListTile(
                                title=ft.Text(
                                    "Breach Intelligence (Hudson Rock)",
                                    weight=ft.FontWeight.W_600,
                                ),
                                subtitle=ft.Text(
                                    "Check infostealer exposure — sends the target after consent"
                                ),
                                leading=ft.Icon(
                                    ft.Icons.SHIELD_ROUNDED,
                                    color=AppColors.PRIMARY,
                                ),
                                visible=not is_phone_results,
                                on_click=lambda e: (
                                    controller.close_dialog(),
                                    _hudson_flow(app_state, controller),
                                ),
                            ),
                            *(
                                []
                                if is_phone_results
                                else [
                                    ft.ListTile(
                                        title=ft.Text(
                                            "PDF Intelligence Dossier (.pdf)",
                                            weight=ft.FontWeight.W_600,
                                        ),
                                        subtitle=ft.Text(
                                            "Gold-branded printable report"
                                        ),
                                        leading=ft.Icon(
                                            ft.Icons.PICTURE_AS_PDF_ROUNDED,
                                            color=AppColors.PRIMARY,
                                        ),
                                        on_click=lambda e: (
                                            controller.close_dialog(),
                                            _on_export_click("pdf"),
                                        ),
                                    ),
                                    ft.ListTile(
                                        title=ft.Text(
                                            "XMind Mind Map (.xmind)",
                                            weight=ft.FontWeight.W_600,
                                        ),
                                        subtitle=ft.Text(
                                            "Visual intelligence case file"
                                        ),
                                        leading=ft.Icon(
                                            ft.Icons.HUB_ROUNDED,
                                            color=AppColors.PRIMARY,
                                        ),
                                        on_click=lambda e: (
                                            controller.close_dialog(),
                                            _on_export_click("xmind"),
                                        ),
                                    ),
                                ]
                            ),
                            ft.ListTile(
                                title=ft.Text(
                                    "CSV Spreadsheet (.csv)", weight=ft.FontWeight.W_600
                                ),
                                subtitle=ft.Text("Spreadsheet compatible data"),
                                leading=ft.Icon(
                                    ft.Icons.TABLE_CHART_ROUNDED,
                                    color=AppColors.PRIMARY,
                                ),
                                on_click=lambda e: (
                                    controller.close_dialog(),
                                    _on_export_click("csv"),
                                ),
                            ),
                            ft.ListTile(
                                title=ft.Text(
                                    "JSON Data (.json)", weight=ft.FontWeight.W_600
                                ),
                                subtitle=ft.Text("Structured JSON export"),
                                leading=ft.Icon(
                                    ft.Icons.DATA_OBJECT_ROUNDED,
                                    color=AppColors.PRIMARY,
                                ),
                                on_click=lambda e: (
                                    controller.close_dialog(),
                                    _on_export_click("json"),
                                ),
                            ),
                            ft.ListTile(
                                title=ft.Text(
                                    "Markdown Report (.md)",
                                    weight=ft.FontWeight.W_600,
                                ),
                                subtitle=ft.Text("Shareable plain-text dossier"),
                                leading=ft.Icon(
                                    ft.Icons.DESCRIPTION_ROUNDED,
                                    color=AppColors.PRIMARY,
                                ),
                                on_click=lambda e: (
                                    controller.close_dialog(),
                                    _on_export_click("md"),
                                ),
                            ),
                            ft.ListTile(
                                title=ft.Text(
                                    "AI Analysis (.md)",
                                    weight=ft.FontWeight.W_600,
                                ),
                                subtitle=ft.Text(
                                    "Narrative summary from your local LM Router"
                                ),
                                leading=ft.Icon(
                                    ft.Icons.SMART_TOY_ROUNDED,
                                    color=AppColors.PRIMARY,
                                ),
                                on_click=lambda e: (
                                    controller.close_dialog(),
                                    _on_export_click("ai"),
                                ),
                            ),
                            ft.ListTile(
                                title=ft.Text(
                                    "HTML Dossier (.html)",
                                    weight=ft.FontWeight.W_600,
                                ),
                                subtitle=ft.Text("Offline single-file report"),
                                leading=ft.Icon(
                                    ft.Icons.HTML_ROUNDED,
                                    color=AppColors.PRIMARY,
                                ),
                                on_click=lambda e: (
                                    controller.close_dialog(),
                                    _on_export_click("html"),
                                ),
                            ),
                            ft.ListTile(
                                title=ft.Text(
                                    "Plain Text List (.txt)", weight=ft.FontWeight.W_600
                                ),
                                subtitle=ft.Text("Discovered URLs only"),
                                leading=ft.Icon(
                                    ft.Icons.ARTICLE_ROUNDED, color=AppColors.PRIMARY
                                ),
                                on_click=lambda e: (
                                    controller.close_dialog(),
                                    _on_export_click("txt"),
                                ),
                            ),
                        ],
                        spacing=0,
                        padding=ft.Padding(0, 0, 0, tokens.SPACE_MD),
                    ),
                    padding=ft.Padding(0, tokens.SPACE_XS, 0, tokens.SPACE_MD),
                    height=470,
                ),
                scrollable=True,
                show_drag_handle=True,
                on_dismiss=lambda e: controller.close_dialog(),
            )
            controller.open_sheet(sheet)

        def _restart(e):
            from core.constants import MODE_EMAIL as _MODE_EMAIL
            from core.constants import MODE_PHONE as _MODE_PHONE
            from core.state import state as app_state

            # Owner fix: the retry button must respect the MODE of the
            # results being viewed — email results re-run the email engine
            # (previously it only ever started a username scan, so the
            # email retry silently did nothing or restarted an old query).
            prog = app_state.search_progress
            is_phone = app_state.search_mode == _MODE_PHONE or getattr(
                prog, "phone", None
            ) is not None
            is_email = app_state.search_mode == _MODE_EMAIL or getattr(
                prog, "email", None
                ) is not None
            if is_phone:
                target = app_state.phone_current or getattr(prog, "phone", "")
                if target:
                    asyncio.create_task(
                        controller.start_phone_search(
                            target, region=app_state.phone_region or None
                        )
                    )
                    controller.show_results()
            elif is_email:
                target = app_state.email_results_address or getattr(
                    prog, "email", None
                )
                if target:
                    asyncio.create_task(controller.start_email_search(target))
                    controller.show_results()
            elif app_state.last_results_username:
                asyncio.create_task(
                    controller.start_search(app_state.last_results_username)
                )
                controller.show_results()

        from core.constants import MODE_EMAIL, MODE_PHONE
        from core.state import state as app_state

        is_email_results = (
            app_state.search_mode == MODE_EMAIL
            or getattr(app_state.search_progress, "email", None) is not None
        )
        is_phone_results = (
            app_state.search_mode == MODE_PHONE
            or getattr(app_state.search_progress, "phone", None) is not None
        )
        _actions: list[ft.Control] = []
        if is_email_results:
            from services.pivots_service import build_review

            _review = build_review(
                list(app_state.email_results or []),
                target=app_state.email_results_address or "",
                links=getattr(app_state, "email_cross_links", "all"),
                emails=getattr(app_state, "email_cross_emails", "verified"),
            )
            if not _review.empty:
                _actions.append(
                    ft.IconButton(
                        icon=ft.Icons.ALT_ROUTE_ROUNDED,
                        tooltip=f"Pivot review ({_review.count})",
                        on_click=lambda _e: controller.open_sheet(
                            _pivot_sheet(app_state, controller)
                        ),
                    )
                )
        if not is_email_results and not is_phone_results:
            _actions.extend(
                [
                    ft.IconButton(
                        icon=ft.Icons.CONTENT_COPY_ROUNDED,
                        tooltip="Copy URLs",
                        on_click=_copy_urls,
                    ),
                    ft.IconButton(
                        icon=ft.Icons.SHARE_ROUNDED,
                        tooltip="Share URLs",
                        on_click=_share_urls,
                    ),
                ]
            )
        if not is_phone_results:
            _actions.append(
                ft.IconButton(
                    icon=ft.Icons.SHIELD_ROUNDED,
                    tooltip="Breach intelligence (Hudson Rock)",
                    on_click=lambda e: _hudson_flow(app_state, controller),
                )
            )
        # Export is available in every mode; the sheet hides formats that do
        # not apply to the results being viewed.
        _actions.append(
            ft.IconButton(
                icon=ft.Icons.DOWNLOAD_ROUNDED,
                tooltip="Export",
                on_click=_show_export_dialog,
            )
        )
        _actions.append(
            ft.IconButton(
                icon=ft.Icons.REFRESH_ROUNDED,
                tooltip="Search again",
                on_click=_restart,
            )
        )
        return ft.AppBar(
            leading=ft.IconButton(
                icon=ft.Icons.ARROW_BACK_ROUNDED,
                on_click=lambda e: controller.go_home(),
            ),
            title=ft.Column(
                [
                    ft.Text(
                        "Search Results",
                        size=tokens.FONT_LG,
                        weight=ft.FontWeight.W_600,
                    ),
                    ft.Text(
                        "Identity footprint & exports",
                        size=tokens.FONT_XS,
                        color=ft.Colors.with_opacity(
                            tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                        ),
                    ),
                ],
                spacing=0,
                tight=True,
            ),
            center_title=False,
            bgcolor=ft.Colors.TRANSPARENT,
            actions=_actions,
        )

    if active_view == "sites":
        return ft.AppBar(
            leading=ft.IconButton(
                icon=ft.Icons.ARROW_BACK_ROUNDED,
                on_click=lambda e: controller.back(),
            ),
            title=ft.Column(
                [
                    ft.Text(
                        "Social Networks",
                        size=tokens.FONT_LG,
                        weight=ft.FontWeight.W_600,
                    ),
                    ft.Text(
                        "Choose networks to scan",
                        size=tokens.FONT_XS,
                        color=ft.Colors.with_opacity(
                            tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                        ),
                    ),
                ],
                spacing=0,
                tight=True,
            ),
            center_title=False,
            bgcolor=ft.Colors.TRANSPARENT,
        )

    # Dashboard — no AppBar (Header component in HomeScreen provides branding)
    return None


def _startup_splash(page: ft.Page | None = None) -> Control:
    """Startup gate: brand SVG icon with the loading spinner beneath it.

    Mirrors the sibling Kiri apps: the client animates the spinner while
    Python finishes the site-database load, so the UI never freezes mid-paint.
    """
    from components.brand_icon import app_icon_image
    from core import tokens

    return ft.Container(
        expand=True,
        bgcolor=AppColors.get_bg(page),
        alignment=ft.Alignment.CENTER,
        content=ft.Column(
            controls=[
                app_icon_image(page, size=tokens.HERO_ICON_SIZE),
                ft.Container(height=tokens.SPACE_XL),
                ft.ProgressRing(
                    width=40,
                    height=40,
                    stroke_width=3,
                    color=AppColors.PRIMARY,
                ),
            ],
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            spacing=0,
        ),
    )


@ft.component
def AppShell() -> Control:
    """Top-level shell. Branches: onboarding, results, sites, or dashboard tabs."""
    active_tab, set_active_tab = ft.use_state(0)
    state = ft.use_context(AppStateCtx)
    # A notification tap or a warm reopen lands on the live Results surface;
    # an explicit pending intent wins over the generic "a job is running" rule.
    initial_view = state.pending_view or (
        "results" if state.is_searching else "dashboard"
    )
    active_view, set_active_view = ft.use_state(initial_view)
    # Single portal-managed overlay dialog (flet 1.0 use_dialog): identity
    # survives every scan-progress re-render — no scheduler drops, no
    # focus loss while results tick (P1-2).
    active_dialog, set_active_dialog = ft.use_state(None)
    try:
        # use_dialog touches ft.context.page, which raises outside a live
        # flet app (unit-test harness). The hook is still invoked every
        # render so hook ordering stays stable; in-app there is no throw.
        ft.use_dialog(active_dialog)
    except RuntimeError:
        pass

    controller = ft.use_context(ControllerMethodsCtx)

    def _navigate(view: str):
        """Leave the current screen with no stale sheet/dialog behind.

        A portal dialog is page-level state: if navigation rerenders while
        a client-dismissed dialog is still stored, `use_dialog` re-appends
        it (the reported "export sheet keeps coming back" bug). Clearing
        first makes navigation the single source of truth.
        """
        set_active_dialog(None)
        set_active_view(view)

    # Inject view-local closures into the controller methods instance
    controller.show_results = lambda: _navigate("results")
    controller.show_sites = lambda: _navigate("sites")
    controller.go_home = lambda: _navigate("dashboard")
    controller.back = lambda: _navigate("dashboard")
    controller.open_sheet = lambda d: set_active_dialog(d)
    controller.close_dialog = lambda: set_active_dialog(None)

    def _show_email_pivots():
        sheet = _pivot_sheet(state, controller)
        if sheet is not None:
            set_active_dialog(sheet)

    controller.show_email_pivots = _show_email_pivots

    def _show_recursive_pivots():
        sheet = _recursive_pivot_sheet(state, controller)
        if sheet is not None:
            set_active_dialog(sheet)

    controller.show_recursive_pivots = _show_recursive_pivots

    def _system_back() -> bool:
        # Flet 1.2.3 delivers Android Back through the root View's
        # on_confirm_pop. Consume it for in-app navigation; return False only
        # at the dashboard root so the OS can finish the activity.
        # Flet 1.2's native dialog-back fix still leaves this handler in
        # charge of dialog-first precedence inside the in-app shell.
        action = _back_action(
            active_view,
            active_tab,
            onboarding=_should_show_onboarding(state),
            dialog_open=active_dialog is not None,
        )
        if action == "dialog":
            set_active_dialog(None)
            return True
        if action == "exit":
            return False
        set_active_dialog(None)
        if action == "back":
            controller.back()
        else:
            set_active_tab(0)
        return True

    controller.handle_system_back = _system_back
    controller.show_history = lambda: (
        _navigate("dashboard"),
        set_active_tab(1),
    )

    from flet import context

    def _sync_chrome():
        """Sync the root view's appbar + navigation_bar to the current branch."""
        page = context.page
        if not page or not page.views:
            return

        # Startup splash: no appbar or navigation bar while the database loads.
        if not state.app_ready:
            page.views[0].appbar = None
            page.views[0].navigation_bar = None
            try:
                page.update()
            except Exception:
                pass
            return

        # Sync appbar
        try:
            page.views[0].appbar = _build_appbar(active_view, active_tab, controller)
        except Exception:
            pass

        # Onboarding: no nav bar
        if _should_show_onboarding(state):
            page.views[0].navigation_bar = None
            try:
                page.update()
            except Exception:
                pass
            return

        # Results / Sites: no navigation bar (full-screen)
        if active_view in ("results", "sites"):
            page.views[0].navigation_bar = None
            try:
                page.update()
            except Exception:
                pass
            return

        # Dashboard: show the navigation bar
        current_nav = page.views[0].navigation_bar
        if isinstance(current_nav, ft.NavigationBar):
            current_nav.selected_index = active_tab
        else:
            destinations = [
                ft.NavigationBarDestination(icon=icon, label=label)
                for icon, label in zip(_TAB_ICONS, _TAB_NAMES, strict=True)
            ]

            def _on_tab_change(e):
                idx = e.control.selected_index
                logger.info("Navigated to tab '%s' (index %d)", _TAB_NAMES[idx], idx)
                set_active_dialog(None)
                set_active_tab(idx)

            page.views[0].navigation_bar = ft.NavigationBar(
                destinations=destinations,
                selected_index=active_tab,
                on_change=_on_tab_change,
            )
        try:
            page.update()
        except Exception:
            pass

    # NOTE: progress_version deliberately NOT in deps — the reactive patch
    # already pushes scan progress to the UI; adding it here forced a second
    # full page.update() serialization per progress tick and saturated the
    # main loop (the scan freeze). Chrome only needs to sync on branch,
    # auth, or theme changes.
    ft.use_effect(
        _sync_chrome,
        [
            active_tab,
            active_view,
            state.has_accepted_terms,
            state.theme_mode,
            state.app_ready,
        ],
    )

    def _consume_intent():
        """Apply a notification/deep-link destination, then clear it."""
        if not state.pending_view:
            return
        view = state.pending_view
        target = state.pending_target
        mode = state.search_mode
        state.results_tab = state.pending_results_tab
        state.pending_view = None
        state.pending_target = ""
        _navigate(view)
        if view == "results" and target:
            live = (
                state.email_searching
                if mode == "email"
                else (
                    state.phone_searching
                    if mode == "phone"
                    else state.username_searching
                )
            )
            if not live and not state.is_searching and hasattr(
                controller, "open_cached_result"
            ):
                controller.open_cached_result(target, mode)

    ft.use_effect(_consume_intent, [state.ui_intent_version])

    def _open_pending_ai_result():
        if not state.pending_ai_result or state.ai_dialog_open:
            return
        if not state.ai_job_result and not state.ai_job_error:
            return
        try:
            page = ft.context.page
        except Exception:
            return
        from components.ai_analysis_dialog import show_ai_result_dialog

        show_ai_result_dialog(page, state.ai_job_username)

    ft.use_effect(
        _open_pending_ai_result,
        [state.ai_job_version, state.pending_ai_result],
    )

    # --- Branching ---
    from screens.history_screen import HistoryScreen
    from screens.home_screen import HomeScreen
    from screens.onboarding_screen import OnboardingScreen
    from screens.results_screen import ResultsScreen
    from screens.settings_screen import SettingsScreen
    from screens.sites_screen import SitesScreen

    if not state.app_ready:
        return ft.SafeArea(content=_startup_splash(), expand=True)

    if _should_show_onboarding(state):
        screen = OnboardingScreen()
    elif active_view == "results":
        screen = ResultsScreen()
    elif active_view == "sites":
        screen = SitesScreen()
    else:
        active_banner = ActiveScans() if state.is_searching else None

        if active_tab == 0:
            tab_body = HomeScreen(banner=active_banner)
        elif active_tab == 1:
            tab_body = HistoryScreen(banner=active_banner)
        else:
            tab_body = SettingsScreen(banner=active_banner)

        screen = _dashboard_scaffold(body=tab_body)

    return ft.SafeArea(content=screen, expand=True)
