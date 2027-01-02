"""Sherlock — main entry point and AppController.

`AppController` owns the long-lived services (storage, ads, sherlock
search engine, email OSINT, profile enrichment) and the AppState
observable singleton. It also builds the `ControllerMethods` dataclass
that bridges the controller layer to the React-style component tree
(`AppShell` and its descendants).

View navigation is handled inside `AppShell` via `use_state` + injected
controller methods. `start_search` / `_apply_progress` only mutate the
observable state; the UI re-renders automatically.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from typing import Any

import flet as ft

from components.update_dialog import show_update_dialog
from core.constants import (
    APP_NAME,
    APP_VERSION,
    EMAIL_CONCURRENCY_RANGE,
    EMAIL_FINGERPRINT_VALUES,
    EMAIL_TIMEOUT_RANGE,
    ERR_GENERIC,
    ERR_INVALID_EMAIL,
    ERR_INVALID_PHONE,
    ERR_NETWORK,
    KIRI_CATALOG_REFRESH_S,
    LEGACY_STORAGE_AI_MODEL,
    MAX_CONNECTIONS_RANGE,
    MODE_EMAIL,
    MODE_PHONE,
    MODE_USERNAME,
    MSG_OFFLINE,
    MSG_ONLINE,
    MSG_SEARCH_OFFLINE,
    PHONE_CONCURRENCY_RANGE,
    PHONE_TIMEOUT_RANGE,
    REQUEST_TIMEOUT_RANGE,
    STORAGE_AI_MODEL,
    STORAGE_AUTO_DISABLE,
    STORAGE_CACHED_RESULTS,
    STORAGE_CACHED_SITES,
    STORAGE_CHECK_DOMAINS,
    STORAGE_CLOUDFLARE_URL,
    STORAGE_COOKIES_PATH,
    STORAGE_DB_UNHEALTHY,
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
    STORAGE_HISTORY,
    STORAGE_I2P_PROXY,
    STORAGE_IGNORE_IDS,
    STORAGE_INCLUDE_TAGS,
    STORAGE_LOCAL_DB,
    STORAGE_MANIFEST,
    STORAGE_MAX_CONNECTIONS,
    STORAGE_NSFW,
    STORAGE_ONBOARDING_DONE,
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
    STORAGE_SEARCH_MODE,
    STORAGE_SELECTED_SITES,
    STORAGE_SORT_AZ,
    STORAGE_THEME,
    STORAGE_TIMEOUT,
    clamp_range,
)
from core.logger_handler import in_memory_log_handler
from core.state import state
from core.theme import AppTheme
from services import job_descriptor
from services.ad_service import AdService
from services.email_service import EmailResult, EmailSearchProgress, EmailService
from services.enrich_service import EnrichService
from services.job_registry import registry
from services.notification_service import NotificationService, center
from services.phone_service import (
    PhoneMetadata,
    PhoneResult,
    PhoneSearchProgress,
    PhoneService,
)
from services.sherlock_service import SearchProgress, SherlockService, SiteResult
from services.storage_service import StorageService, get_storage
from services.ui_binding import binding
from services.update_service import UpdateService
from state.controller_ctx import (
    ControllerMethods,
    ControllerMethodsCtx,
)

logger = logging.getLogger("sherlock")
_ATEXIT_REGISTERED = False


def _int_or(raw: str | None, default: int) -> int:
    """Parse a stored integer without letting one bad value abort settings."""
    try:
        return int(raw) if raw is not None else default
    except (TypeError, ValueError):
        logger.warning("Ignoring malformed integer setting: %r", raw)
        return default


def _clamped_setting(raw: str | None, default: int, bounds: tuple[int, int]) -> int:
    """Load a saved number and keep it inside the control's own range.

    Legacy builds could store values the current sliders cannot render (e.g.
    a concurrency of 1 with a 4–30 slider), which makes Flet raise during the
    first render. Clamp instead of crashing, and say so once.
    """
    value = _int_or(raw, default)
    clamped = clamp_range(value, bounds)
    if clamped != value:
        logger.info(
            "Adjusted saved setting %d → %d to match its control range %s",
            value,
            clamped,
            bounds,
        )
    return clamped


def _result_key(result) -> str:
    """Unique key per claim, so two targets on one site both survive."""
    return "|".join(
        (
            str(getattr(result, "site_name", "") or ""),
            str(getattr(result, "target", "") or ""),
            str(getattr(result, "url_user", "") or getattr(result, "url_main", "") or ""),
        )
    )


def _email_scope(only_modules) -> tuple[set[str] | None, set[str] | None]:
    """Resolve the email discovery scope for one scan.

    An explicit validator list always wins over the broad category scope:
    the focused re-check names one validator, and the Settings module picker
    is an exact choice. Categories apply only when no modules are selected,
    so the two controls can never silently intersect to zero checks.
    """
    explicit = {
        str(name).strip()
        for name in (only_modules or set())
        if str(name).strip()
    }
    if explicit:
        return explicit, None
    modules = {
        str(name).strip()
        for name in (getattr(state, "email_modules", None) or [])
        if str(name).strip()
    }
    if modules:
        return modules, None
    categories = {
        str(name).strip()
        for name in (getattr(state, "email_categories", None) or [])
        if str(name).strip()
    }
    return None, categories or None


class AppController:
    """Top-level controller owning services and reactive state."""

    def __init__(self, page: ft.Page):
        self.page = page
        self.storage: StorageService | None = None
        self.ad_service: AdService | None = None
        self.sherlock_service: SherlockService | None = None
        self.email_service: EmailService | None = None
        self.phone_service: PhoneService | None = None
        self.enrich_service: EnrichService | None = None
        self.update_service: UpdateService | None = None
        self.connectivity: ft.Connectivity | None = None
        self.notifications: NotificationService | None = None
        self._interrupted_job: tuple[str, str] | None = None
        self._interrupted_count = 0
        # Main-thread event loop, captured in init(). Worker threads
        # (the sherlock scan thread) bridge progress callbacks onto it
        # via asyncio.run_coroutine_threadsafe — page.run_task cannot be
        # used off the main loop (it resolves session.connection.loop in
        # a context with no running loop and drops the coroutine).
        self._main_loop: asyncio.AbstractEventLoop | None = None
        # Shared controller-methods instance the component tree reads via
        # use_context(ControllerMethodsCtx). AppShell mutates the view-
        # navigation closures in-place; we hand AppShell a reference so
        # our own methods (start_search, etc.) can invoke them too.
        self._controller_methods: ControllerMethods | None = None
        # Round-robin cursor for the optional email proxy pool.
        self._proxy_cursor: int = 0
        # Streaming real-time enrichment queue & task
        self._enrich_queue: asyncio.Queue[str] | None = None
        self._enriched_seen: set[str] = set()
        self._enrich_worker_task: asyncio.Task | None = None
        # Handles of the in-flight search tasks, one per mode. Username and
        # email use separate engines and may run together; a second scan of
        # the same mode is rejected while that mode's task is still live.
        self._username_task: asyncio.Task | None = None
        self._email_task: asyncio.Task | None = None
        self._phone_task: asyncio.Task | None = None
        # Coalesced progress bridge throttling, one latest snapshot per mode.
        self._last_progress_emit: float = 0.0
        self._pending_progress: dict[str, Any] = {}
        self._progress_emit_scheduled: bool = False
        # Single render-budget flusher: ALL scan-time observable mutations
        # (progress ticks + enrichment batches) funnel through one task that
        # bumps progress_version at most ~2x/sec. Every bump re-renders the
        # whole tree on the main loop (Flet has no internal batching), so
        # per-URL enrichment bumps and 5Hz ticks were saturating the loop —
        # the scan freeze. Completions/cancellations bump directly.
        self._render_dirty: bool = False
        self._pending_enrichments: dict[str, dict] = {}
        self._render_flush_task: asyncio.Task | None = None
        # Strong references for fire-and-forget tasks (asyncio only keeps
        # weak refs; a dropped history/video task can be GC'd mid-flight).
        self._background_tasks: set[asyncio.Task] = set()
        # Serializes the history read-modify-write across the primary-done
        # bridge and the final upsert.
        self._history_lock = asyncio.Lock()
        # Router supervision cadence: fast while the app is visible, slow
        # while backgrounded (Colab/DDGS watchdog contract).
        self._ai_router_background = False
        # A focused email re-check renders the existing full result set while
        # it runs; its one-validator progress must not blank the tabs.
        self._focused_email_scan = False
        # Foreground tracking + update-check coalescing. Android can emit
        # SHOW and RESUME together on one return; only a real transition into
        # the foreground should start an update check.
        self._foreground = False
        self._update_check_running = False

    # --- Lifecycle ----------------------------------------------------

    def _sync_search_flag(self) -> None:
        """`is_searching` is the OR of the three independent mode flags."""
        state.is_searching = bool(
            state.username_searching
            or state.email_searching
            or state.phone_searching
        )
        binding.notify()

    @staticmethod
    def _current_task() -> asyncio.Task | None:
        try:
            return asyncio.current_task()
        except RuntimeError:
            return None

    def _kill_username_activity(self, reason: str) -> None:
        """Stop only the username engine, leaving a live email scan alone."""
        current = self._current_task()
        was_live = state.username_searching or registry.current_id(MODE_USERNAME)
        self._enrich_queue = None
        if self._enrich_worker_task and not self._enrich_worker_task.done():
            self._enrich_worker_task.cancel()
            self._enrich_worker_task = None
        if not registry.cancel(MODE_USERNAME) and hasattr(
            self.sherlock_service, "cancel"
        ):
            self.sherlock_service.cancel()
        if (
            self._username_task
            and self._username_task is not current
            and not self._username_task.done()
        ):
            self._username_task.cancel()
        state.username_searching = False
        self._sync_search_flag()
        if was_live:
            logger.info("KILL %s → username scan stopped", reason)

    def _kill_email_activity(self, reason: str) -> None:
        """Stop only the email engine, leaving a live username scan alone."""
        current = self._current_task()
        was_live = state.email_searching or registry.current_id(MODE_EMAIL)
        if not registry.cancel(MODE_EMAIL) and hasattr(self.email_service, "cancel"):
            self.email_service.cancel()
        if (
            self._email_task
            and self._email_task is not current
            and not self._email_task.done()
        ):
            self._email_task.cancel()
        state.email_searching = False
        self._sync_search_flag()
        if was_live:
            logger.info("KILL %s → email scan stopped", reason)

    def _kill_phone_activity(self, reason: str) -> None:
        """Stop only the phone engine, leaving the other scans alone."""
        current = self._current_task()
        was_live = state.phone_searching or registry.current_id(MODE_PHONE)
        if not registry.cancel(MODE_PHONE) and hasattr(self.phone_service, "cancel"):
            self.phone_service.cancel()
        if (
            self._phone_task
            and self._phone_task is not current
            and not self._phone_task.done()
        ):
            self._phone_task.cancel()
        state.phone_searching = False
        self._sync_search_flag()
        if was_live:
            logger.info("KILL %s → phone scan stopped", reason)

    def _kill_all_activity(self, reason: str) -> None:
        """Instantly kill every running search activity.

        Used when a cached result replaces the live view or the app is
        tearing down. Starting one mode does NOT use this: an email scan
        must not cancel a username scan (they use independent engines).
        """
        if self._render_flush_task and not self._render_flush_task.done():
            self._render_flush_task.cancel()
            self._render_flush_task = None
        self._kill_username_activity(reason)
        self._kill_email_activity(reason)
        self._kill_phone_activity(reason)
        state.is_searching = False
        state.username_searching = False
        state.email_searching = False
        state.phone_searching = False
        for mode in (MODE_USERNAME, MODE_EMAIL, MODE_PHONE):
            try:
                asyncio.create_task(center.cancelled(mode))
            except Exception:
                pass
        try:
            asyncio.create_task(self._clear_active_job())
        except Exception:
            pass
        logger.info("KILL %s → all scan activity stopped", reason)

    def _after_cached_kill(self, mode: str, job_id: str | None = None) -> None:
        """Finish bookkeeping for a scan stopped by opening cached results."""
        try:
            asyncio.create_task(center.cancelled(mode))
            asyncio.create_task(self._clear_active_job(mode, job_id=job_id))
        except Exception:
            pass

    def _select_resume_surface(self) -> None:
        """Land on the surface that matches what is actually still running.

        The saved `search_mode` is the last mode the user looked at, not the
        mode of a scan that survived the activity recreation. Without this, a
        live username scan reopened onto the finished email Results.
        """
        if state.pending_view:
            return
        active = [
            job
            for job in registry.active()
            if job.mode in (MODE_USERNAME, MODE_EMAIL, MODE_PHONE)
        ]
        if not active:
            return
        live_modes = {job.mode for job in active}
        state.username_searching = MODE_USERNAME in live_modes
        state.email_searching = MODE_EMAIL in live_modes
        state.phone_searching = MODE_PHONE in live_modes
        state.is_searching = True
        if len(active) > 1:
            # Two scans are live: the dashboard banners show both and let the
            # user pick; guessing one mode would hide the other.
            state.pending_view = "dashboard"
            return
        mode = active[0].mode
        previous_mode = state.search_mode
        state.search_mode = mode
        if mode != previous_mode:
            state.results_tab = 0
            state.results_filter = ""
            state.filter_reset_version += 1
        progress = (
            state.email_progress
            if mode == MODE_EMAIL
            else (
                state.phone_progress
                if mode == MODE_PHONE
                else state.username_progress
            )
        )
        if progress is None:
            # The job exists but has not published its first snapshot yet.
            state.pending_view = "dashboard"
            return
        state.search_progress = progress

    def _register_search_task(self, mode: str) -> None:
        """Register the calling task as the active task for one mode."""
        task = asyncio.current_task()
        if mode == MODE_EMAIL:
            self._email_task = task
        elif mode == MODE_PHONE:
            self._phone_task = task
        else:
            self._username_task = task
        registry.attach_task(mode, task)
        if task is not None:
            task.add_done_callback(
                lambda finished, m=mode: registry.finish(m, task=finished)
            )
        self._start_render_flusher()

    def _start_render_flusher(self) -> None:
        """Start the single render-budget flusher shared by both modes."""
        if self._render_flush_task and not self._render_flush_task.done():
            return
        self._render_dirty = False
        self._render_flush_task = asyncio.create_task(self._render_flusher())

    async def _render_flusher(self) -> None:
        """Apply scan-time enrichment batches and ask the active page to bump.

        The process-global binding runs the progress_version bump under the
        CURRENT page's context. Direct writes from a task owned by a destroyed
        page would otherwise schedule updates on the dead Flet session.
        """
        try:
            while True:
                await asyncio.sleep(0.5)
                if not self._render_dirty:
                    continue
                self._render_dirty = False
                if self._pending_enrichments:
                    batch = self._pending_enrichments
                    self._pending_enrichments = {}
                    state.enrichments.update(batch)
                    state.enrichment_version += 1
                # Dirty alone means render — the enrichment tail after a
                # scan completes also lands here (is_searching already False).
                binding.notify()
        except asyncio.CancelledError:
            pass

    async def init(self) -> None:
        """Configure the page, init services, load state, mount AppShell."""
        logger.info("Starting %s v%s", APP_NAME, APP_VERSION)
        self._main_loop = asyncio.get_running_loop()

        self.page.title = APP_NAME
        self.page.padding = 0
        self.page.spacing = 0
        # Bundled variable font (src/assets/fonts/Outfit-Variable.ttf) —
        # offline first paint, no Google-Fonts fetch on launch.
        self.page.fonts = {"Outfit": "fonts/Outfit-Variable.ttf"}
        self.page.theme = AppTheme.get_light_theme()
        self.page.dark_theme = AppTheme.get_dark_theme()
        self.page.theme.font_family = "Outfit"
        self.page.dark_theme.font_family = "Outfit"
        self.page.theme_mode = ft.ThemeMode.SYSTEM
        self.page.window.min_width = 360
        self.page.window.min_height = 600

        # One shared FilePicker for the whole session. Flet auto-registers a
        # Service constructed under a live page; platform_services keeps the
        # strong reference, so no page.services append is needed.
        from core.platform_services import file_picker as shared_file_picker

        self.file_picker = shared_file_picker()

        # Connectivity service — native listener for device network state.
        # Drives state.is_online (offline banner, transition toasts, and
        # the search gate). page.on_disconnect is NOT a substitute: it is
        # the Flet web-client session event, not internet availability.
        self.connectivity = ft.Connectivity()
        self.connectivity.on_change = self._on_connectivity_change
        self.page.services.append(self.connectivity)
        self.page.run_task(self._init_connectivity)
        self.page.on_app_lifecycle_state_change = self._on_lifecycle_change
        # The app starts foreground: the platform's initial SHOW/RESUME is not
        # a return from background and must not double the startup check.
        self._foreground = True

        # Android foreground service + notification + screen wake lock. The
        # service is page-bound; the center is process-global so work started
        # by an old page keeps driving the current page's notification.
        self.notifications = NotificationService(self.page)
        center.bind(self.notifications)
        binding.attach(self.page)
        # A new page has no mounted AI dialog; let AppShell reopen a pending
        # result even if the old page's close handler has not run yet.
        state.ai_dialog_open = False
        if self.notifications.notifications is not None:
            self.page.run_task(self.notifications.request_permission)

        # Init services
        self.storage = get_storage(self.page)
        self.ad_service = AdService(self.page)
        # Fresh page session: old pooled NativeAd controls belong to the
        # previous page and must never be reused after activity recreation.
        from components.native_ad import clear_ad_pool

        clear_ad_pool()
        # Engines are process-global: a recreated page must be able to see
        # and cancel a scan started by the previous page.
        self.sherlock_service = registry.sherlock_service()
        self.email_service = registry.email_service()
        self.phone_service = registry.phone_service()
        self.enrich_service = registry.enrich_service()
        self.update_service = UpdateService()

        # Ask the platform for the installed app's real version/build/store
        # (Flet Page.get_package_info) before anything reads a version.
        await self._load_package_info()

        # Load saved state
        await self._load_saved_state()
        self._select_resume_surface()

        # Gather UMP consent then preload interstitial (Play policy)
        async def _consent_and_preload():
            await self.ad_service.gather_consent()
            await self.ad_service.preload_interstitial()

        self.page.run_task(_consent_and_preload)

        # Check for remote updates / announcements in background
        self.page.run_task(self.check_for_updates)

        # Keep the LM Router attached/embedded for the whole session.
        self.page.run_task(self._supervise_ai_router)

        # Mount the React-style component tree
        from app_shell import AppShell

        refresh_sites = (
            self._load_and_cache_sites
            if self.sherlock_service.is_available
            else (lambda: asyncio.sleep(0))
        )

        methods = ControllerMethods(
            refresh_sites=refresh_sites,
            start_search=self.start_search,
            cancel_search=self.cancel_search,
            start_email_search=self.start_email_search,
            cancel_email_search=self.cancel_email_search,
            start_phone_search=self.start_phone_search,
            cancel_phone_search=self.cancel_phone_search,
            save_selected_sites=self.save_selected_sites,
            check_for_updates=self.check_for_updates,
            open_update_dialog=self.open_update_dialog,
            set_onboarding_done=self.set_onboarding_done,
            open_cached_result=self.open_cached_result,
            run_db_health=self.run_db_health,
            update_database=self.update_database,
            database_stats=self.database_stats,
            fetch_ai_models=self.fetch_ai_models,
            show_interstitial=self.show_interstitial,
        )
        self._controller_methods = methods

        # Flet 1.2.3 system Back: the root View blocks its own pop and asks
        # on_confirm_pop what Back means. In-app navigation consumes it
        # (confirm_pop(False)); only the dashboard root allows the pop so
        # Android can finish the activity.
        async def _confirm_shell_pop(event):
            should_pop = False
            try:
                should_pop = not bool(methods.handle_system_back())
            except Exception:
                logger.debug("system-back handling failed", exc_info=True)
            finally:
                try:
                    await event.control.confirm_pop(should_pop)
                except Exception:
                    logger.debug("system-back confirm failed", exc_info=True)

        self.page.on_view_pop = None

        state.viewport_width = int(getattr(self.page, "width", 0) or 0)

        def _on_resize(e=None):
            # Page width is not observable; record it and bump so
            # width-dependent rows (Settings stacks under 600 px) re-render.
            width = getattr(e, "width", None) or getattr(self.page, "width", 0) or 0
            state.viewport_width = int(width)
            state.viewport_version += 1

        self.page.on_resize = _on_resize
        self.page.render(lambda: ControllerMethodsCtx(methods, lambda: AppShell()))
        try:
            shell_view = self.page.views[0]
            shell_view.can_pop = False
            shell_view.on_confirm_pop = _confirm_shell_pop
            self.page.update()
        except Exception:
            logger.debug("system-back confirm install failed", exc_info=True)
        logger.info("AppShell mounted successfully")
        # Warm the site database after the first frame is on screen; the load
        # runs in a worker thread and never gates the UI.
        self.page.run_task(self._preload_sites)
        if self._interrupted_job:
            mode, target = self._interrupted_job
            label = f"{target}" if mode != "email" else target
            if self._interrupted_count > 1:
                text = (
                    f"{self._interrupted_count} previous scans were interrupted. "
                    "Open History to run them again."
                )
            else:
                text = (
                    f"The previous {mode or 'OSINT'} scan for {label} was "
                    "interrupted. Open History to run it again."
                )
            self._show_snack(text, duration=10000)

    async def _load_package_info(self) -> None:
        """Read the built app's version/build/installer from the platform.

        On `flet run` the same call describes the Flet client, not this app,
        so the result is trusted only when the package name identifies
        Sherlock. Otherwise the build constants stay authoritative.
        """
        if not hasattr(self.page, "get_package_info"):
            return
        try:
            info = await self.page.get_package_info()
        except Exception as exc:
            logger.info("Package info unavailable: %s", exc)
            return
        package_name = str(getattr(info, "package_name", "") or "")
        app_name = str(getattr(info, "app_name", "") or "")
        if not (
            package_name in {"ng.kiri.sherlock", "sherlock", "Sherlock"}
            or app_name in {"Sherlock", "sherlock"}
        ):
            logger.info(
                "Package info describes the Flet client (%s/%s) — using build constants",
                app_name or "?",
                package_name or "?",
            )
            return
        state.installed_version = str(getattr(info, "version", "") or "")
        try:
            state.installed_build = int(getattr(info, "build_number", 0) or 0)
        except (TypeError, ValueError):
            state.installed_build = 0
        state.installer_store = str(getattr(info, "installer_store", "") or "")
        state.build_signature = str(getattr(info, "build_signature", "") or "")
        for field, value in (
            ("install_time", getattr(info, "install_time", None)),
            ("update_time", getattr(info, "update_time", None)),
        ):
            if value is not None:
                setattr(state, field, value.strftime("%d %b %Y · %H:%M"))
        if self.update_service:
            self.update_service.current_build = state.app_build
        logger.info(
            "Installed package: v%s (build %s) via %s",
            state.app_version,
            state.app_build,
            state.installer_store or "unknown installer",
        )

    @staticmethod
    def _split_tags(raw: str | None) -> list[str]:
        return [item.strip() for item in (raw or "").split(",") if item.strip()]

    async def _load_saved_state(self) -> None:
        """Load saved settings from storage into observable state."""
        if not self.storage:
            return
        try:
            saved_theme = await self.storage.get(STORAGE_THEME)
            if saved_theme == "dark":
                self.page.theme_mode = ft.ThemeMode.DARK
            elif saved_theme == "system":
                self.page.theme_mode = ft.ThemeMode.SYSTEM
            else:
                self.page.theme_mode = ft.ThemeMode.LIGHT

            nsfw_raw = await self.storage.get(STORAGE_NSFW)
            if nsfw_raw is not None:
                state.nsfw_enabled = nsfw_raw == "true"
            else:
                state.nsfw_enabled = True

            excl_raw = await self.storage.get(STORAGE_EXCLUSIONS)
            if excl_raw is not None:
                state.ignore_exclusions = excl_raw == "true"
            else:
                state.ignore_exclusions = False

            timeout_raw = await self.storage.get(STORAGE_TIMEOUT)
            if timeout_raw:
                state.timeout = _clamped_setting(
                    timeout_raw, state.timeout, REQUEST_TIMEOUT_RANGE
                )

            local_db_raw = await self.storage.get(STORAGE_LOCAL_DB)
            if local_db_raw:
                state.use_local_db = local_db_raw == "true"

            selected_raw = await self.storage.get(STORAGE_SELECTED_SITES)
            if selected_raw:
                state.selected_sites = selected_raw.split(",")
            else:
                state.selected_sites = []

            # Warm site-name cache — lets the Sites screen and the Home
            # targets card show real names before the first load lands.
            cache_raw = await self.storage.get(STORAGE_CACHED_SITES)
            if cache_raw:
                try:
                    names = json.loads(cache_raw)
                    if isinstance(names, list) and names:
                        state.sites_cache = sorted(names, key=str.lower)
                        state.sites_total = len(names)
                        state.sites_version += 1
                except Exception:
                    logger.warning("Site cache unreadable; will repopulate on load")

            manifest_raw = await self.storage.get(STORAGE_MANIFEST)
            state.custom_manifest = manifest_raw if manifest_raw else ""

            # Email mode settings
            search_mode_raw = await self.storage.get(STORAGE_SEARCH_MODE)
            if search_mode_raw in (MODE_USERNAME, MODE_EMAIL, MODE_PHONE):
                state.search_mode = search_mode_raw

            email_timeout_raw = await self.storage.get(STORAGE_EMAIL_TIMEOUT)
            if email_timeout_raw:
                state.email_timeout = _clamped_setting(
                    email_timeout_raw, state.email_timeout, EMAIL_TIMEOUT_RANGE
                )

            conc_raw = await self.storage.get(STORAGE_EMAIL_CONCURRENCY)
            if conc_raw:
                state.email_concurrency = _clamped_setting(
                    conc_raw, state.email_concurrency, EMAIL_CONCURRENCY_RANGE
                )
            only_found_raw = await self.storage.get(STORAGE_EMAIL_ONLY_FOUND)
            if only_found_raw is not None:
                state.email_only_found = only_found_raw == "true"
            fingerprint_raw = await self.storage.get(STORAGE_EMAIL_FINGERPRINT)
            if fingerprint_raw in EMAIL_FINGERPRINT_VALUES:
                state.email_fingerprint = fingerprint_raw
            retry_raw = await self.storage.get(STORAGE_EMAIL_RETRY)
            if retry_raw is not None:
                state.email_retry_failed = retry_raw == "true"
            loud_raw = await self.storage.get(STORAGE_EMAIL_ALLOW_LOUD)
            if loud_raw is not None:
                state.email_allow_loud = loud_raw == "true"
            state.email_categories = self._split_tags(
                await self.storage.get(STORAGE_EMAIL_CATEGORIES)
            )
            state.email_modules = self._split_tags(
                await self.storage.get(STORAGE_EMAIL_MODULES)
            )
            # A saved scope can outlive the Loud/NSFW gate that created it
            # (e.g. loud was disabled in an older build). Keep only choices
            # that can actually run now, so the first scan cannot select 0.
            from services import user_scanner_email as _us_email

            active_modules = {
                name.lower()
                for name in _us_email.module_names(
                    bool(state.nsfw_enabled),
                    bool(state.email_allow_loud),
                )
            }
            if active_modules:
                state.email_modules = [
                    name
                    for name in state.email_modules
                    if str(name).lower() in active_modules
                ]
            active_categories = {
                name.lower()
                for name in _us_email.category_names(
                    bool(state.nsfw_enabled),
                    bool(state.email_allow_loud),
                )
            }
            if active_categories:
                state.email_categories = [
                    name
                    for name in state.email_categories
                    if str(name).lower() in active_categories
                ]
            cross_raw = await self.storage.get(STORAGE_EMAIL_CROSS_SCAN)
            if cross_raw is not None:
                state.email_cross_scan = cross_raw == "true"
            cross_links_raw = await self.storage.get(STORAGE_EMAIL_CROSS_LINKS)
            if cross_links_raw in ("all", "verified", "none"):
                state.email_cross_links = cross_links_raw
            cross_emails_raw = await self.storage.get(STORAGE_EMAIL_CROSS_EMAILS)
            if cross_emails_raw in ("all", "verified", "none"):
                state.email_cross_emails = cross_emails_raw
            pdf_media_raw = await self.storage.get(STORAGE_EMAIL_PDF_MEDIA)
            if pdf_media_raw is not None:
                state.email_pdf_media = pdf_media_raw == "true"
            proxy_pool_raw = await self.storage.get(STORAGE_PROXY_POOL)
            state.proxy_pool = self._split_tags(proxy_pool_raw)
            proxy_raw = await self.storage.get(STORAGE_PROXY_URL)
            if proxy_raw:
                state.proxy_url = proxy_raw
            enrich_mode_raw = await self.storage.get(STORAGE_ENRICHMENT_MODE)
            if enrich_mode_raw in ("basic", "full"):
                state.enrichment_mode = enrich_mode_raw

            phone_region_raw = await self.storage.get(STORAGE_PHONE_REGION)
            if phone_region_raw:
                state.phone_region = phone_region_raw
            phone_timeout_raw = await self.storage.get(STORAGE_PHONE_TIMEOUT)
            if phone_timeout_raw:
                state.phone_timeout = _clamped_setting(
                    phone_timeout_raw, state.phone_timeout, PHONE_TIMEOUT_RANGE
                )
            phone_concurrency_raw = await self.storage.get(STORAGE_PHONE_CONCURRENCY)
            if phone_concurrency_raw:
                state.phone_concurrency = _clamped_setting(
                    phone_concurrency_raw,
                    state.phone_concurrency,
                    PHONE_CONCURRENCY_RANGE,
                )
            state.phone_categories = self._split_tags(
                await self.storage.get(STORAGE_PHONE_CATEGORIES)
            )
            state.phone_modules = self._split_tags(
                await self.storage.get(STORAGE_PHONE_MODULES)
            )
            # Same stale-scope guard as email: a saved category/module that
            # this phonsint build no longer ships would otherwise select 0.
            phone = getattr(self, "phone_service", None)
            if phone is not None:
                try:
                    phone_categories = {
                        name.lower(): name for name in phone.categories()
                    }
                    if phone_categories:
                        state.phone_categories = [
                            phone_categories[str(name).lower()]
                            for name in state.phone_categories
                            if str(name).lower() in phone_categories
                        ]
                    phone_modules = {
                        name.lower(): name for name in phone.module_names()
                    }
                    if phone_modules:
                        state.phone_modules = [
                            phone_modules[str(name).lower()]
                            for name in state.phone_modules
                            if str(name).lower() in phone_modules
                        ]
                except Exception as exc:
                    logger.debug("Phone scope prune skipped: %s", exc)

            scan_depth_raw = await self.storage.get(STORAGE_SCAN_DEPTH)
            from core.constants import SCAN_DEPTH_VALUES

            if scan_depth_raw in SCAN_DEPTH_VALUES:
                state.scan_depth = scan_depth_raw

            kw_raw = await self.storage.get(STORAGE_SEARCH_KEYWORDS)
            if kw_raw is not None:
                state.search_keywords = kw_raw
            deep_raw = await self.storage.get(STORAGE_DEEP_ENRICH)
            if deep_raw is not None:
                state.deep_enrich = deep_raw == "true"
            unhealthy_raw = await self.storage.get(STORAGE_DB_UNHEALTHY)
            if unhealthy_raw:
                try:
                    loaded_flags = json.loads(unhealthy_raw)
                    if isinstance(loaded_flags, list):
                        state.unhealthy_sites = [str(n) for n in loaded_flags]
                except Exception:
                    logger.warning("DB health flags unreadable; ignoring")
            cookies_raw = await self.storage.get(STORAGE_COOKIES_PATH)
            if cookies_raw:
                state.cookies_path = cookies_raw
            i2p_raw = await self.storage.get(STORAGE_I2P_PROXY)
            if i2p_raw:
                state.i2p_proxy = i2p_raw
            cd_raw = await self.storage.get(STORAGE_CHECK_DOMAINS)
            if cd_raw is not None:
                state.check_domains = cd_raw == "true"
            rec_raw = await self.storage.get(STORAGE_RECURSIVE_SEARCH)
            if rec_raw is not None:
                state.recursive_search = rec_raw == "true"

            ext_raw = await self.storage.get(STORAGE_EXTRACT_INFO)
            if ext_raw is not None:
                state.extract_info = ext_raw == "true"

            max_conn_raw = await self.storage.get(STORAGE_MAX_CONNECTIONS)
            if max_conn_raw and max_conn_raw.isdigit():
                state.max_connections = _clamped_setting(
                    max_conn_raw, state.max_connections, MAX_CONNECTIONS_RANGE
                )

            retries_raw = await self.storage.get(STORAGE_RETRIES)
            if retries_raw and retries_raw.isdigit():
                state.retries = _int_or(retries_raw, state.retries)

            dns_res_raw = await self.storage.get(STORAGE_DNS_RESOLVER)
            if dns_res_raw in ("async", "threaded"):
                state.dns_resolver = dns_res_raw

            state.cloudflare_bypass_url = (
                await self.storage.get(STORAGE_CLOUDFLARE_URL) or ""
            )
            permute_raw = await self.storage.get(STORAGE_PERMUTE)
            if permute_raw is not None:
                state.permute_usernames = permute_raw == "true"
            sort_raw = await self.storage.get(STORAGE_SORT_AZ)
            if sort_raw is not None:
                state.sort_results_az = sort_raw == "true"
            auto_raw = await self.storage.get(STORAGE_AUTO_DISABLE)
            if auto_raw is not None:
                state.auto_disable_unhealthy = auto_raw == "true"
            state.ignore_ids = self._split_tags(
                await self.storage.get(STORAGE_IGNORE_IDS)
            )
            state.include_tags = self._split_tags(
                await self.storage.get(STORAGE_INCLUDE_TAGS)
            )
            state.exclude_tags = self._split_tags(
                await self.storage.get(STORAGE_EXCLUDE_TAGS)
            )
            saved_model = await self.storage.get(STORAGE_AI_MODEL)
            if not saved_model:
                # One-time read of the pre-2.3.0 key.
                saved_model = await self.storage.get(LEGACY_STORAGE_AI_MODEL)
            state.ai_model = saved_model or ""

            cached_res_raw = await self.storage.get(STORAGE_CACHED_RESULTS)
            if cached_res_raw:
                try:
                    res_map = json.loads(cached_res_raw)
                    if isinstance(res_map, dict):
                        state.results_cache.update(res_map)
                except Exception:
                    logger.warning("Failed to deserialize cached results from storage")

            onboarding_done = await self.storage.get(STORAGE_ONBOARDING_DONE)
            if onboarding_done == "true":
                state.has_accepted_terms = True
                state.is_first_launch = False

            # Per-mode descriptors with no live process-global job mean the
            # process died mid-scan. Never present them as live progress.
            interrupted: list[tuple[str, str]] = []
            for mode in (MODE_USERNAME, MODE_EMAIL, MODE_PHONE):
                key = self._active_job_key(mode)
                active_raw = await self.storage.get(key)
                if not active_raw:
                    continue
                if registry.get(mode) is not None:
                    # Warm reopen with this mode still live: keep its descriptor.
                    continue
                await self.storage.delete(key)
                try:
                    descriptor = json.loads(active_raw)
                    target = str(descriptor.get("target") or "")
                except Exception:
                    target = ""
                if target:
                    interrupted.append((mode, target))
                    logger.warning(
                        "Previous %s scan for %r was interrupted by process death",
                        mode,
                        target,
                    )
            if interrupted:
                self._interrupted_job = interrupted[0]
                if len(interrupted) > 1:
                    self._interrupted_count = len(interrupted)
        except Exception as e:
            logger.warning("Settings load failed: %s", e)

    async def _preload_sites(self) -> None:
        """Warm the site database in the background after the first frame.

        The whole load/ranking/index build runs in a worker thread and
        publishes a plain snapshot on the main loop, so onboarding and Home
        stay responsive. A failure is logged and surfaced via
        state.sites_error for the Sites screen retry UI.
        """
        if not self.sherlock_service or not self.sherlock_service.is_available:
            state.sites_error = "The site database is unavailable."
            return
        try:
            await self._load_and_cache_sites()
        except Exception as exc:
            logger.exception("Startup site load failed: %s", exc)

    async def _load_and_cache_sites(self) -> None:
        """Load the site database, publish to state, and warm the cache.

        Wraps `SherlockService.load_sites` so the controller (not the
        service) owns persistence. Call sites:
        - startup background preload (`_preload_sites`)
        - `refresh_sites` (used by Settings after manifest/DB changes)
        """
        if not self.sherlock_service:
            return
        count = await self.sherlock_service.load_sites()
        if not count or not state.sites_cache:
            return
        try:
            names = list(state.sites_cache)
            payload = await asyncio.to_thread(json.dumps, names)
            await self.storage.set(STORAGE_CACHED_SITES, payload)
        except Exception as e:
            logger.warning("Failed to cache site names: %s", e)

    @staticmethod
    def _active_job_key(mode: str) -> str:
        return job_descriptor.key_for(mode)

    async def _persist_active_job(
        self, mode: str, target: str, job_id: str
    ) -> None:
        """Small per-mode descriptor so a cold start can report an interruption."""
        if not self.storage:
            return
        try:
            await job_descriptor.persist(self.storage, mode, target, job_id)
        except Exception as exc:
            logger.warning("Could not persist the active job: %s", exc)

    def _clear_active_job(
        self,
        mode: str | None = None,
        *,
        job_id: str | None = None,
        before: float | None = None,
    ):
        cutoff = time.time() if before is None else before
        storage = self.storage
        if not storage:
            async def _noop() -> None:
                return None
            return _noop()

        async def _clear() -> None:
            try:
                await job_descriptor.clear(
                    storage, mode, job_id=job_id, before=cutoff
                )
            except Exception as exc:
                logger.warning("Could not clear the active job: %s", exc)

        return _clear()

    # --- Search -------------------------------------------------------

    async def start_search(self, username: str, id_type: str = "username") -> None:
        """Run a sherlock search. The UI layer (AppShell/HomeScreen) is
        responsible for calling `controller.show_results()` separately
        to switch to the results view — that keeps view navigation in
        the AppShell layer where it belongs.
        """
        if not self.sherlock_service:
            return

        target_clean = username.strip()
        if not target_clean:
            return
        id_type = str(id_type or "username").strip().lower() or "username"

        # SMART RE-ATTACH: If this exact username is already live, show it.
        if (
            state.username_searching
            and state.current_username.strip().lower() == target_clean.lower()
        ):
            logger.info("Re-attaching to ongoing username search for %r", target_clean)
            state.search_mode = MODE_USERNAME
            state.search_progress = state.username_progress
            if self._controller_methods and self._controller_methods.show_results:
                self._controller_methods.show_results()
            return

        # Username + username cannot run on the shared engine safely. The
        # email scan is independent and may keep running.
        if state.username_searching:
            logger.info("Username search blocked: another username scan is live")
            state.search_mode = MODE_USERNAME
            state.search_progress = state.username_progress
            self._show_snack(
                "A username scan is already running. Cancel it or wait for it "
                "to finish before starting another.",
                duration=8000,
            )
            if self._controller_methods and self._controller_methods.show_results:
                self._controller_methods.show_results()
            return

        # Offline gate — reject before killing a live scan or starting a
        # flusher that would idle forever.
        if not state.is_online:
            logger.info("Search blocked: device offline")
            self._show_snack(MSG_SEARCH_OFFLINE, duration=10000)
            return

        # Ask again on every action that starts background work. If the user
        # denied notifications, the scan still runs but the OS notification
        # (and its Cancel action) will be unavailable until they allow it.
        if self.notifications is not None and not await center.ensure_permission():
            self._show_snack(
                "Notifications are off — you won't see progress or Cancel "
                "outside the app. Enable them in Settings → Scan Notifications.",
                duration=10000,
            )

        # Only the username engine is replaced. An email scan is independent.
        self._kill_username_activity(f"username-search[{target_clean}]")
        job = registry.begin(MODE_USERNAME, target_clean, self.sherlock_service)
        if job is None:
            state.search_mode = MODE_USERNAME
            state.search_progress = state.username_progress
            self._show_snack(
                "A username scan is already running. Cancel it or wait for it "
                "to finish before starting another.",
                duration=8000,
            )
            if self._controller_methods and self._controller_methods.show_results:
                self._controller_methods.show_results()
            return
        self._register_search_task(MODE_USERNAME)
        state.scan_generation += 1

        state.current_username = target_clean
        # Close the window where late ticks from the previous username scan
        # still match its cached target list.
        state.search_targets.clear()
        state.target_results.clear()
        state.username_searching = True
        self._sync_search_flag()
        state.search_error = None
        state.recursive_targets = 0
        state.recursive_new_ids = ()
        state.recursive_candidates = []
        state.recursive_current = ""
        state.recursive_found = 0
        state.recursive_errors = 0
        # Reset to a fresh USERNAME-typed progress immediately: the UI
        # switches to ResultsScreen before the first scan tick, and a
        # stale EmailSearchProgress here crashes username-mode render.
        username_progress = SearchProgress(username=target_clean, is_running=True)
        state.username_progress = username_progress
        if state.search_mode == MODE_USERNAME:
            state.search_progress = username_progress
        binding.notify()
        center.job_started(MODE_USERNAME, target_clean)
        await self._persist_active_job(
            MODE_USERNAME, target_clean, job.job_id
        )
        logger.info(
            "WATCHDOG: username search START %r (total_sites pending)",
            target_clean,
        )

        # Interstitial on every search — original v1.4.0 behavior
        if self.ad_service:
            try:
                await self.ad_service.show_interstitial()
            except Exception as exc:
                logger.warning("Interstitial show failed: %s", exc)

        # Initialize streaming real-time enrichment queue & worker task
        self._enriched_seen.clear()
        self._pending_enrichments = {}
        self._enrich_queue = asyncio.Queue()
        if self.enrich_service and self.enrich_service.is_available:
            self._enrich_worker_task = asyncio.create_task(self._drain_enrich_queue())

        # Make sure sites are loaded before searching
        try:
            await self.sherlock_service.load_sites()
        except Exception as e:
            logger.warning("load_sites failed before scan: %s", e)

        # Bridge the thread-shed progress callbacks onto the main loop
        try:
            result = await self.sherlock_service.search(
                username=username,
                on_progress=self._progress_from_thread,
                timeout=state.timeout,
                after_primary=self._on_username_primary_done,
                id_type=id_type,
            )
            # If this scan was cancelled or superseded by another username
            # scan, do not clobber state. An email-mode view does not
            # invalidate a completing username scan.
            if (
                getattr(result, "is_cancelled", False)
                or state.current_username != target_clean
            ):
                logger.info(
                    "WATCHDOG: username search %r cancelled/superseded — ignoring results",
                    username,
                )
                state.username_searching = False
                self._sync_search_flag()
                username_progress.is_running = False
                binding.notify()
                registry.finish(MODE_USERNAME)
                await self._clear_active_job(
                    MODE_USERNAME, job_id=job.job_id
                )
                return

            state.username_searching = False
            self._sync_search_flag()
            state.last_results = {
                _result_key(r): r
                for r in (result.found + result.not_found + result.errors)
            }
            state.last_results_username = username
            logger.info(
                "WATCHDOG: username search COMPLETE %r — %d/%d checked, %d found",
                username,
                result.checked_sites,
                result.total_sites,
                len(result.found),
            )

            await self._save_to_history(
                username, len(result.found), result.total_sites, mode=MODE_USERNAME
            )

            # Final progress apply (enqueues any remaining found URLs).
            # Explicit bump: the flusher only renders while is_searching,
            # and the final result object may be the live one (silent assign).
            await self._apply_progress(result)
            binding.notify()
            registry.finish(MODE_USERNAME)
            await self._clear_active_job(
                MODE_USERNAME, job_id=job.job_id
            )
            await center.finish(
                MODE_USERNAME,
                username,
                ok=True,
                title="Username scan complete",
                body=(
                    f"{len(result.found)} found · "
                    f"{len(result.not_found)} not found · "
                    f"{len(result.errors)} errors"
                ),
            )
            candidates = list(getattr(state, "recursive_candidates", None) or [])
            if (
                getattr(state, "recursive_search", False)
                and candidates
                and self._controller_methods
                and getattr(state, "search_mode", MODE_USERNAME) == MODE_USERNAME
            ):
                try:
                    self._controller_methods.show_results()
                    self._controller_methods.show_recursive_pivots()
                    logger.info(
                        "Recursive review ready for %r: %d discovered ID(s)",
                        username,
                        len(candidates),
                    )
                except Exception as exc:
                    # The page may have been destroyed while the scan ran;
                    # results are stored, so never fail the scan for a sheet.
                    logger.info(
                        "Recursive review could not open after username scan: %s",
                        exc,
                    )
        except asyncio.CancelledError:
            logger.info("WATCHDOG: username search %r killed mid-flight", username)
            raise
        except Exception as e:
            if getattr(state, "current_username", None) == username:
                logger.exception("Search failed")
                state.username_searching = False
                self._sync_search_flag()
                username_progress.is_running = False
                binding.notify()
                state.search_error = str(e)
                # Surface the failure — without this a hard crash renders as
                # silently empty results. Keyword heuristic mirrors DDGS.
                msg = (
                    ERR_NETWORK
                    if any(
                        kw in str(e).lower()
                        for kw in (
                            "dns",
                            "connect",
                            "network",
                            "offline",
                            "unreachable",
                            "timeout",
                            "timed out",
                        )
                    )
                    else ERR_GENERIC
                )
                self._show_snack(msg, duration=10000)
                registry.finish(MODE_USERNAME)
                await self._clear_active_job(
                    MODE_USERNAME, job_id=job.job_id
                )
                await center.finish(
                    MODE_USERNAME,
                    username,
                    ok=False,
                    title="Username scan failed",
                    body=str(e)[:300],
                )

    async def _drain_enrich_queue(self) -> None:
        """Stream profile enrichment in real-time as sites are found."""
        if not self.enrich_service or not self.enrich_service.is_available:
            return

        use_mutations = getattr(state, "enrichment_mode", "basic") == "full"
        concurrency = 3 if use_mutations else 4
        semaphore = asyncio.Semaphore(concurrency)
        pending_tasks: set[asyncio.Task] = set()

        async def _enrich_single(url: str) -> None:
            async with semaphore:
                try:
                    fn = (
                        self.enrich_service.enrich_url_with_mutations
                        if use_mutations
                        else self.enrich_service.enrich_url
                    )
                    data = await fn(url, timeout=8 if use_mutations else 6)
                    if data:
                        # Batch into the flusher — never bump per URL: every
                        # observable write re-renders the whole tree.
                        self._pending_enrichments[url] = data
                        self._render_dirty = True

                        # Warm the on-device avatar cache in the background once
                        # per found profile (never on the render path).
                        avatar_url = (
                            data.get("image") or data.get("avatar") or data.get("photo")
                        )
                        if (
                            avatar_url
                            and isinstance(avatar_url, str)
                            and avatar_url.startswith("http")
                        ):
                            from services.cache_service import (
                                schedule_avatar_download,
                            )

                            asyncio.create_task(schedule_avatar_download(avatar_url))
                except Exception as exc:
                    logger.warning("Streaming enrichment error for %s: %s", url, exc)

        while (
            state.username_searching
            or (self._enrich_queue and not self._enrich_queue.empty())
            or pending_tasks
        ):
            # Clean up completed tasks
            done = {t for t in pending_tasks if t.done()}
            pending_tasks.difference_update(done)

            if self._enrich_queue and not self._enrich_queue.empty():
                try:
                    url = self._enrich_queue.get_nowait()
                    t = asyncio.create_task(_enrich_single(url))
                    pending_tasks.add(t)
                except Exception:
                    pass
            else:
                await asyncio.sleep(0.1)

        # Final wait for in-flight tasks when scan completes
        if pending_tasks:
            await asyncio.gather(*pending_tasks, return_exceptions=True)

    def _progress_from_thread(self, progress) -> None:
        """Bridge a scan-worker progress tick onto the main event loop.

        Coalesces rapid worker updates (500ms window — ~2Hz UI budget) and
        marks the render flusher dirty instead of bumping progress_version
        directly: one pipeline, one bump window, main loop stays free.
        """
        if not self._main_loop:
            logger.warning("No main loop captured; progress tick dropped")
            return
        if hasattr(progress, "checked_modules"):
            key = MODE_EMAIL
        elif hasattr(progress, "results") and hasattr(progress, "phone"):
            key = MODE_PHONE
        else:
            key = MODE_USERNAME
        self._pending_progress[key] = progress
        if self._progress_emit_scheduled:
            return

        now = time.monotonic()
        delay = max(0.0, 0.50 - (now - self._last_progress_emit))
        self._progress_emit_scheduled = True

        async def _flush():
            # The delay lives inside the coroutine: `call_later` is not
            # thread-safe, so the worker thread makes exactly one
            # run_coroutine_threadsafe hop.
            if delay > 0.001:
                await asyncio.sleep(delay)
            self._progress_emit_scheduled = False
            self._last_progress_emit = time.monotonic()
            pending = self._pending_progress
            self._pending_progress = {}
            for snap in pending.values():
                await self._apply_progress(snap)
            if pending:
                self._render_dirty = True

        try:
            asyncio.run_coroutine_threadsafe(_flush(), self._main_loop)
        except Exception as e:
            self._progress_emit_scheduled = False
            logger.warning("Progress dispatch failed: %s", e)

    async def _apply_progress(self, progress) -> None:
        """Push a mode-specific search-progress snapshot into observable state.

        Username and email are independent slots. A tick from a superseded
        scan of the same mode is dropped; a tick from the other mode is
        applied to its own slot and only mirrored into `search_progress`
        when the user is looking at that mode. NOTE: does NOT bump
        progress_version — the render flusher owns that during a scan.
        """
        is_phone_progress = hasattr(progress, "results") and hasattr(
            progress, "phone"
        )
        if is_phone_progress:
            if (
                progress is not state.phone_progress
                or getattr(progress, "phone", "") != state.phone_current
            ):
                logger.debug("Dropping stale phone progress tick — superseded scan")
                return
            state.phone_progress = progress
            if state.search_mode == MODE_PHONE and state.search_progress is not progress:
                state.search_progress = progress
            registered = sum(
                1 for result in progress.results if result.status == "Claimed"
            )
            center.job_progress(
                MODE_PHONE,
                state.phone_current,
                progress.checked,
                progress.total,
                registered,
            )
            return

        is_email_progress = hasattr(progress, "checked_modules")
        if is_email_progress and self._focused_email_scan:
            # The focused re-check keeps the previous full result list on
            # screen; applying its 1-validator progress would blank it.
            return
        if is_email_progress:
            if getattr(progress, "email", None) != state.email_current:
                logger.debug("Dropping stale email progress tick — superseded scan")
                return
            state.email_progress = progress
            if state.search_mode == MODE_EMAIL and state.search_progress is not progress:
                state.search_progress = progress
            center.job_progress(
                MODE_EMAIL,
                state.email_current,
                progress.checked_modules,
                progress.total_modules,
                len(progress.found),
            )
            return

        username = getattr(progress, "username", None)
        if state.search_targets and username not in state.search_targets:
            logger.debug("Dropping stale username progress tick — superseded scan")
            return
        if (
            not state.search_targets
            and state.current_username
            and username != state.current_username
        ):
            logger.debug("Dropping stale username progress tick — superseded scan")
            return
        state.username_progress = progress
        # Flet's observable notifies on same-object assignment, which would
        # re-render the tree on every worker tick on top of the render
        # flusher. The object is mutated in place; the flusher owns the UI
        # notification.
        if state.search_mode == MODE_USERNAME and state.search_progress is not progress:
            state.search_progress = progress
        center.job_progress(
            MODE_USERNAME,
            state.current_username,
            getattr(progress, "checked_sites", 0),
            getattr(progress, "total_sites", 0),
            len(getattr(progress, "found", []) or []),
        )

        # Stream newly discovered found URLs into the enrichment queue
        if (
            self.enrich_service
            and self.enrich_service.is_available
            and self._enrich_queue is not None
            and getattr(progress, "found", None)
        ):
            for r in list(progress.found):
                url = getattr(r, "url_user", None) or getattr(r, "url_main", None)
                if url and url not in self._enriched_seen:
                    self._enriched_seen.add(url)
                    self._enrich_queue.put_nowait(url)

    def cancel_search(self) -> None:
        """Cancel the username scan, leaving an email scan untouched."""
        logger.info("CANCEL requested by user (username mode)")
        job_id = registry.current_id(MODE_USERNAME)
        self._kill_username_activity("user-cancel[username]")
        target = state.username_progress
        if target:
            target.is_running = False
            target.is_cancelled = True
        binding.notify()
        try:
            asyncio.create_task(center.cancelled(MODE_USERNAME))
            asyncio.create_task(
                self._clear_active_job(MODE_USERNAME, job_id=job_id)
            )
        except Exception:
            pass
        try:
            self.page.update()
        except Exception:
            pass

    # --- Email Search -------------------------------------------------

    def _next_email_proxy(self) -> str:
        """Pick this scan's proxy: rotate the pool, else the single proxy."""
        pool = [
            item.strip()
            for item in (getattr(state, "proxy_pool", None) or [])
            if item and item.strip()
        ]
        if not pool:
            return getattr(state, "proxy_url", "") or ""
        proxy = pool[self._proxy_cursor % len(pool)]
        self._proxy_cursor += 1
        return proxy

    async def start_email_search(
        self, email: str, *, only_modules: set[str] | None = None
    ) -> None:
        """Run a UserScanner email OSINT search with optional enrichment."""
        if not self.email_service or not self.email_service.is_available:
            self._show_snack("Email search is not available.")
            return

        email_clean = email.strip()
        if not email_clean:
            return

        # SMART RE-ATTACH: If this exact email is already live, show it.
        if (
            state.email_searching
            and state.email_current.strip().lower() == email_clean.lower()
        ):
            logger.info("Re-attaching to ongoing email search for %r", email_clean)
            state.search_mode = MODE_EMAIL
            state.search_progress = state.email_progress
            if self._controller_methods and self._controller_methods.show_results:
                self._controller_methods.show_results()
            return

        # Email + email cannot run on the shared engine safely. A username
        # scan uses a different engine and may keep running.
        if state.email_searching:
            logger.info("Email search blocked: another email scan is live")
            state.search_mode = MODE_EMAIL
            state.search_progress = state.email_progress
            self._show_snack(
                "An email scan is already running. Cancel it or wait for it "
                "to finish before starting another.",
                duration=8000,
            )
            if self._controller_methods and self._controller_methods.show_results:
                self._controller_methods.show_results()
            return

        # Reject offline / malformed input before killing a live scan or
        # starting a render flusher that would idle forever.
        if not state.is_online:
            logger.info("Email search blocked: device offline")
            self._show_snack(MSG_SEARCH_OFFLINE, duration=10000)
            return

        from services.email_service import validate_email

        if not validate_email(email_clean):
            self._show_snack(ERR_INVALID_EMAIL)
            return

        if self.notifications is not None and not await center.ensure_permission():
            self._show_snack(
                "Notifications are off — you won't see progress or Cancel "
                "outside the app. Enable them in Settings → Scan Notifications.",
                duration=10000,
            )

        # Only the email engine is replaced. A username scan is independent.
        self._kill_email_activity(f"email-search[{email_clean}]")
        job = registry.begin(MODE_EMAIL, email_clean, self.email_service)
        if job is None:
            state.search_mode = MODE_EMAIL
            state.search_progress = state.email_progress
            self._show_snack(
                "An email scan is already running. Cancel it or wait for it "
                "to finish before starting another.",
                duration=8000,
            )
            if self._controller_methods and self._controller_methods.show_results:
                self._controller_methods.show_results()
            return
        self._register_search_task(MODE_EMAIL)

        state.scan_generation += 1 if not only_modules else 0

        # A focused re-check updates one validator inside the existing
        # result set; a full scan replaces it.
        focused = bool(only_modules)
        self._focused_email_scan = focused
        previous_rows = [dict(row) for row in (state.email_results or [])]

        state.email_current = email_clean
        state.email_searching = True
        self._sync_search_flag()
        state.search_error = None
        if not focused:
            state.email_results.clear()
        # Reset to a fresh EMAIL-typed progress immediately: the UI
        # switches to ResultsScreen before the first scan tick, and a
        # stale SearchProgress here crashes email-mode render. A focused
        # re-check keeps the existing rows visible instead.
        email_progress = EmailSearchProgress(email=email_clean, is_running=True)
        if focused:
            state.email_progress = None
            if state.search_mode == MODE_EMAIL:
                state.search_progress = None
        else:
            state.email_progress = email_progress
            if state.search_mode == MODE_EMAIL:
                state.search_progress = email_progress
        binding.notify()
        center.job_started(MODE_EMAIL, email_clean)
        await self._persist_active_job(MODE_EMAIL, email_clean, job.job_id)
        logger.info("WATCHDOG: email search START %r", email_clean)

        # Interstitial on a full email search, not a single-platform re-check.
        if self.ad_service and not focused:
            try:
                await self.ad_service.show_interstitial()
            except Exception as exc:
                logger.warning("Interstitial show failed: %s", exc)

        only_arg, categories_arg = _email_scope(only_modules)
        try:
            result = await self.email_service.search(
                email=email.strip(),
                on_progress=self._progress_from_thread,
                timeout=state.email_timeout,
                concurrency=getattr(state, "email_concurrency", 15),
                fingerprint=getattr(state, "email_fingerprint", "auto"),
                retry_failed=bool(
                    getattr(state, "email_retry_failed", False)
                ),
                only_modules=only_arg,
                categories=categories_arg,
                proxy=self._next_email_proxy(),
                include_nsfw=bool(getattr(state, "nsfw_enabled", True)),
                allow_loud=bool(getattr(state, "email_allow_loud", False)),
            )
            # If this scan was cancelled or superseded by another email
            # scan, do not clobber state. A username-mode view does not
            # invalidate a completing email scan.
            if (
                getattr(result, "is_cancelled", False)
                or state.email_current != email.strip()
            ):
                logger.info(
                    "WATCHDOG: email search %r cancelled/superseded — ignoring results",
                    email,
                )
                state.email_searching = False
                self._sync_search_flag()
                email_progress.is_running = False
                binding.notify()
                registry.finish(MODE_EMAIL)
                await self._clear_active_job(MODE_EMAIL, job_id=job.job_id)
                return

            state.email_searching = False
            self._sync_search_flag()
            logger.info(
                "WATCHDOG: email search COMPLETE %r — %d/%d checked, %d found",
                email,
                result.checked_modules,
                result.total_modules,
                len(result.found),
            )

            # Convert to result list for state
            all_results = [
                {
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
                for r in (
                    result.found
                    + result.not_found
                    + result.rate_limited
                    + result.unavailable
                )
            ]
            if focused:
                # Replace only the re-checked platform, keep every other row
                # and its counts. The Results screen falls back to
                # state.email_results when no live progress is set.
                merged = {
                    str(row.get("name") or ""): row for row in previous_rows
                }
                for row in all_results:
                    merged[str(row.get("name") or "")] = row
                rows = list(merged.values())
                state.email_results[:] = rows
                state.email_results_address = email.strip()
                state.email_found_count = sum(
                    1
                    for row in rows
                    if row.get("exists") and not row.get("rateLimit")
                )
                state.email_not_found_count = sum(
                    1
                    for row in rows
                    if row.get("exists") is False
                    and not row.get("rateLimit")
                    and not row.get("unavailable")
                )
                state.email_rate_limited_count = sum(
                    1 for row in rows if row.get("rateLimit")
                )
                state.email_unavailable_count = sum(
                    1
                    for row in rows
                    if row.get("unavailable") and not row.get("rateLimit")
                )
                if not state.email_total_modules:
                    state.email_total_modules = len(rows)
                state.email_progress = None
                if state.search_mode == MODE_EMAIL:
                    state.search_progress = None
                email_progress.is_running = False
                binding.notify()
                registry.finish(MODE_EMAIL)
                module = next(iter(only_modules or []))
                await self._clear_active_job(MODE_EMAIL, job_id=job.job_id)
                await center.finish(
                    MODE_EMAIL,
                    email.strip(),
                    ok=True,
                    title="Email re-check complete",
                    body=f"Re-checked {module}",
                    notify=False,
                )
                self._show_snack(f"Re-checked {module}")
                return

            state.email_results[:] = all_results
            state.email_results_address = email.strip()
            state.email_found_count = len(result.found)
            state.email_not_found_count = len(result.not_found)
            state.email_rate_limited_count = len(result.rate_limited)
            state.email_unavailable_count = len(result.unavailable)
            state.email_total_modules = result.total_modules

            # URL-based socid enrichment is intentionally skipped for email
            # results: v2's Result.url is the platform homepage, not a
            # profile URL — fetching it would never match a socid scheme
            # (0% hit rate). Rich profile data instead arrives IN-BAND via
            # Result.extra/media, mapped into EmailResult.others and
            # rendered from there. Keep URL-based enrichment for username
            # mode where we have real profile URLs.

            # P2-2: warm the avatar cache for v2 media producers (gravatar,
            # github, etsy, duolingo) so email cards get persistent
            # on-device images. Bounded + fire-and-forget by design.
            from services.cache_service import schedule_avatar_download

            warmed = 0
            for rrow in all_results:
                if not rrow.get("exists"):
                    continue
                media = (rrow.get("others") or {}).get("media") or {}
                avatar = media.get("avatar") or media.get("thumbnail_url")
                if isinstance(avatar, str) and avatar.startswith("http"):
                    asyncio.create_task(schedule_avatar_download(avatar))
                    warmed += 1
                if warmed >= 50:
                    break
            if warmed:
                logger.info("Warmed %d email avatar cache slot(s)", warmed)

            await self._save_to_history(
                email.strip(),
                len(result.found),
                result.total_modules,
                mode=MODE_EMAIL,
            )

            # Final progress apply — explicit bump: the flusher only renders
            # while is_searching, and result may be the live progress object
            # (silent assign).
            await self._apply_progress(result)
            binding.notify()
            registry.finish(MODE_EMAIL)
            await self._clear_active_job(MODE_EMAIL, job_id=job.job_id)
            await center.finish(
                MODE_EMAIL,
                email.strip(),
                ok=True,
                title="Email scan complete",
                body=(
                    f"{len(result.found)} found · "
                    f"{len(result.not_found)} not found · "
                    f"{len(result.rate_limited)} rate limited"
                ),
            )
            if getattr(state, "email_cross_scan", False) and self._controller_methods:
                try:
                    from services.pivots_service import build_review

                    review = build_review(
                        list(state.email_results or []),
                        target=state.email_results_address or email.strip(),
                        links=getattr(state, "email_cross_links", "all"),
                        emails=getattr(state, "email_cross_emails", "verified"),
                    )
                    if not review.empty:
                        self._controller_methods.show_results()
                        self._controller_methods.show_email_pivots()
                        logger.info(
                            "Email pivots ready for %r: %d handles, %d addresses",
                            email.strip(),
                            len(review.handles),
                            len(review.emails),
                        )
                except Exception as exc:
                    # The page may have been destroyed while the scan ran;
                    # results are already stored, so never fail the scan for
                    # a review sheet that cannot open.
                    logger.info("Pivot review could not open after email scan: %s", exc)
        except asyncio.CancelledError:
            logger.info("WATCHDOG: email search %r killed mid-flight", email)
            raise
        except ValueError as ve:
            state.email_searching = False
            self._sync_search_flag()
            email_progress.is_running = False
            binding.notify()
            logger.warning("Email search rejected: %s", ve)
            self._show_snack(str(ve))
            registry.finish(MODE_EMAIL)
            await self._clear_active_job(MODE_EMAIL, job_id=job.job_id)
            await center.finish(
                MODE_EMAIL,
                email.strip(),
                ok=False,
                title="Email scan failed",
                body=str(ve)[:300],
            )
        except Exception as e:
            logger.exception("Email search failed")
            state.email_searching = False
            self._sync_search_flag()
            email_progress.is_running = False
            binding.notify()
            state.search_error = str(e)
            msg = (
                ERR_NETWORK
                if any(
                    kw in str(e).lower()
                    for kw in (
                        "dns",
                        "connect",
                        "network",
                        "offline",
                        "unreachable",
                        "timeout",
                        "timed out",
                    )
                )
                else ERR_GENERIC
            )
            self._show_snack(msg, duration=10000)
            registry.finish(MODE_EMAIL)
            await self._clear_active_job(MODE_EMAIL, job_id=job.job_id)
            await center.finish(
                MODE_EMAIL,
                email.strip(),
                ok=False,
                title="Email scan failed",
                body=str(e)[:300],
            )

    def cancel_email_search(self) -> None:
        """Cancel the email scan, leaving a username scan untouched."""
        logger.info("CANCEL requested by user (email mode)")
        job_id = registry.current_id(MODE_EMAIL)
        self._kill_email_activity("user-cancel[email]")
        target = state.email_progress
        if target:
            target.is_running = False
            target.is_cancelled = True
        binding.notify()
        try:
            asyncio.create_task(center.cancelled(MODE_EMAIL))
            asyncio.create_task(
                self._clear_active_job(MODE_EMAIL, job_id=job_id)
            )
        except Exception:
            pass
        try:
            self.page.update()
        except Exception:
            pass

    async def start_phone_search(
        self, phone: str, *, region: str | None = None
    ) -> None:
        """Run every phonsint validator for a phone number."""
        if not self.phone_service or not self.phone_service.is_available:
            self._show_snack("Phone search is not available in this build.")
            return

        raw = phone.strip()
        if not raw:
            return
        selected_region = (region or state.phone_region or "").strip().upper()
        from services.phone_service import normalize_phone

        try:
            target_clean = normalize_phone(raw, selected_region or None)
        except ValueError as exc:
            self._show_snack(str(exc), duration=8000)
            return
        except RuntimeError as exc:
            self._show_snack(str(exc), duration=8000)
            return

        if (
            state.phone_searching
            and state.phone_current.strip() == target_clean
        ):
            logger.info("Re-attaching to ongoing phone search for %r", target_clean)
            state.search_mode = MODE_PHONE
            state.search_progress = state.phone_progress
            if self._controller_methods and self._controller_methods.show_results:
                self._controller_methods.show_results()
            return

        if state.phone_searching:
            logger.info("Phone search blocked: another phone scan is live")
            state.search_mode = MODE_PHONE
            state.search_progress = state.phone_progress
            self._show_snack(
                "A phone scan is already running. Cancel it or wait for it "
                "to finish before starting another.",
                duration=8000,
            )
            if self._controller_methods and self._controller_methods.show_results:
                self._controller_methods.show_results()
            return

        if not state.is_online:
            logger.info("Phone search blocked: device offline")
            self._show_snack(MSG_SEARCH_OFFLINE, duration=10000)
            return

        if self.notifications is not None and not await center.ensure_permission():
            self._show_snack(
                "Notifications are off — you won't see progress or Cancel "
                "outside the app. Enable them in Settings → Scan Notifications.",
                duration=10000,
            )

        self._kill_phone_activity(f"phone-search[{target_clean}]")
        job = registry.begin(MODE_PHONE, target_clean, self.phone_service)
        if job is None:
            state.search_mode = MODE_PHONE
            state.search_progress = state.phone_progress
            self._show_snack(
                "A phone scan is already running. Cancel it or wait for it "
                "to finish before starting another.",
                duration=8000,
            )
            if self._controller_methods and self._controller_methods.show_results:
                self._controller_methods.show_results()
            return
        self._register_search_task(MODE_PHONE)

        state.scan_generation += 1
        state.phone_current = target_clean
        state.phone_region = selected_region
        state.phone_searching = True
        self._sync_search_flag()
        state.search_error = None
        progress = PhoneSearchProgress(target_clean, selected_region or None)
        state.phone_progress = progress
        if state.search_mode == MODE_PHONE:
            state.search_progress = progress
        binding.notify()
        center.job_started(MODE_PHONE, target_clean)
        await self._persist_active_job(MODE_PHONE, target_clean, job.job_id)
        logger.info("WATCHDOG: phone search START %r", target_clean)

        if self.ad_service:
            try:
                await self.ad_service.show_interstitial()
            except Exception as exc:
                logger.warning("Interstitial show failed: %s", exc)

        try:
            result = await self.phone_service.search(
                target_clean,
                region=selected_region or None,
                progress=progress,
                on_progress=self._progress_from_thread,
                timeout=float(getattr(state, "phone_timeout", 15)),
                concurrency=int(getattr(state, "phone_concurrency", 5)),
                proxy=getattr(state, "proxy_url", "") or "",
                categories=list(getattr(state, "phone_categories", None) or []),
                modules=list(getattr(state, "phone_modules", None) or []),
            )
            if result.is_cancelled or state.phone_current != target_clean:
                logger.info(
                    "WATCHDOG: phone search %r cancelled/superseded — ignoring results",
                    target_clean,
                )
                state.phone_searching = False
                self._sync_search_flag()
                progress.is_running = False
                binding.notify()
                registry.finish(MODE_PHONE)
                await self._clear_active_job(MODE_PHONE, job_id=job.job_id)
                return

            state.phone_searching = False
            self._sync_search_flag()
            state.phone_progress = result
            registered = sum(
                1 for item in result.results if item.status == "Claimed"
            )
            await self._save_to_history(
                target_clean,
                registered,
                result.total,
                mode=MODE_PHONE,
            )
            await self._apply_progress(result)
            binding.notify()
            registry.finish(MODE_PHONE)
            await self._clear_active_job(MODE_PHONE, job_id=job.job_id)
            await center.finish(
                MODE_PHONE,
                target_clean,
                ok=True,
                title="Phone scan complete",
                body=f"{registered} registered · {result.total} checks",
            )
        except asyncio.CancelledError:
            logger.info("WATCHDOG: phone search %r killed mid-flight", target_clean)
            raise
        except Exception as exc:
            logger.exception("Phone search failed")
            if state.phone_current == target_clean:
                state.phone_searching = False
                self._sync_search_flag()
                progress.is_running = False
                state.search_error = str(exc)
                message = str(exc)
                lowered = message.lower()
                if "validators" in lowered or "selected scope" in lowered:
                    snack = message
                elif "valid" in lowered:
                    snack = ERR_INVALID_PHONE
                else:
                    snack = ERR_GENERIC
                self._show_snack(snack)
                binding.notify()
                registry.finish(MODE_PHONE)
                await self._clear_active_job(MODE_PHONE, job_id=job.job_id)
                await center.finish(
                    MODE_PHONE,
                    target_clean,
                    ok=False,
                    title="Phone scan failed",
                    body=str(exc)[:300],
                )

    def cancel_phone_search(self) -> None:
        """Cancel the phone scan, leaving username/email scans untouched."""
        logger.info("CANCEL requested by user (phone mode)")
        job_id = registry.current_id(MODE_PHONE)
        self._kill_phone_activity("user-cancel[phone]")
        target = state.phone_progress
        if target:
            target.is_running = False
            target.is_cancelled = True
        binding.notify()
        try:
            asyncio.create_task(center.cancelled(MODE_PHONE))
            asyncio.create_task(
                self._clear_active_job(MODE_PHONE, job_id=job_id)
            )
        except Exception:
            pass
        try:
            self.page.update()
        except Exception:
            pass

    async def save_selected_sites(self, sites: list[str]) -> None:
        """Persist the network-selection scope and update observable state.

        An empty list means "no custom scope" — scan every available
        network (same semantics the pre-restructure rewrite used).
        """
        state.selected_sites = list(sites) if sites else []
        if not self.storage:
            return
        try:
            if sites:
                await self.storage.set(STORAGE_SELECTED_SITES, ",".join(sites))
            else:
                await self.storage.delete(STORAGE_SELECTED_SITES)
        except Exception as e:
            logger.warning("Failed to persist site selection: %s", e)

    async def set_onboarding_done(self) -> None:
        """Mark onboarding complete in state and immediately flush to storage."""
        state.has_accepted_terms = True
        state.is_first_launch = False
        if self.storage:
            try:
                await self.storage.set(STORAGE_ONBOARDING_DONE, "true")
                await self.storage.flush()
                logger.info("Onboarding state successfully persisted")
            except Exception as e:
                logger.warning("Failed to persist onboarding state: %s", e)

    def open_cached_result(self, query: str, mode: str) -> bool:
        """Open past results from cache instantly without re-scanning."""
        snapshot = state.get_cached_result(mode, query)
        if not snapshot:
            return False

        # Opening a stored result replaces that mode's live view only. The
        # other mode runs on an independent engine and must keep scanning.
        if mode == MODE_USERNAME and state.username_searching:
            job_id = registry.current_id(MODE_USERNAME)
            self._kill_username_activity(f"open-cached-result[{query}]")
            self._after_cached_kill(MODE_USERNAME, job_id)
        elif mode == MODE_EMAIL and state.email_searching:
            job_id = registry.current_id(MODE_EMAIL)
            self._kill_email_activity(f"open-cached-result[{query}]")
            self._after_cached_kill(MODE_EMAIL, job_id)
        elif mode == MODE_PHONE and state.phone_searching:
            job_id = registry.current_id(MODE_PHONE)
            self._kill_phone_activity(f"open-cached-result[{query}]")
            self._after_cached_kill(MODE_PHONE, job_id)
        if not (
            state.username_searching
            or state.email_searching
            or state.phone_searching
        ):
            if self._render_flush_task and not self._render_flush_task.done():
                self._render_flush_task.cancel()
                self._render_flush_task = None

        if mode == MODE_USERNAME:
            found_objs = [
                SiteResult(
                    site_name=r.get("site_name", "?"),
                    url_main=r.get("url_main", ""),
                    url_user=r.get("url_user", ""),
                    status=r.get("status", "Claimed"),
                    http_status=r.get("http_status", ""),
                    query_time=r.get("query_time"),
                    context=r.get("context"),
                    tags=r.get("tags", []),
                    ids_data=r.get("ids_data"),
                    error_type=r.get("error_type"),
                    error_hint=r.get("error_hint", ""),
                    protection=r.get("protection", []),
                    badge=r.get("badge", ""),
                    keyword_hit=r.get("keyword_hit", False),
                    confidence=r.get("confidence")
                    or (r.get("extra") or {}).get("confidence", ""),
                    extra=r.get("extra") or {},
                    target=r.get("target", ""),
                )
                for r in snapshot.get("found", [])
            ]
            notfound_objs = [
                SiteResult(
                    site_name=r.get("site_name", "?"),
                    url_main=r.get("url_main", ""),
                    url_user=r.get("url_user", ""),
                    status=r.get("status", "Available"),
                    http_status="",
                    error_type=r.get("error_type"),
                    error_hint=r.get("error_hint", ""),
                    protection=r.get("protection", []),
                    badge=r.get("badge", ""),
                    keyword_hit=r.get("keyword_hit", False),
                    extra=r.get("extra") or {},
                    target=r.get("target", ""),
                )
                for r in snapshot.get("not_found", [])
            ]
            error_objs = [
                SiteResult(
                    site_name=r.get("site_name", "?"),
                    url_main=r.get("url_main", ""),
                    url_user=r.get("url_user", ""),
                    status=r.get("status", "Error"),
                    http_status="",
                    context=r.get("context"),
                    error_type=r.get("error_type"),
                    error_hint=r.get("error_hint", ""),
                    protection=r.get("protection", []),
                    badge=r.get("badge", ""),
                    keyword_hit=r.get("keyword_hit", False),
                    extra=r.get("extra") or {},
                    target=r.get("target", ""),
                )
                for r in snapshot.get("errors", [])
            ]
            total = snapshot.get("total") or len(found_objs) + len(notfound_objs) + len(
                error_objs
            )
            progress = SearchProgress(
                username=query.strip(),
                total_sites=total,
                checked_sites=total,
                found=found_objs,
                not_found=notfound_objs,
                errors=error_objs,
                is_running=False,
            )
            state.current_username = query.strip()
            state.last_results_username = query.strip()
            state.last_results = {
                _result_key(r): r
                for r in (found_objs + notfound_objs + error_objs)
            }
            state.search_mode = MODE_USERNAME
            state.username_progress = progress
            state.search_progress = progress
            if snapshot.get("enrichments"):
                state.enrichments.update(snapshot["enrichments"])
                state.enrichment_version += 1
            recursion = snapshot.get("recursion") or {}
            raw_new_ids = tuple(recursion.get("new_ids") or ())
            raw_candidates = recursion.get("candidates")
            normalized_candidates: list[dict] = []
            if isinstance(raw_candidates, list):
                for item in raw_candidates:
                    if isinstance(item, dict):
                        value = str(item.get("value") or "").strip()
                        candidate_type = str(item.get("id_type") or "username")
                    else:
                        value = str(item).strip()
                        candidate_type = "username"
                    if value:
                        normalized_candidates.append(
                            {"value": value, "id_type": candidate_type}
                        )
            if not normalized_candidates:
                normalized_candidates = [
                    {"value": str(value), "id_type": "username"}
                    for value in raw_new_ids
                    if str(value).strip()
                ]
            state.recursive_targets = int(recursion.get("targets", 0) or 0) or len(
                normalized_candidates
            )
            state.recursive_new_ids = raw_new_ids
            state.recursive_candidates = normalized_candidates
            state.recursive_found = int(recursion.get("found", 0) or 0)
            state.recursive_errors = int(recursion.get("errors", 0) or 0)
            state.recursive_current = ""
        elif mode == MODE_PHONE:
            metadata = PhoneMetadata.from_dict(snapshot.get("metadata") or {})
            results = [
                PhoneResult(
                    platform=str(row.get("platform") or "Unknown"),
                    category=str(row.get("category") or ""),
                    status=str(row.get("status") or "Error"),
                    phone=str(row.get("phone") or query.strip()),
                    url=str(row.get("url") or ""),
                    reason=str(row.get("reason") or ""),
                    extra=dict(row.get("extra") or {}),
                    media=dict(row.get("media") or {}),
                )
                for row in snapshot.get("results", [])
            ]
            progress = PhoneSearchProgress(query.strip(), metadata.region_code)
            progress.metadata = metadata
            progress.results = results
            progress.total = int(snapshot.get("total") or len(results))
            progress.checked = int(snapshot.get("checked") or progress.total)
            progress.is_running = False
            state.phone_current = query.strip()
            if not state.phone_region:
                state.phone_region = metadata.region_code
            state.phone_progress = progress
            state.search_mode = MODE_PHONE
            state.search_progress = progress
        else:
            all_email = snapshot.get("email_results", [])
            state.recursive_targets = 0
            state.recursive_new_ids = ()
            state.recursive_candidates = []
            state.recursive_found = 0
            state.recursive_errors = 0
            state.recursive_current = ""
            found_count = len(
                [r for r in all_email if r.get("exists") and not r.get("rateLimit")]
            )
            state.email_results[:] = all_email
            state.email_results_address = query.strip()
            state.email_current = query.strip()
            if not state.username_searching:
                # Shared display target only; a live username scan keeps its
                # own target for notification labels and result rendering.
                state.current_username = query.strip()
            state.search_mode = MODE_EMAIL
            state.email_found_count = found_count
            state.email_not_found_count = sum(
                1 for r in all_email if r.get("exists") is False
            )
            state.email_rate_limited_count = sum(
                1 for r in all_email if r.get("rateLimit")
            )
            state.email_unavailable_count = sum(
                1 for r in all_email if r.get("unavailable") and not r.get("rateLimit")
            )
            state.email_total_modules = snapshot.get("total") or len(all_email)
            email_progress = EmailSearchProgress(
                email=query.strip(),
                total_modules=state.email_total_modules,
                checked_modules=state.email_total_modules,
                found=[
                    EmailResult(
                        name=r.get("name", ""),
                        domain=r.get("domain", ""),
                        method=r.get("method", ""),
                        exists=r.get("exists"),
                        rate_limit=r.get("rateLimit", False),
                        frequent_rate_limit=r.get("frequent_rate_limit", False),
                        email_recovery=r.get("emailrecovery"),
                        phone_number=r.get("phoneNumber"),
                        others=r.get("others"),
                    )
                    for r in all_email
                    if r.get("exists") and not r.get("rateLimit")
                ],
                is_running=False,
            )
            state.email_progress = email_progress
            state.search_progress = email_progress

        state.is_searching = bool(
            state.username_searching
            or state.email_searching
            or state.phone_searching
        )
        binding.notify()
        if self._controller_methods and self._controller_methods.show_results:
            self._controller_methods.show_results()
        return True

    def _on_username_primary_done(self, query: str, found: int, total: int) -> None:
        """Bridge from the scan worker thread: save history the moment the
        PRIMARY pass completes — discovery collection and finalization still
        follow, and the final (upserting) save only happens after them. Owner
        report: Recent must populate as soon as the user sees the scan
        'finish'."""
        loop = self._main_loop
        if loop is None or not loop.is_running():
            logger.warning("Primary-done history bridge skipped (no main loop)")
            return

        def _schedule():
            task = asyncio.ensure_future(
                self._save_to_history(query, found, total, mode=MODE_USERNAME)
            )
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)

        try:
            loop.call_soon_threadsafe(_schedule)
        except RuntimeError:
            logger.warning("Primary-done history bridge failed (loop closing)")

    async def _save_to_history(
        self, query: str, found: int, total: int, mode: str = MODE_USERNAME
    ) -> None:
        """Append a search entry to persistent history, snapshot results, and observable state."""
        # 1. Capture full results snapshot for instant history viewing
        try:
            if mode == MODE_USERNAME:
                prog = state.username_progress
                snapshot = {
                    "query": query,
                    "mode": mode,
                    "total": total,
                    "checked": total,
                    "found": [
                        {
                            "site_name": getattr(r, "site_name", "?"),
                            "url_main": getattr(r, "url_main", ""),
                            "url_user": getattr(r, "url_user", ""),
                            "status": getattr(r, "status", "Claimed"),
                            "http_status": getattr(r, "http_status", ""),
                            "query_time": getattr(r, "query_time", None),
                            "tags": getattr(r, "tags", []),
                            "ids_data": getattr(r, "ids_data", None),
                            "error_type": getattr(r, "error_type", None),
                            "error_hint": getattr(r, "error_hint", ""),
                            "protection": getattr(r, "protection", []),
                            "badge": getattr(r, "badge", ""),
                            "keyword_hit": getattr(r, "keyword_hit", False),
                            "confidence": getattr(r, "confidence", "")
                            or (getattr(r, "extra", {}) or {}).get("confidence", ""),
                            "extra": dict(getattr(r, "extra", {}) or {}),
                            "target": getattr(r, "target", ""),
                        }
                        for r in getattr(prog, "found", [])
                    ],
                    "not_found": [
                        {
                            "site_name": getattr(r, "site_name", "?"),
                            "url_main": getattr(r, "url_main", ""),
                            "url_user": getattr(r, "url_user", None)
                            or getattr(r, "url_main", ""),
                            "status": getattr(r, "status", "Available"),
                            "error_type": getattr(r, "error_type", None),
                            "error_hint": getattr(r, "error_hint", ""),
                            "protection": getattr(r, "protection", []),
                            "badge": getattr(r, "badge", ""),
                            "keyword_hit": getattr(r, "keyword_hit", False),
                            "extra": dict(getattr(r, "extra", {}) or {}),
                            "target": getattr(r, "target", ""),
                        }
                        for r in getattr(prog, "not_found", [])
                    ],
                    "errors": [
                        {
                            "site_name": getattr(r, "site_name", "?"),
                            "url_main": getattr(r, "url_main", ""),
                            "url_user": getattr(r, "url_user", None)
                            or getattr(r, "url_main", ""),
                            "status": getattr(r, "status", "Error"),
                            "context": getattr(r, "context", None),
                            "error_type": getattr(r, "error_type", None),
                            "error_hint": getattr(r, "error_hint", ""),
                            "protection": getattr(r, "protection", []),
                            "badge": getattr(r, "badge", ""),
                            "keyword_hit": getattr(r, "keyword_hit", False),
                            "extra": dict(getattr(r, "extra", {}) or {}),
                            "target": getattr(r, "target", ""),
                        }
                        for r in getattr(prog, "errors", [])
                    ],
                    "enrichments": dict(state.enrichments or {}),
                    "recursion": {
                        "targets": int(state.recursive_targets or 0),
                        "new_ids": list(state.recursive_new_ids or ()),
                        "candidates": list(state.recursive_candidates or []),
                        "found": int(state.recursive_found or 0),
                        "errors": int(state.recursive_errors or 0),
                    },
                    "timestamp": time.strftime("%Y-%m-%d %H:%M"),
                }
            elif mode == MODE_PHONE:
                prog = state.phone_progress
                snapshot = {
                    "query": query,
                    "mode": mode,
                    "total": total,
                    "checked": getattr(prog, "checked", total),
                    "metadata": (
                        prog.metadata.to_dict()
                        if prog is not None
                        and getattr(prog, "metadata", None) is not None
                        else {}
                    ),
                    "results": [
                        result.to_dict()
                        for result in getattr(prog, "results", []) or []
                    ],
                    "timestamp": time.strftime("%Y-%m-%d %H:%M"),
                }
            else:
                snapshot = {
                    "query": query,
                    "mode": mode,
                    "total": total,
                    "checked": total,
                    "email_results": list(state.email_results or []),
                    "timestamp": time.strftime("%Y-%m-%d %H:%M"),
                }
            state.set_cached_result(mode, query, snapshot)
            if self.storage:
                await self.storage.set(
                    STORAGE_CACHED_RESULTS, json.dumps(state.results_cache)
                )
        except Exception as snap_exc:
            logger.warning("Failed to snapshot search results: %s", snap_exc)

        # 2. Append to history metadata list
        if not self.storage:
            return
        try:
            entry = {
                "query": query,
                "username": query,  # backward compatibility
                "mode": mode,
                "found": found,
                "total": total,
                "timestamp": time.strftime("%Y-%m-%d %H:%M"),
            }
            async with self._history_lock:
                raw = await self.storage.get(STORAGE_HISTORY)
                entries = json.loads(raw) if raw else []
                # Upsert: a username scan saves when its PRIMARY pass
                # completes (so Recent appears immediately) and again after
                # discovery collection with final counts — same query+mode
                # replaces, no dupes.
                if (
                    entries
                    and entries[-1].get("query") == entry["query"]
                    and entries[-1].get("mode") == entry["mode"]
                ):
                    entries[-1] = entry
                else:
                    entries.append(entry)
                await self.storage.set(STORAGE_HISTORY, json.dumps(entries))
                # Observable mirror is newest-first (display order); the
                # stored list stays oldest-first. Loaders must reverse.
                if (
                    state.history
                    and state.history[0].get("query") == entry["query"]
                    and state.history[0].get("mode") == entry["mode"]
                ):
                    state.history[0] = entry
                else:
                    state.history.insert(0, entry)
        except Exception as e:
            logger.warning("Failed to save history: %s", e)

    # --- Updates & Announcements --------------------------------------

    async def show_interstitial(self) -> bool:
        """One shared, cooldown-gated interstitial for major actions."""
        if not self.ad_service:
            return False
        try:
            return await self.ad_service.show_interstitial()
        except Exception as exc:
            logger.warning("Interstitial show failed: %s", exc)
            return False

    async def update_database(self) -> dict:
        """Download and verify Maigret's latest site database."""
        if not self.sherlock_service:
            return {"error": "engine unavailable"}
        await self.show_interstitial()
        result = await self.sherlock_service.update_database()
        if result.get("error"):
            self._show_snack(
                f"Database update failed: {result['error']}", duration=10000
            )
            return result
        # A successful update switches the active database to the downloaded
        # copy; persist that setting so the toggle and reload agree.
        if self.storage:
            try:
                from core.constants import STORAGE_LOCAL_DB

                await self.storage.set(STORAGE_LOCAL_DB, "false")
            except Exception as exc:
                logger.warning("Could not persist downloaded-DB selection: %s", exc)
        if self._controller_methods and self._controller_methods.refresh_sites:
            await self._controller_methods.refresh_sites()
        self._show_snack(
            f"Site database updated — {result.get('sites_total', 0):,} sites loadable",
            duration=8000,
        )
        return result

    async def database_stats(self) -> str:
        """Maigret's database statistics (Markdown)."""
        if not self.sherlock_service:
            return ""
        return await self.sherlock_service.database_stats()

    async def fetch_ai_models(self) -> list[str]:
        """Refresh the model catalog from the LM Router.

        Every real model the router offers is kept (all tiers). The fastest
        high/medium model becomes the default only when no valid pick is
        stored; an existing in-catalog choice is never overwritten.
        """
        from services import router
        from services.ai_catalog import fetch_model_rows

        base_url = await router.router_base()
        if not base_url:
            state.ai_models = []
            state.ai_model_rows = []
            state.ai_router_url = ""
            state.ai_catalog_revision += 1
            logger.info("AI catalog: router unavailable")
            return []
        try:
            rows = await fetch_model_rows("any", base_url)
        except Exception as exc:
            logger.warning("AI model catalog failed: %s", exc)
            self._show_snack(f"Could not list router models: {exc}")
            return []
        ids = [row["id"] for row in rows]
        state.ai_models = ids
        state.ai_model_rows = rows
        state.ai_router_url = base_url
        state.ai_catalog_revision += 1
        if ids and state.ai_model not in ids:
            state.ai_model = ids[0]
            if self.storage:
                try:
                    await self.storage.set(STORAGE_AI_MODEL, state.ai_model)
                except Exception as exc:
                    logger.warning("Could not persist the AI model: %s", exc)
        logger.info(
            "AI catalog: %d model(s) available (selected %s)",
            len(ids),
            state.ai_model or "none",
        )
        return ids

    async def _supervise_ai_router(self) -> None:
        """Keep the LM Router running for the whole app session.

        Colab/DDGS contract: attach to a router that is already up, otherwise
        embed the live engine; then poll `/health` on the foreground cadence
        and recover automatically after a stop or crash. Failures never kill
        the loop.
        """
        from services import router

        fetched_port: int | None = None
        last_catalog = 0.0
        while True:
            try:
                status, port = await router.probe_router()
                router.publish_status(status, port)
                if status != "ready" and not router.in_cooldown():
                    port = await router.ensure_router(verify=True)
                if port is not None:
                    state.ai_router_url = router.current_url()
                    now = time.monotonic()
                    if (
                        port != fetched_port
                        or last_catalog == 0.0
                        or now - last_catalog >= KIRI_CATALOG_REFRESH_S
                    ):
                        await self.fetch_ai_models()
                        fetched_port = port
                        last_catalog = now
                else:
                    fetched_port = None
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("AI router supervision failed: %s", exc)
            await asyncio.sleep(30.0 if self._ai_router_background else 3.0)

    async def run_db_health(self, sample_size: int | None = 25) -> dict:
        """Database-health check: probe N sites (None = all), persist, refresh.

        Flags replace (not accumulate): a fully healthy run clears the
        exclusion list. Results are shown, never silent.
        """
        if not self.sherlock_service:
            return {"error": "engine unavailable"}
        await self.show_interstitial()
        summary = await self.sherlock_service.run_db_health(sample_size=sample_size)
        if summary.get("error"):
            self._show_snack(f"DB health failed: {summary['error']}", duration=10000)
            return summary
        if not getattr(state, "auto_disable_unhealthy", True):
            # User asked to keep flagged sites in future scans.
            self._show_snack(
                f"DB health: {summary.get('ok', 0)}/{summary.get('sample', 0)} OK "
                "(auto-exclude is off)",
                duration=8000,
            )
            return summary
        state.unhealthy_sites = list(summary.get("unhealthy") or [])
        if self.storage:
            try:
                await self.storage.set(
                    STORAGE_DB_UNHEALTHY, json.dumps(state.unhealthy_sites)
                )
            except Exception as exc:
                logger.warning("Failed to persist DB health flags: %s", exc)
        if self._controller_methods and self._controller_methods.refresh_sites:
            await self._controller_methods.refresh_sites()
        label = f"DB health: {summary.get('ok', 0)}/{summary.get('sample', 0)} OK"
        if summary.get("flagged"):
            label += f" · {summary['flagged']} flagged (excluded from scans)"
        self._show_snack(label, duration=8000)
        return summary

    def open_update_dialog(self) -> None:
        """Open update or announcement dialog using data loaded from version.json."""
        if state.update_available and state.update_data:
            show_update_dialog(self.page, state.update_data)

    async def check_for_updates(self, notify_if_latest: bool = False) -> None:
        """Query version.json on GitHub for updates/announcements."""
        if not self.update_service:
            return
        if self._update_check_running:
            logger.debug("Update check already in flight — skipping duplicate trigger")
            return
        self._update_check_running = True
        try:
            update_info = await self.update_service.check_for_update()
            if update_info:
                state.update_available = True
                state.update_data = update_info
                binding.notify()
                if update_info.get("mandatory"):
                    self.open_update_dialog()
                try:
                    self.page.update()
                except Exception:
                    pass
            elif notify_if_latest:
                self._show_snack(f"Sherlock v{APP_VERSION} is up to date!")
        finally:
            self._update_check_running = False

    # --- Errors -------------------------------------------------------

    def _show_snack(self, message: str, duration: int = 4000) -> None:
        """Best-effort snackbar for user-facing messages."""
        from core.notify import show_snack

        show_snack(self.page, message, duration=duration)

    def on_error(self, e) -> None:
        """Page-level error handler. Best-effort snackbar."""
        logger.error("Page error: %s", getattr(e, "data", e))
        self._show_snack(ERR_GENERIC)

    # --- Connectivity -------------------------------------------------

    async def _init_connectivity(self) -> None:
        """Initial network probe. Until it lands, is_online stays at its
        default (True) so the app opens online."""
        if not self.connectivity:
            return
        try:
            result = await self.connectivity.get_connectivity()
            state.is_online = ft.ConnectivityType.NONE not in result
        except Exception:
            pass

    def _on_connectivity_change(self, e) -> None:
        """Native listener callback for device connectivity changes."""
        was_online = state.is_online
        try:
            types = getattr(e, "connectivity", None) or [e.data]
            state.is_online = ft.ConnectivityType.NONE not in types
        except Exception:
            return
        if was_online and not state.is_online:
            logger.warning("Connectivity lost")
            self._show_snack(MSG_OFFLINE, duration=10000)
        elif not was_online and state.is_online:
            logger.info("Connectivity restored")
            self._show_snack(MSG_ONLINE)
            self.page.run_task(self.check_for_updates)

    async def _on_lifecycle_change(self, e: ft.AppLifecycleStateChangeEvent) -> None:
        """Track foreground visibility and re-probe on resume."""
        background = e.state in (
            ft.AppLifecycleState.HIDE,
            ft.AppLifecycleState.PAUSE,
            ft.AppLifecycleState.DETACH,
        )
        if background:
            self._foreground = False
        self._ai_router_background = background
        if e.state == ft.AppLifecycleState.DETACH and self.notifications is not None:
            center.activity_destroyed(self.notifications)
        try:
            await center.set_visible(not background)
        except Exception as exc:
            logger.debug("notification visibility update failed: %s", exc)
        if background:
            return
        if e.state in (
            ft.AppLifecycleState.RESUME,
            ft.AppLifecycleState.SHOW,
        ) and not self._foreground:
            self._foreground = True
            self.page.run_task(self.check_for_updates)
        if not self.connectivity:
            return
        try:
            result = await self.connectivity.get_connectivity()
            state.is_online = ft.ConnectivityType.NONE not in result
        except Exception as exc:
            logger.warning("Connectivity probe failed: %s", exc)


