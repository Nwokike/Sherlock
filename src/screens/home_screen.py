"""HomeScreen — compact search-first dashboard (DDGS style).

Search bar above the fold, category chips, search tools, recent searches,
feature cards, how it works, and trust banner.
"""

from __future__ import annotations

import asyncio
import logging
from functools import lru_cache

import flet as ft
from flet import Control

from components.app_header import AppHeader
from components.beta_badge import beta_badge
from components.native_ad import build_native_ad
from components.pill_dropdown import pill_dropdown
from components.targets_card import TargetsCard
from core import tokens
from core.constants import (
    APP_NAME,
    EMAIL_CONCURRENCY_RANGE,
    EMAIL_FINGERPRINTS,
    ERR_INVALID_EMAIL,
    ERR_INVALID_PHONE,
    MODE_EMAIL,
    MODE_PHONE,
    MODE_USERNAME,
    MSG_OFFLINE,
    MSG_SEARCH_OFFLINE,
    PHONE_CONCURRENCY_RANGE,
    PHONE_TIMEOUT_RANGE,
    STORAGE_EMAIL_ALLOW_LOUD,
    STORAGE_EMAIL_CONCURRENCY,
    STORAGE_EMAIL_FINGERPRINT,
    STORAGE_EMAIL_MODULES,
    STORAGE_EMAIL_TIMEOUT,
    STORAGE_EXCLUSIONS,
    STORAGE_HISTORY,
    STORAGE_NSFW,
    STORAGE_PHONE_CONCURRENCY,
    STORAGE_PHONE_REGION,
    STORAGE_PHONE_TIMEOUT,
    STORAGE_RECURSIVE_SEARCH,
    STORAGE_SCAN_DEPTH,
    STORAGE_SEARCH_MODE,
    STORAGE_TIMEOUT,
)
from core.notify import show_snack
from core.platform_services import clipboard, haptic
from core.theme import (
    AppColors,
    AppStyles,
    adaptive_glass_bg,
    adaptive_glass_border,
    is_dark_mode,
)
from state.app_state import AppStateCtx
from state.controller_ctx import ControllerMethodsCtx

logger = logging.getLogger("HomeScreen")


def _blur_search_control(control) -> bool:
    """Dismiss the keyboard via Flet 1.2's async SearchBar.blur().

    Must be called with a running loop; returns whether a blur task was
    scheduled so callers can stay silent when the event loop is absent.
    The fire-and-forget task logs failures (for example if the control is
    unmounted while the call is in flight) instead of leaking an unhandled
    task exception.
    """
    blur = getattr(control, "blur", None)
    if not callable(blur):
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False

    async def _blur_quietly():
        try:
            await blur()
        except Exception as exc:
            logger.debug("SearchBar.blur failed: %s", exc)

    loop.create_task(_blur_quietly())
    return True


@lru_cache(maxsize=1)
def _phone_region_options() -> tuple[list[str], dict[str, str]]:
    """Region picker values/labels from the installed numbering-plan data."""
    try:
        import phonenumbers
        import pycountry

        codes = sorted(phonenumbers.SUPPORTED_REGIONS)
    except Exception:
        return [""], {"": "Auto (country code required)"}
    labels = {"": "Auto (country code required)"}
    for code in codes:
        try:
            country = pycountry.countries.get(alpha_2=code)
            name = country.name if country is not None else code
        except Exception:
            name = code
        labels[code] = f"{code} · {name}"
    return ["", *codes], labels


# ── Feature cards data ─────────────────────────────────────────────────


def _features_username(total: int) -> list[dict]:
    return [
        {
            "icon": ft.Icons.PERSON_SEARCH_ROUNDED,
            "title": (
                f"Hunt Across {total:,} Networks"
                if total
                else "Hunt Across Social Networks"
            ),
            "desc": "Scan GitHub, X, Instagram, TikTok, Reddit, Spotify, and more — simultaneously.",
            "color": AppColors.PRIMARY,
        },
        {
            "icon": ft.Icons.SPEED_ROUNDED,
            "title": "Ultra-Fast Offline Scans",
            "desc": "Scan from the local offline database — no site-list download first. A connection is still needed to reach each site.",
            "color": AppColors.PRIMARY_DARK,
        },
        {
            "icon": ft.Icons.DOWNLOAD_ROUNDED,
            "title": "Premium Data Exports",
            "desc": "Export reports as PDF dossiers, XMind mind maps, CSV/JSON, or Text lists.",
            "color": AppColors.PRIMARY_LIGHT,
        },
    ]


def _features_email(total: int) -> list[dict]:
    return [
        {
            "icon": ft.Icons.ALTERNATE_EMAIL_ROUNDED,
            "title": (
                f"Check {total:,} Platforms" if total else "Check Every Platform"
            ),
            "desc": "Discover where an email is registered — social media, shopping, forums, CRM, and more.",
            "color": AppColors.PRIMARY,
        },
        {
            "icon": ft.Icons.SECURITY_ROUNDED,
            "title": "Recovery Data & Leaked Hints",
            "desc": "Uncover masked recovery emails, phone numbers, full names, and account creation dates.",
            "color": AppColors.PRIMARY_DARK,
        },
        {
            "icon": ft.Icons.CATEGORY_ROUNDED,
            "title": "All Network Categories",
            "desc": "Social media, mail providers, programming, music, shopping, forums, jobs, and more.",
            "color": AppColors.PRIMARY_LIGHT,
        },
    ]


def _features_phone(count: int) -> list[dict]:
    checks = f"{count} platform checks" if count else "platform checks"
    return [
        {
            "icon": ft.Icons.PHONE_IPHONE_ROUNDED,
            "title": "Phone Intelligence",
            "badge": True,
            "desc": "Validate the number and read its region, carrier, timezone, and line type offline.",
            "color": AppColors.PRIMARY,
        },
        {
            "icon": ft.Icons.RADAR_ROUNDED,
            "title": f"{checks.capitalize()}",
            "desc": "phonsint checks social, auth, shopping, and CRM platforms for registrations.",
            "color": AppColors.PRIMARY_DARK,
        },
        {
            "icon": ft.Icons.SHIELD_ROUNDED,
            "title": "Silent by Default",
            "desc": "Checks use pre-dispatch recovery endpoints — no SMS or push is sent to the number.",
            "color": AppColors.PRIMARY_LIGHT,
        },
    ]


