"""Router lifecycle: attach-or-embed, ownership, status and recovery."""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

import services.router as router
import services.router_engine as router_engine
from core.state import state


class _Resp:
    def __init__(self, status: int = 200, payload: dict | None = None):
        self.status_code = status
        self._payload = payload or {}

    def json(self) -> dict:
        return self._payload


def _fake_client(monkeypatch, handler):
    calls: list[dict] = []

    class FakeClient:
        def __init__(self, **kwargs):
            calls.append(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url):
            return handler(url)

    monkeypatch.setattr(router.httpx, "AsyncClient", FakeClient)
    return calls


def _kiri_handler(ports: set[int]):
    def handler(url: str):
        port = int(url.split(":")[2].split("/")[0])
        if port in ports:
            return _Resp(200, {"adapter": "kiri-router"})
        raise OSError("connection refused")

    return handler


def _no_router(url: str):
    raise OSError("connection refused")


class _Server:
    def __init__(self):
        self.access_log = True
        self.served = threading.Event()
        self.stopped = False
        self.closed = False

    def serve_forever(self):
        self.served.set()
        time.sleep(0.01)

    def shutdown(self):
        self.stopped = True

    def server_close(self):
        self.closed = True


def _engine(server, port):
    return SimpleNamespace(acquire_server=lambda base, span: (server, port))


@pytest.fixture(autouse=True)
def _fresh_router(monkeypatch):
    router._router_server = None
    router._router_port = None
    router._probe_miss_until = 0.0
    router._router_failed_until = 0.0
    router._ensure_lock = asyncio.Lock()
    state.ai_router_status = "starting"
    state.ai_router_port = None
    yield
    router._router_server = None
    router._router_port = None
    router._probe_miss_until = 0.0
    router._router_failed_until = 0.0
    state.ai_router_status = "starting"
    state.ai_router_port = None


def test_foreign_health_is_skipped_and_kiri_is_adopted(monkeypatch):
    def handler(url: str):
        port = int(url.split(":")[2].split("/")[0])
        if port == 8082:
            return _Resp(200, {"adapter": "some-other-server"})
        if port == 8084:
            return _Resp(200, {"adapter": "kiri-router"})
        raise OSError("connection refused")

    _fake_client(monkeypatch, handler)
    assert asyncio.run(router._probe_existing_router()) == 8084


def test_full_miss_is_memoized(monkeypatch):
    calls = _fake_client(monkeypatch, _no_router)
    assert asyncio.run(router._probe_existing_router()) is None
    first = len(calls)
    assert asyncio.run(router._probe_existing_router()) is None
    assert len(calls) == first  # second scan skipped by the miss memo


def test_ensure_router_attaches_without_loading_an_engine(monkeypatch):
    calls = _fake_client(monkeypatch, _kiri_handler({8086}))

    async def forbidden():
        raise AssertionError("engine must not load when a router is up")

    monkeypatch.setattr(router_engine, "load_engine", forbidden)
    port = asyncio.run(router.ensure_router())
    assert port == 8086
    assert calls[0]["trust_env"] is False
    assert router.owns_embedded() is False
    assert router.current_url() == "http://127.0.0.1:8086/v1"


def test_concurrent_callers_embed_only_one_router(monkeypatch):
    _fake_client(monkeypatch, _no_router)
    server = _Server()
    loads = 0

    async def fake_load():
        nonlocal loads
        loads += 1
        await asyncio.sleep(0.02)
        return _engine(server, 8092), "cached 9.9.9"

    monkeypatch.setattr(router_engine, "load_engine", fake_load)

    async def run():
        return await asyncio.gather(
            router.ensure_router(), router.ensure_router()
        )

    assert asyncio.run(run()) == [8092, 8092]
    assert loads == 1
    assert router.owns_embedded() is True


def test_ensure_router_embeds_and_stop_only_stops_owned(monkeypatch):
    _fake_client(monkeypatch, _no_router)
    server = _Server()

    async def fake_load():
        return _engine(server, 8091), "cached 9.9.9"

    monkeypatch.setattr(router_engine, "load_engine", fake_load)
    port = asyncio.run(router.ensure_router())
    assert port == 8091
    assert server.served.wait(1.0)
    assert server.access_log is False
    assert router.owns_embedded() is True

    router.stop_router()
    assert server.stopped and server.closed
    assert router.owns_embedded() is False
    assert router.current_url() == ""
    assert state.ai_router_status == "stopped"


def test_bind_race_attaches_to_the_winner_port(monkeypatch):
    _fake_client(monkeypatch, _no_router)

    async def fake_load():
        return _engine(None, 8088), "fetched 1.0"

    monkeypatch.setattr(router_engine, "load_engine", fake_load)
    assert asyncio.run(router.ensure_router()) == 8088
    assert router.owns_embedded() is False


def test_router_base_recovers_early_from_blackout(monkeypatch):
    router._router_port = 8082
    router._router_failed_until = time.monotonic() + 60
    _fake_client(monkeypatch, _kiri_handler({8082}))
    assert asyncio.run(router.router_base()) == "http://127.0.0.1:8082/v1"
    assert router.in_cooldown() is False


def test_router_base_returns_none_while_health_fails(monkeypatch):
    router._router_port = 8082
    router._router_failed_until = time.monotonic() + 60
    _fake_client(monkeypatch, lambda url: _Resp(500))
    assert asyncio.run(router.router_base()) is None


def test_stop_router_leaves_an_attached_router_running(monkeypatch):
    _fake_client(monkeypatch, _kiri_handler({8085}))
    assert asyncio.run(router.ensure_router()) == 8085
    router.stop_router()
    assert router.owns_embedded() is False
    assert router.current_url() == ""


def test_in_cooldown_window():
    router._router_failed_until = time.monotonic() + 60
    assert router.in_cooldown() is True
    router._router_failed_until = 0.0
    assert router.in_cooldown() is False