async def main(page: ft.Page) -> None:
    global _ATEXIT_REGISTERED
    import atexit

    from services import graph_service
    from services import router as ai_router

    if not _ATEXIT_REGISTERED:
        atexit.register(ai_router.shutdown)
        atexit.register(graph_service.stop_graph_server)
        _ATEXIT_REGISTERED = True
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    root_logger = logging.getLogger()
    if in_memory_log_handler not in root_logger.handlers:
        root_logger.addHandler(in_memory_log_handler)

    controller = AppController(page)
    await controller.init()

    page.on_error = controller.on_error

    async def _on_disconnect(e=None):
        with contextlib.suppress(Exception):
            if controller.storage:
                await controller.storage.flush()

    page.on_disconnect = _on_disconnect

    async def _on_close(e=None):
        # Session teardown, not app exit: flush and drop page-bound handles.
        # A live scan keeps its engines, FGS and notification; the next page
        # re-binds and re-syncs them. Router/HTTP teardown happens at exit.
        with contextlib.suppress(Exception):
            if controller.storage:
                await controller.storage.flush()
        with contextlib.suppress(Exception):
            if controller.notifications:
                center.activity_destroyed(controller.notifications)
                center.detach(controller.notifications)
                await controller.notifications.set_wakelock(False)
        if not registry.active_count():
            if (
                controller._render_flush_task
                and not controller._render_flush_task.done()
            ):
                controller._render_flush_task.cancel()
                controller._render_flush_task = None
        binding.detach(page)
        state.ai_dialog_open = False
        with contextlib.suppress(Exception):
            if controller.ad_service:
                await controller.ad_service.close()

    page.on_close = _on_close


if __name__ == "__main__":
    # Absolute path: `flet run` resolves a relative assets_dir against the
    # app path (`src`), which produced the bogus `src/src/assets` warning.
    from pathlib import Path

    _assets = Path(__file__).resolve().parent / "assets"
    ft.run(main, assets_dir=str(_assets) if _assets.is_dir() else None)
