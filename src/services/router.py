"""LM Router lifecycle — the exact Colab/DDGS attach-or-embed contract.

A router already running on this device is adopted, never duplicated. If
none answers, the engine fetched LIVE from router.kiri.ng is embedded and
served on a daemon thread. Ownership matters: only an embedded server is
ever shut down here; a router the user started keeps running.

Loopback traffic is plain HTTP and must never go through the app proxy.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time

import httpx

from core import constants

logger = logging.getLogger("router")


class _QuietLoopbackHealth(logging.Filter):
    """Hide the 3-second /health poll from httpx's INFO request log.

    The supervisor already reports real state changes; printing one line per
    poll drowned out the scan log. Only loopback health requests are dropped —
    every other HTTP request keeps its normal logging.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        if "/health" not in message or "127.0.0.1" not in message:
            return True
        # Keep failing probe responses visible; only the successful 3-second
        # poll line is noise.
        return not (" 200 " in message or " 204 " in message)


logging.getLogger("httpx").addFilter(_QuietLoopbackHealth())

# Non-None only when THIS process embedded the server.
_router_server: object | None = None
_router_port: int | None = None
_router_lock = threading.Lock()
# Serializes probe -> load -> bind so two callers (supervisor + export)
# cannot embed two servers and lose ownership of one.
_ensure_lock = asyncio.Lock()
_probe_miss_until: float = 0.0
_router_failed_until: float = 0.0

_LOCAL_CLIENT = {"trust_env": False}


def _ports() -> range:
    return range(
        constants.KIRI_ROUTER_BASE_PORT,
        constants.KIRI_ROUTER_BASE_PORT + constants.KIRI_ROUTER_SPAN + 1,
    )


def _publish_status(status: str, port: int | None) -> None:
    """Write lifecycle state only when it actually changed."""
    from core.state import state

    if state.ai_router_status == status and state.ai_router_port == port:
        return
    try:
        state.ai_router_status = status
        state.ai_router_port = port
    except RuntimeError:  # session already gone during shutdown
        logger.debug("Router status not published: session closed")


async def _probe_existing_router() -> int | None:
    """Scan the gateway port range; accept only a real LM Router."""
    global _probe_miss_until
    now = time.monotonic()
    if now < _probe_miss_until:
        return None
    try:
        client = httpx.AsyncClient(**_LOCAL_CLIENT, timeout=constants.KIRI_PROBE_TIMEOUT)
    except Exception as exc:  # Android CA trouble must not poison the memo
        logger.debug("Router probe client unavailable: %s", exc)
        return None
    try:
        async with client:
            for port in _ports():
                try:
                    response = await client.get(
                        f"http://{constants.KIRI_ROUTER_HOST}:{port}/health"
                    )
                    if (
                        response.status_code == 200
                        and response.json().get("adapter") == "kiri-router"
                    ):
                        return port
                except Exception:
                    continue
    except Exception as exc:
        logger.debug("Router probe failed: %s", exc)
        return None
    _probe_miss_until = time.monotonic() + constants.KIRI_PROBE_MISS_TTL
    return None


async def probe_router() -> tuple[str, int | None]:
    """Side-effect-free status: ready | stopped | unavailable."""
    port = _router_port
    if port is None:
        found = await _probe_existing_router()
        if found is None:
            return ("unavailable", None)
        return ("ready", found)
    try:
        async with httpx.AsyncClient(
            **_LOCAL_CLIENT, timeout=constants.KIRI_HEALTH_TIMEOUT
        ) as client:
            response = await client.get(
                f"http://{constants.KIRI_ROUTER_HOST}:{port}/health"
            )
            if response.status_code == 200:
                return ("ready", port)
    except Exception as exc:
        logger.debug("Router health check failed on %s: %s", port, exc)
    return ("stopped", port)


def owns_embedded() -> bool:
    return _router_server is not None


