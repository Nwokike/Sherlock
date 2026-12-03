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
    ns.center._destroyed = False
    ns.center._last_emit.clear()
    ns.center._activity_task = None
    ns.center._sync_lock = asyncio.Lock()
    ns._cpu_lock = None
    ns._cpu_warned = False
    state.pending_view = None
    state.pending_target = ""
    state.ui_intent_version = 0
    yield
    ns.center._service = None
    ns.center._destroyed = False
    ns.center._last_emit.clear()
    ns.center._activity_task = None
    ns.center._sync_lock = asyncio.Lock()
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


def test_phone_intent_sets_phone_mode_and_slot():
    state.phone_current = ""
    state.phone_progress = SimpleNamespace(phone="+2348031234567")
    state.search_mode = "email"
    ns.center.on_tap(ns.intent_for("phone", "+2348031234567"))
    assert state.search_mode == "phone"
    assert state.phone_current == "+2348031234567"
    assert state.search_progress is state.phone_progress
    assert state.pending_view == "results"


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
        self.progress = []
        self.cancelled_progress = []
        self.summaries = []

    async def update(self, body, checked, total, mode, target):
        self.updates.append((body, checked, total, mode, target))

    async def show_progress(self, mode, target, body, checked, total):
        self.progress.append((mode, target, body, checked, total))

    async def cancel_progress(self, mode):
        self.cancelled_progress.append(mode)

    async def show_summary(self, count, mode=None, target=""):
        self.summaries.append((count, mode, target))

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


def test_two_jobs_stack_progress_notifications():
    async def scenario():
        fake = _FakeService()
        ns.center._service = fake
        state.username_progress = SimpleNamespace(
            checked_sites=10, total_sites=20, found=[]
        )
        state.email_progress = SimpleNamespace(
            checked_modules=5, total_modules=10, found=[]
        )
        registry.begin("username", "alice", object())
        registry.begin("email", "a@b.co", object())
        await ns.center._sync_notifications()
        assert fake.summaries and fake.summaries[0][0] == 2
        assert {row[0] for row in fake.progress} == {"username", "email"}

    asyncio.run(scenario())


def test_activity_destroyed_leaves_a_static_summary():
    async def scenario():
        fake = _FakeService()
        ns.center._service = fake
        registry.begin("username", "alice", object())
        ns.center.activity_destroyed()
        await asyncio.sleep(0)
        assert set(fake.cancelled_progress) == set(ns.PROGRESS_IDS)
        assert fake.summaries and fake.summaries[0][0] == 1
        assert fake.wakelocks and fake.wakelocks[-1] is False

    asyncio.run(scenario())


def test_old_page_cannot_destroy_the_new_pages_notifications():
    async def scenario():
        old = _FakeService()
        new = _FakeService()
        ns.center._service = new
        ns.center.activity_destroyed(old)
        await asyncio.sleep(0)
        assert old.cancelled_progress == []
        assert new.cancelled_progress == []

    asyncio.run(scenario())


def test_activity_destroyed_natively_cancels_stale_progress(monkeypatch):
    monkeypatch.setattr(ns, "ftn", _fake_ftn())
    native = []
    monkeypatch.setattr(
        ns,
        "_native_cancel_notification",
        lambda *ids: native.append(ids) or True,
    )
    page = SimpleNamespace(
        platform=ft.PagePlatform.ANDROID,
        services=[],
        run_task=lambda fn, *a, **k: None,
    )
    service = ns.NotificationService(page)
    ns.center._service = service
    registry.begin("username", "alice", object())

    async def scenario():
        ns.center.activity_destroyed()
        await asyncio.sleep(0)
        assert native
        assert set(native[0]) == set(ns.PROGRESS_IDS.values())

    asyncio.run(scenario())


def test_destroyed_activity_ignores_late_progress_syncs():
    async def scenario():
        fake = _FakeService()
        ns.center._service = fake
        registry.begin("username", "alice", object())
        ns.center.activity_destroyed()
        await asyncio.sleep(0)

        fake.updates.clear()
        await ns.center._sync_notifications()
        assert fake.updates == []

    asyncio.run(scenario())


def test_progress_throttle_is_per_mode(monkeypatch):
    fake = _FakeService()
    ns.center._service = fake
    calls = []
    monkeypatch.setattr(ns.center, "_schedule_sync", lambda: calls.append(1))
    registry.begin("username", "alice", object())
    registry.begin("email", "a@b.co", object())

    ns.center.job_progress("username", "alice", 1, 10, 0)
    ns.center.job_progress("email", "a@b.co", 1, 10, 0)

    assert len(calls) == 2


def test_static_summary_waits_for_an_inflight_sync():
    class _BlockingService(_FakeService):
        def __init__(self):
            super().__init__()
            self.entered = asyncio.Event()
            self.release = asyncio.Event()
            self.events = []

        async def update(self, body, checked, total, mode, target):
            self.events.append("update-start")
            self.entered.set()
            await self.release.wait()
            self.events.append("update-end")
            await super().update(body, checked, total, mode, target)

        async def show_summary(self, count, mode=None, target=""):
            self.events.append("summary")
            await super().show_summary(count, mode, target)

    async def scenario():
        fake = _BlockingService()
        ns.center._service = fake
        state.username_progress = SimpleNamespace(
            checked_sites=1, total_sites=10, found=[]
        )
        registry.begin("username", "alice", object())

        sync = asyncio.create_task(ns.center._sync_notifications())
        await fake.entered.wait()
        ns.center.activity_destroyed()
        await asyncio.sleep(0.01)
        # The summary must not jump ahead of the sync already holding the lock.
        assert "summary" not in fake.events

        fake.release.set()
        await sync
        await asyncio.sleep(0.02)
        assert fake.events.index("summary") > fake.events.index("update-end")

        fake.events.clear()
        await ns.center._sync_notifications()
        assert "update-start" not in fake.events

    asyncio.run(scenario())