def _steps_phone(count: int) -> list[tuple[str, str, str]]:
    return [
        ("1", "Enter", "Type a phone number with country code, or choose a region"),
        ("2", "Scan", f"Run {count or 'all'} phonsint checks in parallel"),
        ("3", "Review", "See registered platforms, metadata, and export the dossier"),
    ]


def _steps_username(total: int) -> list[tuple[str, str, str]]:
    scan = (
        f"Sherlock checks {total:,} platforms simultaneously"
        if total
        else "Sherlock checks every platform simultaneously"
    )
    return [
        ("1", "Enter", "Type a username to hunt across social networks"),
        ("2", "Scan", scan),
        ("3", "Done", "View results, export reports, or open profiles in browser"),
    ]


def _steps_email(total: int) -> list[tuple[str, str, str]]:
    scan = (
        f"Checks {total:,} platforms for registrations"
        if total
        else "Checks every platform for registrations"
    )
    return [
        ("1", "Enter", "Type an email address to investigate"),
        ("2", "Scan", scan),
        ("3", "Done", "View where the email is used, recovery hints, and more"),
    ]


# ── Compact components ─────────────────────────────────────────────────


def _category_chip(
    icon: str,
    label: str,
    color: str,
    is_active: bool,
    on_click=None,
    tooltip: str | None = None,
) -> ft.Control:
    """Material 3 Chip — replaces hand-rolled Container pill."""
    if on_click is not None:
        return ft.Chip(
            label=ft.Text(
                label,
                size=12,
                weight=ft.FontWeight.W_600 if is_active else ft.FontWeight.W_400,
                font_family="Outfit",
            ),
            leading=ft.Icon(
                icon,
                size=15,
                color=color if is_active else ft.Colors.ON_SURFACE_VARIANT,
            ),
            selected=is_active,
            selected_color=ft.Colors.with_opacity(0.14, color),
            bgcolor=ft.Colors.with_opacity(0.08, color)
            if is_active
            else ft.Colors.TRANSPARENT,
            show_checkmark=False,
            on_select=on_click,
            tooltip=tooltip,
        )
    # Informational — stay enabled with explicit styling (never disabled grey on grey)
    return ft.Chip(
        label=ft.Text(
            label,
            size=12,
            color=ft.Colors.ON_SURFACE,
            font_family="Outfit",
        ),
        leading=ft.Icon(icon, size=15, color=ft.Colors.ON_SURFACE_VARIANT),
        bgcolor=ft.Colors.TRANSPARENT,
        border_side=ft.BorderSide(
            1, ft.Colors.with_opacity(0.15, ft.Colors.ON_SURFACE)
        ),
        show_checkmark=False,
        on_select=lambda e: None,
        tooltip=tooltip,
    )


