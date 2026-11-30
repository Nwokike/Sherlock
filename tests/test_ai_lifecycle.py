"""AI lifecycle: catalog defaults, persistence, and supervisor ticks."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

import main as app_main
import services.ai_catalog as ai_catalog
import services.router as router
from core.constants import STORAGE_AI_MODEL
from core.state import state


class _Storage:
    def __init__(self):
        self.saved: dict[str, str] = {}

    async def set(self, key, value):
        self.saved[key] = value


def _controller():
    controller = app_main.AppController(SimpleNamespace())
    controller.storage = _Storage()
    return controller


def _rows():
    return [
        {
            "id": "fast-high",
            "tier": "high",
            "latency_ms": 90,
            "status": "active",
            "label": "fast-high · high · 90ms",
        },
        {
            "id": "tiny-low",
            "tier": "low",
            "latency_ms": 400,
            "status": "slow",
            "label": "tiny-low · low · 400ms",
        },
    ]


def test_fetch_models_defaults_to_the_fastest_and_persists(monkeypatch):
    async def fake_base():
        return "http://127.0.0.1:8082/v1"

    async def fake_rows(api_key, base_url):
        assert api_key == "any"
        return _rows()

    monkeypatch.setattr(router, "router_base", fake_base)
    monkeypatch.setattr(ai_catalog, "fetch_model_rows", fake_rows)
    controller = _controller()
    state.ai_model = ""

    ids = asyncio.run(controller.fetch_ai_models())
    assert ids == ["fast-high", "tiny-low"]
    assert state.ai_models == ids
    assert state.ai_model == "fast-high"
    assert controller.storage.saved[STORAGE_AI_MODEL] == "fast-high"

    # A valid user pick, including a low tier, is never overwritten.
    state.ai_model = "tiny-low"
    asyncio.run(controller.fetch_ai_models())
    assert state.ai_model == "tiny-low"


def test_fetch_models_clears_state_when_the_router_is_down(monkeypatch):
    async def no_router():
        return None

    monkeypatch.setattr(router, "router_base", no_router)
    state.ai_models = ["stale"]
    state.ai_model_rows = [{"id": "stale"}]
    state.ai_router_url = "http://127.0.0.1:8082/v1"

    assert asyncio.run(_controller().fetch_ai_models()) == []
    assert state.ai_models == []
    assert state.ai_model_rows == []
    assert state.ai_router_url == ""


def test_supervisor_starts_the_router_and_fetches_the_catalog(monkeypatch):
    controller = _controller()
    calls = {"ensure": 0, "fetch": 0}

    async def fake_probe():
        return ("unavailable", None)

    async def fake_ensure(verify=False):
        calls["ensure"] += 1
        return 8082

    async def fake_fetch():
        calls["fetch"] += 1
        state.ai_models = ["model"]
        return ["model"]

    async def stop(_seconds):
        raise RuntimeError("one tick")

    monkeypatch.setattr(router, "probe_router", fake_probe)
    monkeypatch.setattr(router, "ensure_router", fake_ensure)
    monkeypatch.setattr(router, "publish_status", lambda status, port: None)
    monkeypatch.setattr(router, "in_cooldown", lambda: False)
    monkeypatch.setattr(
        router, "current_url", lambda: "http://127.0.0.1:8082/v1"
    )
    monkeypatch.setattr(controller, "fetch_ai_models", fake_fetch)
    monkeypatch.setattr(app_main.asyncio, "sleep", stop)

    with pytest.raises(RuntimeError, match="one tick"):
        asyncio.run(controller._supervise_ai_router())

    assert calls == {"ensure": 1, "fetch": 1}
    assert state.ai_router_url == "http://127.0.0.1:8082/v1"


def test_supervisor_waits_out_a_failed_start(monkeypatch):
    controller = _controller()

    async def fake_probe():
        return ("unavailable", None)

    async def forbidden_ensure(verify=False):
        raise AssertionError("cool-off must prevent an immediate retry")

    async def stop(_seconds):
        raise RuntimeError("one tick")

    monkeypatch.setattr(router, "probe_router", fake_probe)
    monkeypatch.setattr(router, "ensure_router", forbidden_ensure)
    monkeypatch.setattr(router, "publish_status", lambda status, port: None)
    monkeypatch.setattr(router, "in_cooldown", lambda: True)
    monkeypatch.setattr(app_main.asyncio, "sleep", stop)

    with pytest.raises(RuntimeError, match="one tick"):
        asyncio.run(controller._supervise_ai_router())
