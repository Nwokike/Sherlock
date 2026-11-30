"""Engine delivery: live download, anti-brick cache, and UA contract."""

from __future__ import annotations

import asyncio

import pytest

import services.router_engine as re

GOOD = (
    b'VERSION = "9.9.9"\n\n\n'
    b"def acquire_server(want, span=10):\n"
    b"    return None, want\n\n\n"
    b'if __name__ == "__main__":\n    pass\n'
)
BROKEN_IMPORT = (
    b'VERSION = "9.9.9"\n'
    b'raise RuntimeError("boom")\n'
    b'if __name__ == "__main__":\n    pass\n'
)


@pytest.fixture(autouse=True)
def _cache(tmp_path, monkeypatch):
    cache = tmp_path / "kiri_router_engine.py"
    monkeypatch.setattr(re, "engine_cache_path", lambda: cache)
    return cache


def test_validate_requires_guard_and_version():
    assert re._validate(GOOD) == "9.9.9"
    with pytest.raises(ValueError):
        re._validate(b'VERSION = "1.0"\n')
    with pytest.raises(ValueError):
        re._validate(b'if __name__ == "__main__":\n    pass\n')


def test_download_is_fetched_live_and_cached(_cache, monkeypatch):
    async def fake_download(url):
        return GOOD

    monkeypatch.setattr(re, "_download", fake_download)
    module, how = asyncio.run(re.load_engine())
    assert how == "fetched 9.9.9"
    assert callable(module.acquire_server)
    assert _cache.read_bytes() == GOOD


def test_unloadable_download_never_replaces_the_cache(_cache, monkeypatch):
    _cache.write_bytes(GOOD)

    async def bad_download(url):
        return BROKEN_IMPORT

    monkeypatch.setattr(re, "_download", bad_download)
    module, how = asyncio.run(re.load_engine())
    assert how == "cached 9.9.9"
    assert callable(module.acquire_server)
    assert _cache.read_bytes() == GOOD


def test_no_network_and_no_cache_is_unavailable(_cache, monkeypatch):
    async def failing(url):
        raise OSError("offline")

    monkeypatch.setattr(re, "_download", failing)
    with pytest.raises(re.EngineUnavailable) as exc:
        asyncio.run(re.load_engine())
    assert "router.kiri.ng" in str(exc.value)


def test_download_sends_the_app_user_agent(monkeypatch):
    seen: dict = {}

    class Resp:
        content = GOOD

        def raise_for_status(self):
            return None

    class Client:
        def __init__(self, **kwargs):
            seen.update(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, **kwargs):
            seen["headers"] = kwargs.get("headers") or {}
            return Resp()

    monkeypatch.setattr(re.httpx, "AsyncClient", Client)
    assert asyncio.run(re._download("https://router.kiri.ng/run.py")) == GOOD
    assert seen["http2"] is False
    assert seen["headers"]["User-Agent"].startswith("Sherlock/")
