"""Kiri Router engine: download, validate, load, cache — Colab's exact port.

The engine is `run.py`, fetched LIVE from router.kiri.ng on every cold start and
cached in the cache tier. A bundled snapshot would silently shadow upstream, so
there is none. A download must import successfully before it may replace the
cached copy.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import logging
import os
import re
from pathlib import Path

import httpx

from core import constants

logger = logging.getLogger("router_engine")

MODULE_NAME = "sherlock_router_engine"
VERSION_RE = re.compile(rb'VERSION = "([^"]+)"')


class EngineUnavailable(RuntimeError):
    """No engine could be fetched, and none is cached."""


def engine_cache_path() -> Path:
    from services.storage_service import get_cache_dir

    return Path(get_cache_dir()) / "kiri_router_engine.py"


async def _download(url: str) -> bytes:
    last: Exception | None = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(http2=False) as client:
                response = await client.get(
                    url,
                    headers={"User-Agent": constants.KIRI_ENGINE_USER_AGENT},
                    timeout=30.0,
                    follow_redirects=True,
                )
                response.raise_for_status()
                return response.content
        except Exception as exc:
            last = exc
            if attempt == 0:
                logger.warning("engine download failed (%s); retrying once", exc)
                await asyncio.sleep(1.0)
    raise last  # type: ignore[misc]


def _validate(data: bytes) -> str:
    if b'if __name__ == "__main__":' not in data:
        raise ValueError("missing main guard")
    match = VERSION_RE.search(data)
    if not match:
        raise ValueError("missing VERSION token")
    raw = match.group(1).decode("ascii", errors="replace").strip()
    if not raw:
        raise ValueError("empty VERSION token")
    return re.sub(r"[^A-Za-z0-9.+_-]", "", raw)[:40]


def _load_module(path: Path) -> object:
    spec = importlib.util.spec_from_file_location(MODULE_NAME, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load engine from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not callable(getattr(module, "acquire_server", None)):
        raise TypeError(f"engine at {path} has no acquire_server()")
    return module


async def load_engine() -> tuple[object, str]:
    """Live download first, then the last-known-good cached copy."""
    cache = engine_cache_path()
    tmp = cache.with_name(cache.stem + ".new.py")
    try:
        data = await _download(constants.KIRI_ENGINE_URL)
        version = _validate(data)
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(data)
        module = _load_module(tmp)
        os.replace(tmp, cache)
        return module, f"fetched {version}"
    except Exception as exc:
        logger.warning("engine download unusable (%s); trying cached copy", exc)
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
    try:
        data = cache.read_bytes()
        version = _validate(data)
        return _load_module(cache), f"cached {version}"
    except Exception as exc:
        raise EngineUnavailable(
            f"Could not reach {constants.KIRI_ENGINE_URL} and no cached engine "
            f"is available ({exc}). Connect to the internet and retry."
        ) from exc
