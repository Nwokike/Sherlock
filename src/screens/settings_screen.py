"""SettingsScreen — search parameters, theme, and database updates.

@ft.component — reads/writes observable state via AppStateCtx.
Premium settings with grouped cards, modern switches, and clear hierarchy.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from functools import lru_cache

import flet as ft
from flet import Control

from components.app_header import AppHeader
from components.brand_icon import app_icon_image
from components.loud_consent import confirm_loud_checks
from components.multi_select_field import multi_select_field
from components.native_ad import build_native_ad
from components.pill_dropdown import pill_dropdown
from components.section_header import SectionHeader
from core import tokens
from core.constants import (
    APP_NAME,
    CONTACT_EMAIL,
    EMAIL_CONCURRENCY_RANGE,
    EMAIL_FINGERPRINTS,
    EMAIL_TIMEOUT_RANGE,
    GITHUB_REPO_URL,
    KIRI_APPS_PLAY_URL,
    KIRI_APPS_URL,
    MAX_CONNECTIONS_RANGE,
    PHONE_CONCURRENCY_RANGE,
    PHONE_TIMEOUT_RANGE,
    PLAY_STORE_URL,
    PRIVACY_POLICY_URL,
    REQUEST_TIMEOUT_RANGE,
    SCAN_DEPTHS,
    STORAGE_AI_MODEL,
    STORAGE_AUTO_DISABLE,
    STORAGE_CHECK_DOMAINS,
    STORAGE_CLOUDFLARE_URL,
    STORAGE_COOKIES_PATH,
    STORAGE_DEEP_ENRICH,
    STORAGE_DNS_RESOLVER,
    STORAGE_EMAIL_ALLOW_LOUD,
    STORAGE_EMAIL_CATEGORIES,
    STORAGE_EMAIL_CONCURRENCY,
    STORAGE_EMAIL_CROSS_EMAILS,
    STORAGE_EMAIL_CROSS_LINKS,
    STORAGE_EMAIL_CROSS_SCAN,
    STORAGE_EMAIL_FINGERPRINT,
    STORAGE_EMAIL_MODULES,
    STORAGE_EMAIL_ONLY_FOUND,
    STORAGE_EMAIL_PDF_MEDIA,
    STORAGE_EMAIL_RETRY,
    STORAGE_EMAIL_TIMEOUT,
    STORAGE_ENRICHMENT_MODE,
    STORAGE_EXCLUDE_TAGS,
    STORAGE_EXCLUSIONS,
    STORAGE_EXTRACT_INFO,
    STORAGE_I2P_PROXY,
    STORAGE_IGNORE_IDS,
    STORAGE_INCLUDE_TAGS,
    STORAGE_LOCAL_DB,
    STORAGE_MANIFEST,
    STORAGE_MAX_CONNECTIONS,
    STORAGE_NSFW,
    STORAGE_PERMUTE,
    STORAGE_PHONE_CATEGORIES,
    STORAGE_PHONE_CONCURRENCY,
    STORAGE_PHONE_MODULES,
    STORAGE_PHONE_REGION,
    STORAGE_PHONE_TIMEOUT,
    STORAGE_PROXY_POOL,
    STORAGE_PROXY_URL,
    STORAGE_RECURSIVE_SEARCH,
    STORAGE_RETRIES,
    STORAGE_SCAN_DEPTH,
    STORAGE_SEARCH_KEYWORDS,
    STORAGE_SORT_AZ,
    STORAGE_THEME,
    STORAGE_TIMEOUT,
    TERMS_OF_SERVICE_URL,
    clamp_range,
)
from core.logger_handler import get_telemetry_snapshot, in_memory_log_handler
from core.notify import show_snack
from core.platform_services import clipboard
from core.theme import AppColors
from state.app_state import AppStateCtx
from state.controller_ctx import ControllerMethodsCtx

logger = logging.getLogger("SettingsScreen")


def _canonical_selection(options: list[str], values) -> list[str]:
    """Map saved values to the installed option spelling, case-insensitively.

    Older builds stored lowercase categories/labels; the picker checkboxes
    need the exact installed option, while scans already compare lowercased.
    """
    lookup = {option.lower(): option for option in options}
    return [
        lookup.get(str(value).strip().lower(), str(value).strip())
        for value in (values or [])
        if str(value).strip()
    ]


def _selected_segment(control, default: str) -> str:
    """Read the selected SegmentedButton value across Flet 1.1/1.2 shapes.

    Flet 1.2 changed ``SegmentedButton.selected`` from a list sent by Python
    to a client-updated ``set[str]``; indexing ``[0]`` now raises TypeError.
    """
    selected = getattr(control, "selected", None)
    if isinstance(selected, str):
        return selected or default
    if selected:
        try:
            value = next(iter(selected))
        except TypeError:
            return default
        return str(value) if value is not None else default
    return default


@lru_cache(maxsize=1)
def _phone_region_choices() -> tuple[list[str], dict[str, str]]:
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


def _setting_row(
    icon: ft.IconData,
    title: str,
    subtitle: str,
    trailing: Control | None = None,
    *,
    stacked: bool | None = None,
    value: str | None = None,
    on_tap=None,
) -> ft.Container:
    """Settings row: icon, title, subtitle, optional live value + control.

    Mirrors Proot's row: on a narrow page (or phone width) the trailing value
    and control move to a second, indented line; `on_tap` makes the whole row
    tappable. `stacked=None` auto-detects the page width.
    """
    if stacked is None:
        try:
            from flet import context

            page_ctx = context.page
        except Exception:
            page_ctx = None
        from core.layout import is_narrow

        stacked = is_narrow(page_ctx)

    icon_box = ft.Container(
        content=ft.Icon(
            icon,
            size=tokens.ICON_MD,
            color=ft.Colors.ON_SURFACE_VARIANT,
        ),
        width=tokens.ICON_BACKDROP,
        height=tokens.ICON_BACKDROP,
        border_radius=tokens.ICON_BACKDROP_RADIUS,
        bgcolor=ft.Colors.with_opacity(tokens.OPACITY_LIGHT, ft.Colors.ON_SURFACE),
        alignment=ft.Alignment.CENTER,
    )
    text_col = ft.Column(
        controls=[
            ft.Text(
                title,
                size=tokens.FONT_MD,
                weight=ft.FontWeight.W_500,
            ),
            ft.Text(
                subtitle,
                size=tokens.FONT_XS,
                color=ft.Colors.with_opacity(tokens.OPACITY_DIM, ft.Colors.ON_SURFACE),
            ),
        ],
        spacing=tokens.SPACE_XXS,
        expand=True,
    )

    tail_controls: list[Control] = []
    if value is not None:
        tail_controls.append(
            ft.Text(
                value,
                size=tokens.FONT_XS,
                color=ft.Colors.ON_SURFACE,
                text_align=ft.TextAlign.RIGHT,
                no_wrap=False,
            )
        )
    if trailing is not None:
        tail_controls.append(trailing)
    if on_tap is not None and trailing is None and value is None:
        tail_controls.append(
            ft.Icon(
                ft.Icons.CHEVRON_RIGHT_ROUNDED,
                size=tokens.ICON_SM,
                color=ft.Colors.ON_SURFACE_VARIANT,
            )
        )

    stretches = isinstance(trailing, (ft.Slider, ft.SegmentedButton))
    tail_row = (
        ft.Row(
            controls=tail_controls,
            spacing=tokens.SPACE_XS,
            tight=True,
            alignment=ft.MainAxisAlignment.END,
        )
        if tail_controls
        else None
    )

    if stacked:
        trailing_line = ft.Row(
            controls=[
                ft.Container(width=tokens.ICON_BACKDROP + tokens.SPACE_MD),
                (
                    ft.Row(controls=[tail_row], expand=True)
                    if stretches and tail_row is not None
                    else (tail_row or ft.Container(width=0))
                ),
            ],
            spacing=0,
        )
        content: Control = ft.Column(
            controls=[
                ft.Row(
                    controls=[icon_box, text_col],
                    spacing=tokens.SPACE_MD,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                trailing_line,
            ],
            spacing=tokens.SPACE_XS,
        )
    else:
        content = ft.Row(
            controls=[icon_box, text_col, *(tail_controls or [])],
            spacing=tokens.SPACE_MD,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

    return ft.Container(
        content=content,
        padding=ft.Padding(
            left=tokens.SPACE_LG,
            right=tokens.SPACE_LG,
            top=tokens.SPACE_MD,
            bottom=tokens.SPACE_MD,
        ),
        on_click=on_tap,
        ink=on_tap is not None,
    )


def _router_status_line(state) -> str:
    """Honest, never-alarming router status (Colab wording)."""
    status = str(getattr(state, "ai_router_status", "") or "")
    port = getattr(state, "ai_router_port", None)
    if status == "ready" and port:
        return f"Running on 127.0.0.1:{port} — replies are being served."
    if status == "ready":
        return "Running — replies are being served."
    if status == "stopped":
        return "The local model router stopped. It restarts automatically."
    if status == "unavailable":
        return "No local model router is running. It starts automatically."
    if status == "starting":
        return "Looking for a local model router…"
    return "Router status unknown."


def _settings_card(controls: list[Control]) -> ft.Container:
    """Grouped settings card with Material 3 surface."""
    return ft.Container(
        content=ft.Column(controls=controls, spacing=0),
        margin=ft.Margin(tokens.SPACE_XL, 0, tokens.SPACE_XL, tokens.SPACE_SM),
        border_radius=tokens.RADIUS_LG,
        bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST,
        border=ft.Border.all(
            width=1,
            color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
        ),
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
    )


@ft.component
def SettingsScreen(banner: Control | None = None) -> Control:
    state = ft.use_context(AppStateCtx)
    controller = ft.use_context(ControllerMethodsCtx)
    from flet import context

    try:
        page = context.page
    except Exception:
        page = None

    is_mobile = bool(page and hasattr(page, "platform") and page.platform.is_mobile())
    sample_choice, set_sample_choice = ft.use_state("25")

    async def _on_theme_change(val: str):
        if val == "system":
            new_mode = ft.ThemeMode.SYSTEM
        elif val == "light":
            new_mode = ft.ThemeMode.LIGHT
        else:
            new_mode = ft.ThemeMode.DARK
        page.theme_mode = new_mode
        state.theme_mode = new_mode
        from services.storage_service import get_storage

        storage = get_storage(page)
        await storage.set(STORAGE_THEME, val)
        await storage.flush()
        try:
            page.update()
        except Exception:
            pass

    def _create_theme_card(mode: str, label: str, icon: str):
        curr_mode = (
            page.theme_mode
            if page and hasattr(page, "theme_mode")
            else state.theme_mode
        )
        is_sel = (
            (mode == "dark" and curr_mode == ft.ThemeMode.DARK)
            or (mode == "light" and curr_mode == ft.ThemeMode.LIGHT)
            or (
                mode == "system"
                and (curr_mode == ft.ThemeMode.SYSTEM or curr_mode is None)
            )
        )
        return ft.Container(
            content=ft.Row(
                [
                    ft.Icon(
                        icon,
                        color=AppColors.PRIMARY
                        if is_sel
                        else ft.Colors.ON_SURFACE_VARIANT,
                        size=tokens.ICON_SM,
                    ),
                    ft.Text(
                        label,
                        size=tokens.FONT_SM,
                        weight=ft.FontWeight.W_600 if is_sel else ft.FontWeight.NORMAL,
                        color=AppColors.PRIMARY if is_sel else ft.Colors.ON_SURFACE,
                        font_family="Outfit",
                    ),
                ],
                alignment=ft.MainAxisAlignment.CENTER,
                spacing=6,
            ),
            padding=ft.Padding(8, 8, 8, 8),
            border_radius=tokens.RADIUS_SM,
            border=ft.Border.all(
                1.5 if is_sel else 1,
                AppColors.PRIMARY
                if is_sel
                else ft.Colors.with_opacity(0.12, ft.Colors.ON_SURFACE),
            ),
            bgcolor=(
                ft.Colors.with_opacity(0.10, AppColors.PRIMARY)
                if is_sel
                else ft.Colors.TRANSPARENT
            ),
            expand=True,
            ink=True,
            on_click=lambda e, m=mode: asyncio.create_task(_on_theme_change(m)),
            animate=ft.Animation(tokens.ANIM_FAST, "easeOut"),
        )

    def _toggle_nsfw(val: bool):
        state.nsfw_enabled = val
        asyncio.create_task(_persist(STORAGE_NSFW, "true" if val else "false"))
        _prune_email_scope()
        if controller.refresh_sites:
            asyncio.create_task(controller.refresh_sites())

    def _toggle_exclusions(val: bool):
        state.ignore_exclusions = val
        asyncio.create_task(_persist(STORAGE_EXCLUSIONS, "true" if val else "false"))
        if controller.refresh_sites:
            asyncio.create_task(controller.refresh_sites())

    def _toggle_local_db(val: bool):
        state.use_local_db = val
        asyncio.create_task(_persist(STORAGE_LOCAL_DB, "true" if val else "false"))
        if controller.refresh_sites:
            asyncio.create_task(controller.refresh_sites())

    def _on_manifest_change(val: str):
        state.custom_manifest = val
        asyncio.create_task(_persist(STORAGE_MANIFEST, val))
        # refresh_sites is debounced via AppController — not per-keystroke.

    def _on_manifest_submit(e):
        val = e.control.value.strip() if e.control.value else ""
        state.custom_manifest = val
        asyncio.create_task(_persist(STORAGE_MANIFEST, val))
        if controller.refresh_sites:
            asyncio.create_task(controller.refresh_sites())

    def _on_timeout_change(val: str):
        state.timeout = clamp_range(int(val), REQUEST_TIMEOUT_RANGE)
        asyncio.create_task(_persist(STORAGE_TIMEOUT, str(state.timeout)))

    def _on_email_timeout_change(val: str):
        state.email_timeout = clamp_range(int(val), EMAIL_TIMEOUT_RANGE)
        asyncio.create_task(_persist(STORAGE_EMAIL_TIMEOUT, str(state.email_timeout)))

    def _on_email_concurrency_change(val: str):
        # Persist exactly what the slider shows — no silent clamp mismatch.
        state.email_concurrency = clamp_range(int(val), EMAIL_CONCURRENCY_RANGE)
        asyncio.create_task(
            _persist(STORAGE_EMAIL_CONCURRENCY, str(state.email_concurrency))
        )

    def _toggle_email_only_found(val: bool):
        state.email_only_found = val
        asyncio.create_task(
            _persist(STORAGE_EMAIL_ONLY_FOUND, "true" if val else "false")
        )

    def _on_email_fingerprint(val: str):
        state.email_fingerprint = val
        asyncio.create_task(_persist(STORAGE_EMAIL_FINGERPRINT, val))

    def _toggle_email_retry(val: bool):
        state.email_retry_failed = bool(val)
        asyncio.create_task(
            _persist(STORAGE_EMAIL_RETRY, "true" if val else "false")
        )

    def _prune_email_scope():
        """Drop saved choices that the current loud/NSFW gates made inactive."""
        from services import user_scanner_email

        active_modules = {
            name.lower(): name
            for name in user_scanner_email.module_names(
                bool(getattr(state, "nsfw_enabled", True)),
                bool(getattr(state, "email_allow_loud", False)),
            )
        }
        modules = [
            active_modules[str(name).lower()]
            for name in (getattr(state, "email_modules", None) or [])
            if str(name).lower() in active_modules
        ]
        if modules != list(getattr(state, "email_modules", None) or []):
            state.email_modules = modules
            asyncio.create_task(_persist(STORAGE_EMAIL_MODULES, ",".join(modules)))

        active_categories = {
            name.lower(): name
            for name in user_scanner_email.category_names(
                bool(getattr(state, "nsfw_enabled", True)),
                bool(getattr(state, "email_allow_loud", False)),
            )
        }
        categories = [
            active_categories[str(name).lower()]
            for name in (getattr(state, "email_categories", None) or [])
            if str(name).lower() in active_categories
        ]
        if categories != list(getattr(state, "email_categories", None) or []):
            state.email_categories = categories
            asyncio.create_task(
                _persist(STORAGE_EMAIL_CATEGORIES, ",".join(categories))
            )

    def _toggle_email_loud(val: bool, control=None):
        def _apply(enabled: bool):
            state.email_allow_loud = enabled
            _prune_email_scope()
            asyncio.create_task(
                _persist(
                    STORAGE_EMAIL_ALLOW_LOUD, "true" if enabled else "false"
                )
            )

        def _cancel():
            if control is not None:
                control.value = False
                try:
                    control.update()
                except Exception:
                    pass

        if val and not state.email_allow_loud:
            if page is None:
                _cancel()
                return
            confirm_loud_checks(page, lambda: _apply(True), _cancel)
            return
        _apply(bool(val))

    def _on_email_categories(val):
        items = [str(item).strip() for item in (val or []) if str(item).strip()]
        state.email_categories = items
        asyncio.create_task(_persist(STORAGE_EMAIL_CATEGORIES, ",".join(items)))

    def _on_email_modules(val):
        items = [str(item).strip() for item in (val or []) if str(item).strip()]
        state.email_modules = items
        asyncio.create_task(_persist(STORAGE_EMAIL_MODULES, ",".join(items)))

    def _toggle_email_cross_scan(val: bool):
        state.email_cross_scan = bool(val)
        asyncio.create_task(
            _persist(STORAGE_EMAIL_CROSS_SCAN, "true" if val else "false")
        )

    def _on_email_cross_links(val: str):
        state.email_cross_links = val
        asyncio.create_task(_persist(STORAGE_EMAIL_CROSS_LINKS, val))

    def _on_email_cross_emails(val: str):
        state.email_cross_emails = val
        asyncio.create_task(_persist(STORAGE_EMAIL_CROSS_EMAILS, val))

    def _toggle_email_pdf_media(val: bool):
        state.email_pdf_media = bool(val)
        asyncio.create_task(
            _persist(STORAGE_EMAIL_PDF_MEDIA, "true" if val else "false")
        )

    def _on_phone_timeout_change(val: str):
        state.phone_timeout = clamp_range(int(val), PHONE_TIMEOUT_RANGE)
        asyncio.create_task(
            _persist(STORAGE_PHONE_TIMEOUT, str(state.phone_timeout))
        )

    def _on_phone_concurrency_change(val: str):
        state.phone_concurrency = clamp_range(int(val), PHONE_CONCURRENCY_RANGE)
        asyncio.create_task(
            _persist(STORAGE_PHONE_CONCURRENCY, str(state.phone_concurrency))
        )

    def _on_phone_region(val: str):
        state.phone_region = (val or "").strip().upper()
        asyncio.create_task(_persist(STORAGE_PHONE_REGION, state.phone_region))

    def _on_phone_categories_change(val):
        items = [str(item).strip() for item in (val or []) if str(item).strip()]
        state.phone_categories = items
        asyncio.create_task(
            _persist(STORAGE_PHONE_CATEGORIES, ",".join(items))
        )

    def _on_phone_modules_change(val):
        items = [str(item).strip() for item in (val or []) if str(item).strip()]
        state.phone_modules = items
        asyncio.create_task(_persist(STORAGE_PHONE_MODULES, ",".join(items)))

    def _on_proxy_change(val: str):
        cleaned = val.strip()
        if cleaned and not any(
            cleaned.lower().startswith(p)
            for p in ("http://", "https://", "socks5://", "socks5h://")
        ):
            show_snack(
                page,
                "Invalid proxy URL. Please use http://, https://, or socks5://",
                bgcolor=AppColors.WARNING,
            )
            return
        state.proxy_url = cleaned
        asyncio.create_task(_persist(STORAGE_PROXY_URL, cleaned))

    def _on_proxy_pool_change(val: str):
        items = [
            item.strip()
            for item in (val or "").replace("\n", ",").split(",")
            if item.strip()
        ]
        bad = [
            item
            for item in items
            if not item.lower().startswith(
                ("http://", "https://", "socks5://", "socks5h://")
            )
        ]
        if bad:
            show_snack(
                page,
                f"Invalid proxy in pool: {bad[0]} — use http://, https://, or socks5://",
                bgcolor=AppColors.WARNING,
            )
            return
        state.proxy_pool = items
        asyncio.create_task(_persist(STORAGE_PROXY_POOL, ",".join(items)))

    def _on_enrichment_mode_change(val: str):
        state.enrichment_mode = val
        asyncio.create_task(_persist(STORAGE_ENRICHMENT_MODE, val))

    def _on_keywords_change(val: str):
        cleaned = (val or "").strip()
        state.search_keywords = cleaned
        asyncio.create_task(_persist(STORAGE_SEARCH_KEYWORDS, cleaned))

    def _on_deep_enrich_change(val: bool):
        state.deep_enrich = bool(val)
        asyncio.create_task(
            _persist(STORAGE_DEEP_ENRICH, "true" if val else "false")
        )
        _guard_recursive_support()

    def _on_cookies_change(val: str):
        cleaned = (val or "").strip()
        state.cookies_path = cleaned
        asyncio.create_task(_persist(STORAGE_COOKIES_PATH, cleaned))

    def _on_i2p_change(val: str):
        cleaned = (val or "").strip()
        state.i2p_proxy = cleaned
        asyncio.create_task(_persist(STORAGE_I2P_PROXY, cleaned))

    def _on_check_domains_change(val: bool):
        state.check_domains = bool(val)
        asyncio.create_task(
            _persist(STORAGE_CHECK_DOMAINS, "true" if val else "false")
        )

    def _on_cloudflare_change(val: str):
        state.cloudflare_bypass_url = (val or "").strip()
        asyncio.create_task(
            _persist(STORAGE_CLOUDFLARE_URL, state.cloudflare_bypass_url)
        )

    def _toggle_permute(val: bool):
        state.permute_usernames = bool(val)
        asyncio.create_task(_persist(STORAGE_PERMUTE, "true" if val else "false"))

    def _on_list_setting(val: str, attr: str, key: str):
        items = [item.strip() for item in (val or "").split(",") if item.strip()]
        setattr(state, attr, items)
        asyncio.create_task(_persist(key, ",".join(items)))
        if attr in ("include_tags", "exclude_tags") and controller.refresh_sites:
            # Tag filters change the site dictionary; reload it like depth.
            asyncio.create_task(controller.refresh_sites())

    def _toggle_sort_az(val: bool):
        state.sort_results_az = bool(val)
        asyncio.create_task(_persist(STORAGE_SORT_AZ, "true" if val else "false"))

    def _toggle_auto_disable(val: bool):
        state.auto_disable_unhealthy = bool(val)
        asyncio.create_task(
            _persist(STORAGE_AUTO_DISABLE, "true" if val else "false")
        )

    def _on_ai_model(val: str):
        state.ai_model = (val or "").strip()
        asyncio.create_task(_persist(STORAGE_AI_MODEL, state.ai_model))

    async def _refresh_ai_models(_e=None):
        models = await controller.fetch_ai_models()
        if models:
            show_snack(
                page,
                f"{len(models)} model(s) available",
                bgcolor=AppColors.SUCCESS,
            )
        else:
            show_snack(
                page,
                "The router has not reported any models yet.",
                bgcolor=AppColors.WARNING,
            )

    async def _import_targets(_e=None):
        from core.platform_services import file_picker

        files = await file_picker().pick_files(
            dialog_title="Import identifiers",
            file_type=ft.FilePickerFileType.CUSTOM,
            allowed_extensions=["txt", "csv"],
            with_data=True,
        )
        if not files:
            return
        picked = files[0]
        raw = picked.bytes
        if not raw and picked.path:
            from pathlib import Path

            raw = Path(picked.path).read_bytes()
        if not raw:
            show_snack(page, "That file is empty.", bgcolor=AppColors.WARNING)
            return
        entries = []
        for line in raw.decode("utf-8", "replace").splitlines():
            value = line.strip()
            if not value or value.startswith("#"):
                continue
            # Maigret input files accept `id_type:value`; the app's primary
            # scan is username, so keep the value side.
            if ":" in value:
                prefix, candidate = value.split(":", 1)
                if prefix in {"username", "email"}:
                    value = candidate.strip()
            if value:
                entries.append(value)
        if not entries:
            show_snack(
                page, "No identifiers found in that file.", bgcolor=AppColors.WARNING
            )
            return
        await controller.start_search(",".join(entries))
        if controller.show_results:
            controller.show_results()
        show_snack(
            page,
            f"Scanning {len(entries)} identifier(s) from {picked.name}",
            bgcolor=AppColors.SUCCESS,
        )

    async def _run_database_update(_e=None):
        show_snack(page, "Downloading the latest site database…")
        if not controller.update_database:
            return
        result = await controller.update_database()
        if result.get("error"):
            show_snack(
                page,
                f"Database update failed: {result['error']}",
                bgcolor=AppColors.ERROR,
                duration=10000,
            )

    async def _open_database_stats(_e=None):
        if not controller.database_stats:
            return
        stats = await controller.database_stats()
        if not stats:
            show_snack(page, "Database statistics unavailable.", bgcolor=AppColors.ERROR)
            return
        dlg = ft.AlertDialog(
            title=ft.Text(
                "Maigret Database Statistics",
                size=tokens.FONT_MD,
                weight=ft.FontWeight.BOLD,
                color=AppColors.PRIMARY,
            ),
            content=ft.Container(
                content=ft.Column(
                    [
                        ft.Markdown(
                            stats,
                            selectable=True,
                            extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,
                        )
                    ],
                    scroll=ft.ScrollMode.AUTO,
                    expand=True,
                ),
                width=min(520, max(300, (getattr(page, "width", 0) or 420) - 48)),
                height=440,
                padding=ft.Padding(
                    tokens.SPACE_SM, 0, tokens.SPACE_SM, 0
                ),
            ),
            actions=[ft.TextButton("Close", on_click=lambda e: page.pop_dialog())],
        )
        page.show_dialog(dlg)

    def _show_health_report(summary: dict):
        if not page:
            return
        details = summary.get("details") or []
        if not details:
            show_snack(page, "All probed sites passed.", bgcolor=AppColors.SUCCESS)
            return
        rows = []
        for item in details:
            issues = "; ".join(item.get("issues") or [])
            recs = "; ".join(item.get("recommendations") or [])
            rows.append(
                ft.Container(
                    content=ft.Column(
                        [
                            ft.Text(
                                item.get("site", "?"),
                                size=tokens.FONT_SM,
                                weight=ft.FontWeight.W_600,
                            ),
                            ft.Text(issues, size=tokens.FONT_XS),
                            ft.Text(
                                f"→ {recs}",
                                size=tokens.FONT_XS,
                                color=AppColors.PRIMARY,
                            )
                            if recs
                            else ft.Container(height=0),
                        ],
                        spacing=2,
                    ),
                    padding=ft.Padding(0, tokens.SPACE_XS, 0, tokens.SPACE_XS),
                )
            )
        dlg = ft.AlertDialog(
            title=ft.Text(
                f"DB Health · {summary.get('ok', 0)}/{summary.get('sample', 0)} OK",
                size=tokens.FONT_MD,
                weight=ft.FontWeight.BOLD,
                color=AppColors.PRIMARY,
            ),
            content=ft.Container(
                content=ft.ListView(rows, spacing=0, expand=True),
                width=360,
                height=380,
            ),
            actions=[
                ft.TextButton("Close", on_click=lambda e: page.pop_dialog()),
            ],
        )
        page.show_dialog(dlg)

    async def _run_db_health_check(e=None):
        size = None if sample_choice == "All" else int(sample_choice)
        label = "all enabled sites" if size is None else f"{size} random sites"
        show_snack(page, f"DB health: probing {label}…")
        try:
            if controller.run_db_health:
                summary = await controller.run_db_health(size)
                if summary and not summary.get("error"):
                    _show_health_report(summary)
        except Exception as exc:
            # Fire-and-forget tasks eat exceptions — never let this die
            # silently (owner saw exactly that on device).
            logger.exception("DB health check crashed")
            show_snack(
                page, f"DB health failed: {exc}", bgcolor=AppColors.ERROR, duration=8000
            )

    def _on_scan_depth_change(val: str):
        state.scan_depth = val
        asyncio.create_task(_persist(STORAGE_SCAN_DEPTH, val))
        asyncio.create_task(controller.refresh_sites())

    def _toggle_recursive_search(val: bool):
        if val and not (state.extract_info or state.deep_enrich):
            show_snack(
                page,
                "Recursive search needs Parse or Deep Enrichment — enable one first.",
                bgcolor=AppColors.WARNING,
            )
            return
        state.recursive_search = val
        asyncio.create_task(
            _persist(STORAGE_RECURSIVE_SEARCH, "true" if val else "false")
        )

    def _toggle_extract_info(val: bool):
        state.extract_info = val
        asyncio.create_task(_persist(STORAGE_EXTRACT_INFO, "true" if val else "false"))
        _guard_recursive_support()

    def _guard_recursive_support():
        """Recursive search cannot run without parsed IDs or deep enrichment.

        Turning both sources off must also turn recursion off — otherwise the
        toggle stays ON while the second pass can never find a target.
        """
        if state.recursive_search and not (state.extract_info or state.deep_enrich):
            state.recursive_search = False
            asyncio.create_task(_persist(STORAGE_RECURSIVE_SEARCH, "false"))
            show_snack(
                page,
                "Recursive search turned off — it needs Parse or Deep Enrichment.",
                bgcolor=AppColors.WARNING,
            )

    def _on_max_connections_change(val: str):
        state.max_connections = clamp_range(
            int(val), MAX_CONNECTIONS_RANGE
        )
        asyncio.create_task(
            _persist(STORAGE_MAX_CONNECTIONS, str(state.max_connections))
        )

    def _on_retries_change(val: str):
        state.retries = int(val)
        asyncio.create_task(_persist(STORAGE_RETRIES, val))

    def _on_dns_resolver_change(val: str):
        state.dns_resolver = val
        asyncio.create_task(_persist(STORAGE_DNS_RESOLVER, val))

    async def _persist(key: str, value: str):
        from flet import context

        from services.storage_service import get_storage

        storage = get_storage(context.page)
        await storage.set(key, value)

    async def _open_notification_settings(e=None):
        from services.notification_service import center

        service = center.service
        if service is None or service.notifications is None:
            return
        granted = await service.request_permission()
        state.notifications_enabled = bool(granted)
        state.progress_version += 1
        if not granted:
            await service.open_settings()
        else:
            if page is not None:
                show_snack(
                    page,
                    "Notifications are enabled",
                    bgcolor=AppColors.SUCCESS,
                    duration=4000,
                )

    notification_status = (
        "Allowed"
        if state.notifications_enabled
        else (
            "Blocked: tap to allow"
            if state.notifications_enabled is False
            else "tap to check"
        )
    )

    # ─── Cards ──────────────────────────────────────────────────────────

    # Preferences
    preferences_card = _settings_card(
        [
            ft.Container(
                content=ft.Column(
                    [
                        ft.Row(
                            [
                                ft.Container(
                                    content=ft.Icon(
                                        ft.Icons.COLOR_LENS_ROUNDED,
                                        size=tokens.ICON_MD,
                                        color=ft.Colors.ON_SURFACE_VARIANT,
                                    ),
                                    width=tokens.ICON_BACKDROP,
                                    height=tokens.ICON_BACKDROP,
                                    border_radius=tokens.ICON_BACKDROP_RADIUS,
                                    bgcolor=ft.Colors.with_opacity(
                                        tokens.OPACITY_LIGHT, ft.Colors.ON_SURFACE
                                    ),
                                    alignment=ft.Alignment.CENTER,
                                ),
                                ft.Column(
                                    [
                                        ft.Text(
                                            "App Theme",
                                            size=tokens.FONT_MD,
                                            weight=ft.FontWeight.W_500,
                                        ),
                                        ft.Text(
                                            "Choose between Light, Dark, or System",
                                            size=tokens.FONT_XS,
                                            color=ft.Colors.with_opacity(
                                                tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                                            ),
                                        ),
                                    ],
                                    spacing=tokens.SPACE_XXS,
                                    expand=True,
                                ),
                            ],
                            spacing=tokens.SPACE_MD,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        ft.Row(
                            [
                                _create_theme_card(
                                    "light", "Light", ft.Icons.LIGHT_MODE_ROUNDED
                                ),
                                _create_theme_card(
                                    "dark", "Dark", ft.Icons.DARK_MODE_ROUNDED
                                ),
                                _create_theme_card(
                                    "system",
                                    "System",
                                    ft.Icons.SETTINGS_SYSTEM_DAYDREAM_ROUNDED,
                                ),
                            ],
                            spacing=tokens.SPACE_SM,
                        ),
                    ],
                    spacing=tokens.SPACE_MD,
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG, tokens.SPACE_MD, tokens.SPACE_LG, tokens.SPACE_MD
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.NOTIFICATIONS_ROUNDED,
                "Notifications",
                "The persistent notification keeps your scans alive and "
                "cancellable in the background",
                value=notification_status,
                on_tap=lambda e: asyncio.create_task(
                    _open_notification_settings(e)
                ),
            ),
        ]
    )

    # Scan Parameters (Maigret Engine)
    scan_controls = [
        _setting_row(
            ft.Icons.SAVED_SEARCH_ROUNDED,
            "Recursive OSINT Search",
            "Discover usernames & IDs in profiles, then review them after the scan",
            ft.Switch(
                value=getattr(state, "recursive_search", False),
                on_change=lambda e: _toggle_recursive_search(e.control.value),
                active_color=ft.Colors.PRIMARY,
            ),
        ),
        ft.Divider(
            height=1,
            color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
        ),
        _setting_row(
            ft.Icons.ACCOUNT_BOX_ROUNDED,
            "Profile Data Extraction",
            "Parse claimed profile HTML for names, bios, avatars, and locations",
            ft.Switch(
                value=getattr(state, "extract_info", True),
                on_change=lambda e: _toggle_extract_info(e.control.value),
                active_color=ft.Colors.PRIMARY,
            ),
        ),
        ft.Divider(
            height=1,
            color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
        ),
        _setting_row(
            ft.Icons.SHIELD_ROUNDED,
            "Include Disabled Sites",
            "Scan unstable or broken networks (may increase false positives)",
            ft.Switch(
                value=state.ignore_exclusions,
                on_change=lambda e: _toggle_exclusions(e.control.value),
                active_color=ft.Colors.PRIMARY,
            ),
        ),
        ft.Divider(
            height=1,
            color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
        ),
        _setting_row(
            ft.Icons.BLOCK_ROUNDED,
            "Include Adult Sites",
            f"Include Maigret's {state.adult_sites_total} porn-tagged networks",
            ft.Switch(
                value=state.nsfw_enabled,
                on_change=lambda e: _toggle_nsfw(e.control.value),
                active_color=ft.Colors.PRIMARY,
            ),
        ),
        ft.Divider(
            height=1,
            color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
        ),
        _setting_row(
            ft.Icons.REPLAY_ROUNDED,
            "Request Retries",
            "Number of retries when a network request drops or times out",
            ft.SegmentedButton(
                segments=[
                    ft.Segment(value="0", label=ft.Text("0", size=10)),
                    ft.Segment(value="1", label=ft.Text("1", size=10)),
                    ft.Segment(value="2", label=ft.Text("2", size=10)),
                    ft.Segment(value="3", label=ft.Text("3", size=10)),
                ],
                selected=[str(getattr(state, "retries", 0))],
                on_change=lambda e: _on_retries_change(
                    _selected_segment(e.control, "0")
                ),
                show_selected_icon=False,
            ),
        ),
    ]
    if not is_mobile:
        scan_controls.extend(
            [
                ft.Divider(
                    height=1,
                    color=ft.Colors.with_opacity(
                        tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE
                    ),
                ),
                _setting_row(
                    ft.Icons.DNS_ROUNDED,
                    "DNS Resolver Mode",
                    "Async (c-ares) for speed · System (Threaded) for network compat",
                    ft.SegmentedButton(
                        segments=[
                            ft.Segment(value="async", label=ft.Text("Async", size=10)),
                            ft.Segment(
                                value="threaded", label=ft.Text("System", size=10)
                            ),
                        ],
                        selected=[getattr(state, "dns_resolver", "threaded")],
                        on_change=lambda e: _on_dns_resolver_change(
                            _selected_segment(e.control, "threaded")
                        ),
                        show_selected_icon=False,
                    ),
                ),
            ]
        )
    scan_card = _settings_card(scan_controls)

    # Email Intelligence (UserScanner)
    from services import user_scanner_email

    email_categories = user_scanner_email.category_names(
        bool(getattr(state, "nsfw_enabled", True)),
        bool(getattr(state, "email_allow_loud", False)),
    )
    email_modules = user_scanner_email.module_names(
        bool(getattr(state, "nsfw_enabled", True)),
        bool(getattr(state, "email_allow_loud", False)),
    )
    email_active_count = user_scanner_email.module_count(
        bool(getattr(state, "nsfw_enabled", True)),
        bool(getattr(state, "email_allow_loud", False)),
    )
    email_loud_count = user_scanner_email.loud_count(
        bool(getattr(state, "nsfw_enabled", True))
    )
    email_card = _settings_card(
        [
            _setting_row(
                ft.Icons.SECURITY_ROUNDED,
                "TLS Fingerprint",
                "Applies to the impersonation-backed validators; the rest use "
                "plain HTTP",
                pill_dropdown(
                    "Fingerprint",
                    ft.Icons.SECURITY_ROUNDED,
                    [key for key, _label in EMAIL_FINGERPRINTS],
                    getattr(state, "email_fingerprint", "auto"),
                    _on_email_fingerprint,
                    tooltip="TLS profile for curl-cffi validators",
                    labels=dict(EMAIL_FINGERPRINTS),
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.ALTERNATE_EMAIL_ROUNDED,
                "Email Request Timeout",
                "Max wait time per email check (UserScanner)",
                ft.Slider(
                    value=float(state.email_timeout),
                    min=EMAIL_TIMEOUT_RANGE[0],
                    max=EMAIL_TIMEOUT_RANGE[1],
                    divisions=5,
                    label=f"{state.email_timeout}s",
                    active_color=AppColors.PRIMARY,
                    on_change=lambda e: _on_email_timeout_change(
                        str(int(e.control.value))
                    ),
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.SPEED_ROUNDED,
                "Email Concurrency",
                "Parallel checks — lower is stealthier, higher is faster",
                ft.Slider(
                    value=float(getattr(state, "email_concurrency", 12)),
                    min=EMAIL_CONCURRENCY_RANGE[0],
                    max=EMAIL_CONCURRENCY_RANGE[1],
                    divisions=13,
                    label=f"{getattr(state, 'email_concurrency', 12)}",
                    active_color=AppColors.PRIMARY,
                    on_change=lambda e: _on_email_concurrency_change(
                        str(int(e.control.value))
                    ),
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            ft.Container(
                content=multi_select_field(
                    title="Email Categories",
                    options=email_categories,
                    selected=_canonical_selection(
                        email_categories,
                        getattr(state, "email_categories", None),
                    ),
                    on_apply=_on_email_categories,
                    helper="Tap to choose categories. Used when no exact modules are selected.",
                    empty_label=f"All categories ({len(email_categories)})",
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG, tokens.SPACE_MD, tokens.SPACE_LG, tokens.SPACE_MD
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            ft.Container(
                content=multi_select_field(
                    title="Only Email Modules",
                    options=email_modules,
                    selected=_canonical_selection(
                        email_modules,
                        getattr(state, "email_modules", None),
                    ),
                    on_apply=_on_email_modules,
                    helper="Tap to choose exact validators. Empty = every active validator.",
                    searchable=True,
                    empty_label=f"All active validators ({email_active_count})",
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG, tokens.SPACE_MD, tokens.SPACE_LG, tokens.SPACE_MD
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.NOTIFICATIONS_ACTIVE_ROUNDED,
                "Loud Checks",
                f"Some sites send a recovery email or notification when checked. "
                f"Off keeps the scan silent; on adds {email_loud_count} such checks "
                f"({email_active_count} checks run now).",
                ft.Switch(
                    value=bool(getattr(state, "email_allow_loud", False)),
                    on_change=lambda e: _toggle_email_loud(
                        e.control.value, e.control
                    ),
                    active_color=ft.Colors.ERROR,
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.RESTART_ALT_ROUNDED,
                "Retry Blocked Checks",
                "If a platform rate-limits or times out, try that platform one "
                "more time after the scan.",
                ft.Switch(
                    value=getattr(state, "email_retry_failed", False),
                    on_change=lambda e: _toggle_email_retry(e.control.value),
                    active_color=ft.Colors.PRIMARY,
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.ALT_ROUTE_ROUNDED,
                "Review Pivots After Email",
                "When a scan finishes, show the usernames and addresses found "
                "inside the registered profiles. Tap one to scan it.",
                ft.Switch(
                    value=bool(getattr(state, "email_cross_scan", True)),
                    on_change=lambda e: _toggle_email_cross_scan(e.control.value),
                    active_color=ft.Colors.PRIMARY,
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.LINK_ROUNDED,
                "Pivot Links",
                "Profile links that can become username targets. Verified only "
                "keeps links the platform itself confirmed; All also includes "
                "links the profile owner typed.",
                pill_dropdown(
                    "Links",
                    ft.Icons.LINK_ROUNDED,
                    ["all", "verified", "none"],
                    getattr(state, "email_cross_links", "all"),
                    _on_email_cross_links,
                    labels={
                        "all": "All links",
                        "verified": "Verified only",
                        "none": "No links",
                    },
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.ALTERNATE_EMAIL_ROUNDED,
                "Pivot Emails",
                "Addresses published by profiles. Verified only uses the site's "
                "own email field; All also includes addresses written in bios.",
                pill_dropdown(
                    "Emails",
                    ft.Icons.ALTERNATE_EMAIL_ROUNDED,
                    ["all", "verified", "none"],
                    getattr(state, "email_cross_emails", "verified"),
                    _on_email_cross_emails,
                    labels={
                        "all": "All addresses",
                        "verified": "Verified only",
                        "none": "No addresses",
                    },
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.IMAGE_ROUNDED,
                "Profile Photos in Email PDF",
                "Embed cached profile photos in the email PDF dossier",
                ft.Switch(
                    value=bool(getattr(state, "email_pdf_media", True)),
                    on_change=lambda e: _toggle_email_pdf_media(e.control.value),
                    active_color=ft.Colors.PRIMARY,
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.FILTER_ALT_ROUNDED,
                "Show Found Only",
                "Hide not-found platforms in email results",
                ft.Switch(
                    value=getattr(state, "email_only_found", False),
                    on_change=lambda e: _toggle_email_only_found(e.control.value),
                    active_color=ft.Colors.PRIMARY,
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
        ]
    )

    phone_regions, phone_region_labels = _phone_region_choices()
    phone_category_names: list[str] = []
    phone_module_names: list[str] = []
    phone_module_count = 0
    try:
        from services.job_registry import registry as phone_registry

        phone_service = phone_registry.phone_service()
        phone_module_count = phone_service.module_count()
        phone_category_names = phone_service.categories()
        phone_module_names = phone_service.module_names()
    except Exception:
        phone_module_count = 0
    phone_card = _settings_card(
        [
            _setting_row(
                ft.Icons.PUBLIC_ROUNDED,
                "Default Phone Region",
                "Used for numbers without a country code",
                pill_dropdown(
                    "Region",
                    ft.Icons.PUBLIC_ROUNDED,
                    phone_regions,
                    state.phone_region or "",
                    _on_phone_region,
                    tooltip="Default ISO region for phone numbers",
                    labels=phone_region_labels,
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            ft.Container(
                content=multi_select_field(
                    title="Phone Categories",
                    options=phone_category_names,
                    selected=_canonical_selection(
                        phone_category_names,
                        getattr(state, "phone_categories", None),
                    ),
                    on_apply=_on_phone_categories_change,
                    helper="Tap to choose phonsint categories. Empty = every category.",
                    empty_label=f"All categories ({len(phone_category_names)})",
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG, tokens.SPACE_MD, tokens.SPACE_LG, tokens.SPACE_MD
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            ft.Container(
                content=multi_select_field(
                    title="Only Phone Modules",
                    options=phone_module_names,
                    selected=_canonical_selection(
                        phone_module_names,
                        getattr(state, "phone_modules", None),
                    ),
                    on_apply=_on_phone_modules_change,
                    helper="Tap to choose exact validators. Empty = every installed check.",
                    searchable=True,
                    empty_label=f"All validators ({phone_module_count})",
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG, tokens.SPACE_MD, tokens.SPACE_LG, tokens.SPACE_MD
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.TIMER_OUTLINED,
                "Phone Check Timeout",
                f"Per-platform timeout for phonsint's {phone_module_count or 'all'} checks",
                ft.Slider(
                    value=float(getattr(state, "phone_timeout", 15)),
                    min=PHONE_TIMEOUT_RANGE[0],
                    max=PHONE_TIMEOUT_RANGE[1],
                    divisions=5,
                    label=f"{getattr(state, 'phone_timeout', 15)}s",
                    active_color=AppColors.PRIMARY,
                    on_change=lambda e: _on_phone_timeout_change(
                        str(int(e.control.value))
                    ),
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.SPEED_ROUNDED,
                "Phone Concurrency",
                "Parallel phonsint platform checks",
                ft.Slider(
                    value=float(getattr(state, "phone_concurrency", 5)),
                    min=PHONE_CONCURRENCY_RANGE[0],
                    max=PHONE_CONCURRENCY_RANGE[1],
                    divisions=4,
                    label=f"{getattr(state, 'phone_concurrency', 5)}",
                    active_color=AppColors.PRIMARY,
                    on_change=lambda e: _on_phone_concurrency_change(
                        str(int(e.control.value))
                    ),
                ),
            ),
        ]
    )

    # Performance
    performance_card = _settings_card(
        [
            _setting_row(
                ft.Icons.TRAVEL_EXPLORE_ROUNDED,
                "Scan Scope & Depth",
                "Full sweep of the loaded database or a top-ranked slice",
                pill_dropdown(
                    "Depth",
                    ft.Icons.TRAVEL_EXPLORE_ROUNDED,
                    [key for key, _limit in SCAN_DEPTHS],
                    state.scan_depth or "all",
                    _on_scan_depth_change,
                    tooltip="Scan scope: full database or a top-ranked slice",
                    labels={
                        key: (
                            f"All {state.sites_total:,}"
                            if key == "all" and state.sites_total
                            else ("All" if key == "all" else f"Top {limit:,}")
                        )
                        for key, limit in SCAN_DEPTHS
                    },
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.SPEED_ROUNDED,
                "Network Concurrency",
                "Max parallel requests during username scans (10 - 100)",
                ft.Slider(
                    value=float(getattr(state, "max_connections", 50)),
                    min=MAX_CONNECTIONS_RANGE[0],
                    max=MAX_CONNECTIONS_RANGE[1],
                    divisions=9,
                    label=f"{getattr(state, 'max_connections', 50)}",
                    active_color=AppColors.PRIMARY,
                    on_change=lambda e: _on_max_connections_change(
                        str(int(e.control.value))
                    ),
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.FLASH_ON_ROUNDED,
                "Bundled Database",
                "Use the database packaged with the installed Maigret release; off uses the downloaded copy",
                ft.Switch(
                    value=state.use_local_db,
                    on_change=lambda e: _toggle_local_db(e.control.value),
                    active_color=ft.Colors.PRIMARY,
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.TIMER_OUTLINED,
                "Request Timeout",
                "Maximum connection wait time per site (5s - 60s)",
                ft.Slider(
                    value=float(state.timeout),
                    min=REQUEST_TIMEOUT_RANGE[0],
                    max=REQUEST_TIMEOUT_RANGE[1],
                    divisions=11,
                    label=f"{state.timeout}s",
                    active_color=AppColors.PRIMARY,
                    on_change=lambda e: _on_timeout_change(str(int(e.control.value))),
                ),
            ),
        ]
    )

    # Custom Manifest
    manifest_card = _settings_card(
        [
            ft.Container(
                content=ft.Row(
                    controls=[
                        ft.Container(
                            content=ft.Icon(
                                ft.Icons.FOLDER_OPEN_ROUNDED,
                                size=tokens.ICON_MD,
                                color=ft.Colors.ON_SURFACE_VARIANT,
                            ),
                            width=36,
                            height=36,
                            border_radius=18,
                            bgcolor=ft.Colors.with_opacity(
                                tokens.OPACITY_LIGHT, ft.Colors.ON_SURFACE
                            ),
                            alignment=ft.Alignment.CENTER,
                        ),
                        ft.Column(
                            controls=[
                                ft.Text(
                                    "Custom Manifest",
                                    size=tokens.FONT_MD,
                                    weight=ft.FontWeight.W_500,
                                ),
                                ft.Text(
                                    "JSON URL or local path",
                                    size=tokens.FONT_XS,
                                    color=ft.Colors.with_opacity(
                                        tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                                    ),
                                ),
                            ],
                            spacing=tokens.SPACE_XXS,
                            expand=True,
                        ),
                    ],
                    spacing=tokens.SPACE_MD,
                ),
                padding=ft.Padding(
                    left=tokens.SPACE_LG,
                    right=tokens.SPACE_LG,
                    top=tokens.SPACE_MD,
                    bottom=tokens.SPACE_SM,
                ),
            ),
            ft.Container(
                content=ft.TextField(
                    text_input_action=ft.TextInputAction.DONE,
                    value=state.custom_manifest,
                    hint_text="https://raw.githubusercontent.com/.../data.json",
                    text_size=tokens.FONT_SM,
                    content_padding=tokens.SPACE_SM,
                    bgcolor=ft.Colors.SURFACE,
                    filled=True,
                    on_change=lambda e: _on_manifest_change(e.control.value),
                    on_submit=_on_manifest_submit,
                ),
                padding=ft.Padding(
                    left=tokens.SPACE_LG,
                    right=tokens.SPACE_LG,
                    bottom=tokens.SPACE_MD,
                ),
            ),
        ]
    )

    # NOTE: the UMP consent form is intentionally NOT surfaced as a
    # settings entry. It appears on its own when the user's region requires
    # it (gather_consent at startup), and there is no "Manage/withdraw
    # consent" row: a revocation path mostly serves users who already
    # consented — revenue-negative by design decision (owner, 2026-09-03).

    # About & Updates
    def _open_version_dialog(e=None):
        from components.update_dialog import show_update_dialog

        show_update_dialog(page)

    installer_labels = {
        "com.android.vending": "Google Play",
        "com.apple": "App Store",
        "com.apple.testflight": "TestFlight",
    }
    about_details: list[Control] = []
    if state.installer_store:
        about_details.append(
            _setting_row(
                ft.Icons.INSTALL_MOBILE_ROUNDED,
                "Installed From",
                installer_labels.get(state.installer_store, state.installer_store),
                ft.Container(width=0),
            )
        )
    if state.install_time:
        about_details.append(
            _setting_row(
                ft.Icons.SCHEDULE_ROUNDED,
                "Installed",
                state.install_time,
                ft.Container(width=0),
            )
        )
    if state.update_time:
        about_details.append(
            _setting_row(
                ft.Icons.UPDATE_ROUNDED,
                "Last Updated",
                state.update_time,
                ft.Container(width=0),
            )
        )
    if state.build_signature:
        about_details.append(
            _setting_row(
                ft.Icons.VERIFIED_USER_ROUNDED,
                "Build Signature (SHA-256)",
                state.build_signature,
                ft.Container(width=0),
            )
        )

    # Kiri family rows — same shape as Proot/Asase/KTV About.
    def _open_external(url: str):
        async def _go():
            try:
                from core.platform_services import url_launcher

                await url_launcher().launch_url(url)
            except Exception as exc:
                logger.warning("Could not open %s: %s", url, exc)
                show_snack(page, f"Couldn't open {url}", bgcolor=AppColors.ERROR)

        asyncio.create_task(_go())

    def _external_icon() -> Control:
        return ft.Icon(
            ft.Icons.OPEN_IN_NEW_ROUNDED,
            size=tokens.ICON_SM,
            color=ft.Colors.ON_SURFACE_VARIANT,
        )

    def _divider() -> Control:
        return ft.Divider(
            height=1,
            color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
        )

    store_device = state.installer_store == "com.android.vending" or (
        page is not None
        and getattr(page, "platform", None)
        in (
            ft.PagePlatform.ANDROID,
            ft.PagePlatform.IOS,
            ft.PagePlatform.ANDROID_TV,
        )
    )
    rate_url = PLAY_STORE_URL if store_device else GITHUB_REPO_URL
    rate_subtitle = "Rate us on Google Play" if store_device else "Star us on GitHub"
    apps_url = KIRI_APPS_PLAY_URL if store_device else KIRI_APPS_URL
    family_rows: list[Control] = [
        _divider(),
        _setting_row(
            ft.Icons.MAIL_OUTLINE_ROUNDED,
            "Contact developer",
            CONTACT_EMAIL,
            _external_icon(),
            on_tap=lambda e: _open_external(f"mailto:{CONTACT_EMAIL}"),
        ),
        _divider(),
        _setting_row(
            ft.Icons.STAR_ROUNDED,
            "Rate 5 stars",
            rate_subtitle,
            _external_icon(),
            on_tap=lambda e: _open_external(rate_url),
        ),
        _divider(),
        _setting_row(
            ft.Icons.APPS_ROUNDED,
            "More apps from Kiri",
            "Colab, KTV Player, Proot Distro and more",
            _external_icon(),
            on_tap=lambda e: _open_external(apps_url),
        ),
        _divider(),
        _setting_row(
            ft.Icons.CODE_ROUNDED,
            "Source code",
            "github.com/Nwokike/Sherlock (builds, issues, releases)",
            _external_icon(),
            on_tap=lambda e: _open_external(GITHUB_REPO_URL),
        ),
        ft.Row(
            controls=[
                ft.TextButton(
                    "Privacy Policy",
                    icon=ft.Icons.PRIVACY_TIP_ROUNDED,
                    style=ft.ButtonStyle(color=AppColors.PRIMARY),
                    on_click=lambda e: _open_external(PRIVACY_POLICY_URL),
                ),
                ft.TextButton(
                    "Terms of Service",
                    icon=ft.Icons.GAVEL_ROUNDED,
                    style=ft.ButtonStyle(color=AppColors.PRIMARY),
                    on_click=lambda e: _open_external(TERMS_OF_SERVICE_URL),
                ),
            ],
            alignment=ft.MainAxisAlignment.SPACE_EVENLY,
            wrap=True,
        ),
    ]

    about_card = _settings_card(
        [
            ft.Container(
                content=ft.Column(
                    controls=[
                        app_icon_image(page, size=48),
                        ft.Container(height=tokens.SPACE_SM),
                        ft.Text(
                            APP_NAME,
                            size=tokens.FONT_LG,
                            weight=ft.FontWeight.W_700,
                            color=ft.Colors.ON_SURFACE,
                        ),
                        ft.Container(
                            content=ft.Text(
                                f"Version {state.app_version} · build {state.app_build}"
                                f" · Flet {getattr(ft, '__version__', '')}",
                                size=tokens.FONT_SM,
                                color=ft.Colors.with_opacity(
                                    tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                                ),
                            ),
                            ink=True,
                            tooltip="Tap to view changelog",
                            on_click=_open_version_dialog,
                        ),
                        ft.Container(height=tokens.SPACE_XS),
                        ft.Text(
                            "A UI for Maigret, UserScanner & phonsint.\nUsername, Email & Phone OSINT made easy.",
                            size=tokens.FONT_SM,
                            color=ft.Colors.with_opacity(
                                tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                            ),
                            text_align=ft.TextAlign.CENTER,
                        ),
                    ],
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=0,
                ),
                padding=ft.Padding(
                    left=tokens.SPACE_LG,
                    right=tokens.SPACE_LG,
                    top=tokens.SPACE_XL,
                    bottom=tokens.SPACE_LG,
                ),
                alignment=ft.Alignment.CENTER,
            ),
            *about_details,
            *family_rows,
        ]
    )

    # Extra cards: Network & Enrichment
    network_card = _settings_card(
        [
            ft.Container(
                content=ft.TextField(
                    text_input_action=ft.TextInputAction.DONE,
                    value=state.proxy_url,
                    hint_text="socks5://127.0.0.1:1080 or http://proxy:8080 (empty = direct)",
                    label="Proxy URL",
                    prefix_icon=ft.Icons.LANGUAGE_ROUNDED,
                    text_size=tokens.FONT_SM,
                    content_padding=tokens.SPACE_SM,
                    bgcolor=ft.Colors.SURFACE,
                    filled=True,
                    on_submit=lambda e: _on_proxy_change(e.control.value),
                    on_blur=lambda e: _on_proxy_change(e.control.value),
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG, tokens.SPACE_MD, tokens.SPACE_LG, tokens.SPACE_MD
                ),
            ),
            ft.Container(
                content=ft.TextField(
                    text_input_action=ft.TextInputAction.DONE,
                    value="\n".join(state.proxy_pool or []),
                    hint_text="socks5://a:1080, http://b:8080 (one per scan)",
                    label="Proxy Pool (optional)",
                    helper="Comma or newline separated; used before the single proxy, rotating each email scan",
                    multiline=True,
                    min_lines=1,
                    max_lines=3,
                    prefix_icon=ft.Icons.SWAP_HORIZ_ROUNDED,
                    text_size=tokens.FONT_SM,
                    content_padding=tokens.SPACE_SM,
                    bgcolor=ft.Colors.SURFACE,
                    filled=True,
                    on_submit=lambda e: _on_proxy_pool_change(e.control.value),
                    on_blur=lambda e: _on_proxy_pool_change(e.control.value),
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG, 0, tokens.SPACE_LG, tokens.SPACE_MD
                ),
            ),
            ft.Container(
                content=ft.TextField(
                    text_input_action=ft.TextInputAction.DONE,
                    value=state.i2p_proxy,
                    hint_text="http://127.0.0.1:4444 (empty = unused)",
                    label="I2P Gateway (optional)",
                    prefix_icon=ft.Icons.LANGUAGE_ROUNDED,
                    text_size=tokens.FONT_SM,
                    content_padding=tokens.SPACE_SM,
                    bgcolor=ft.Colors.SURFACE,
                    filled=True,
                    on_submit=lambda e: _on_i2p_change(e.control.value),
                    on_blur=lambda e: _on_i2p_change(e.control.value),
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG, tokens.SPACE_XS, tokens.SPACE_LG, tokens.SPACE_XS
                ),
            ),
            ft.Container(
                content=ft.TextField(
                    text_input_action=ft.TextInputAction.DONE,
                    value=state.cookies_path,
                    hint_text="path/to/cookies.txt — auth-gated sites",
                    label="Cookies File (optional)",
                    prefix_icon=ft.Icons.PASSWORD_ROUNDED,
                    text_size=tokens.FONT_SM,
                    content_padding=tokens.SPACE_SM,
                    bgcolor=ft.Colors.SURFACE,
                    filled=True,
                    on_submit=lambda e: _on_cookies_change(e.control.value),
                    on_blur=lambda e: _on_cookies_change(e.control.value),
                ),
                padding=ft.Padding(
                    tokens.SPACE_LG, tokens.SPACE_XS, tokens.SPACE_LG, tokens.SPACE_MD
                ),
            ),
            # Domain-check mode uses aiodns — unavailable on Android
            # (/etc/resolv.conf), so the row only exists on desktop.
            *(
                [
                    ft.Divider(
                        height=1,
                        color=ft.Colors.with_opacity(
                            tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE
                        ),
                    ),
                    _setting_row(
                        ft.Icons.DNS_ROUNDED,
                        "Domain Checks (experimental)",
                        "DNS-only probes for protocol=dns sites (desktop)",
                        ft.Switch(
                            value=state.check_domains,
                            on_change=lambda e: _on_check_domains_change(
                                e.control.value
                            ),
                            active_color=ft.Colors.PRIMARY,
                        ),
                    ),
                ]
                if not is_mobile
                else []
            ),
        ]
    )
    enrichment_card = _settings_card(
        [
            _setting_row(
                ft.Icons.AUTO_AWESOME_ROUNDED,
                "Enrichment Mode",
                "Basic = fast (1 req/url) · Full = richer via API mutations",
                ft.SegmentedButton(
                    segments=[
                        ft.Segment(
                            value="basic",
                            label=ft.Text("Basic", size=10, font_family="Outfit"),
                        ),
                        ft.Segment(
                            value="full",
                            label=ft.Text("Full", size=10, font_family="Outfit"),
                        ),
                    ],
                    selected=[state.enrichment_mode or "full"],
                    on_change=lambda e: _on_enrichment_mode_change(
                        _selected_segment(e.control, "full")
                    ),
                    show_selected_icon=False,
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.TUNE_ROUNDED,
                "Search Keywords",
                "Comma-separated — matches get a KEYWORD badge on results",
                ft.TextField(
                    text_input_action=ft.TextInputAction.DONE,
                    value=state.search_keywords or "",
                    hint_text="osint, investigator, security",
                    width=200,
                    text_size=tokens.FONT_SM,
                    content_padding=tokens.SPACE_SM,
                    on_submit=lambda e: _on_keywords_change(e.control.value),
                    on_blur=lambda e: _on_keywords_change(e.control.value),
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.BOLT_ROUNDED,
                "Deep Enrichment",
                "Dig deeper on every found account (up to 3 extra API lookups each) — richer profile data; slower scans, more data usage",
                ft.Switch(
                    value=state.deep_enrich,
                    on_change=lambda e: _on_deep_enrich_change(e.control.value),
                    active_color=ft.Colors.PRIMARY,
                ),
            ),
        ]
    )

    def _open_terminal():
        with contextlib.suppress(Exception):
            page.pop_dialog()

        logs_list = in_memory_log_handler.get_logs()
        log_text = ft.Text(
            value="\n".join(logs_list)
            if logs_list
            else "No activity recorded yet.\nEngine, network, and UI logs will appear here.",
            size=tokens.FONT_XS,
            font_family="Courier New",
            color=AppColors.TERMINAL_GREEN,
            selectable=True,
        )

        async def _copy_logs(e):
            try:
                cb = clipboard()
                current_logs = "\n".join(in_memory_log_handler.get_logs())
                await cb.set(current_logs)
                show_snack(page, "Logs copied to clipboard", bgcolor=AppColors.SUCCESS)
            except Exception as exc:
                logger.warning("Failed to copy logs: %s", exc)

        telemetry_text = ft.Text(
            get_telemetry_snapshot(),
            size=11,
            font_family="Courier New",
            color=AppColors.PRIMARY,
            weight=ft.FontWeight.W_600,
            expand=True,
        )

        def _refresh_telemetry(e):
            telemetry_text.value = get_telemetry_snapshot()
            cur_logs = in_memory_log_handler.get_logs()
            if cur_logs:
                log_text.value = "\n".join(cur_logs)
            page.update()

        def _clear_logs(e):
            in_memory_log_handler.clear_logs()
            log_text.value = "Logs cleared.\nNew activity will appear here."
            page.update()

        def _dismiss(e):
            page.pop_dialog()

        terminal_dlg = ft.AlertDialog(
            modal=False,
            title=ft.Row(
                [
                    ft.Icon(
                        ft.Icons.TERMINAL_ROUNDED,
                        color=AppColors.PRIMARY,
                        size=tokens.ICON_MD,
                    ),
                    ft.Text(
                        "Live Activity Terminal",
                        size=tokens.FONT_MD,
                        weight=ft.FontWeight.BOLD,
                        font_family="Outfit",
                        color=AppColors.PRIMARY,
                        expand=True,
                    ),
                    ft.IconButton(
                        icon=ft.Icons.REFRESH_ROUNDED,
                        tooltip="Refresh telemetry",
                        icon_size=18,
                        icon_color=AppColors.PRIMARY,
                        on_click=_refresh_telemetry,
                    ),
                ],
                spacing=tokens.SPACE_SM,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            content=ft.Container(
                content=ft.Column(
                    controls=[
                        ft.Container(
                            content=ft.Row(
                                [
                                    telemetry_text,
                                ],
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            ),
                            padding=ft.Padding(8, 4, 8, 4),
                            border_radius=tokens.RADIUS_SM,
                            bgcolor=ft.Colors.with_opacity(0.08, AppColors.PRIMARY),
                            margin=ft.Margin(0, 0, 0, tokens.SPACE_XS),
                        ),
                        ft.Text(
                            "Real-time engine execution, network status, and diagnostic logs.",
                            size=tokens.FONT_XS,
                            color=ft.Colors.ON_SURFACE_VARIANT,
                        ),
                        ft.Container(height=tokens.SPACE_XS),
                        ft.Container(
                            content=ft.Column(
                                [log_text],
                                scroll=ft.ScrollMode.AUTO,
                            ),
                            bgcolor=AppColors.TERMINAL_BG,
                            border=ft.Border.all(
                                1,
                                ft.Colors.with_opacity(
                                    tokens.OPACITY_LIGHT, ft.Colors.WHITE
                                ),
                            ),
                            border_radius=tokens.RADIUS_SM,
                            padding=tokens.SPACE_MD,
                            expand=True,
                        ),
                    ],
                    spacing=0,
                ),
                width=tokens.DIALOG_WIDTH_LG,
                height=tokens.DIALOG_HEIGHT_LG,
            ),
            actions=[
                ft.TextButton(
                    "Copy Logs",
                    icon=ft.Icons.COPY_ROUNDED,
                    on_click=lambda e: asyncio.create_task(_copy_logs(e)),
                ),
                ft.TextButton(
                    "Clear",
                    icon=ft.Icons.DELETE_SWEEP_ROUNDED,
                    on_click=_clear_logs,
                ),
                ft.TextButton("Close", on_click=_dismiss),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        page.show_dialog(terminal_dlg)

    log_count = len(in_memory_log_handler.get_logs())
    logs_card = _settings_card(
        [
            _setting_row(
                ft.Icons.TERMINAL_ROUNDED,
                "Live Activity Terminal",
                f"{log_count} entries recorded · Real-time engine diagnostics",
                ft.FilledButton(
                    "Open Terminal",
                    icon=ft.Icons.TERMINAL_ROUNDED,
                    on_click=lambda e: _open_terminal(),
                ),
            ),
            ft.Divider(
                height=1,
                color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
            ),
            _setting_row(
                ft.Icons.HEALTH_AND_SAFETY_ROUNDED,
                "Database Health Check",
                "Choose a sample or probe every enabled site · flags broken ones "
                "and excludes them from scans",
                ft.Row(
                    [
                        pill_dropdown(
                            "Sample",
                            ft.Icons.FILTER_ALT_ROUNDED,
                            ["25", "100", "500", "All"],
                            sample_choice,
                            set_sample_choice,
                            tooltip="How many random sites to probe",
                            labels={"All": "All sites"},
                        ),
                        ft.FilledButton(
                            "Run Check",
                            icon=ft.Icons.SEARCH_ROUNDED,
                            on_click=lambda e: asyncio.create_task(
                                _run_db_health_check(e)
                            ),
                        ),
                    ],
                    spacing=tokens.SPACE_SM,
                    wrap=True,
                ),
            ),
        ]
    )

    def _advanced_text(
        icon: ft.IconData,
        title: str,
        subtitle: str,
        value: str,
        hint: str,
        on_commit,
        password: bool = False,
    ) -> ft.Container:
        return ft.Container(
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ft.Icon(
                                icon, size=tokens.ICON_MD, color=ft.Colors.PRIMARY
                            ),
                            ft.Column(
                                [
                                    ft.Text(
                                        title,
                                        size=tokens.FONT_MD,
                                        weight=ft.FontWeight.W_500,
                                    ),
                                    ft.Text(
                                        subtitle,
                                        size=tokens.FONT_XS,
                                        color=ft.Colors.with_opacity(
                                            tokens.OPACITY_DIM,
                                            ft.Colors.ON_SURFACE,
                                        ),
                                    ),
                                ],
                                spacing=tokens.SPACE_XXS,
                                expand=True,
                            ),
                        ],
                        spacing=tokens.SPACE_MD,
                    ),
                    ft.TextField(
                        text_input_action=ft.TextInputAction.DONE,
                        value=value,
                        hint_text=hint,
                        password=password,
                        can_reveal_password=password,
                        text_size=tokens.FONT_SM,
                        content_padding=tokens.SPACE_SM,
                        bgcolor=ft.Colors.SURFACE,
                        filled=True,
                        on_submit=lambda e: on_commit(e.control.value),
                        on_blur=lambda e: on_commit(e.control.value),
                    ),
                ],
                spacing=tokens.SPACE_SM,
            ),
            padding=ft.Padding(
                tokens.SPACE_LG, tokens.SPACE_MD, tokens.SPACE_LG, tokens.SPACE_MD
            ),
        )

    def _divider() -> ft.Control:
        return ft.Divider(
            height=1,
            color=ft.Colors.with_opacity(tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE),
        )

    engine_card = _settings_card(
        [
            _setting_row(
                ft.Icons.SHUFFLE_ROUNDED,
                "Username Permutation",
                "Expand multiple usernames into combinations (Maigret --permute)",
                ft.Switch(
                    value=state.permute_usernames,
                    on_change=lambda e: _toggle_permute(e.control.value),
                    active_color=ft.Colors.PRIMARY,
                ),
            ),
            _divider(),
            _setting_row(
                ft.Icons.SORT_BY_ALPHA_ROUNDED,
                "Sort Results A–Z",
                "Off keeps Maigret's own result order",
                ft.Switch(
                    value=state.sort_results_az,
                    on_change=lambda e: _toggle_sort_az(e.control.value),
                    active_color=ft.Colors.PRIMARY,
                ),
            ),
            _divider(),
            _setting_row(
                ft.Icons.HEALTH_AND_SAFETY_ROUNDED,
                "Auto-exclude Flagged Sites",
                "DB health failures stay out of future scans",
                ft.Switch(
                    value=state.auto_disable_unhealthy,
                    on_change=lambda e: _toggle_auto_disable(e.control.value),
                    active_color=ft.Colors.PRIMARY,
                ),
            ),
            _divider(),
            _advanced_text(
                ft.Icons.FILTER_ALT_OFF_ROUNDED,
                "Ignored IDs",
                "Comma-separated targets to never scan (Maigret --ignore-ids)",
                ",".join(state.ignore_ids or []),
                "e.g. oldname, throwaway",
                lambda value: _on_list_setting(
                    value, "ignore_ids", STORAGE_IGNORE_IDS
                ),
            ),
            _divider(),
            _advanced_text(
                ft.Icons.SELL_ROUNDED,
                "Include Tags",
                "Only scan sites carrying these Maigret tags (comma-separated)",
                ",".join(state.include_tags or []),
                "e.g. coding, social",
                lambda value: _on_list_setting(
                    value, "include_tags", STORAGE_INCLUDE_TAGS
                ),
            ),
            _divider(),
            _advanced_text(
                ft.Icons.BLOCK_ROUNDED,
                "Exclude Tags",
                "Skip sites carrying these Maigret tags (comma-separated)",
                ",".join(state.exclude_tags or []),
                "e.g. forum, dating",
                lambda value: _on_list_setting(
                    value, "exclude_tags", STORAGE_EXCLUDE_TAGS
                ),
            ),
            _divider(),
            _advanced_text(
                ft.Icons.CLOUD_ROUNDED,
                "Cloudflare Bypass (FlareSolverr URL)",
                "Used for cf_js_challenge / cf_firewall / webgate sites",
                state.cloudflare_bypass_url,
                "http://127.0.0.1:8191/v1",
                _on_cloudflare_change,
            ),
            _divider(),
            _setting_row(
                ft.Icons.UPLOAD_FILE_ROUNDED,
                "Import Identifiers From File",
                "One username per line (Maigret --input-file)",
                ft.FilledButton(
                    "Import",
                    icon=ft.Icons.FOLDER_OPEN_ROUNDED,
                    on_click=lambda e: asyncio.create_task(_import_targets(e)),
                ),
            ),
            _divider(),
            _setting_row(
                ft.Icons.CLOUD_DOWNLOAD_ROUNDED,
                "Update Site Database",
                "Download Maigret's latest database and verify its SHA-256",
                ft.FilledButton(
                    "Update",
                    icon=ft.Icons.DOWNLOAD_ROUNDED,
                    on_click=lambda e: asyncio.create_task(_run_database_update(e)),
                ),
            ),
            _divider(),
            _setting_row(
                ft.Icons.INSIGHTS_ROUNDED,
                "Database Statistics",
                "Maigret's own site, engine, tag and country census",
                ft.FilledButton(
                    "View",
                    icon=ft.Icons.TABLE_CHART_ROUNDED,
                    on_click=lambda e: asyncio.create_task(_open_database_stats(e)),
                ),
            ),
        ]
    )

    model_rows = list(state.ai_model_rows or [])
    model_ids = [str(row["id"]) for row in model_rows if row.get("id")]
    model_labels = {
        str(row["id"]): str(row.get("label") or row["id"])
        for row in model_rows
        if row.get("id")
    }
    if model_ids:
        model_control: Control = pill_dropdown(
            "Model",
            ft.Icons.SMART_TOY_ROUNDED,
            model_ids,
            state.ai_model if state.ai_model in model_ids else model_ids[0],
            _on_ai_model,
            tooltip="Every model the LM Router offers",
            labels=model_labels,
        )
        model_subtitle = f"{len(model_ids)} model(s) from the LM Router"
    else:
        model_control = ft.Text(
            "Waiting for the router's model list…",
            size=tokens.FONT_XS,
            color=ft.Colors.ON_SURFACE_VARIANT,
            italic=True,
        )
        model_subtitle = "The router's catalog decides what is offered here"

    router_detail = ft.Container(
        content=ft.Column(
            [
                ft.Text(
                    _router_status_line(state),
                    size=tokens.FONT_XS,
                    color=ft.Colors.ON_SURFACE_VARIANT,
                ),
                ft.Text(
                    state.ai_router_url or "—",
                    size=tokens.FONT_XS,
                    color=ft.Colors.ON_SURFACE_VARIANT,
                    selectable=True,
                    font_family="monospace",
                ),
            ],
            spacing=tokens.SPACE_XXS,
        ),
        padding=ft.Padding(
            tokens.SPACE_LG + tokens.ICON_BACKDROP,
            0,
            tokens.SPACE_LG,
            tokens.SPACE_MD,
        ),
    )

    ai_card = _settings_card(
        [
            _setting_row(
                ft.Icons.ROUTER_ROUNDED,
                "LM Router",
                "Local model gateway — starts with the app and stays running.",
            ),
            router_detail,
            _divider(),
            _setting_row(
                ft.Icons.SUBJECT_ROUNDED,
                "What it does",
                "Adds a narrative investigation summary to exported reports. "
                "The report is sent through your local LM Router to the "
                "model you select.",
            ),
            _divider(),
            _setting_row(
                ft.Icons.SMART_TOY_ROUNDED,
                "AI model",
                model_subtitle,
                ft.Row(
                    [
                        model_control,
                        ft.IconButton(
                            ft.Icons.REFRESH_ROUNDED,
                            icon_size=tokens.ICON_SM,
                            tooltip="Refresh the model list",
                            on_click=lambda e: asyncio.create_task(
                                _refresh_ai_models(e)
                            ),
                        ),
                    ],
                    spacing=tokens.SPACE_XS,
                    wrap=True,
                ),
            ),
        ]
    )

    content = ft.ListView(
        controls=[
            ft.Container(height=tokens.SPACE_SM),
            SectionHeader("PREFERENCES"),
            preferences_card,
            build_native_ad(size="medium"),
            SectionHeader("SCAN PARAMETERS"),
            scan_card,
            build_native_ad(size="small"),
            SectionHeader("EMAIL INTELLIGENCE"),
            email_card,
            build_native_ad(size="medium"),
            SectionHeader("PHONE INTELLIGENCE", badge=True),
            phone_card,
            build_native_ad(size="small"),
            SectionHeader("NETWORK & PROXY"),
            network_card,
            build_native_ad(size="medium"),
            SectionHeader("ENRICHMENT"),
            enrichment_card,
            build_native_ad(size="small"),
            SectionHeader("CONNECTION & SPEED"),
            performance_card,
            build_native_ad(size="medium"),
            SectionHeader("CUSTOM MANIFEST"),
            manifest_card,
            SectionHeader("MAIGRET ENGINE"),
            engine_card,
            build_native_ad(size="small"),
            SectionHeader("AI ANALYSIS"),
            ai_card,
            SectionHeader("TROUBLESHOOTING & LOGS"),
            logs_card,
            SectionHeader("ABOUT"),
            about_card,
            ft.Container(height=tokens.SPACE_XXXL),
        ],
        spacing=0,
        expand=True,
    )

    header_controls: list[Control] = [
        AppHeader(
            page,
            title="Settings",
            subtitle="Preferences & site database",
        ),
    ]
    if banner:
        header_controls.append(banner)

    return ft.Column(
        controls=[
            *header_controls,
            content,
        ],
        expand=True,
        spacing=0,
    )