@ft.memo
def _history_row(
    query: str,
    found: int,
    total: int,
    timestamp: str,
    mode: str = MODE_USERNAME,
    on_click=None,
) -> ft.Container:
    """Compact recent search row with mode icon."""
    is_email = mode == MODE_EMAIL or "@" in query
    is_phone = mode == MODE_PHONE
    icon = (
        ft.Icons.PHONE_IPHONE_ROUNDED
        if is_phone
        else (
            ft.Icons.ALTERNATE_EMAIL_ROUNDED
            if is_email
            else ft.Icons.PERSON_SEARCH_ROUNDED
        )
    )
    return ft.Container(
        content=ft.Row(
            [
                ft.Icon(icon, size=16, color=AppColors.PRIMARY),
                ft.Text(
                    query,
                    size=12,
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                    expand=True,
                    font_family="Outfit",
                    weight=ft.FontWeight.W_500,
                ),
                ft.Text(
                    f"{found}/{total}",
                    size=10,
                    color=ft.Colors.ON_SURFACE_VARIANT,
                    font_family="Outfit",
                ),
                ft.Text(
                    timestamp,
                    size=10,
                    color=ft.Colors.ON_SURFACE_VARIANT,
                    font_family="Outfit",
                ),
                ft.Icon(
                    ft.Icons.ARROW_FORWARD_ROUNDED,
                    size=14,
                    color=ft.Colors.ON_SURFACE_VARIANT,
                ),
            ],
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding(12, 8, 12, 8),
        border_radius=tokens.RADIUS_MD,
        bgcolor=adaptive_glass_bg(),
        border=ft.Border.all(1, adaptive_glass_border()),
        ink=True,
        on_click=on_click,
    )


@ft.memo
def _feature_card(
    icon: str,
    title: str,
    desc: str,
    color: str,
    badge: bool = False,
) -> ft.Container:
    """Feature highlight card row."""
    title_row = ft.Row(
        [
            ft.Text(
                title,
                size=tokens.FONT_SM,
                weight=ft.FontWeight.W_600,
                font_family="Outfit",
                max_lines=1,
                overflow="ellipsis",
                expand=True,
            ),
            *([beta_badge()] if badge else []),
        ],
        spacing=6,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )
    return ft.Container(
        content=ft.Row(
            controls=[
                ft.Container(
                    content=ft.Icon(icon, size=20, color=color),
                    width=38,
                    height=38,
                    border_radius=10,
                    bgcolor=ft.Colors.with_opacity(0.1, color),
                    alignment=ft.Alignment.CENTER,
                ),
                ft.Column(
                    controls=[
                        title_row,
                        ft.Text(
                            desc,
                            size=tokens.FONT_XS,
                            color=ft.Colors.ON_SURFACE_VARIANT,
                            max_lines=2,
                            overflow="ellipsis",
                            font_family="Outfit",
                        ),
                    ],
                    spacing=2,
                    expand=True,
                ),
            ],
            spacing=tokens.SPACE_MD,
            vertical_alignment="center",
        ),
        padding=12,
        border_radius=12,
        bgcolor=adaptive_glass_bg(),
        border=ft.Border.all(1, adaptive_glass_border()),
        ink=True,
    )


@ft.memo
def _step_row(number: str, title: str, desc: str) -> ft.Row:
    """Numbered step row."""
    return ft.Row(
        controls=[
            ft.Container(
                content=ft.Text(
                    number,
                    size=tokens.FONT_SM,
                    weight=ft.FontWeight.W_700,
                    color=ft.Colors.WHITE,
                    text_align=ft.TextAlign.CENTER,
                    font_family="Outfit",
                ),
                width=26,
                height=26,
                border_radius=13,
                bgcolor=AppColors.PRIMARY,
                alignment=ft.Alignment.CENTER,
            ),
            ft.Column(
                controls=[
                    ft.Text(
                        title,
                        size=tokens.FONT_SM,
                        weight=ft.FontWeight.W_600,
                        font_family="Outfit",
                    ),
                    ft.Text(
                        desc,
                        size=tokens.FONT_XS,
                        color=ft.Colors.ON_SURFACE_VARIANT,
                        font_family="Outfit",
                    ),
                ],
                spacing=tokens.SPACE_XXS,
                expand=True,
            ),
        ],
        spacing=tokens.SPACE_MD,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )


# ── Main screen ───────────────────────────────────────────────────────


@ft.component
def HomeScreen(banner: Control | None = None) -> Control:
    """Compact search-first home dashboard (DDGS style)."""
    state = ft.use_context(AppStateCtx)
    controller = ft.use_context(ControllerMethodsCtx)

    search_query, set_search_query = ft.use_state("")
    theme_version, set_theme_version = ft.use_state(0)

    # Mode is driven by observable state so it persists across screens
    is_email_mode = state.search_mode == MODE_EMAIL
    is_phone_mode = state.search_mode == MODE_PHONE
    phone_checks = 0
    if is_phone_mode:
        try:
            from services.job_registry import registry as phone_registry

            phone_checks = phone_registry.phone_service().module_count()
        except Exception:
            phone_checks = 0

    from flet import context as flet_context

    def _get_page():
        try:
            return flet_context.page
        except Exception:
            return None

    def _is_dark():
        return is_dark_mode(_get_page())

    # ── Mode switcher ──

    def _switch_mode(new_mode: str):
        state.search_mode = new_mode
        # The Results screen and home banner follow the viewed mode's own
        # live slot; switching modes must not leave the other mode's
        # progress object in the shared display slot.
        state.search_progress = (
            state.email_progress
            if new_mode == MODE_EMAIL
            else (
                state.phone_progress
                if new_mode == MODE_PHONE
                else state.username_progress
            )
        )
        state.results_tab = 0
        state.results_filter = ""
        state.filter_reset_version += 1

        async def _save():
            try:
                from services.storage_service import get_storage

                storage = get_storage(_get_page())
                await storage.set(STORAGE_SEARCH_MODE, new_mode)
            except Exception:
                pass

        asyncio.create_task(_save())

    # ── Quick Setting Toggles ──

    def _cycle_scan_depth(e):
        from core.constants import SCAN_DEPTHS

        depths = [key for key, _limit in SCAN_DEPTHS]
        curr = state.scan_depth or "all"
        next_val = (
            depths[(depths.index(curr) + 1) % len(depths)] if curr in depths else "all"
        )
        state.scan_depth = next_val
        state.progress_version += 1

        async def _save():
            try:
                from services.storage_service import get_storage

                storage = get_storage(_get_page())
                await storage.set(STORAGE_SCAN_DEPTH, next_val)
                if controller.refresh_sites:
                    await controller.refresh_sites()
            except Exception:
                pass

        asyncio.create_task(_save())

    def _cycle_timeout(e):
        timeouts = [5, 10, 15, 30, 60]
        curr = state.timeout
        next_val = (
            timeouts[(timeouts.index(curr) + 1) % len(timeouts)]
            if curr in timeouts
            else 10
        )
        state.timeout = next_val
        state.progress_version += 1

        async def _save():
            try:
                from services.storage_service import get_storage

                storage = get_storage(_get_page())
                await storage.set(STORAGE_TIMEOUT, str(next_val))
            except Exception:
                pass

        asyncio.create_task(_save())

    def _toggle_recursive_search(e):
        new_val = not getattr(state, "recursive_search", False)
        if new_val and not (state.extract_info or state.deep_enrich):
            from core.notify import show_snack

            show_snack(
                _get_page(),
                "Recursive search needs Parse or Deep Enrichment — enable one first.",
                bgcolor=AppColors.WARNING,
            )
            return
        state.recursive_search = new_val
        state.progress_version += 1

        async def _save():
            try:
                from services.storage_service import get_storage

                storage = get_storage(_get_page())
                await storage.set(
                    STORAGE_RECURSIVE_SEARCH, "true" if new_val else "false"
                )
            except Exception:
                pass

        asyncio.create_task(_save())

    def _toggle_nsfw(e):
        new_val = not state.nsfw_enabled
        state.nsfw_enabled = new_val
        state.progress_version += 1

        async def _save():
            try:
                from services.storage_service import get_storage

                storage = get_storage(_get_page())
                await storage.set(STORAGE_NSFW, "true" if new_val else "false")
                if controller.refresh_sites:
                    await controller.refresh_sites()
            except Exception:
                pass

        asyncio.create_task(_save())

    def _toggle_exclusions(e):
        new_val = not state.ignore_exclusions
        state.ignore_exclusions = new_val
        state.progress_version += 1

        async def _save():
            try:
                from services.storage_service import get_storage

                storage = get_storage(_get_page())
                await storage.set(STORAGE_EXCLUSIONS, "true" if new_val else "false")
                if controller.refresh_sites:
                    await controller.refresh_sites()
            except Exception:
                pass

        asyncio.create_task(_save())

    def _cycle_email_timeout(e):
        timeouts = [5, 10, 15, 30]
        curr = state.email_timeout
        next_val = (
            timeouts[(timeouts.index(curr) + 1) % len(timeouts)]
            if curr in timeouts
            else 30
        )
        state.email_timeout = next_val
        state.progress_version += 1

        async def _save():
            try:
                from services.storage_service import get_storage

                storage = get_storage(_get_page())
                await storage.set(STORAGE_EMAIL_TIMEOUT, str(next_val))
            except Exception:
                pass

        asyncio.create_task(_save())

    def _cycle_email_concurrency(e):
        low, high = EMAIL_CONCURRENCY_RANGE
        values = [v for v in (4, 8, 12, 16, 20, 25, 30) if low <= v <= high]
        current = int(getattr(state, "email_concurrency", 12))
        next_value = (
            values[(values.index(current) + 1) % len(values)]
            if current in values
            else values[0]
        )
        state.email_concurrency = next_value
        state.progress_version += 1

        async def _save():
            try:
                from services.storage_service import get_storage

                await get_storage(_get_page()).set(
                    STORAGE_EMAIL_CONCURRENCY, str(next_value)
                )
            except Exception:
                pass

        asyncio.create_task(_save())

    def _set_email_loud(new_val: bool):
        state.email_allow_loud = new_val
        state.progress_version += 1
        pruned_modules = None
        if not new_val:
            # Turning loud off must not leave loud-only validators in the
            # module scope: the next scan would find zero usable modules.
            # Prune synchronously so a scan started immediately is safe.
            from services import user_scanner_email

            active = {
                name.lower()
                for name in user_scanner_email.module_names(
                    bool(getattr(state, "nsfw_enabled", True)), False
                )
            }
            current = list(getattr(state, "email_modules", None) or [])
            kept = [name for name in current if str(name).lower() in active]
            if kept != current:
                state.email_modules = kept
                pruned_modules = kept

        async def _save():
            try:
                from services.storage_service import get_storage

                storage = get_storage(_get_page())
                await storage.set(
                    STORAGE_EMAIL_ALLOW_LOUD, "true" if new_val else "false"
                )
                if pruned_modules is not None:
                    await storage.set(STORAGE_EMAIL_MODULES, ",".join(pruned_modules))
            except Exception:
                pass

        asyncio.create_task(_save())

    def _toggle_email_loud(e):
        if getattr(state, "email_allow_loud", False):
            _set_email_loud(False)
            return
        page = _get_page()
        if page is None:
            return
        from components.loud_consent import confirm_loud_checks

        confirm_loud_checks(page, lambda: _set_email_loud(True))

    def _cycle_email_fingerprint(e):
        keys = [key for key, _label in EMAIL_FINGERPRINTS]
        current = getattr(state, "email_fingerprint", "auto")
        next_value = (
            keys[(keys.index(current) + 1) % len(keys)] if current in keys else keys[0]
        )
        state.email_fingerprint = next_value
        state.progress_version += 1

        async def _save():
            try:
                from services.storage_service import get_storage

                storage = get_storage(_get_page())
                await storage.set(STORAGE_EMAIL_FINGERPRINT, next_value)
            except Exception:
                pass

        asyncio.create_task(_save())

    # ── Search logic ──

    # Populated below when the SearchBar is built; lets the Search button
    # dismiss the keyboard too (its click event carries the button, not the
    # SearchBar).
    search_input: dict[str, Control | None] = {"control": None}

    def _dismiss_search_keyboard(e=None):
        control = getattr(e, "control", None) if e is not None else None
        if not callable(getattr(control, "blur", None)):
            control = search_input.get("control")
        _blur_search_control(control)

    def _on_search(e=None):
        query = search_query.strip() if search_query else ""
        if not query:
            return

        # Flet 1.2 SearchBar.blur() dismisses the mobile keyboard cleanly.
        _dismiss_search_keyboard(e)

        try:
            asyncio.create_task(haptic().medium_impact())
        except Exception:
            pass

        # Offline gate on client submit
        if not state.is_online:
            page = _get_page()
            if page:
                show_snack(page, MSG_SEARCH_OFFLINE, bgcolor=AppColors.ERROR)
            return

        from services.email_service import validate_email

        if state.search_mode == MODE_EMAIL and not validate_email(query):
            page = _get_page()
            if page:
                show_snack(page, ERR_INVALID_EMAIL, bgcolor=AppColors.ERROR)
            return
        if state.search_mode == MODE_PHONE:
            from services.phone_service import normalize_phone

            try:
                normalize_phone(query, state.phone_region or None)
            except (ValueError, RuntimeError) as exc:
                page = _get_page()
                if page:
                    show_snack(
                        page,
                        str(exc) or ERR_INVALID_PHONE,
                        bgcolor=AppColors.ERROR,
                    )
                return

        target_mode = state.search_mode

        async def _run():
            controller.show_results()
            if target_mode == MODE_EMAIL:
                await controller.start_email_search(query)
            elif target_mode == MODE_PHONE:
                await controller.start_phone_search(
                    query, region=state.phone_region or None
                )
            else:
                await controller.start_search(query)

        asyncio.create_task(_run())

    def _on_input_change(e):
        value = e.control.value or ""
        set_search_query(value)

    def _maybe_switch_mode(value: str):
        """Auto-switch on paste only when the pasted value is unambiguous."""
        from services.email_service import validate_email

        val = value.strip()
        if not val:
            return
        if val.startswith("+"):
            if state.search_mode != MODE_PHONE:
                _switch_mode(MODE_PHONE)
        elif validate_email(val):
            if state.search_mode != MODE_EMAIL:
                _switch_mode(MODE_EMAIL)
        elif state.search_mode == MODE_PHONE:
            # A local-format number is valid in Phone mode when a region is
            # selected; only leave Phone mode for a clearly non-number value.
            numeric = sum(1 for char in val if char.isdigit())
            is_local_number = numeric >= 7 and all(
                char.isdigit() or char in " -()./" for char in val
            )
            if not is_local_number:
                _switch_mode(MODE_USERNAME)
        elif state.search_mode == MODE_EMAIL and "@" not in val:
            _switch_mode(MODE_USERNAME)

    def _on_paste(e):
        async def _paste():
            try:
                cb = clipboard()
                text = await cb.get()
                if text:
                    value = text.strip()
                    set_search_query(value)
                    _maybe_switch_mode(value)
            except Exception:
                pass

        asyncio.create_task(_paste())

    def _on_history_click(entry: dict):
        query = entry.get("query") or entry.get("username") or ""
        mode = entry.get("mode") or (
            MODE_EMAIL
            if "@" in query
            else (MODE_PHONE if query.startswith("+") else MODE_USERNAME)
        )
        if not query:
            return
        if state.search_mode != mode:
            _switch_mode(mode)
        set_search_query(query)

        # 1. Try instant load from cache
        if controller.open_cached_result and controller.open_cached_result(query, mode):
            return

        # 2. Fallback to fresh scan if not in cache
        controller.show_results()

        async def _run_hist():
            if mode == MODE_EMAIL:
                await controller.start_email_search(query)
            elif mode == MODE_PHONE:
                await controller.start_phone_search(
                    query, region=state.phone_region or None
                )
            else:
                await controller.start_search(query)

        asyncio.create_task(_run_hist())

    # ── Load history on mount ──
    def _load_history():
        async def _fetch():
            try:
                from services.storage_service import get_storage, load_history_entries

                storage = get_storage(_get_page())
                raw = await storage.get(STORAGE_HISTORY)
                entries = load_history_entries(raw)
                if entries and not state.history:
                    # Only hydrate an empty list: a search finishing during
                    # the read must not be wiped by a stale snapshot.
                    state.history.extend(entries)
            except Exception as exc:
                logger.warning("History hydration failed: %s", exc)

        asyncio.create_task(_fetch())

    ft.use_effect(_load_history, [])

    # ── Build UI ──

    is_dark = _is_dark()

    def _on_phone_region(value: str):
        state.phone_region = (value or "").strip().upper()
        state.progress_version += 1

        async def _save():
            try:
                from services.storage_service import get_storage

                storage = get_storage(_get_page())
                if state.phone_region:
                    await storage.set(STORAGE_PHONE_REGION, state.phone_region)
                else:
                    await storage.delete(STORAGE_PHONE_REGION)
            except Exception:
                pass

        asyncio.create_task(_save())

    def _cycle_phone_timeout(e):
        values = list(range(PHONE_TIMEOUT_RANGE[0], PHONE_TIMEOUT_RANGE[1] + 1, 5))
        current = int(getattr(state, "phone_timeout", 15))
        next_value = (
            values[(values.index(current) + 1) % len(values)]
            if current in values
            else values[0]
        )
        state.phone_timeout = next_value
        state.progress_version += 1

        async def _save():
            try:
                from services.storage_service import get_storage

                await get_storage(_get_page()).set(
                    STORAGE_PHONE_TIMEOUT, str(next_value)
                )
            except Exception:
                pass

        asyncio.create_task(_save())

    def _cycle_phone_concurrency(e):
        low, high = PHONE_CONCURRENCY_RANGE
        values = list(range(low, high + 1))
        current = int(getattr(state, "phone_concurrency", 5))
        next_value = (
            values[(values.index(current) + 1) % len(values)]
            if current in values
            else values[0]
        )
        state.phone_concurrency = next_value
        state.progress_version += 1

        async def _save():
            try:
                from services.storage_service import get_storage

                await get_storage(_get_page()).set(
                    STORAGE_PHONE_CONCURRENCY, str(next_value)
                )
            except Exception:
                pass

        asyncio.create_task(_save())

    # Mode-aware category / quick settings chips
    if is_phone_mode:
        region_values, region_labels = _phone_region_options()
        chips = [
            pill_dropdown(
                "Region",
                ft.Icons.PUBLIC_ROUNDED,
                region_values,
                state.phone_region or "",
                _on_phone_region,
                tooltip="Default region for numbers without a country code",
                labels=region_labels,
            ),
            _category_chip(
                icon=ft.Icons.TIMER_OUTLINED,
                label=f"{getattr(state, 'phone_timeout', 15)}s Timeout",
                color=AppColors.PRIMARY,
                is_active=True,
                on_click=_cycle_phone_timeout,
            ),
            _category_chip(
                icon=ft.Icons.SPEED_ROUNDED,
                label=f"Concurrency: {getattr(state, 'phone_concurrency', 5)}",
                color=AppColors.PRIMARY,
                is_active=True,
                on_click=_cycle_phone_concurrency,
            ),
        ]
    elif is_email_mode:
        from services import user_scanner_email

        loud_on = bool(getattr(state, "email_allow_loud", False))
        loud_n = user_scanner_email.loud_count(
            bool(getattr(state, "nsfw_enabled", True))
        )
        chips = [
            _category_chip(
                icon=ft.Icons.TIMER_OUTLINED,
                label=f"{state.email_timeout}s Timeout",
                color=AppColors.PRIMARY,
                is_active=True,
                on_click=_cycle_email_timeout,
            ),
            _category_chip(
                icon=ft.Icons.SPEED_ROUNDED,
                label=f"Concurrency: {getattr(state, 'email_concurrency', 12)}",
                color=AppColors.PRIMARY,
                is_active=True,
                on_click=_cycle_email_concurrency,
            ),
            _category_chip(
                icon=ft.Icons.NOTIFICATIONS_ACTIVE_ROUNDED,
                label="Loud checks: ON" if loud_on else "Loud checks: OFF",
                color=AppColors.WARNING if loud_on else AppColors.GREY,
                is_active=loud_on,
                on_click=_toggle_email_loud,
                tooltip=(
                    f"{loud_n} validators can send recovery emails or notify "
                    + (
                        "the target. Tap to turn off."
                        if loud_on
                        else "the target. Tap to enable."
                    )
                ),
            ),
            _category_chip(
                icon=ft.Icons.SECURITY_ROUNDED,
                label=f"TLS: {dict(EMAIL_FINGERPRINTS).get(getattr(state, 'email_fingerprint', 'auto'), 'Auto')}",
                color=AppColors.PRIMARY_LIGHT,
                is_active=True,
                on_click=_cycle_email_fingerprint,
                tooltip="TLS profile for impersonation-backed validators.",
            ),
        ]
    else:
        from core.constants import depth_limit

        curr_depth = getattr(state, "scan_depth", "all")
        limit = depth_limit(curr_depth)
        depth_label = (
            f"Scope: Top {limit:,}"
            if limit is not None
            else (
                f"Scope: All {state.sites_total:,}"
                if state.sites_total
                else "Scope: All"
            )
        )
        chips = [
            _category_chip(
                icon=ft.Icons.TRAVEL_EXPLORE_ROUNDED,
                label=depth_label,
                color=AppColors.PRIMARY,
                is_active=curr_depth != "all",
                on_click=_cycle_scan_depth,
            ),
            _category_chip(
                icon=ft.Icons.TIMER_OUTLINED,
                label=f"{state.timeout}s Timeout",
                color=AppColors.PRIMARY,
                is_active=True,
                on_click=_cycle_timeout,
            ),
            _category_chip(
                icon=ft.Icons.SAVED_SEARCH_ROUNDED,
                label="Recursive: ON"
                if getattr(state, "recursive_search", False)
                else "Recursive: OFF",
                color=AppColors.PRIMARY_LIGHT
                if getattr(state, "recursive_search", False)
                else AppColors.GREY,
                is_active=getattr(state, "recursive_search", False),
                on_click=_toggle_recursive_search,
            ),
            _category_chip(
                icon=ft.Icons.BLOCK_ROUNDED,
                label="Adult (porn): ON" if state.nsfw_enabled else "Adult (porn): OFF",
                color=AppColors.PRIMARY if state.nsfw_enabled else AppColors.GREY,
                is_active=state.nsfw_enabled,
                on_click=_toggle_nsfw,
            ),
            _category_chip(
                icon=ft.Icons.SHIELD_ROUNDED,
                label="Disabled Sites: ON"
                if state.ignore_exclusions
                else "Disabled Sites: OFF",
                color=AppColors.WARNING if state.ignore_exclusions else AppColors.GREY,
                is_active=state.ignore_exclusions,
                on_click=_toggle_exclusions,
            ),
        ]

    # Recent searches — read observable state directly (reactive), so
    # the three most recent sit on top.
    recent_rows = []
    if state.history:
        for entry in list(state.history[:3]):
            q = entry.get("query") or entry.get("username", "")
            found = entry.get("found", 0)
            total = entry.get("total", 0)
            ts = entry.get("timestamp", "")
            m = entry.get("mode", MODE_USERNAME)
            recent_rows.append(
                _history_row(
                    query=q,
                    found=found,
                    total=total,
                    timestamp=ts,
                    mode=m,
                    on_click=lambda _, e=entry: _on_history_click(e),
                )
            )

    # ── Assemble ──

    header_controls: list[Control] = [
        # Compact header
        AppHeader(
            _get_page(),
            title=APP_NAME,
            subtitle="Username, Email & Phone OSINT",
        ),
    ]
    if banner:
        header_controls.append(banner)

    content = ft.Column(
        controls=[
            *header_controls,
            # Offline — subtle inline banner (visible only when offline)
            ft.Container(
                content=ft.Row(
                    [
                        ft.Icon(
                            ft.Icons.WIFI_OFF_ROUNDED,
                            size=14,
                            color=ft.Colors.ON_ERROR_CONTAINER,
                        ),
                        ft.Text(
                            MSG_OFFLINE,
                            size=tokens.FONT_XS,
                            color=ft.Colors.ON_ERROR_CONTAINER,
                            expand=True,
                        ),
                    ],
                    spacing=6,
                ),
                padding=ft.Padding(tokens.SPACE_LG, 6, tokens.SPACE_LG, 6),
                bgcolor=ft.Colors.ERROR_CONTAINER,
                visible=not state.is_online,
            ),
            # ── Mode Switcher (Username / Email) — KTV Player pill style ──
            ft.Container(
                padding=ft.Padding(
                    tokens.SPACE_LG, tokens.SPACE_SM, tokens.SPACE_LG, 0
                ),
                content=ft.Container(
                    padding=ft.Padding(4, 4, 4, 4),
                    border_radius=12,
                    bgcolor=ft.Colors.with_opacity(0.1, ft.Colors.ON_SURFACE),
                    border=ft.Border.all(
                        1, ft.Colors.with_opacity(0.15, ft.Colors.ON_SURFACE)
                    ),
                    content=ft.Row(
                        controls=[
                            ft.Container(
                                content=ft.Row(
                                    [
                                        ft.Icon(
                                            ft.Icons.PERSON_SEARCH_ROUNDED,
                                            size=16,
                                            color=ft.Colors.WHITE
                                            if not is_email_mode and not is_phone_mode
                                            else ft.Colors.ON_SURFACE_VARIANT,
                                        ),
                                        ft.Text(
                                            "Username",
                                            size=12,
                                            weight=ft.FontWeight.BOLD,
                                            color=ft.Colors.WHITE
                                            if not is_email_mode and not is_phone_mode
                                            else ft.Colors.ON_SURFACE_VARIANT,
                                        ),
                                    ],
                                    spacing=6,
                                    alignment=ft.MainAxisAlignment.CENTER,
                                ),
                                bgcolor=AppColors.PRIMARY
                                if not is_email_mode and not is_phone_mode
                                else ft.Colors.TRANSPARENT,
                                border_radius=8,
                                padding=ft.Padding(12, 6, 12, 6),
                                ink=True,
                                expand=True,
                                alignment=ft.Alignment.CENTER,
                                on_click=lambda e: _switch_mode(MODE_USERNAME),
                            ),
                            ft.Container(
                                content=ft.Row(
                                    [
                                        ft.Icon(
                                            ft.Icons.ALTERNATE_EMAIL_ROUNDED,
                                            size=16,
                                            color=ft.Colors.WHITE
                                            if is_email_mode
                                            else ft.Colors.ON_SURFACE_VARIANT,
                                        ),
                                        ft.Text(
                                            "Email",
                                            size=12,
                                            weight=ft.FontWeight.BOLD,
                                            color=ft.Colors.WHITE
                                            if is_email_mode
                                            else ft.Colors.ON_SURFACE_VARIANT,
                                        ),
                                    ],
                                    spacing=6,
                                    alignment=ft.MainAxisAlignment.CENTER,
                                ),
                                bgcolor=AppColors.PRIMARY
                                if is_email_mode
                                else ft.Colors.TRANSPARENT,
                                border_radius=8,
                                padding=ft.Padding(12, 6, 12, 6),
                                ink=True,
                                expand=True,
                                alignment=ft.Alignment.CENTER,
                                on_click=lambda e: _switch_mode(MODE_EMAIL),
                            ),
                            ft.Container(
                                content=ft.Row(
                                    [
                                        ft.Icon(
                                            ft.Icons.PHONE_IPHONE_ROUNDED,
                                            size=16,
                                            color=ft.Colors.WHITE
                                            if is_phone_mode
                                            else ft.Colors.ON_SURFACE_VARIANT,
                                        ),
                                        ft.Text(
                                            "Phone",
                                            size=12,
                                            weight=ft.FontWeight.BOLD,
                                            color=ft.Colors.WHITE
                                            if is_phone_mode
                                            else ft.Colors.ON_SURFACE_VARIANT,
                                        ),
                                        beta_badge(),
                                    ],
                                    spacing=5,
                                    alignment=ft.MainAxisAlignment.CENTER,
                                ),
                                bgcolor=AppColors.PRIMARY
                                if is_phone_mode
                                else ft.Colors.TRANSPARENT,
                                border_radius=8,
                                padding=ft.Padding(8, 6, 8, 6),
                                ink=True,
                                expand=True,
                                alignment=ft.Alignment.CENTER,
                                on_click=lambda e: _switch_mode(MODE_PHONE),
                            ),
                        ],
                        spacing=4,
                    ),
                ),
            ),
            # Search field — modern SearchBar
            ft.Container(
                alignment=ft.Alignment.CENTER,
                content=(
                    search_bar_control := ft.SearchBar(
                        value=search_query,
                        bar_hint_text=(
                            "Enter phone (+234…) — or choose a region"
                            if is_phone_mode
                            else (
                                (
                                    f"Enter email to check {state.email_total_modules:,} platforms..."
                                    if state.email_total_modules
                                    else "Enter email to check every platform..."
                                )
                                if is_email_mode
                                else "Enter username (tip: user{?}name → 3 variants)..."
                            )
                        ),
                        bar_leading=ft.Icon(
                            ft.Icons.PHONE_IPHONE_ROUNDED
                            if is_phone_mode
                            else (
                                ft.Icons.ALTERNATE_EMAIL_ROUNDED
                                if is_email_mode
                                else ft.Icons.SEARCH_ROUNDED
                            ),
                            color=AppColors.PRIMARY,
                        ),
                        bar_trailing=[
                            ft.IconButton(
                                icon=ft.Icons.PASTE_ROUNDED,
                                icon_size=18,
                                icon_color=AppColors.PRIMARY,
                                tooltip="Paste from clipboard",
                                on_click=_on_paste,
                            ),
                        ],
                        bar_bgcolor=(
                            AppColors.DARK_SURFACE
                            if is_dark
                            else AppColors.LIGHT_SURFACE
                        ),
                        bar_border_side=ft.BorderSide(
                            1,
                            ft.Colors.with_opacity(
                                0.12,
                                AppColors.DARK_TEXT
                                if is_dark
                                else AppColors.LIGHT_TEXT,
                            ),
                        ),
                        bar_shape=ft.RoundedRectangleBorder(radius=tokens.RADIUS_MD),
                        bar_text_style=ft.TextStyle(
                            size=tokens.FONT_MD,
                            weight=ft.FontWeight.W_500,
                        ),
                        bar_hint_text_style=ft.TextStyle(
                            size=tokens.FONT_MD,
                            weight=ft.FontWeight.W_400,
                            color=ft.Colors.with_opacity(
                                0.4,
                                AppColors.DARK_TEXT
                                if is_dark
                                else AppColors.LIGHT_TEXT,
                            ),
                        ),
                        full_screen=True,
                        text_input_action=ft.TextInputAction.SEARCH,
                        on_submit=lambda e: _on_search(e),
                        on_change=_on_input_change,
                        autofocus=False,
                        controls=[
                            ft.ListTile(
                                title=ft.Text(
                                    e.get("query", ""),
                                    size=tokens.FONT_SM,
                                    font_family="Outfit",
                                ),
                                leading=ft.Icon(
                                    ft.Icons.PHONE_IPHONE_ROUNDED
                                    if is_phone_mode
                                    else (
                                        ft.Icons.ALTERNATE_EMAIL_ROUNDED
                                        if is_email_mode
                                        else ft.Icons.HISTORY_ROUNDED
                                    ),
                                    size=16,
                                    color=AppColors.PRIMARY,
                                ),
                                on_click=lambda _, entry=e: _on_history_click(entry),
                            )
                            for e in (
                                [
                                    item
                                    for item in (state.history or [])
                                    if (
                                        item.get("mode")
                                        or (
                                            MODE_EMAIL
                                            if "@" in item.get("query", "")
                                            else MODE_USERNAME
                                        )
                                    )
                                    == state.search_mode
                                ][:5]
                            )
                        ],
                    )
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG, tokens.SPACE_SM, tokens.SPACE_LG, 0
                ),
            ),
            # ── Targets card — live network-scope summary (username mode only) ──
            ft.Container(
                content=TargetsCard(
                    selected_count=len(state.selected_sites)
                    if state.selected_sites
                    else 0,
                    total_count=state.sites_total,
                    on_open=lambda e: controller.show_sites(),
                    page=_get_page(),
                ),
                visible=not is_email_mode and not is_phone_mode,
            ),
            # Category / Quick Setting Chips — single horizontal track that
            # scrolls on narrow screens (never wraps to a second line).
            ft.Container(
                content=ft.Row(
                    chips,
                    wrap=False,
                    scroll=ft.ScrollMode.AUTO,
                    spacing=tokens.SPACE_SM,
                    alignment=ft.MainAxisAlignment.CENTER,
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG, tokens.SPACE_SM, tokens.SPACE_LG, 0
                ),
            ),
            # Search button
            ft.Container(
                content=ft.Row(
                    [
                        ft.Semantics(
                            identifier="home-scan",
                            content=ft.FilledButton(
                                content=ft.Row(
                                    [
                                        ft.Icon(
                                            ft.Icons.PHONE_IPHONE_ROUNDED
                                            if is_phone_mode
                                            else (
                                                ft.Icons.ALTERNATE_EMAIL_ROUNDED
                                                if is_email_mode
                                                else ft.Icons.SEARCH_ROUNDED
                                            ),
                                            size=tokens.ICON_MD,
                                            color=ft.Colors.WHITE,
                                        ),
                                        ft.Text(
                                            "Scan Phone"
                                            if is_phone_mode
                                            else (
                                                "Search Emails"
                                                if is_email_mode
                                                else "Search Networks"
                                            ),
                                            size=tokens.FONT_MD,
                                            weight=ft.FontWeight.W_600,
                                            color=ft.Colors.WHITE,
                                            font_family="Outfit",
                                        ),
                                    ],
                                    spacing=8,
                                    tight=True,
                                ),
                                on_click=lambda _: _on_search(),
                                style=ft.ButtonStyle(
                                    shape=ft.RoundedRectangleBorder(
                                        radius=tokens.RADIUS_FULL,
                                    ),
                                    bgcolor=AppColors.PRIMARY,
                                    padding=ft.Padding(32, 14, 32, 14),
                                ),
                            ),
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.CENTER,
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG, tokens.SPACE_SM, tokens.SPACE_LG, tokens.SPACE_SM
                ),
            ),
            # Recent searches
            *(
                [
                    ft.Container(
                        content=ft.Column(
                            [
                                ft.Row(
                                    [
                                        ft.Text(
                                            "Recent",
                                            size=tokens.FONT_SM,
                                            weight=ft.FontWeight.W_600,
                                            color=ft.Colors.ON_SURFACE_VARIANT,
                                            font_family="Outfit",
                                        ),
                                        ft.Container(expand=True),
                                        ft.Container(
                                            content=ft.Icon(
                                                ft.Icons.ARROW_FORWARD_ROUNDED,
                                                size=tokens.ICON_SM,
                                                color=ft.Colors.ON_SURFACE_VARIANT,
                                            ),
                                            padding=6,
                                            border_radius=tokens.RADIUS_SM,
                                            ink=True,
                                            tooltip="View all history",
                                            on_click=lambda _: (
                                                controller.show_history()
                                            ),
                                        ),
                                    ],
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                ),
                                *recent_rows,
                            ],
                            spacing=tokens.SPACE_SM,
                        ),
                        padding=ft.Padding(
                            tokens.SPACE_LG, 0, tokens.SPACE_LG, tokens.SPACE_SM
                        ),
                    )
                ]
                if recent_rows
                else []
            ),
            # Native ad (Medium — scrollable slot after recent searches)
            build_native_ad(size="medium"),
            # What Sherlock Can Do / Email Intelligence
            ft.Container(
                content=ft.Column(
                    [
                        ft.Text(
                            "Phone Intelligence"
                            if is_phone_mode
                            else (
                                "What Sherlock Can Do"
                                if not is_email_mode
                                else "Email Intelligence"
                            ),
                            size=tokens.FONT_SM,
                            weight=ft.FontWeight.W_600,
                            font_family="Outfit",
                        ),
                        ft.Container(height=tokens.SPACE_SM),
                        *[
                            ft.Container(
                                content=_feature_card(
                                    f["icon"],
                                    f["title"],
                                    f["desc"],
                                    f["color"],
                                    f.get("badge", False),
                                ),
                                margin=ft.Margin(0, 0, 0, tokens.SPACE_SM),
                            )
                            for f in (
                                _features_phone(phone_checks)
                                if is_phone_mode
                                else (
                                    _features_email(state.email_total_modules)
                                    if is_email_mode
                                    else _features_username(state.sites_total)
                                )
                            )
                        ],
                    ],
                    spacing=0,
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG, 0, tokens.SPACE_LG, tokens.SPACE_LG
                ),
            ),
            # Native ad (Small — alternating scrollable slot after features)
            build_native_ad(size="small"),
            # How It Works
            ft.Container(
                content=ft.Column(
                    [
                        ft.Text(
                            "How It Works",
                            size=tokens.FONT_SM,
                            weight=ft.FontWeight.W_600,
                            font_family="Outfit",
                        ),
                        ft.Container(height=tokens.SPACE_SM),
                        *[
                            _step_row(n, t, d)
                            for n, t, d in (
                                _steps_phone(phone_checks)
                                if is_phone_mode
                                else (
                                    _steps_email(state.email_total_modules)
                                    if is_email_mode
                                    else _steps_username(state.sites_total)
                                )
                            )
                        ],
                    ],
                    spacing=tokens.SPACE_SM,
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG, 0, tokens.SPACE_LG, tokens.SPACE_LG
                ),
            ),
            # Trust banner
            ft.Container(
                content=ft.Row(
                    [
                        ft.Icon(
                            ft.Icons.SHIELD_ROUNDED,
                            size=20,
                            color=AppColors.PRIMARY,
                        ),
                        ft.Column(
                            [
                                ft.Text(
                                    "100% Privacy-First",
                                    size=tokens.FONT_SM,
                                    weight=ft.FontWeight.W_600,
                                    font_family="Outfit",
                                ),
                                ft.Text(
                                    "Your searches stay on this device — no account, "
                                    "no server. Results come directly from public profiles. "
                                    "History is stored locally and you can clear it anytime.",
                                    size=tokens.FONT_XS,
                                    color=ft.Colors.ON_SURFACE_VARIANT,
                                    font_family="Outfit",
                                    style=ft.TextStyle(height=1.3),
                                ),
                            ],
                            spacing=tokens.SPACE_XXS,
                            expand=True,
                        ),
                    ],
                    spacing=tokens.SPACE_MD,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG, tokens.SPACE_MD, tokens.SPACE_LG, tokens.SPACE_MD
                ),
                margin=ft.Margin(tokens.SPACE_LG, 0, tokens.SPACE_LG, tokens.SPACE_LG),
                border_radius=tokens.RADIUS_LG,
                bgcolor=ft.Colors.with_opacity(0.06, AppColors.PRIMARY),
                border=ft.Border.all(
                    1, ft.Colors.with_opacity(0.15, AppColors.PRIMARY)
                ),
            ),
            ft.Container(height=80),  # Bottom nav bar spacing
        ],
        scroll=ft.ScrollMode.AUTO,
        expand=True,
    )
    search_input["control"] = search_bar_control

    return ft.Container(
        content=ft.Column(
            [content],
            expand=True,
            spacing=0,
        ),
        gradient=AppStyles.brand_gradient(_get_page())
        if hasattr(AppStyles, "brand_gradient")
        else None,
        expand=True,
    )
