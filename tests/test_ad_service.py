"""AdService behavior tests — honest outcomes, no silent failures.

Desktop-platform gates are exercised with a fake non-mobile page; the
mobile-only paths are exercised with a fake mobile page and a fake
``fta.AdPreloader`` (constructing real flet_ads services outside a real Flet
session is safe — Service.init() skips registration without a page context —
but the native preloader methods need a client). The goal is that every gate
LOGS and returns a truthful, actionable outcome instead of swallowing.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import flet_ads as fta

import services.ad_service as ad_service_module
from services.ad_service import AdService


@pytest.fixture(autouse=True)
def _reset_ads_state():
    AdService._last_interstitial_at = None
    _FakePreloader.instances.clear()
    yield
    AdService._last_interstitial_at = None
    _FakePreloader.instances.clear()


class _Platform:
    def __init__(self, mobile: bool):
        self._mobile = mobile

    def is_mobile(self) -> bool:
        return self._mobile


class _FakePage:
    def __init__(self, mobile: bool = False):
        self.platform = _Platform(mobile)
        self.services: list = []


class _FakePreloader:
    """Stands in for flet_ads.AdPreloader in tests."""

    instances: list[_FakePreloader] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.available: int = 1
        self.available_error: Exception | None = None
        self.show_error: Exception | None = None
        self.shown = 0
        type(self).instances.append(self)

    async def get_available_count(self) -> int:
        if self.available_error is not None:
            raise self.available_error
        return self.available

    async def show(self) -> None:
        if self.show_error is not None:
            raise self.show_error
        self.shown += 1


def _run(coro):
    return asyncio.run(coro)


def _desktop_service() -> AdService:
    return AdService(_FakePage(mobile=False))


def _mobile_service() -> AdService:
    return AdService(_FakePage(mobile=True))


def test_gather_consent_desktop_allows_ads_and_logs(caplog):
    ad_service = _desktop_service()
    with caplog.at_level(logging.DEBUG):
        _run(ad_service.gather_consent())
    assert ad_service._can_request_ads is True
    assert any("non-mobile" in r.message for r in caplog.records)


def test_show_privacy_options_without_manager_is_honest(caplog):
    ad_service = _desktop_service()
    with caplog.at_level(logging.WARNING):
        outcome = _run(ad_service.show_privacy_options())
    assert outcome == "no_manager"
    assert any("missing" in r.message for r in caplog.records)


def test_preload_interstitial_desktop_skips_with_log(caplog):
    ad_service = _desktop_service()
    with caplog.at_level(logging.DEBUG):
        _run(ad_service.preload_interstitial())
    assert ad_service.preloader is None
    assert any("preload skipped" in r.message for r in caplog.records)


def test_show_interstitial_desktop_returns_false_with_log(caplog):
    ad_service = _desktop_service()
    with caplog.at_level(logging.DEBUG):
        shown = _run(ad_service.show_interstitial())
    assert shown is False
    assert any("interstitial skipped" in r.message.lower() for r in caplog.records)


def test_close_is_idempotent():
    ad_service = _desktop_service()
    _run(ad_service.close())
    assert ad_service._is_shutting_down is True
    _run(ad_service.close())  # must not raise


# ── Mobile AdPreloader regression tests (keep-alive is the 7c4aa43 bug class) ──


def test_mobile_preload_starts_keep_alive_preloader(monkeypatch):
    monkeypatch.setattr(fta, "AdPreloader", _FakePreloader)
    ad_service = _mobile_service()
    _run(ad_service.preload_interstitial())
    assert ad_service.preloader is not None
    assert ad_service.preloader in ad_service.page.services
    kwargs = ad_service.preloader.kwargs
    assert kwargs["unit_id"] == ad_service.interstitial_id
    assert kwargs["ad_format"] == fta.PreloadAdFormat.INTERSTITIAL
    assert kwargs["buffer_size"] == AdService.PRELOAD_BUFFER_SIZE
    assert callable(kwargs["on_load"])
    assert callable(kwargs["on_error"])
    assert callable(kwargs["on_close"])
    assert callable(kwargs["on_exhausted"])
    # Idempotent: a second preload does not spawn a second preloader.
    _run(ad_service.preload_interstitial())
    assert len(_FakePreloader.instances) == 1


def test_test_ids_switch_selects_google_test_unit(monkeypatch):
    monkeypatch.setattr(fta, "AdPreloader", _FakePreloader)
    ad_service = _mobile_service()
    monkeypatch.setattr(AdService, "USE_TEST_IDS", True)
    _run(ad_service.preload_interstitial())
    assert (
        ad_service.preloader.kwargs["unit_id"] == AdService.INTERSTITIAL_ID_ANDROID_TEST
    )


def test_preload_constructor_failure_is_logged_and_stays_none(monkeypatch, caplog):
    def _boom(**kwargs):
        raise RuntimeError("sdk missing")

    monkeypatch.setattr(fta, "AdPreloader", _boom)
    ad_service = _mobile_service()
    with caplog.at_level(logging.WARNING):
        _run(ad_service.preload_interstitial())
    assert ad_service.preloader is None
    assert any("failed to construct AdPreloader" in r.message for r in caplog.records)


def test_preload_skips_when_flet_ads_unavailable(monkeypatch, caplog):
    monkeypatch.setattr(ad_service_module, "_HAS_ADS", False)
    ad_service = _mobile_service()
    with caplog.at_level(logging.DEBUG):
        _run(ad_service.preload_interstitial())
    assert ad_service.preloader is None
    assert any("preload skipped" in r.message for r in caplog.records)


def test_show_interstitial_with_ready_ad_shows_and_stamps_cooldown(monkeypatch):
    monkeypatch.setattr(fta, "AdPreloader", _FakePreloader)
    ad_service = _mobile_service()
    _run(ad_service.preload_interstitial())
    shown = _run(ad_service.show_interstitial())
    assert shown is True
    assert ad_service.preloader.shown == 1
    assert AdService._last_interstitial_at is not None


def test_show_interstitial_with_empty_buffer_returns_false_without_cooldown(
    monkeypatch, caplog
):
    monkeypatch.setattr(fta, "AdPreloader", _FakePreloader)
    ad_service = _mobile_service()
    _run(ad_service.preload_interstitial())
    ad_service.preloader.available = 0
    with caplog.at_level(logging.DEBUG):
        shown = _run(ad_service.show_interstitial())
    assert shown is False
    assert ad_service.preloader.shown == 0
    assert AdService._last_interstitial_at is None
    assert any("no ad ready yet" in r.message for r in caplog.records)


def test_show_interstitial_auto_starts_preloader_when_missing(monkeypatch):
    monkeypatch.setattr(fta, "AdPreloader", _FakePreloader)
    ad_service = _mobile_service()
    shown = _run(ad_service.show_interstitial())
    assert shown is True
    assert ad_service.preloader is not None
    assert ad_service.preloader.kwargs["ad_format"] == fta.PreloadAdFormat.INTERSTITIAL


def test_show_interstitial_failure_is_logged_and_does_not_consume_cooldown(
    monkeypatch, caplog
):
    monkeypatch.setattr(fta, "AdPreloader", _FakePreloader)
    ad_service = _mobile_service()
    _run(ad_service.preload_interstitial())
    ad_service.preloader.show_error = RuntimeError("stale ad")
    with caplog.at_level(logging.WARNING):
        shown = _run(ad_service.show_interstitial())
    assert shown is False
    assert AdService._last_interstitial_at is None
    assert any("show failed" in r.message for r in caplog.records)


def test_show_interstitial_count_error_is_logged(monkeypatch, caplog):
    monkeypatch.setattr(fta, "AdPreloader", _FakePreloader)
    ad_service = _mobile_service()
    _run(ad_service.preload_interstitial())
    ad_service.preloader.available_error = RuntimeError("bridge down")
    with caplog.at_level(logging.WARNING):
        shown = _run(ad_service.show_interstitial())
    assert shown is False
    assert AdService._last_interstitial_at is None
    assert any("availability check failed" in r.message for r in caplog.records)


def test_mobile_interstitial_has_a_global_cooldown(monkeypatch):
    import time

    monkeypatch.setattr(fta, "AdPreloader", _FakePreloader)
    ad_service = _mobile_service()
    _run(ad_service.preload_interstitial())
    AdService._last_interstitial_at = time.monotonic()
    assert _run(ad_service.show_interstitial()) is False
    assert ad_service.preloader.shown == 0


def test_cooldown_survives_a_new_page_service():
    import time

    first = _mobile_service()
    AdService._last_interstitial_at = time.monotonic()
    assert _run(first.show_interstitial()) is False
    # Activity recreation constructs a new AdService; the window is global.
    second = _mobile_service()
    assert _run(second.show_interstitial()) is False


def test_show_interstitial_respects_the_consent_gate(caplog):
    ad_service = _mobile_service()
    ad_service._can_request_ads = False
    with caplog.at_level(logging.DEBUG):
        assert _run(ad_service.show_interstitial()) is False
    assert any("consent gate closed" in r.message for r in caplog.records)


def test_preload_respects_the_consent_gate(caplog):
    ad_service = _mobile_service()
    ad_service._can_request_ads = False
    with caplog.at_level(logging.DEBUG):
        _run(ad_service.preload_interstitial())
    assert ad_service.preloader is None
    assert any("consent gate closed" in r.message for r in caplog.records)


def test_show_after_close_does_not_build_a_preloader(monkeypatch):
    monkeypatch.setattr(fta, "AdPreloader", _FakePreloader)
    ad_service = _mobile_service()
    _run(ad_service.close())
    assert _run(ad_service.show_interstitial()) is False
    assert ad_service.preloader is None
    assert _FakePreloader.instances == []


def test_close_releases_preloader_keep_alive(monkeypatch):
    monkeypatch.setattr(fta, "AdPreloader", _FakePreloader)
    ad_service = _mobile_service()
    _run(ad_service.preload_interstitial())
    preloader = ad_service.preloader
    assert preloader in ad_service.page.services
    _run(ad_service.close())
    assert ad_service.preloader is None
    assert preloader not in ad_service.page.services
    _run(ad_service.close())  # idempotent


# ── Ad event handlers ─────────────────────────────────────────────────────


def test_load_error_exhausted_and_close_events_are_logged(monkeypatch, caplog):
    import time

    monkeypatch.setattr(fta, "AdPreloader", _FakePreloader)
    ad_service = _mobile_service()
    _run(ad_service.preload_interstitial())
    preloader = ad_service.preloader
    with caplog.at_level(logging.INFO):
        preloader.kwargs["on_load"](
            type("E", (), {"response_id": "resp-1", "adapter": "adapter-x"})()
        )
        preloader.kwargs["on_error"](
            type("E", (), {"message": "no fill", "code": 3, "domain": "admob"})()
        )
        preloader.kwargs["on_exhausted"](None)
        before = time.monotonic()
        _run(preloader.kwargs["on_close"](None))
    messages = " | ".join(r.message for r in caplog.records)
    assert "resp-1" in messages and "adapter-x" in messages
    assert "no fill" in messages and "code=3" in messages and "domain=admob" in messages
    assert "buffer exhausted" in messages
    assert "interstitial closed" in messages
    assert AdService._last_interstitial_at is None
    assert before <= time.monotonic()


def test_close_event_invokes_sync_and_async_callbacks(monkeypatch):
    monkeypatch.setattr(fta, "AdPreloader", _FakePreloader)
    ad_service = _mobile_service()
    calls = []
    _run(ad_service.preload_interstitial(on_close=lambda: calls.append("sync")))
    _run(ad_service.preloader.kwargs["on_close"](None))
    assert calls == ["sync"]

    async def _async_cb():
        calls.append("async")

    _run(ad_service.preload_interstitial(on_close=_async_cb))
    _run(ad_service.preloader.kwargs["on_close"](None))
    assert calls == ["sync", "async"]


def test_close_event_callback_failure_is_logged(monkeypatch, caplog):
    monkeypatch.setattr(fta, "AdPreloader", _FakePreloader)
    ad_service = _mobile_service()

    def _boom():
        raise RuntimeError("callback broke")

    _run(ad_service.preload_interstitial(on_close=_boom))
    with caplog.at_level(logging.WARNING):
        _run(ad_service.preloader.kwargs["on_close"](None))
    assert any("on_close callback failed" in r.message for r in caplog.records)


# ── Privacy-options outcome branches (the dead Manage button bug class) ──


class _StubConsentManager:
    def __init__(self, status):
        self._status = status

    async def get_privacy_options_requirement_status(self):
        return self._status

    async def show_privacy_options_form(self):
        self.form_shown = True

    async def can_request_ads(self):
        return True


def test_privacy_options_not_required_returns_honest_outcome(caplog):
    ad_service = _desktop_service()
    ad_service._consent_manager = _StubConsentManager(
        fta.PrivacyOptionsRequirementStatus.NOT_REQUIRED
    )
    with caplog.at_level(logging.DEBUG):
        outcome = _run(ad_service.show_privacy_options())
    assert outcome == "not_required"
    assert any("not required" in r.message for r in caplog.records)


def test_privacy_options_required_shows_form(caplog):
    ad_service = _desktop_service()
    stub = _StubConsentManager(fta.PrivacyOptionsRequirementStatus.REQUIRED)
    ad_service._consent_manager = stub
    with caplog.at_level(logging.DEBUG):
        outcome = _run(ad_service.show_privacy_options())
    assert outcome == "form_shown"
    assert stub.form_shown is True


def test_privacy_options_status_probe_error_is_reported(caplog):
    ad_service = _desktop_service()

    class _Broken(_StubConsentManager):
        async def get_privacy_options_requirement_status(self):
            raise RuntimeError("bridge down")

    ad_service._consent_manager = _Broken(None)
    with caplog.at_level(logging.WARNING):
        outcome = _run(ad_service.show_privacy_options())
    assert outcome.startswith("error:")
    assert any("status check failed" in r.message for r in caplog.records)
