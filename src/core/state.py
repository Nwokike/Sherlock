"""Observable application state."""

from __future__ import annotations

import logging

import flet as ft
from flet.components.observable import Observable

from core.constants import APP_BUILD_NUMBER, APP_VERSION, MODE_USERNAME

logger = logging.getLogger("state")


@ft.observable
class AppState:
    # Fields that are read on render but must never be deep-wrapped or
    # notify on every write (10k-row snapshots, per-tap selections).
    # Site database collections are published as one plain snapshot from
    # the worker load and invalidated by the observable ``sites_version``
    # counter, so Flet never copies/wraps 31k names and tag lists.
    _PLAIN_FIELDS = frozenset(
        {
            "results_cache",
            "enrichments",
            "selected_sites",
            "sites_cache",
            "sites_tags_map",
            "sites_tag_index",
            "sites_popular",
            "sites_all_tags",
        }
    )

    def __setattr__(self, name, value):
        if name in AppState._PLAIN_FIELDS:
            object.__setattr__(self, name, value)
            return
        Observable.__setattr__(self, name, value)

    def _notify(self, field: str | None):
        """Notify subscribers, tolerating a page that Android destroyed.

        Scan tasks outlive their page. Attribute writes and observable-list
        mutations both end here, and Flet's component scheduler raises when
        the writing task's page session is gone. The state value has already
        been applied; keep it and repaint the current page instead of aborting
        the surviving scan.
        """
        if getattr(self, "_state_write_recovery", False):
            return
        try:
            Observable._notify(self, field)
        except RuntimeError as exc:
            if "destroyed session" not in str(exc):
                raise
            object.__setattr__(self, "_state_write_recovery", True)
            logger.debug(
                "State write %r outlived its page; applying globally", field
            )
            try:
                from services.ui_binding import binding

                binding.notify()
            except Exception:
                pass
            finally:
                object.__setattr__(self, "_state_write_recovery", False)

    # --- Top-level flags ---
    is_loading: bool = False
    is_searching: bool = False
    is_first_launch: bool = True
    has_accepted_terms: bool = False
    # Device connectivity (ft.Connectivity service). Only the connectivity
    # handlers in main.py mutate this — UI gates (offline banner, search
    # gate) re-render reactively when it flips.
    is_online: bool = True

    # --- Search mode ---
    # Username mode (sherlock-project engine) or email mode (UserScanner engine)
    search_mode: str = MODE_USERNAME

    # --- Current search ---
    current_username: str = ""
    active_username: str = ""
    search_targets: list[str] | None = None
    target_results: dict | None = None  # {username: SearchProgress}
    search_progress: object | None = None  # SearchProgress | None — keep untyped
    # Per-mode live slots. Username, email and phone run on separate engines,
    # so scans may be live at the same time; the same mode cannot run twice.
    # `search_progress` mirrors whichever slot the currently viewed mode owns.
    username_progress: object | None = None
    email_progress: object | None = None
    phone_progress: object | None = None
    username_searching: bool = False
    email_searching: bool = False
    phone_searching: bool = False
    email_current: str = ""
    phone_current: str = ""
    phone_region: str = ""
    phone_timeout: int = 15
    phone_concurrency: int = 5
    # Empty = every installed phonsint category/module. Values are persisted
    # user scopes, never hidden caps.
    phone_categories: list | None = None
    phone_modules: list | None = None
    progress_version: int = 0
    # Notification/deep-link intent consumed by AppShell after a new page
    # mounts. Kept process-global so an activity recreation lands on the
    # same Results surface.
    pending_view: str | None = None
    pending_target: str = ""
    pending_results_tab: int = 0
    ui_intent_version: int = 0
    # Results view state (survives page recreation).
    results_tab: int = 0
    results_filter: str = ""
    filter_reset_version: int = 0
    # Android notification permission status (None = not checked yet).
    notifications_enabled: bool | None = None
    # Process-global AI export job (the dialog and its task are page-bound;
    # the request and its result must survive a page recreation).
    ai_job_running: bool = False
    ai_job_result: str | None = None
    ai_job_served: str = ""
    ai_job_error: str | None = None
    ai_job_username: str = ""
    ai_job_version: int = 0
    pending_ai_result: bool = False
    ai_dialog_open: bool = False
    # Bumped when a NEW query starts, so chunked views reset to their first
    # page even if they stayed mounted.
    scan_generation: int = 0
    search_error: str | None = None

    # --- Theme ---
    theme_mode: ft.ThemeMode = ft.ThemeMode.LIGHT

    # --- Last results ---
    last_results: dict | None = None
    last_results_username: str = ""
    total_sites_checked: int = 0
    found_count: int = 0
    not_found_count: int = 0
    error_count: int = 0

    # --- Email OSINT results ---
    # Stores list of UserScanner result dicts for the last email search
    email_results: list | None = None
    email_results_address: str = ""
    email_found_count: int = 0
    email_not_found_count: int = 0
    email_rate_limited_count: int = 0
    email_unavailable_count: int = 0
    email_total_modules: int = 0

    # --- Profile enrichment ---
    # {url_or_site_name: {field: value, ...}} from socid-extractor — every
    # extracted record is kept; the user clears the session explicitly.
    enrichments: dict | None = None
    # Bumped whenever enrichment payloads change (values, not just count),
    # so memoized card lists invalidate when new facts stream in.
    enrichment_version: int = 0

    # --- History & Result Cache ---
    history: list | None = None
    # {f"{mode}:{query.lower()}": {found: [...], not_found: [...], errors: [...], ...}}
    results_cache: dict | None = None

    # --- Settings state ---
    nsfw_enabled: bool = True
    ignore_exclusions: bool = False
    timeout: int = 15
    email_timeout: int = 10
    email_concurrency: int = 12
    email_only_found: bool = False
    # TLS profile for UserScanner's impersonation-backed validators.
    email_fingerprint: str = "auto"
    # Re-run rate-limited/unavailable validators once at half concurrency.
    email_retry_failed: bool = False
    email_allow_loud: bool = False
    email_categories: list | None = None
    email_modules: list | None = None
    email_cross_scan: bool = True
    email_cross_links: str = "all"
    email_cross_emails: str = "verified"
    email_pdf_media: bool = True
    proxy_url: str = ""
    proxy_pool: list | None = None
    enrichment_mode: str = "full"
    # P3-3/P3-9 scan enrichment knobs
    search_keywords: str = ""
    deep_enrich: bool = False
    # P3-7 stealth fields (Tor removed by owner — it breaks on Android)
    cookies_path: str = ""
    i2p_proxy: str = ""
    check_domains: bool = False
    # FlareSolverr / CloudflareBypassForScraping endpoint (Maigret
    # --cloudflare-bypass). Empty = bypass off.
    cloudflare_bypass_url: str = ""
    # Maigret --permute: expand multiple identifiers into combinations.
    permute_usernames: bool = False
    # Maigret --ignore-ids / include/exclude-tags.
    ignore_ids: list | None = None
    include_tags: list | None = None
    exclude_tags: list | None = None
    # Results reporting order (Maigret --reports-sorting equivalent).
    sort_results_az: bool = True
    # DB health: persist flagged sites as scan exclusions.
    auto_disable_unhealthy: bool = True
    # AI Analysis export — router-only. The selected model id and the live
    # catalog rows (id, tier, latency, label) come from the LM Router.
    ai_model: str = ""
    ai_models: list | None = None
    ai_model_rows: list | None = None
    # Local LM Router (Colab pattern): always running while the app is up.
    ai_router_url: str = ""
    # Router lifecycle, published by services.router on every real change:
    # starting | ready | stopped | unavailable (Colab/DDGS contract).
    ai_router_status: str = "starting"
    ai_router_port: int | None = None
    # Bumped whenever the gateway catalog changes, so views can rebuild.
    ai_catalog_revision: int = 0
    # P3-6 sites flagged by the sampled DB-health panel (excluded on load)
    unhealthy_sites: list[str] | None = None
    selected_sites: list[str] | None = None
    use_local_db: bool = True
    custom_manifest: str = ""
    scan_depth: str = "all"
    # Owner rule: features users want default ON; trade-offs default OFF.
    # Recursive search is the headline feature — on unless the user opts out
    # (stored values are still honored on load).
    recursive_search: bool = True
    extract_info: bool = True
    max_connections: int = 50
    retries: int = 0
    dns_resolver: str = "threaded"

    # --- Site database ---
    # Total sites in the active site database (0 until first load lands).
    sites_total: int = 0
    # Bumped after every successful site-database load so screens
    # subscribed to it (e.g. SitesScreen) re-render when names arrive.
    sites_version: int = 0
    # True while the database load is running in its worker thread; the
    # Sites screen uses it to distinguish loading from a failed/empty load.
    sites_loading: bool = False
    # User-facing load failure message; empty when no load has failed.
    sites_error: str = ""
    # Warm copy of site names persisted to storage — lets the Sites
    # screen render before (or if) a fresh load finishes.
    sites_cache: list | None = None
    # Map of site_name -> list of category/country tags
    sites_tags_map: dict | None = None
    # Inverted index {tag -> [site names]} built after each DB load —
    # powers O(1) category chip filtering in SitesScreen.
    sites_tag_index: dict | None = None
    # Ranked top slice for the "Top-ranked" selection preset (derived from
    # the live Alexa ordering, never a hardcoded site list).
    sites_popular: list | None = None
    # Every tag in the active DB as (tag, site_count), most common first —
    # the Sites screen chips are generated from this, not a fixed list.
    sites_all_tags: list | None = None

    # Bumped on page resize so width-dependent layouts re-render.
    viewport_version: int = 0
    # Last known viewport width. `page.width` is unset on the first render
    # and is not observable, so resize events fill this in and rows read it.
    viewport_width: int = 0
    # Live census of Maigret's adult tag (`porn` — the DB has no `nsfw` tag).
    adult_sites_total: int = 0
    # Recursive discovery outcome for the current search (worker-thread
    # writes; read on progress ticks). Discoveries are reviewed, never
    # scanned automatically.
    recursive_targets: int = 0
    recursive_new_ids: list | None = None
    # [{value, id_type}] candidates shown in the review sheet.
    recursive_candidates: list | None = None
    # Legacy counters kept for restoring older history snapshots.
    recursive_current: str = ""
    recursive_found: int = 0
    recursive_errors: int = 0

    # --- Installed package (Page.get_package_info on the built app) ---
    # Empty until the platform reports them; UI falls back to the build
    # constants only when the package cannot be identified (e.g. `flet run`).
    installed_version: str = ""
    installed_build: int = 0
    installer_store: str = ""
    build_signature: str = ""
    install_time: str = ""
    update_time: str = ""

    @property
    def app_version(self) -> str:
        return self.installed_version or APP_VERSION

    @property
    def app_build(self) -> int:
        return self.installed_build or APP_BUILD_NUMBER

    # --- Update & Announcement ---
    update_available: bool = False
    update_data: dict | None = None

    def __init__(self):
        # Collections must be assigned in __init__ so the Observable
        # __setattr__ auto-wraps them into ObservableList / ObservableDict
        # (use_state initial values wouldn't trigger wrapping otherwise).
        self.history = []
        self.results_cache = {}
        self.last_results = {}
        self.selected_sites = []
        self.search_targets = []
        self.target_results = {}
        self.sites_cache = []
        self.sites_tags_map = {}
        self.sites_tag_index = {}
        self.sites_popular = []
        self.sites_all_tags = []
        self.email_results = []
        self.enrichments = {}
        self.update_data = None
        self.search_error = None
        # Heavy caches stay plain dicts. Flet's observable deep-wraps every
        # nested list/dict on observable assignment, which would copy each
        # 10k-row result snapshot into ObservableDicts. Renders are invalidated
        # explicitly by progress_version / enrichment_version instead.
        object.__setattr__(self, "results_cache", {})
        object.__setattr__(self, "enrichments", {})
        # Selection is patched row-by-row in SitesScreen; making it
        # non-observable prevents a controller write from rebuilding the
        # whole 10k-row screen on every checkbox tap. Home reads it when it
        # next renders (navigation), which is all it needs.
        object.__setattr__(self, "selected_sites", [])
        self.recursive_new_ids = []
        self.recursive_candidates = []
        self.ignore_ids = []
        self.include_tags = []
        self.exclude_tags = []
        self.proxy_pool = []
        self.email_categories = []
        self.email_modules = []
        self.phone_categories = []
        self.phone_modules = []

    def set_cached_result(self, mode: str, query: str, data: dict) -> None:
        """Store a result snapshot — every query is kept, no eviction."""
        key = f"{mode}:{query.strip().lower()}"
        self.results_cache[key] = data

    def get_cached_result(self, mode: str, query: str) -> dict | None:
        """Get cached search results for a specific query and mode."""
        key = f"{mode}:{query.strip().lower()}"
        return self.results_cache.get(key)

    def set_enrichment(self, url: str, data: dict) -> None:
        """Add an enrichment — nothing is evicted."""
        self.enrichments[url] = data

    def reset_search(self) -> None:
        """Clear all search-related state. Called on app start, cancel, etc.

        Mutates assigned collections in place so existing
        ObservableList/ObservableDict wrappers stay attached to this state
        and downstream subscribers keep working.
        """
        self.is_searching = False
        self.search_progress = None
        self.username_progress = None
        self.email_progress = None
        self.phone_progress = None
        self.username_searching = False
        self.email_searching = False
        self.phone_searching = False
        self.email_current = ""
        self.phone_current = ""
        self.progress_version = 0
        self.search_error = None
        self.active_username = ""
        self.is_online = True
        self.search_targets.clear()
        self.target_results.clear()
        self.email_results.clear()
        self.enrichments.clear()


state = AppState()