def in_cooldown() -> bool:
    """True while a failed start is still in its sticky cool-off window."""
    return time.monotonic() < _router_failed_until


def publish_status(status: str, port: int | None) -> None:
    """Publish a probed status (no-op when nothing changed)."""
    _publish_status(status, port)


def _mark_router_failed() -> None:
    global _router_failed_until
    _router_failed_until = time.monotonic() + constants.KIRI_STICKY_COOLDOWN
    _publish_status("starting", _router_port)


async def ensure_router(*, verify: bool = False) -> int | None:
    """Attach to an existing router, or embed the live engine. Returns a port.

    Serialized: concurrent callers wait for the first probe/embed to finish
    instead of racing two `acquire_server` binds.
    """
    async with _ensure_lock:
        return await _ensure_router_locked(verify=verify)


async def _ensure_router_locked(*, verify: bool = False) -> int | None:
    global _router_server, _router_port, _probe_miss_until, _router_failed_until

    port = _router_port
    if port is not None and not verify:
        return port
    if port is not None and verify:
        status, found = await probe_router()
        if status == "ready":
            return found
        with _router_lock:
            _router_port = None
        _probe_miss_until = 0.0

    _publish_status("starting", None)
    found = await _probe_existing_router()
    if found is not None:
        with _router_lock:
            _router_port = found
        _probe_miss_until = 0.0
        _publish_status("ready", found)
        return found

    # Nobody is listening; close a dead embedded object before rebinding.
    stop_router()
    try:
        from services.router_engine import EngineUnavailable, load_engine

        engine, how = await load_engine()
        logger.info("Router engine %s", how)
        server, bound = engine.acquire_server(
            constants.KIRI_ROUTER_BASE_PORT, constants.KIRI_ROUTER_SPAN
        )
        if server is None:
            # Another instance won the bind race between probe and acquire.
            with _router_lock:
                _router_port = bound
            _probe_miss_until = 0.0
            _router_failed_until = 0.0
            _publish_status("ready", bound)
            return bound
        server.access_log = False
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with _router_lock:
            _router_server = server
            _router_port = bound
        _probe_miss_until = 0.0
        _router_failed_until = 0.0
        logger.info("LM Router embedded on %s", bound)
        _publish_status("ready", bound)
        return bound
    except EngineUnavailable as exc:
        logger.warning("Router engine unavailable: %s", exc)
        _mark_router_failed()
        return None
    except SystemExit:
        logger.warning("No free port in the router range")
        _mark_router_failed()
        return None
    except Exception as exc:
        logger.warning("Router start failed: %s", exc)
        _mark_router_failed()
        return None


async def router_base() -> str | None:
    """Hot-path URL: trust a known port, recover from a short blackout."""
    global _router_failed_until
    if time.monotonic() < _router_failed_until:
        port = _router_port
        if port is None:
            return None
        try:
            async with httpx.AsyncClient(
                **_LOCAL_CLIENT, timeout=1.0
            ) as client:
                response = await client.get(
                    f"http://{constants.KIRI_ROUTER_HOST}:{port}/health"
                )
                if response.status_code != 200:
                    return None
        except Exception:
            return None
        _router_failed_until = 0.0
    port = await ensure_router()
    if port is None:
        return None
    return f"http://{constants.KIRI_ROUTER_HOST}:{port}/v1"


def current_url() -> str:
    port = _router_port
    if port is None:
        return ""
    return f"http://{constants.KIRI_ROUTER_HOST}:{port}/v1"


def stop_router() -> None:
    """Stop only a server this process embedded; always forget the port."""
    global _router_server, _router_port
    with _router_lock:
        server = _router_server
        _router_server = None
        _router_port = None
    if server is not None:
        try:
            server.shutdown()
        except Exception as exc:
            logger.debug("Router shutdown: %s", exc)
        try:
            server.server_close()
        except Exception as exc:
            logger.debug("Router close: %s", exc)
    _publish_status("stopped", None)


def shutdown() -> None:
    stop_router()
