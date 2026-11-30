"""Notification intents, foreground-service options, and completion routing."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import flet as ft
import pytest

import services.notification_service as ns
from core.state import state
from services.job_registry import registry


@pytest.fixture(autouse=True)
def _reset_center():
    ns.center._service = None
    ns.center._epoch = 0
    ns._cpu_lock = None
    ns._cpu_warned = False
    ns._permission_requested = False
    state.pending_view = None
    state.pending_target = ""
    state.ui_intent_version = 0
    yield
    ns.center._service = None
    state.pending_view = None


def test_intent_roundtrip_encodes_target():
    payload = ns.intent_for("username", "a b&c")
    assert ns.parse_intent(payload) == ("username", "a b&c")
    assert ns.parse_intent("https://example.com") is None
    assert ns.parse_intent(None) is None


def test_ai_intent_sets_the_pending_result():
    state.pending_ai_result = False
    state.ui_intent_version = 0
    ns.center.on_tap(ns.intent_for("ai", "alice"))
    assert state.pending_ai_result is True
    assert state.pending_target == "alice"
    assert state.ui_intent_version == 1
    assert ns.parse_intent(ns.intent_for("ai", "alice")) == ("ai", "alice")


def test_center_tap_sets_results_intent():
    state.pending_view = None
    state.ui_intent_version = 0
    state.search_mode = "email"
    state.results_tab = 2
    ns.center.on_tap(ns.intent_for("email", "a@b.co"))
    assert state.pending_view == "results"
    assert state.search_mode == "email"
    assert state.pending_target == "a@b.co"
    assert state.pending_results_tab == 2
    assert state.ui_intent_version == 1


def test_cpu_lock_is_safe_when_no_android_activity_exists(monkeypatch):
    monkeypatch.setattr(ns, "_android_activity", lambda: None)
    ns._cpu_lock = None
    ns._acquire_cpu_lock()
    assert ns._cpu_lock is None
    ns._release_cpu_lock()


def test_stale_completion_does_not_stop_a_new_job():
    async def scenario():
        fake = _FakeService()
        ns.center._service = fake
        registry.begin("username", "alice", object())
        registry.finish("username")
        registry.begin("username", "bob", object())
        await ns.center.finish(
            "username",
            "alice",
            ok=True,
            title="done",
            body="done",
        )
        assert fake.stops == 0
        assert fake.done == []

    asyncio.run(scenario())


def test_native_stop_is_safe_without_an_activity(monkeypatch):
    monkeypatch.setattr(ns, "_android_activity", lambda: None)
    assert ns._native_stop_foreground() is False


class _FakeService:
    def __init__(self):
        self.updates = []
        self.stops = 0
        self.done = []
        self.wakelocks = []

    async def update(self, body, checked, total, mode, target):
        self.updates.append((body, checked, total, mode, target))

    async def stop(self):
        self.stops += 1

    async def notify_done(self, **kwargs):
        self.done.append(kwargs)

    async def set_wakelock(self, on):
        self.wakelocks.append(on)


def test_cross_mode_tap_resets_tab_and_filter():
    state.search_mode = "username"
    state.results_tab = 2
    state.results_filter = "alice"
    state.filter_reset_version = 0
    ns.center.on_tap(ns.intent_for("email", "a@b.co"))
    assert state.search_mode == "email"
    assert state.pending_results_tab == 0
    assert state.results_filter == ""
    assert state.filter_reset_version == 1


def test_center_finishes_the_fgs_and_posts_a_result():
    async def scenario():
        fake = _FakeService()
        ns.center._service = fake
        state.username_progress = SimpleNamespace(
            checked_sites=10, total_sites=10, found=[object()]
        )
        registry.begin("username", "alice", object())
        registry.finish("username")
        await ns.center.finish(
            "username",
            "alice",
            ok=True,
            title="Username scan complete",
            body="1 found",
        )
        assert fake.stops == 1
        assert fake.done and fake.done[0]["ok"] is True
        assert fake.done[0]["title"] == "Username scan complete"

    asyncio.run(scenario())


def test_center_stays_up_while_the_other_mode_runs():
    async def scenario():
        fake = _FakeService()
        ns.center._service = fake
        registry.begin("email", "a@b.co", object())
        registry.begin("username", "alice", object())
        registry.finish("username")
        await ns.center.finish(
            "username",
            "alice",
            ok=True,
            title="done",
            body="done",
        )
        assert fake.stops == 0
        assert fake.done and fake.done[0]["ok"] is True

    asyncio.run(scenario())


def test_center_defers_the_stop_when_no_page_is_live(monkeypatch):
    async def scenario():
        stopped = []
        monkeypatch.setattr(
            ns, "_native_stop_foreground", lambda: stopped.append(1) or True
        )
        ns.center._service = None
        registry.begin("username", "alice", object())
        registry.finish("username")
        await ns.center.finish(
            "username",
            "alice",
            ok=True,
            title="done",
            body="done",
        )
        assert stopped == [1]

    asyncio.run(scenario())


class _FakeNotifications:
    instances: list = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.on_tap = kwargs.get("on_tap")
        self.on_action = kwargs.get("on_action")
        self.fgs = []
        self.stops = 0
        self.shown = []
        self.permission_requests = 0
        self.permissions = True
        _FakeNotifications.instances.append(self)

    async def request_permissions(self):
        self.permission_requests += 1
        return self.permissions

    async def are_notifications_enabled(self):
        return self.permissions

    async def start_foreground_service(self, **kwargs):
        self.fgs.append(kwargs)

    async def stop_foreground_service(self):
        self.stops += 1

    async def show(self, notification_id, **kwargs):
        self.shown.append((notification_id, kwargs))

    async def cancel(self, notification_id, **kwargs):
        pass

    async def open_settings(self):
        pass


def _fake_ftn():
    return SimpleNamespace(
        Notifications=_FakeNotifications,
        NotificationOptions=lambda **kw: ("options", kw),
        AndroidOptions=lambda **kw: ("android", kw),
        NotificationChannel=lambda **kw: ("channel", kw),
        AndroidProgress=lambda **kw: ("progress", kw),
        NotificationAction=lambda **kw: ("action", kw),
        AndroidImportance=SimpleNamespace(LOW="LOW"),
        AndroidServiceStartType=SimpleNamespace(STICKY="STICKY"),
        AndroidForegroundServiceType=SimpleNamespace(DATA_SYNC="DATA_SYNC"),
    )


def test_permission_is_requested_once_per_process(monkeypatch):
    monkeypatch.setattr(ns, "ftn", _fake_ftn())
    page = SimpleNamespace(
        platform=ft.PagePlatform.ANDROID,
        services=[],
        run_task=lambda fn, *a, **k: None,
    )
    service = ns.NotificationService(page)
    assert asyncio.run(service.request_permission()) is True
    assert asyncio.run(service.request_permission()) is True
    assert service.notifications.permission_requests == 1


def test_service_posts_low_silent_data_sync_progress(monkeypatch):
    monkeypatch.setattr(ns, "ftn", _fake_ftn())
    page = SimpleNamespace(
        platform=ft.PagePlatform.ANDROID,
        services=[],
        run_task=lambda fn, *a, **k: None,
    )
    service = ns.NotificationService(page)
    asyncio.run(service.update("Scanning", 5, 10, "username", "alice"))
    assert service._fgs_running is True
    call = service.notifications.fgs[0]
    assert call["id"] == ns.FGS_ID
    assert call["service_types"] == ["DATA_SYNC"]
    assert call["start_type"] == "STICKY"
    options = call["options"][1]
    android = options["android"][1]
    assert android["silent"] is True
    assert android["only_alert_once"] is True
    channel = android["channel"][1]
    assert channel["importance"] == "LOW"
    assert channel["play_sound"] is False
    progress = android["progress"][1]
    assert progress == {"value": 5, "max": 10}
    assert call["payload"] == ns.intent_for("username", "alice")


def test_completion_notification_wraps_android_options(monkeypatch):
    monkeypatch.setattr(ns, "ftn", _fake_ftn())
    page = SimpleNamespace(
        platform=ft.PagePlatform.ANDROID,
        services=[],
        run_task=lambda fn, *a, **k: None,
    )
    service = ns.NotificationService(page)
    asyncio.run(
        service.notify_done(
            ok=True,
            title="Email scan complete",
            body="1 found",
            mode="email",
            target="a@b.co",
        )
    )
    notification_id, kwargs = service.notifications.shown[0]
    assert notification_id == ns.DONE_IDS["email"]
    options = kwargs["options"][1]
    android = options["android"][1]
    assert android["auto_cancel"] is True
    assert android["channel"][1]["id"] == ns.CHANNEL_ID


def test_service_stop_disables_the_service(monkeypatch):
    monkeypatch.setattr(ns, "ftn", _fake_ftn())
    page = SimpleNamespace(
        platform=ft.PagePlatform.ANDROID,
        services=[],
        run_task=lambda fn, *a, **k: None,
    )
    service = ns.NotificationService(page)
    asyncio.run(service.update("Scanning", 1, 2, "email", "a@b.co"))
    asyncio.run(service.stop())
    assert service._fgs_running is False
    assert service.notifications.stops == 1
    assert service._wakelock_on is False
