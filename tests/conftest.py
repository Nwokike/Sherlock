"""Shared fixtures for component tests."""

import asyncio
from collections import deque
from typing import Any

import pytest


class FakePage:
    """Minimal stand-in for ft.Page for unit testing the controller branch.

    Only the methods AppController touches are implemented. Component
    render tests in later tasks extend this with `components_mode` toggling.
    """

    def __init__(self, route: str = "/"):
        self.title = ""
        self.padding: Any = 0
        self.spacing = 0
        self.fonts: dict[str, str] = {}
        self.theme = None
        self.dark_theme = None
        self.theme_mode = None
        self.route = route
        self.views: list[Any] = []
        self.on_error = None
        self.on_route_change = None
        self.on_view_pop = None
        self.on_disconnect = None
        self.on_close = None
        self._render_calls: deque = deque()
        self._update_calls: int = 0
        self._dialogs: deque = deque()
        self._pushed_routes: deque = deque()
        self.services: list[Any] = []
        self.file_picker = None
        self.window: Any = type("W", (), {"min_width": 0, "min_height": 0})()

    def render(self, component: Any, *args: Any, **kwargs: Any) -> None:
        self._render_calls.append((component, args, kwargs))

    def render_views(self, component: Any, *args: Any, **kwargs: Any) -> None:
        self._render_calls.append((component, args, kwargs))

    def update(self, *controls: Any) -> None:
        self._update_calls += 1

    def schedule_update(self) -> None:
        self._update_calls += 1

    def show_dialog(self, dialog: Any) -> None:
        self._dialogs.append(dialog)

    def pop_dialog(self) -> None:
        if self._dialogs:
            self._dialogs.pop()

    def push_route(self, route: str) -> None:
        self._pushed_routes.append(route)

    def pop_views_until(self, route: str, result: Any = None) -> None:
        while self.views and getattr(self.views[-1], "route", None) != route:
            self.views.pop()

    def run_task(self, coro_or_fn, *args, **kwargs):
        self._render_calls.append(("run_task", coro_or_fn, args, kwargs))

    @property
    def render_calls(self):
        return list(self._render_calls)

    @property
    def pushed_routes(self):
        return list(self._pushed_routes)


@pytest.fixture
def fake_page():
    return FakePage()


@pytest.fixture(autouse=True)
def _reset_search_flags():
    """Per-mode scan flags are process-global — never leak across tests."""
    from core.state import state

    state.is_searching = False
    state.username_searching = False
    state.email_searching = False
    state.phone_searching = False
    state.search_mode = "username"
    state.search_progress = None
    state.username_progress = None
    state.email_progress = None
    state.phone_progress = None
    state.current_username = ""
    state.email_current = ""
    state.phone_current = ""
    state.phone_region = ""
    state.phone_timeout = 15
    state.phone_concurrency = 5
    state.phone_categories = []
    state.phone_modules = []
    state.search_error = None
    state.ai_job_running = False
    state.ai_job_result = None
    state.ai_job_served = ""
    state.ai_job_error = None
    state.ai_job_username = ""
    state.ai_job_version = 0
    state.pending_ai_result = False
    state.ai_dialog_open = False
    state.notifications_enabled = None
    state.pending_view = None
    state.pending_target = ""
    state.pending_results_tab = 0
    state.results_tab = 0
    state.results_filter = ""
    state.filter_reset_version = 0
    state.sites_total = 0
    state.sites_version = 0
    state.sites_cache = []
    state.sites_tags_map = {}
    state.sites_tag_index = {}
    state.sites_popular = []
    state.sites_all_tags = []
    state.sites_loading = False
    state.sites_error = ""
    state.adult_sites_total = 0
    from services import job_descriptor, notification_service

    job_descriptor._lock = asyncio.Lock()
    notification_service.center._service = None
    notification_service.center._epoch = 0
    notification_service.center._destroyed = False
    notification_service.center._last_emit.clear()
    notification_service.center._activity_task = None
    notification_service.center._sync_lock = asyncio.Lock()
    notification_service._cpu_warned = False
    from services.ui_binding import binding

    binding.detach()
    yield
    state.is_searching = False
    state.username_searching = False
    state.email_searching = False
    state.phone_searching = False
    state.search_mode = "username"
    state.search_error = None
    state.ai_job_running = False
    state.pending_ai_result = False
    state.ai_dialog_open = False
    state.pending_view = None
    state.pending_target = ""
    state.pending_results_tab = 0
    state.results_tab = 0
    state.results_filter = ""
    state.filter_reset_version = 0
    state.sites_total = 0
    state.sites_version = 0
    state.sites_cache = []
    state.sites_tags_map = {}
    state.sites_tag_index = {}
    state.sites_popular = []
    state.sites_all_tags = []
    state.sites_loading = False
    state.sites_error = ""
    state.adult_sites_total = 0
    notification_service.center._service = None
    notification_service.center._epoch = 0
    notification_service.center._destroyed = False
    notification_service.center._last_emit.clear()
    notification_service.center._activity_task = None
    notification_service.center._sync_lock = asyncio.Lock()
    notification_service._cpu_warned = False
    binding.detach()