def test_notification_cancel_clears_only_that_jobs_descriptor(monkeypatch):
    calls = []

    async def _fake_clear(mode=None, *, job_id=None, before=None):
        calls.append((mode, job_id))

    monkeypatch.setattr(ns, "_clear_job_descriptor", _fake_clear)

    async def scenario():
        ns.center._service = None
        registry.begin("username", "alice", object())
        phone_job = registry.begin("phone", "+2348031234567", object())
        ns.center.on_action(
            "cancel", ns.intent_for("phone", "+2348031234567")
        )
        await asyncio.sleep(0)
        assert calls == [("phone", phone_job.job_id)]

    asyncio.run(scenario())


def test_notification_cancel_all_clears_each_jobs_own_descriptor(monkeypatch):
    calls = []

    async def _fake_clear(mode=None, *, job_id=None, before=None):
        calls.append((mode, job_id))

    monkeypatch.setattr(ns, "_clear_job_descriptor", _fake_clear)

    async def scenario():
        ns.center._service = None
        username_job = registry.begin("username", "alice", object())
        email_job = registry.begin("email", "a@b.co", object())
        phone_job = registry.begin("phone", "+2348031234567", object())
        ns.center.on_action("cancel_all", None)
        await asyncio.sleep(0)
        assert set(calls) == {
            ("username", username_job.job_id),
            ("email", email_job.job_id),
            ("phone", phone_job.job_id),
        }

    asyncio.run(scenario())


def test_three_jobs_cancel_the_finished_modes_progress_row():
    async def scenario():
        fake = _FakeService()
        ns.center._service = fake
        registry.begin("username", "alice", object())
        registry.begin("email", "a@b.co", object())
        registry.begin("phone", "+2348031234567", object())
        await ns.center._sync_notifications()
        assert {row[0] for row in fake.progress} == {
            "username",
            "email",
            "phone",
        }
        fake.progress.clear()

        registry.finish("phone")
        await ns.center.finish(
            "phone",
            "+2348031234567",
            ok=True,
            title="done",
            body="done",
        )
        assert "phone" in fake.cancelled_progress
        assert {row[0] for row in fake.progress} == {"username", "email"}

    asyncio.run(scenario())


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
        AndroidFlag=SimpleNamespace(NO_CLEAR=32, ONGOING_EVENT=2),
    )


def test_permission_is_requested_again_after_denial(monkeypatch):
    monkeypatch.setattr(ns, "ftn", _fake_ftn())
    page = SimpleNamespace(
        platform=ft.PagePlatform.ANDROID,
        services=[],
        run_task=lambda fn, *a, **k: None,
    )
    service = ns.NotificationService(page)
    service.notifications.permissions = False
    assert asyncio.run(service.request_permission()) is False
    assert asyncio.run(service.request_permission()) is False
    assert service.notifications.permission_requests == 2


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


def test_fgs_update_signature_includes_mode_and_target(monkeypatch):
    monkeypatch.setattr(ns, "ftn", _fake_ftn())
    page = SimpleNamespace(
        platform=ft.PagePlatform.ANDROID,
        services=[],
        run_task=lambda fn, *a, **k: None,
    )
    service = ns.NotificationService(page)

    async def scenario():
        await service.update("Analysing the dossier with AI…", 0, 0, "ai", "alice")
        # Same body/counts, different target: must not reuse the stale payload.
        await service.update("Analysing the dossier with AI…", 0, 0, "ai", "bob")
        await service.update("Analysing the dossier with AI…", 0, 0, "ai", "bob")
        assert len(service.notifications.fgs) == 2
        assert service.notifications.fgs[1]["payload"] == ns.intent_for("ai", "bob")

    asyncio.run(scenario())


def test_stop_failure_falls_back_to_native_stop(monkeypatch):
    monkeypatch.setattr(ns, "ftn", _fake_ftn())
    native = []
    monkeypatch.setattr(
        ns, "_native_stop_foreground", lambda: native.append(1) or True
    )

    class _BrokenStop(_FakeNotifications):
        async def stop_foreground_service(self):
            raise RuntimeError("Session closed")

    page = SimpleNamespace(
        platform=ft.PagePlatform.ANDROID,
        services=[],
        run_task=lambda fn, *a, **k: None,
    )
    service = ns.NotificationService(page)
    # Replace with a failing bridge but keep the same page/state.
    service.notifications = _BrokenStop()
    service._fgs_running = True

    asyncio.run(service.stop())
    assert native == [1]
    assert service._fgs_running is False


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


def test_static_summary_is_ongoing_and_not_clearable(monkeypatch):
    monkeypatch.setattr(ns, "ftn", _fake_ftn())
    page = SimpleNamespace(
        platform=ft.PagePlatform.ANDROID,
        services=[],
        run_task=lambda fn, *a, **k: None,
    )
    service = ns.NotificationService(page)
    asyncio.run(service.show_summary(2, "username", "alice"))

    call = service.notifications.fgs[0]
    android = call["options"][1]["android"][1]
    assert android["ongoing"] is True
    assert android["auto_cancel"] is False
    assert android["additional_flags"] == 32
    assert "Cancel all" == call["actions"][0][1]["title"]
