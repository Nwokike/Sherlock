"""ResultsScreen — live search results for username, email and phone OSINT.

@ft.component — reads observable state.progress_version to re-render on each tick.

In username mode: shows Found / Not Found / Errors tabs driven by sherlock-project.
In email mode:    shows Found / Not Found / Rate Limited tabs driven by UserScanner.

Both modes support: filter bar, stat cards, cancel, export.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import NamedTuple

import flet as ft
from flet import Control

from components.confidence_badge import show_confidence_help
from components.native_ad import build_native_ad, insert_list_ads
from components.profile_detail_dialog import show_profile_detail_dialog
from components.result_card import ResultCard
from components.stat_card import StatCard
from core import tokens
from core.constants import AD_LIST_EVERY, MODE_EMAIL, MODE_PHONE
from core.theme import AppColors
from hooks.use_debounce import use_debounce
from state.app_state import AppStateCtx
from state.controller_ctx import ControllerMethodsCtx

logger = logging.getLogger("ResultsScreen")


def _username_row_key(r) -> str:
    return "u:" + repr(
        (
            str(getattr(r, "site_name", "") or ""),
            str(getattr(r, "target", "") or ""),
            str(getattr(r, "url_user", "") or getattr(r, "url_main", "") or ""),
        )
    )


def _email_row_key(r) -> str:
    return "e:" + repr(
        (
            str(r.get("name", "") or ""),
            str(r.get("domain", "") or ""),
            str(r.get("method", "") or ""),
        )
    )


def _phone_row_key(r) -> str:
    return "p:" + repr(
        (
            str(getattr(r, "platform", "") or ""),
            str(getattr(r, "url", "") or ""),
            str(getattr(r, "category", "") or ""),
        )
    )


def _email_fallback_rows(state) -> list:
    return list(state.email_results or [])


def _canonical_others(value) -> str:
    """Stable snapshot of the dynamic `others` payload used on email cards."""
    if value is None:
        return ""
    try:
        return json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))
    except Exception:
        return repr(value)


def _email_fallback_signature(state) -> tuple:
    return tuple(
        (
            str(r.get("name", "") or ""),
            str(r.get("domain", "") or ""),
            str(r.get("method", "") or ""),
            r.get("exists"),
            r.get("rateLimit"),
            r.get("unavailable"),
            r.get("frequent_rate_limit"),
            r.get("emailrecovery"),
            r.get("phoneNumber"),
            _canonical_others(r.get("others")),
        )
        for r in _email_fallback_rows(state)
    )


def _email_progress_signature(progress) -> tuple:
    def _rows(rows) -> tuple:
        return tuple(
            (
                str(getattr(r, "name", "") or ""),
                str(getattr(r, "domain", "") or ""),
                str(getattr(r, "method", "") or ""),
                getattr(r, "exists", None),
                getattr(r, "rate_limit", None),
                getattr(r, "unavailable", None),
                getattr(r, "frequent_rate_limit", None),
                getattr(r, "email_recovery", None),
                getattr(r, "phone_number", None),
                _canonical_others(getattr(r, "others", None)),
            )
            for r in rows
        )

    return (
        _rows(progress.found),
        _rows(progress.not_found),
        _rows(progress.rate_limited),
        _rows(progress.unavailable),
    )


class _UsernameViewData(NamedTuple):
    """Normalized snapshot for username-mode rendering.

    Shields the render path from cross-mode progress objects: a stale
    EmailSearchProgress must never be dereferenced as SearchProgress
    (total_sites/checked_sites/site_name AttributeErrors during render
    kill Flet's updates scheduler task, freezing the whole UI with no
    visible log — the v2.0.0 email→username hang).
    """

    found: list
    not_found: list
    errors: list
    total: int
    checked: int
    engine_total: int
    has_progress: bool
    is_cancelled: bool
    is_running: bool
    username: str


def _resolve_username_view_data(state, progress=None) -> _UsernameViewData:
    """Read username-mode data without ever raising during render."""
    if progress is None:
        progress = state.search_progress
    has_progress = progress is not None and hasattr(progress, "total_sites")

    if has_progress:
        found = list(progress.found)
        not_found = list(progress.not_found)
        errors = list(progress.errors)
        engine_total = progress.total_sites or 0
        total = engine_total or state.sites_total
        checked = progress.checked_sites
        is_cancelled = bool(getattr(progress, "is_cancelled", False))
        is_running = bool(getattr(progress, "is_running", False))
        username = getattr(progress, "username", "") or state.current_username
    else:
        # Fall back to the last completed username scan (dict of
        # site_name → SiteResult), or an empty idle view.
        last = state.last_results or {}
        found = [r for r in last.values() if getattr(r, "status", "") == "Claimed"]
        not_found = [
            r
            for r in last.values()
            if getattr(r, "status", "") in ("Available", "Illegal")
        ]
        errors = [
            r
            for r in last.values()
            if getattr(r, "status", "") not in ("Claimed", "Available", "Illegal")
        ]
        engine_total = 0
        total = state.sites_total or len(last)
        checked = len(last)
        is_cancelled = False
        is_running = False
        username = state.last_results_username or state.current_username

    return _UsernameViewData(
        found=found,
        not_found=not_found,
        errors=errors,
        total=total,
        checked=checked,
        engine_total=engine_total,
        has_progress=has_progress,
        is_cancelled=is_cancelled,
        is_running=is_running,
        username=username,
    )


class _PhoneViewData(NamedTuple):
    results: list
    registered: list
    not_registered: list
    errors: list
    skipped: list
    total: int
    checked: int
    metadata: object | None
    is_cancelled: bool
    is_running: bool
    phone: str


def _resolve_phone_view_data(state, progress=None) -> _PhoneViewData:
    if progress is None:
        progress = state.phone_progress
    results = list(getattr(progress, "results", []) or [])
    grouped = {
        "Claimed": [r for r in results if getattr(r, "status", "") == "Claimed"],
        "Available": [
            r for r in results if getattr(r, "status", "") == "Available"
        ],
        "Error": [r for r in results if getattr(r, "status", "") == "Error"],
        "Skipped": [r for r in results if getattr(r, "status", "") == "Skipped"],
    }
    return _PhoneViewData(
        results=results,
        registered=grouped["Claimed"],
        not_registered=grouped["Available"],
        errors=grouped["Error"],
        skipped=grouped["Skipped"],
        total=int(getattr(progress, "total", 0) or len(results)),
        checked=int(getattr(progress, "checked", 0) or len(results)),
        metadata=getattr(progress, "metadata", None),
        is_cancelled=bool(getattr(progress, "is_cancelled", False)),
        is_running=bool(getattr(progress, "is_running", False)),
        phone=str(getattr(progress, "phone", "") or state.phone_current),
    )


def _phone_meta_card(metadata) -> Control:
    if metadata is None:
        return ft.Container(width=0, height=0)
    chips = [
        ("Region", metadata.region_name or metadata.region_code or "—"),
        ("Carrier", metadata.carrier or "—"),
        ("Line", metadata.number_type.replace("_", " ").title()),
        ("Timezone", ", ".join(metadata.timezones) or "—"),
    ]
    return ft.Container(
        content=ft.Column(
            [
                ft.Row(
                    [
                        ft.Icon(
                            ft.Icons.PHONE_IPHONE_ROUNDED,
                            size=tokens.ICON_MD,
                            color=AppColors.PRIMARY,
                        ),
                        ft.Text(
                            metadata.e164,
                            size=tokens.FONT_MD,
                            weight=ft.FontWeight.W_700,
                            selectable=True,
                        ),
                        ft.Container(expand=True),
                        ft.Text(
                            metadata.international,
                            size=tokens.FONT_XS,
                            color=ft.Colors.ON_SURFACE_VARIANT,
                        ),
                    ],
                    spacing=tokens.SPACE_SM,
                ),
                ft.Row(
                    [
                        ft.Container(
                            content=ft.Text(
                                f"{label}: {value}",
                                size=tokens.FONT_XS,
                                color=ft.Colors.ON_SURFACE_VARIANT,
                            ),
                            padding=ft.Padding(
                                tokens.SPACE_SM,
                                tokens.SPACE_XS,
                                tokens.SPACE_SM,
                                tokens.SPACE_XS,
                            ),
                            border_radius=tokens.RADIUS_SM,
                            bgcolor=ft.Colors.with_opacity(
                                0.08, AppColors.PRIMARY
                            ),
                        )
                        for label, value in chips
                    ],
                    wrap=True,
                    spacing=tokens.SPACE_XS,
                ),
            ],
            spacing=tokens.SPACE_XS,
        ),
        padding=ft.Padding(
            tokens.SPACE_XL,
            tokens.SPACE_SM,
            tokens.SPACE_XL,
            tokens.SPACE_SM,
        ),
        margin=ft.Margin(
            tokens.SPACE_XL, tokens.SPACE_MD, tokens.SPACE_XL, 0
        ),
        border_radius=tokens.RADIUS_LG,
        bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST,
        border=ft.Border.all(
            1, ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE)
        ),
    )


def _build_result_list(
    items,
    empty_title: str,
    empty_msg: str,
    build_card,
    debounced_filter: str = "",
    on_refresh=None,
    *,
    visible_limit: int = 150,
    on_load_more=None,
    slot_prefix: str = "results",
    card_cache=None,
    cache_scope=None,
    key_fn=None,
) -> Control:
    """Shared list builder that renders a first chunk and grows on scroll.

    Not-found lists can contain thousands of rows. Building every card before
    the first frame froze the screen; the full set stays in memory and remains
    reachable, but only `visible_limit` cards are materialized per chunk.
    """
    if not items:
        from components.empty_state import EmptyState

        return EmptyState(
            title="No matches" if debounced_filter else empty_title,
            message=f'No results match "{debounced_filter}"'
            if debounced_filter
            else empty_msg,
            icon=ft.Icons.SEARCH_OFF_ROUNDED,
        )

    visible = items[:visible_limit]
    shown = len(visible)
    total = len(items)

    keys: list[str] = []
    used_keys: set[str] = set()
    for row in visible:
        base = key_fn(row) if key_fn is not None else str(id(row))
        candidate = base
        suffix = 1
        while candidate in used_keys:
            candidate = f"{base}#{suffix}"
            suffix += 1
        used_keys.add(candidate)
        keys.append(candidate)

    cached_cards: dict[str, Control] = {}
    if card_cache is not None and cache_scope is not None:
        cached = card_cache.get("result_cards")
        if isinstance(cached, dict) and cached.get("scope") == cache_scope:
            cached_cards = cached.get("cards") or {}

    cards: list[Control] = []
    next_cards: dict[str, Control] = {}
    for row, key in zip(visible, keys, strict=True):
        card = cached_cards.get(key)
        if card is None:
            card = build_card(row, key)
        next_cards[key] = card
        cards.append(card)
    if card_cache is not None and cache_scope is not None:
        card_cache["result_cards"] = {"scope": cache_scope, "cards": next_cards}

    footer = ft.Container(
        key=f"{slot_prefix}-footer",
        content=ft.Text(
            (
                f"All {total:,} results shown"
                if shown >= total
                else f"Showing {shown:,} of {total:,} results"
            ),
            size=tokens.FONT_XS,
            color=ft.Colors.with_opacity(tokens.OPACITY_DIM, ft.Colors.ON_SURFACE),
            text_align=ft.TextAlign.CENTER,
        ),
        padding=ft.Padding(0, tokens.SPACE_MD, 0, tokens.SPACE_XXL),
        alignment=ft.Alignment.CENTER,
    )

    def _on_scroll(e):
        if on_load_more is None or shown >= total:
            return
        if e.pixels >= max(0.0, e.max_scroll_extent - 500):
            on_load_more()

    listing = ft.ListView(
        controls=[
            *insert_list_ads(
                cards,
                slot_prefix=slot_prefix,
                every=AD_LIST_EVERY,
            ),
            footer,
        ],
        spacing=0,
        expand=True,
        build_controls_on_demand=True,
        on_scroll=_on_scroll,
        scroll_interval=150,
    )
    if on_refresh is None:
        return listing
    return ft.RefreshIndicator(
        content=listing,
        on_refresh=on_refresh,
        color=AppColors.PRIMARY,
        expand=True,
    )


@ft.component
def ResultsScreen() -> Control:
    state = ft.use_context(AppStateCtx)
    controller = ft.use_context(ControllerMethodsCtx)

    # Force re-render on each progress_version bump
    _ = state.progress_version

    # Mode is the user's current view; each mode owns its own live slot, so
    # switching modes never shows the other mode's progress as this one's.
    is_email_mode = state.search_mode == MODE_EMAIL
    is_phone_mode = state.search_mode == MODE_PHONE
    active_progress = (
        state.phone_progress
        if is_phone_mode
        else (state.email_progress if is_email_mode else state.username_progress)
    )
    phone_view = None
    username_view = None
    if is_phone_mode:
        phone_view = _resolve_phone_view_data(state, active_progress)
    elif not is_email_mode:
        # Typed snapshot for username mode — never dereference the raw
        # progress object for username rendering (see _resolve_username_view_data).
        username_view = _resolve_username_view_data(state, active_progress)
    # Single source of truth for "a scan is live": the mode's own pipeline
    # flag, not progress.is_running (which flips False per-target the moment
    # maigret returns — owner saw Results say 'finished' while the banner
    # still counted 504/509). Results and the ActiveScanBanner now agree.
    is_running = bool(
        state.phone_searching
        if is_phone_mode
        else (state.email_searching if is_email_mode else state.username_searching)
    )

    filter_query, set_local_filter = ft.use_state(state.results_filter)
    debounced_filter = use_debounce(filter_query, 250)

    def set_filter_query(value: str) -> None:
        set_local_filter(value)

    # Mirror only the debounced value into process state: typing stays local
    # (no per-keystroke whole-tree render) while the filter survives a page
    # recreation. An explicit reset (mode switch / cross-mode notification)
    # clears the local field through filter_reset_version.
    def _persist_filter():
        if state.results_filter != debounced_filter:
            state.results_filter = debounced_filter

    ft.use_effect(_persist_filter, [debounced_filter])

    def _reset_filter():
        set_local_filter(state.results_filter)

    ft.use_effect(_reset_filter, [state.filter_reset_version])

    tab_index = state.results_tab
    # A mode switch can leave a tab index from the other mode's tab count.
    tab_index = min(tab_index, 3 if (is_email_mode or is_phone_mode) else 2)

    def set_tab_index(value: int) -> None:
        state.results_tab = value
    # Chunked rendering: the first 150 cards, then 200 more per scroll.
    visible_count, set_visible_count = ft.use_state(150)
    ft.use_effect(
        lambda: set_visible_count(150),
        [
            tab_index,
            debounced_filter,
            is_email_mode,
            state.scan_generation,
        ],
    )

    def _load_more(total: int) -> None:
        if visible_count < total:
            set_visible_count(min(total, visible_count + 200))

    # Persistent card-control cache shared by the active tab; memo/keying
    # keeps unchanged rows out of the rebuild path while new rows stream in.
    card_cache_ref = ft.use_ref({})
    active_has_items = False

    async def _refresh_results(_e=None):
        """Pull-to-refresh: re-run the query currently on screen."""
        if is_running:
            return
        if is_phone_mode:
            target = state.phone_current or phone_view.phone
            if target and hasattr(controller, "start_phone_search"):
                await controller.start_phone_search(
                    target, region=state.phone_region or None
                )
        elif is_email_mode:
            target = (
                state.email_results_address
                or state.email_current
                or getattr(active_progress, "email", None)
            )
            if target:
                await controller.start_email_search(target)
        else:
            target = state.last_results_username or state.current_username
            if target:
                await controller.start_search(target)

    def _show_username_details(r):
        from flet import context

        page = context.page
        if not page:
            return
        from core.platform_services import haptic

        with contextlib.suppress(Exception):
            asyncio.create_task(haptic().light_impact())
        with contextlib.suppress(Exception):
            page.pop_dialog()
        enrich = (
            state.enrichments.get(r.url_user or r.url_main or "", None)
            if state.enrichments
            else None
        )
        show_profile_detail_dialog(
            page=page,
            site_name=r.site_name,
            status=r.status,
            mode="username",
            target_query=state.current_username or state.last_results_username,
            url_user=r.url_user,
            url_main=r.url_main,
            query_time=r.query_time,
            enrichment=enrich,
            extra=getattr(r, "extra", None),
            ids_data=getattr(r, "ids_data", None),
            tags=getattr(r, "tags", None),
            protection=getattr(r, "protection", None),
            error_type=getattr(r, "error_type", None),
            error_hint=getattr(r, "error_hint", "") or "",
            context=getattr(r, "context", None),
            keyword_hit=bool(getattr(r, "keyword_hit", False)),
            confidence=getattr(r, "confidence", "") or "",
            http_status=getattr(r, "http_status", None),
        )

    def _show_phone_details(r):
        from flet import context

        page = context.page
        if not page:
            return
        from core.platform_services import haptic

        with contextlib.suppress(Exception):
            asyncio.create_task(haptic().light_impact())
        with contextlib.suppress(Exception):
            page.pop_dialog()
        show_profile_detail_dialog(
            page=page,
            site_name=getattr(r, "platform", "Unknown"),
            status=getattr(r, "status", "Error"),
            mode="phone",
            target_query=phone_view.phone,
            url_main=getattr(r, "url", "") or None,
            others={
                **dict(getattr(r, "extra", {}) or {}),
                "category": getattr(r, "category", ""),
                "media": dict(getattr(r, "media", {}) or {}),
                "reason": getattr(r, "reason", ""),
            },
            phone_metadata=phone_view.metadata,
        )

    def _show_email_details(r):
        from flet import context

        page = context.page
        if not page:
            return
        from core.platform_services import haptic

        with contextlib.suppress(Exception):
            asyncio.create_task(haptic().light_impact())
        with contextlib.suppress(Exception):
            page.pop_dialog()
        domain_url = f"https://{r.get('domain', '')}" if r.get("domain") else None

        def _recheck():
            target = (
                state.email_results_address
                or state.email_current
                or getattr(active_progress, "email", None)
            )
            module = str(r.get("name") or "")
            if target and module:
                asyncio.create_task(
                    controller.start_email_search(
                        target, only_modules={module}
                    )
                )
                controller.show_results()

        show_profile_detail_dialog(
            page=page,
            site_name=r.get("name", "unknown"),
            status="Claimed"
            if r.get("exists")
            else (
                "Error"
                if r.get("rateLimit")
                else ("Unavailable" if r.get("unavailable") else "Available")
            ),
            mode="email",
            target_query=state.email_results_address
            or (active_progress.email if hasattr(active_progress, "email") else None),
            url_user=None,
            url_main=domain_url,
            email_recovery=r.get("emailrecovery"),
            phone_number=r.get("phoneNumber"),
            others=r.get("others"),
            method=r.get("method", ""),
            rate_limit=r.get("rateLimit", False),
            frequent_rate_limit=r.get("frequent_rate_limit", False),
            on_recheck=_recheck,
        )

    def _filter_by_name(items, key_fn):
        q = debounced_filter.strip().lower()
        if not q:
            return items
        return [r for r in items if q in key_fn(r).lower()]

    # ── Build content based on mode ───────────────────────────────────
    phone_meta_card = ft.Container(width=0, height=0)
    if is_phone_mode:
        def _phone_filter_key(r):
            return " ".join(
                [
                    getattr(r, "platform", "") or "",
                    getattr(r, "category", "") or "",
                    getattr(r, "url", "") or "",
                    " ".join(
                        str(value)
                        for value in (getattr(r, "extra", {}) or {}).values()
                    ),
                ]
            )

        def _derive_phone_lists():
            registered = _filter_by_name(
                phone_view.registered, _phone_filter_key
            )
            not_registered = _filter_by_name(
                phone_view.not_registered, _phone_filter_key
            )
            errors = _filter_by_name(phone_view.errors, _phone_filter_key)
            skipped = _filter_by_name(phone_view.skipped, _phone_filter_key)
            if state.sort_results_az:
                for rows in (
                    registered,
                    not_registered,
                    errors,
                    skipped,
                ):
                    rows.sort(
                        key=lambda r: (getattr(r, "platform", "") or "").lower()
                    )
            return registered, not_registered, errors, skipped

        (
            registered_items,
            not_registered_items,
            phone_error_items,
            skipped_items,
        ) = ft.use_memo(
            _derive_phone_lists,
            [
                debounced_filter,
                state.sort_results_az,
                state.scan_generation,
                id(active_progress),
                len(phone_view.registered),
                len(phone_view.not_registered),
                len(phone_view.errors),
                len(phone_view.skipped),
            ],
        )
        total = phone_view.total
        checked = phone_view.checked

        def _make_phone_card(r, key):
            extra = dict(getattr(r, "extra", {}) or {})
            media = dict(getattr(r, "media", {}) or {})
            return ResultCard(
                site_name=getattr(r, "platform", "Unknown"),
                status=getattr(r, "status", "Error"),
                url_main=getattr(r, "url", None),
                on_tap=lambda item=r: _show_phone_details(item),
                others={
                    **extra,
                    "category": getattr(r, "category", ""),
                    "media": media,
                    "reason": getattr(r, "reason", ""),
                },
                primary_query=phone_view.phone,
                show_status=False,
                key=key,
            )

        phone_specs = [
            (
                registered_items,
                "No registrations found",
                "No phonsint platform reported this number as registered.",
            ),
            (
                not_registered_items,
                "All checks registered",
                "Every checked platform reported this number as registered.",
            ),
            (
                phone_error_items,
                "No errors",
                "Every phone check completed without an error.",
            ),
            (
                skipped_items,
                "No skipped checks",
                "No checks were skipped.",
            ),
        ]
        phone_spec = phone_specs[min(tab_index, len(phone_specs) - 1)]
        phone_cache_scope = (
            "phone",
            tab_index,
            debounced_filter,
            state.sort_results_az,
            state.scan_generation,
            id(active_progress),
            phone_view.phone,
            id(phone_view.metadata),
        )
        phone_slot = _build_result_list(
            phone_spec[0],
            phone_spec[1],
            phone_spec[2],
            _make_phone_card,
            debounced_filter,
            on_refresh=_refresh_results,
            visible_limit=visible_count,
            on_load_more=lambda: _load_more(len(phone_spec[0])),
            slot_prefix=f"results-p-{tab_index}",
            card_cache=card_cache_ref.current,
            cache_scope=phone_cache_scope,
            key_fn=_phone_row_key,
        )
        active_has_items = bool(phone_spec[0])
        tabs = ft.Tabs(
            selected_index=tab_index,
            length=4,
            on_change=lambda e: set_tab_index(e.control.selected_index),
            content=ft.Column(
                [
                    ft.TabBar(
                        tabs=[
                            ft.Tab(label=f"Registered ({len(registered_items)})"),
                            ft.Tab(label=f"Not Registered ({len(not_registered_items)})"),
                            ft.Tab(label=f"Errors ({len(phone_error_items)})"),
                            ft.Tab(label=f"Skipped ({len(skipped_items)})"),
                        ],
                        scrollable=False,
                        indicator_color=ft.Colors.PRIMARY,
                        label_color=ft.Colors.PRIMARY,
                        unselected_label_color=ft.Colors.with_opacity(
                            tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                        ),
                        label_padding=ft.Padding(
                            tokens.SPACE_LG,
                            tokens.SPACE_SM,
                            tokens.SPACE_LG,
                            tokens.SPACE_SM,
                        ),
                    ),
                    ft.TabBarView(
                        controls=[
                            phone_slot if tab_index == 0 else ft.Container(),
                            phone_slot if tab_index == 1 else ft.Container(),
                            phone_slot if tab_index == 2 else ft.Container(),
                            phone_slot if tab_index == 3 else ft.Container(),
                        ],
                        expand=True,
                    ),
                ],
                expand=True,
                spacing=0,
            ),
            expand=True,
        )
        stats_row = ft.Row(
            controls=[
                StatCard(
                    "Registered",
                    str(len(phone_view.registered)),
                    AppColors.SUCCESS,
                    on_click=lambda: set_tab_index(0),
                    selected=tab_index == 0,
                ),
                StatCard(
                    "Not Registered",
                    str(len(phone_view.not_registered)),
                    ft.Colors.with_opacity(tokens.OPACITY_DIM, ft.Colors.ON_SURFACE),
                    on_click=lambda: set_tab_index(1),
                    selected=tab_index == 1,
                    bgcolor=ft.Colors.TRANSPARENT,
                ),
                StatCard(
                    "Errors",
                    str(len(phone_view.errors)),
                    AppColors.WARNING,
                    on_click=lambda: set_tab_index(2),
                    selected=tab_index == 2,
                ),
                StatCard(
                    "Skipped",
                    str(len(phone_view.skipped)),
                    ft.Colors.PRIMARY,
                    on_click=lambda: set_tab_index(3),
                    selected=tab_index == 3,
                ),
            ],
            spacing=tokens.SPACE_SM,
            alignment=ft.MainAxisAlignment.SPACE_EVENLY,
        )
        if phone_view.is_cancelled:
            progress_label = (
                f"Cancelled — {phone_view.checked}/{phone_view.total} checks"
            )
        elif phone_view.checked == 0:
            # Initializing phase — stay here until the first check completes
            # (1/N); never show a frozen 0/N while waiting for it.
            progress_label = "Initializing..."
        else:
            pct = int(phone_view.checked / max(phone_view.total, 1) * 100)
            progress_label = (
                f"Checking {phone_view.checked}/{phone_view.total} platforms "
                f"({pct}%)..."
            )

        def cancel_callback(e):
            controller.cancel_phone_search()

        phone_meta_card = _phone_meta_card(phone_view.metadata)
    elif is_email_mode:
        if active_progress and hasattr(active_progress, "checked_modules"):
            email_dep_state = _email_progress_signature(active_progress)
            total = (
                active_progress.total_modules or 0
            ) or state.email_total_modules
            checked = active_progress.checked_modules
        else:
            email_dep_state = _email_fallback_signature(state)
            total = state.email_total_modules or len(state.email_results or [])
            checked = total if state.email_results else 0

        def _to_dict(r):
            if isinstance(r, dict):
                return dict(r)
            return {
                "name": r.name,
                "domain": r.domain,
                "method": r.method,
                "exists": r.exists,
                "rateLimit": r.rate_limit,
                "unavailable": r.unavailable,
                "frequent_rate_limit": r.frequent_rate_limit,
                "emailrecovery": r.email_recovery,
                "phoneNumber": r.phone_number,
                "others": r.others,
            }

        def _derive_email_lists():
            if active_progress and hasattr(active_progress, "checked_modules"):
                raw_f = [_to_dict(r) for r in active_progress.found]
                raw_nf = [_to_dict(r) for r in active_progress.not_found]
                raw_rl = [_to_dict(r) for r in active_progress.rate_limited]
                raw_un = [_to_dict(r) for r in active_progress.unavailable]
            else:
                all_email = list(state.email_results) if state.email_results else []
                raw_f = [
                    r
                    for r in all_email
                    if r.get("exists") and not r.get("rateLimit")
                ]
                raw_nf = [
                    r
                    for r in all_email
                    if not r.get("exists")
                    and not r.get("rateLimit")
                    and not r.get("unavailable")
                ]
                raw_rl = [
                    r
                    for r in all_email
                    if r.get("rateLimit") and not r.get("unavailable")
                ]
                raw_un = [r for r in all_email if r.get("unavailable")]

            # Apply only-found filter (method filtering was removed together
            # with the old email engine — UserScanner validators carry no
            # method metadata).
            only_found = getattr(state, "email_only_found", False)
            raw_nf = [] if only_found else raw_nf
            raw_rl = [] if only_found else raw_rl
            raw_un = [] if only_found else raw_un

            def _email_key(r):
                return f"{r.get('name', '')} {r.get('domain', '')}"

            found_f = _filter_by_name(raw_f, _email_key)
            not_found_f = _filter_by_name(raw_nf, _email_key)
            rate_f = _filter_by_name(raw_rl, _email_key)
            unavailable_f = _filter_by_name(raw_un, _email_key)

            # A-Z by platform name when the user keeps sorting on; otherwise
            # Maigret's own arrival order is preserved.
            if state.sort_results_az:
                for rows in (found_f, not_found_f, rate_f, unavailable_f):
                    rows.sort(
                        key=lambda r: (r.get("name") or "").lower()
                    )
            return raw_f, raw_nf, raw_rl, raw_un, found_f, not_found_f, rate_f, unavailable_f

        def _make_email_card(r, key):
            if r.get("exists"):
                status = "Claimed"
            elif r.get("rateLimit"):
                status = "Error"
            elif r.get("unavailable"):
                status = "Unavailable"
            else:
                status = "Available"
            return ResultCard(
                site_name=r.get("name", "unknown"),
                status=status,
                url_user=None,
                url_main=f"https://{r.get('domain', '')}" if r.get("domain") else None,
                on_tap=lambda item=r: _show_email_details(item),
                email_recovery=r.get("emailrecovery"),
                phone_number=r.get("phoneNumber"),
                others=r.get("others"),
                method=r.get("method", ""),
                rate_limit=r.get("rateLimit", False),
                frequent_rate_limit=r.get("frequent_rate_limit", False),
                show_status=False,
                key=key,
            )

        (
            raw_found,
            raw_not_found,
            raw_rate_limited,
            raw_unavailable,
            email_found_filtered,
            email_not_found_filtered,
            email_rate_limited_filtered,
            email_unavailable_filtered,
        ) = ft.use_memo(
            _derive_email_lists,
            [
                debounced_filter,
                state.sort_results_az,
                getattr(state, "email_only_found", False),
                state.scan_generation,
                id(active_progress),
                email_dep_state,
            ],
        )

        # Active-tab card list reuses unchanged ResultCard controls and
        # inline-ad slots; exactly one use_memo per branch keeps hook slots
        # aligned across email/phone/username switches.
        email_specs = [
            (
                email_found_filtered,
                "No registrations found",
                "No platforms matched this email address.",
            ),
            (
                email_not_found_filtered,
                "All found",
                "Every platform confirmed this email is registered.",
            ),
            (
                email_rate_limited_filtered,
                "No rate limits",
                "All checks completed without rate limiting.",
            ),
            (
                email_unavailable_filtered,
                "No unavailable platforms",
                "Every platform check is currently supported.",
            ),
        ]
        email_spec = email_specs[min(tab_index, len(email_specs) - 1)]
        email_cache_scope = (
            "email",
            tab_index,
            debounced_filter,
            state.sort_results_az,
            getattr(state, "email_only_found", False),
            state.scan_generation,
            id(active_progress),
            email_dep_state,
        )
        email_slot = _build_result_list(
            email_spec[0],
            email_spec[1],
            email_spec[2],
            _make_email_card,
            debounced_filter,
            on_refresh=_refresh_results,
            visible_limit=visible_count,
            on_load_more=lambda: _load_more(len(email_spec[0])),
            slot_prefix=f"results-e-{tab_index}",
            card_cache=card_cache_ref.current,
            cache_scope=email_cache_scope,
            key_fn=_email_row_key,
        )
        active_has_items = bool(email_spec[0])
        tabs = ft.Tabs(
            selected_index=tab_index,
            length=4,
            on_change=lambda e: set_tab_index(e.control.selected_index),
            content=ft.Column(
                [
                    ft.TabBar(
                        tabs=[
                            ft.Tab(label=f"Found ({len(email_found_filtered)})"),
                            ft.Tab(
                                label=f"Not Found ({len(email_not_found_filtered)})"
                            ),
                            ft.Tab(
                                label=f"Rate Limited ({len(email_rate_limited_filtered)})"
                            ),
                            ft.Tab(
                                label=f"Unavailable ({len(email_unavailable_filtered)})"
                            ),
                        ],
                        scrollable=False,
                        indicator_color=ft.Colors.PRIMARY,
                        label_color=ft.Colors.PRIMARY,
                        unselected_label_color=ft.Colors.with_opacity(
                            tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                        ),
                        label_padding=ft.Padding(
                            tokens.SPACE_LG,
                            tokens.SPACE_SM,
                            tokens.SPACE_LG,
                            tokens.SPACE_SM,
                        ),
                    ),
                    ft.TabBarView(
                        controls=[
                            email_slot if tab_index == 0 else ft.Container(),
                            email_slot if tab_index == 1 else ft.Container(),
                            email_slot if tab_index == 2 else ft.Container(),
                            email_slot if tab_index == 3 else ft.Container(),
                        ],
                        expand=True,
                    ),
                ],
                expand=True,
                spacing=0,
            ),
            expand=True,
        )
        stats_row = ft.Row(
            controls=[
                StatCard(
                    "Found",
                    str(len(raw_found)),
                    AppColors.SUCCESS,
                    on_click=lambda: set_tab_index(0),
                    selected=tab_index == 0,
                ),
                StatCard(
                    "Not Found",
                    str(len(raw_not_found)),
                    ft.Colors.with_opacity(tokens.OPACITY_DIM, ft.Colors.ON_SURFACE),
                    on_click=lambda: set_tab_index(1),
                    selected=tab_index == 1,
                    bgcolor=ft.Colors.TRANSPARENT,
                ),
                StatCard(
                    "Rate Ltd",
                    str(len(raw_rate_limited)),
                    AppColors.WARNING,
                    on_click=lambda: set_tab_index(2),
                    selected=tab_index == 2,
                ),
                StatCard(
                    "Unavail",
                    str(len(raw_unavailable)),
                    AppColors.ERROR,
                    on_click=lambda: set_tab_index(3),
                    selected=tab_index == 3,
                ),
            ],
            spacing=tokens.SPACE_SM,
            alignment=ft.MainAxisAlignment.SPACE_EVENLY,
        )
        if active_progress and getattr(active_progress, "is_cancelled", False):
            progress_label = f"Cancelled — {checked}/{total} checked"
        elif checked == 0:
            # Initializing phase — same rationale as the username branch:
            # stay here until the first check completes (1/N).
            progress_label = "Initializing..."
        else:
            pct = int(checked / max(total, 1) * 100)
            progress_label = f"Checking {checked}/{total} platforms ({pct}%)..."

        def cancel_callback(e):
            controller.cancel_email_search()

    else:

        def _make_username_card(r, key):
            status = getattr(r, "status", "Claimed")
            return ResultCard(
                site_name=getattr(r, "site_name", "unknown"),
                status=status,
                url_user=getattr(r, "url_user", None),
                url_main=getattr(r, "url_main", None),
                query_time=getattr(r, "query_time", None),
                on_tap=lambda item=r: _show_username_details(item),
                enrichment=state.enrichments.get(
                    getattr(r, "url_user", None) or getattr(r, "url_main", None) or "",
                    None,
                )
                if state.enrichments
                else None,
                tags=tuple(getattr(r, "tags", None) or ()),
                error_type=getattr(r, "error_type", None),
                error_hint=getattr(r, "error_hint", "") or "",
                protection=tuple(getattr(r, "protection", None) or ()),
                badge=getattr(r, "badge", "") or "",
                keyword_hit=bool(getattr(r, "keyword_hit", False)),
                confidence=getattr(r, "confidence", "") or "",
                target=getattr(r, "target", "") or "",
                primary_query=username_view.username or "",
                # The tab already states the status; only the mixed Errors tab
                # needs the per-row WAF/Error chip.
                show_status=tab_index == 2,
                key=key,
            )

        def _username_filter_key(r):
            parts = [
                getattr(r, "site_name", "") or "",
                getattr(r, "url_user", "") or "",
                getattr(r, "url_main", "") or "",
            ]
            t_list = getattr(r, "tags", None)
            if t_list:
                parts.extend(t_list)
            u_key = getattr(r, "url_user", None) or getattr(r, "url_main", None) or ""
            enrich = state.enrichments.get(u_key) if state.enrichments else None
            if enrich and isinstance(enrich, dict):
                # Every extracted value is searchable — no key list.
                from core.fields import iter_strings

                parts.extend(str(value) for value in iter_strings(enrich))
            return " ".join(parts)

        def _derive_username_lists():
            found = _filter_by_name(username_view.found, _username_filter_key)
            not_found = _filter_by_name(
                username_view.not_found, _username_filter_key
            )
            errors = _filter_by_name(username_view.errors, _username_filter_key)
            # A-Z by site name when the user keeps sorting on; otherwise keep
            # Maigret's own result order.
            if state.sort_results_az:
                for rows in (found, not_found, errors):
                    rows.sort(
                        key=lambda r: (
                            getattr(r, "site_name", "") or ""
                        ).lower()
                    )
            return found, not_found, errors

        found_items, notfound_items, error_items = ft.use_memo(
            _derive_username_lists,
            [
                debounced_filter,
                state.sort_results_az,
                state.enrichment_version,
                state.scan_generation,
                id(active_progress),
                len(username_view.found),
                len(username_view.not_found),
                len(username_view.errors),
            ],
        )
        total = username_view.total
        checked = username_view.checked

        _empty_title = "No matches" if debounced_filter else "No results yet"
        _empty_msg = (
            f'No results match "{debounced_filter}"'
            if debounced_filter
            else "Results will appear as the scan progresses."
        )
        username_lists = [found_items, notfound_items, error_items]
        active_username_items = username_lists[
            min(tab_index, len(username_lists) - 1)
        ]
        username_cache_scope = (
            "username",
            tab_index,
            debounced_filter,
            state.sort_results_az,
            state.scan_generation,
            id(active_progress),
            state.enrichment_version if tab_index == 0 else 0,
            username_view.username,
        )
        username_slot = _build_result_list(
            active_username_items,
            _empty_title,
            _empty_msg,
            _make_username_card,
            debounced_filter,
            on_refresh=_refresh_results,
            visible_limit=visible_count,
            on_load_more=lambda: _load_more(len(active_username_items)),
            slot_prefix=f"results-u-{tab_index}",
            card_cache=card_cache_ref.current,
            cache_scope=username_cache_scope,
            key_fn=_username_row_key,
        )
        active_has_items = bool(active_username_items)

        tabs = ft.Tabs(
            selected_index=tab_index,
            length=3,
            on_change=lambda e: set_tab_index(e.control.selected_index),
            content=ft.Column(
                [
                    ft.TabBar(
                        tabs=[
                            ft.Tab(label=f"Found ({len(found_items)})"),
                            ft.Tab(label=f"Not Found ({len(notfound_items)})"),
                            ft.Tab(label=f"Errors ({len(error_items)})"),
                        ],
                        scrollable=False,
                        indicator_color=ft.Colors.PRIMARY,
                        label_color=ft.Colors.PRIMARY,
                        unselected_label_color=ft.Colors.with_opacity(
                            tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                        ),
                        label_padding=ft.Padding(
                            tokens.SPACE_LG,
                            tokens.SPACE_SM,
                            tokens.SPACE_LG,
                            tokens.SPACE_SM,
                        ),
                    ),
                    ft.TabBarView(
                        controls=[
                            username_slot if tab_index == 0 else ft.Container(),
                            username_slot if tab_index == 1 else ft.Container(),
                            username_slot if tab_index == 2 else ft.Container(),
                        ],
                        expand=True,
                    ),
                ],
                expand=True,
                spacing=0,
            ),
            expand=True,
        )
        stats_row = ft.Row(
            controls=[
                StatCard(
                    "Found",
                    str(len(username_view.found)),
                    AppColors.SUCCESS,
                    on_click=lambda: set_tab_index(0),
                    selected=tab_index == 0,
                ),
                StatCard(
                    "Not Found",
                    str(len(username_view.not_found)),
                    ft.Colors.with_opacity(tokens.OPACITY_DIM, ft.Colors.ON_SURFACE),
                    on_click=lambda: set_tab_index(1),
                    selected=tab_index == 1,
                    bgcolor=ft.Colors.TRANSPARENT,
                ),
                StatCard(
                    "Errors",
                    str(len(username_view.errors)),
                    AppColors.WARNING,
                    on_click=lambda: set_tab_index(2),
                    selected=tab_index == 2,
                ),
                StatCard(
                    "Total",
                    str(total),
                    ft.Colors.PRIMARY,
                ),
            ],
            spacing=tokens.SPACE_SM,
            alignment=ft.MainAxisAlignment.SPACE_EVENLY,
        )
        if username_view.is_cancelled:
            progress_label = f"Cancelled — {checked}/{total} checked"
        elif checked == 0:
            # Initializing phase — stay in this state until the first site
            # check completes (1/N). The engine total can be known before any
            # result arrives, so switch on checked, not on the denominator.
            progress_label = "Initializing..."
        else:
            pct = int(checked / max(total, 1) * 100)
            progress_label = f"Checking {checked}/{total} sites ({pct}%)..."

        def cancel_callback(e):
            controller.cancel_search()

    stats_card = ft.Container(
        content=stats_row,
        padding=tokens.SPACE_MD,
        border_radius=tokens.RADIUS_LG,
        bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST,
        border=ft.Border.all(
            width=1,
            color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
        ),
        margin=ft.Margin(
            tokens.SPACE_XL, tokens.SPACE_MD, tokens.SPACE_XL, tokens.SPACE_SM
        ),
    )
    filter_hint = (
        "Filter by platform, category, or metadata..."
        if is_phone_mode
        else (
            "Filter by platform, domain, or recovery hint..."
            if is_email_mode
            else "Filter by network, domain, tag, or name..."
        )
    )
    filter_field = ft.TextField(
        text_input_action=ft.TextInputAction.SEARCH,
        value=filter_query,
        hint_text=filter_hint,
        prefix_icon=ft.Icons.FILTER_LIST_ROUNDED,
        bgcolor=ft.Colors.SURFACE,
        filled=True,
        on_change=lambda e: set_filter_query(e.control.value),
        text_size=tokens.FONT_SM,
        content_padding=tokens.SPACE_SM,
        height=44,
    )

    def _open_confidence_help(_e=None):
        try:
            show_confidence_help()
        except Exception:
            logger.debug("Confidence help dialog failed", exc_info=True)

    filter_content: Control = filter_field
    if not is_email_mode and not is_phone_mode:
        filter_content = ft.Row(
            controls=[
                ft.Container(content=filter_field, expand=True),
                ft.IconButton(
                    icon=ft.Icons.INFO_OUTLINE_ROUNDED,
                    icon_size=20,
                    icon_color=AppColors.PRIMARY,
                    tooltip="What do confidence levels mean?",
                    on_click=_open_confidence_help,
                ),
            ],
            spacing=tokens.SPACE_XS,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
    filter_box = ft.Container(
        content=filter_content,
        padding=ft.Padding(
            left=tokens.SPACE_XL,
            right=tokens.SPACE_XL,
            top=tokens.SPACE_XS,
            bottom=tokens.SPACE_SM,
        ),
    )
    progress_section = ft.Container(width=0, height=0)
    if is_running and active_progress:
        # Indeterminate (value=None) for the whole Initializing phase — the
        # same continuously-filling animation the ActiveScanBanner shows.
        # Only once the first check completes (1/N) switch to the determinate
        # 0..1 fraction.
        if checked == 0:
            progress_val = None
        elif total > 0:
            progress_val = checked / total
        else:
            progress_val = None
        progress_section = ft.Container(
            content=ft.Column(
                controls=[
                    ft.ProgressBar(
                        value=progress_val,
                        color=ft.Colors.PRIMARY,
                        bgcolor=ft.Colors.with_opacity(
                            tokens.OPACITY_LIGHT, ft.Colors.PRIMARY
                        ),
                        height=tokens.PROGRESS_BAR_HEIGHT,
                    ),
                    ft.Row(
                        controls=[
                            ft.Text(
                                progress_label,
                                size=tokens.FONT_SM,
                                color=ft.Colors.with_opacity(
                                    tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                                ),
                            ),
                            ft.Container(expand=True),
                            ft.TextButton(
                                content=ft.Text(
                                    "Cancel",
                                    size=tokens.FONT_SM,
                                    color=AppColors.ERROR,
                                    weight=ft.FontWeight.W_600,
                                ),
                                on_click=cancel_callback,
                            ),
                        ]
                    ),
                ],
                spacing=tokens.SPACE_XS,
            ),
            padding=ft.Padding(
                left=tokens.SPACE_XL,
                right=tokens.SPACE_XL,
                top=tokens.SPACE_SM,
                bottom=0,
            ),
        )

    recursion_note = ft.Container(width=0, height=0)
    if (
        not is_email_mode
        and not is_phone_mode
        and state.recursive_search
        and (is_running or username_view.checked)
    ):
        candidates = list(getattr(state, "recursive_candidates", None) or [])
        secondary = int(state.recursive_targets or 0) or len(candidates)
        if is_running:
            note = "Recursive: collecting discovered IDs…"
            note_color = ft.Colors.ON_SURFACE_VARIANT
        elif secondary:
            note = f"Recursive: {secondary} discovered ID(s) ready to review"
            note_color = AppColors.SUCCESS
        else:
            note = "Recursive: no new IDs found in this scan"
            note_color = ft.Colors.ON_SURFACE_VARIANT
        note_controls: list[ft.Control] = [
            ft.Icon(ft.Icons.SYNC_ALT_ROUNDED, size=14, color=note_color),
            ft.Text(
                note,
                size=tokens.FONT_XS,
                color=note_color,
                no_wrap=False,
                expand=True,
            ),
        ]
        if secondary and not is_running:
            review = getattr(controller, "show_recursive_pivots", None)
            if callable(review):
                note_controls.append(
                    ft.TextButton(
                        "Review",
                        on_click=lambda _e: review(),
                    )
                )
        recursion_note = ft.Container(
            content=ft.Row(
                note_controls,
                spacing=tokens.SPACE_SM,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            padding=ft.Padding(
                tokens.SPACE_XL, 0, tokens.SPACE_XL, tokens.SPACE_XS
            ),
        )

    controls = [
        progress_section,
        phone_meta_card,
        recursion_note,
        stats_card,
        filter_box,
        tabs,
    ]
    if not active_has_items:
        # Empty / loading / no-match states keep one pinned Small ad.
        controls.append(build_native_ad(size="small"))
    return ft.Column(
        controls=controls,
        expand=True,
        spacing=0,
    )