@pytest.fixture(autouse=True)
def _reset_job_registry():
    """Process-global scan jobs/engines are shared — never leak across tests."""
    from services.job_registry import registry

    registry.reset_for_tests()
    yield
    registry.reset_for_tests()


@pytest.fixture(autouse=True)
def _reset_shared_http_client():
    """Fresh shared httpx client per test — its proxy-keyed cache would
    otherwise leak a (possibly monkeypatched-away) client across tests."""
    import services.http_client as http_client

    http_client._client = None
    http_client._client_proxy = None
    yield
    http_client._client = None
    http_client._client_proxy = None


@pytest.fixture(autouse=True)
def _reset_shared_services_and_storage():
    """Shared service singletons are page-bound — never leak across tests."""
    from core import platform_services
    from services.storage_service import reset_shared_storage

    platform_services.reset()
    reset_shared_storage()
    yield
    platform_services.reset()
    reset_shared_storage()


@pytest.fixture(autouse=True)
def _reset_graph_server():
    """The viewer HTTP server is process-global; never leak it across tests."""
    from services import graph_service

    graph_service.stop_graph_server()
    yield
    graph_service.stop_graph_server()


@pytest.fixture(autouse=True)
def _reset_router_and_ai_state():
    """Router globals and AI observables are process-wide — restore them."""
    import services.router as router
    from core.state import state

    saved = {
        "server": router._router_server,
        "port": router._router_port,
        "miss": router._probe_miss_until,
        "failed": router._router_failed_until,
        "model": state.ai_model,
        "models": list(state.ai_models or []),
        "rows": list(state.ai_model_rows or []),
        "status": state.ai_router_status,
        "router_port": state.ai_router_port,
        "router_url": state.ai_router_url,
        "revision": state.ai_catalog_revision,
        "installed_version": state.installed_version,
        "installed_build": state.installed_build,
        "installer_store": state.installer_store,
        "build_signature": state.build_signature,
        "install_time": state.install_time,
        "update_time": state.update_time,
    }
    yield
    router._router_server = saved["server"]
    router._router_port = saved["port"]
    router._probe_miss_until = saved["miss"]
    router._router_failed_until = saved["failed"]
    state.ai_model = saved["model"]
    state.ai_models = saved["models"]
    state.ai_model_rows = saved["rows"]
    state.ai_router_status = saved["status"]
    state.ai_router_port = saved["router_port"]
    state.ai_router_url = saved["router_url"]
    state.ai_catalog_revision = saved["revision"]
    state.installed_version = saved["installed_version"]
    state.installed_build = saved["installed_build"]
    state.installer_store = saved["installer_store"]
    state.build_signature = saved["build_signature"]
    state.install_time = saved["install_time"]
    state.update_time = saved["update_time"]
