"""Sherlock OSINT search engine — powered by the live Maigret database."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

_MAIGRET_AVAILABLE = False
try:
    import maigret
    from maigret.checking import maigret as maigret_search
    from maigret.errors import solution_of as _error_solution
    from maigret.notify import QueryNotifyPrint
    from maigret.result import MaigretCheckResult, MaigretCheckStatus
    from maigret.sites import MaigretDatabase, MaigretSite

    _MAIGRET_AVAILABLE = True
except ImportError as err:
    logger.warning("Maigret library not available: %s", err)
    maigret = None
    maigret_search = None
    MaigretDatabase = None
    MaigretSite = None
    MaigretCheckResult = None
    MaigretCheckStatus = None
    QueryNotifyPrint = object

    def _error_solution(_err_type: str) -> str:
        return ""


if _MAIGRET_AVAILABLE:

    class _SilentBar:
        """Drop-in replacement for alive_progress's alive_bar handle.

        maigret constructs an alive_bar unconditionally (checking.py calls
        it even with disable=True). alive_progress initializes its text
        engine at construction, and the grapheme package it depends on
        loads its data with a raw open() inside site-packages — which on
        Android is the sitepackages.zip FILE, so the path open() raises
        [Errno 20] Not a directory and every scan dies before starting.
        We never render the bar (we drive progress through our own notify
        bridge with no_progressbar=True), so a silent handle is
        behavior-identical on every platform and sidesteps the zip trap.
        """

        def __call__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def text(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> _SilentBar:
            return self

        def __exit__(self, *args: Any) -> bool:
            return False

    def _silent_alive_bar(*args: Any, **kwargs: Any) -> _SilentBar:
        return _SilentBar()

    maigret.checking.alive_bar = _silent_alive_bar

    # P3-8 shared-DNS connector defaults: maigret builds a FRESH
    # TCPConnector per site check (checking.py), so the connector's
    # default ttl_dns_cache=10s dies between checks and the DNS prewarm
    # cache is never re-read by later connectors. Patch construction
    # defaults so every connector keeps resolutions for the whole scan.
    # aiohttp is only used by maigret in this process (email uses
    # httpx/curl_cffi), so the blast radius is the scan engine.
    try:
        import aiohttp as _aiohttp

        _orig_tcp_init = _aiohttp.TCPConnector.__init__

        def _tcp_init_with_scan_defaults(self, *args, **kwargs):
            kwargs.setdefault("ttl_dns_cache", 300)
            kwargs.setdefault("dns_cache_max_size", 10000)
            kwargs.setdefault("keepalive_timeout", 30)
            _orig_tcp_init(self, *args, **kwargs)

        _aiohttp.TCPConnector.__init__ = _tcp_init_with_scan_defaults
        logger.info("aiohttp connector defaults patched (ttl_dns_cache=300s)")
    except Exception as exc:
        logger.warning("Connector DNS-cache patch failed: %s", exc)


def _resolve_local_db() -> str:
    """Return a real filesystem path to Maigret's bundled site database.

    This is the database packaged with the installed Maigret release; the
    user-downloaded copy (``synced_data.json``) is chosen separately when the
    Bundled Database setting is off. On desktop the package lives in a real
    directory, but on mobile the Flet runtime imports it from inside
    sitepackages.zip — a zip *file*, not a folder — so naively joining
    dirname(__file__) yields a virtual path that open() rejects with
    [Errno 20] Not a directory. There we read the resource through the
    package loader and materialize a copy in the app storage dir,
    re-extracting only when the bundled content changes.
    """
    import hashlib
    import os
    import pkgutil

    from services.storage_service import get_storage_dir

    if maigret is not None and hasattr(maigret, "__file__"):
        bundled = os.path.join(
            os.path.dirname(maigret.__file__), "resources", "data.json"
        )
        if os.path.isfile(bundled):
            logger.info("Using local package database: %s", bundled)
            return bundled

    raw = pkgutil.get_data("maigret", "resources/data.json")
    if raw is None:
        # Check fallback to sherlock if maigret raw is not present
        raw = pkgutil.get_data("sherlock_project", "resources/data.json")
    if raw is None:
        raise FileNotFoundError("bundled resources/data.json not found in package")

    storage = get_storage_dir()
    storage.mkdir(parents=True, exist_ok=True)
    db_path = storage / "bundled_maigret_data.json"
    digest = hashlib.sha256(raw).hexdigest()
    hash_path = storage / "bundled_maigret_data.json.sha256"
    stored_hash = ""
    if hash_path.exists():
        try:
            stored_hash = hash_path.read_text(encoding="utf-8").strip()
        except OSError:
            pass
    if not (db_path.exists() and stored_hash == digest):
        db_path.write_bytes(raw)
        hash_path.write_text(digest, encoding="utf-8")
    logger.info("Using extracted package database: %s", db_path)
    return str(db_path)


@dataclass
class SiteResult:
    site_name: str
    url_main: str
    url_user: str
    status: str
    http_status: str
    query_time: float | None = None
    context: str | None = None
    tags: list[str] = field(default_factory=list)
    ids_data: dict | None = None
    # Typed maigret CheckError + site protection metadata — drives the
    # WAF/bot-walled badges, the advice line, and keyword-hit chips.
    error_type: str | None = None
    error_hint: str = ""
    protection: list[str] = field(default_factory=list)
    badge: str = ""  # "bot" | "dead" | "rate" | "error" | ""
    keyword_hit: bool = False
    # Maigret 0.6.8 confidence label for a claimed result: high/medium/low.
    confidence: str = ""
    # Full JSON-safe snapshot of every upstream fact for this check (site
    # metadata + result fields the typed columns don't carry). Rendered by
    # the dynamic dossier via core.fields.
    extra: dict = field(default_factory=dict)
    # Identifier this row was found for. Primary results carry the query;
    # recursive discoveries carry the secondary id, so the UI can label them
    # without mixing identities.
    target: str = ""


_SECRET_KEY_TOKENS = frozenset(
    {
        "cookie", "cookies", "header", "headers", "authorization", "auth",
        "token", "password", "passwd", "secret", "session", "sessionid",
        "csrf", "apikey", "bearer", "credential", "credentials",
    }
)


def _json_safe(value: Any, depth: int = 0) -> Any:
    """Convert arbitrary maigret site/result values to JSON-safe data.

    Unknown objects are dropped (None) rather than stringified: their repr
    is noise and can embed memory addresses. Secrets are dropped by key.
    """
    if depth > 4:
        return None
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item, depth + 1) for item in value]
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            tokens = {
                token
                for token in str(key).replace("-", "_").lower().split("_")
                if token
            }
            if tokens & _SECRET_KEY_TOKENS:
                continue
            safe = _json_safe(item, depth + 1)
            if safe is not None:
                out[str(key)] = safe
        return out
    return None


# maigret CheckError.type values that mean "a bot wall stopped us" —
# exact vocabulary from maigret/errors.py (COMMON_ERRORS + ERRORS_TYPES).
_BOT_ERROR_TYPES = frozenset(
    {
        "Captcha",
        "Bot protection",
        "Access denied",
        "Request blocked",
        "Just a moment: bot redirect challenge",
        "Login required",
    }
)
_DEAD_ERROR_PREFIX = "Connecting failure"
_RATE_ERROR_TYPE = "Rate limited"
# Generic failures on a site that carries protection tags are almost
# always the wall rather than the endpoint.
_GENERIC_ERROR_TYPES = frozenset({"Unknown", "", "HTTP", "Request failed", "Payload"})


def classify_error(error_type: str | None, protection: list[str] | None = None) -> str:
    """Map a CheckError type (+ site protection tags) → badge class.

    Returns one of "bot", "dead", "rate", "error", or "" (no error).
    """
    et = error_type or ""
    if not et:
        # No error on this result — site protection alone is not a badge
        # (a CLAIMED result on a walled site is a success, not a block).
        return ""
    if et == _RATE_ERROR_TYPE:
        return "rate"
    if et in _BOT_ERROR_TYPES:
        return "bot"
    if et == _DEAD_ERROR_PREFIX or et.startswith(_DEAD_ERROR_PREFIX + " "):
        return "dead"
    if et in _GENERIC_ERROR_TYPES and protection:
        return "bot"
    if et:
        return "error"
    return ""


@dataclass
class SearchProgress:
    username: str
    total_sites: int = 0
    checked_sites: int = 0
    found: list[SiteResult] = field(default_factory=list)
    not_found: list[SiteResult] = field(default_factory=list)
    errors: list[SiteResult] = field(default_factory=list)
    is_running: bool = False
    is_cancelled: bool = False


class _CountingLogger:
    """Logger adapter that counts per-site issues instead of printing each.

    Maigret logs one line per site (URL, 403, timeout). That is useful as a
    count, not as 1,000 lines in the in-app terminal. Warnings/errors are
    tallied and reported once at the end of the scan; per-site detail stays
    at DEBUG for anyone running with verbose logs.
    """

    def __init__(self, name: str):
        self._logger = logging.getLogger(name)
        self.counts: dict[str, int] = {}

    def __getattr__(self, item):
        return getattr(self._logger, item)

    def _count(self, message: object) -> None:
        key = str(message).split(":")[0].strip()[:60] or "issue"
        self.counts[key] = self.counts.get(key, 0) + 1

    def debug(self, *args, **kwargs) -> None:
        self._logger.debug(*args, **kwargs)

    def info(self, *args, **kwargs) -> None:
        # Per-site URLs stay available at DEBUG; normal scans keep only the
        # summary so the in-app terminal is readable.
        self._logger.debug(*args, **kwargs)

    def warning(self, message: object = "", *args, **kwargs) -> None:
        self._count(message)
        self._logger.debug(message, *args, **kwargs)

    def error(self, message: object = "", *args, **kwargs) -> None:
        self._count(message)
        self._logger.debug(message, *args, **kwargs)

    def exception(self, message: object = "", *args, **kwargs) -> None:
        self._logger.exception(message, *args, **kwargs)

    def log(self, level: int, message: object = "", *args, **kwargs) -> None:
        if level >= logging.WARNING:
            self._count(message)
        self._logger.debug(message, *args, **kwargs)


class _MaigretQueryNotify:
    """Custom Maigret query notify callback collecting results into reactive SearchProgress."""

    def __init__(
        self,
        total: int,
        cancel_event: asyncio.Event,
        progress: SearchProgress | None = None,
        on_progress: Callable[[SearchProgress], None] | None = None,
        sites_lookup: dict[str, Any] | None = None,
        target: str = "",
    ):
        self.total = total
        self.cancel_event = cancel_event
        self.progress = progress
        self.on_progress = on_progress
        self.target = target
        # Site objects for protection metadata (bot-wall badges).
        self.sites_lookup = sites_lookup or {}
        self.last_update_time = time.monotonic()
        self.collector: list[SiteResult] = []
        self._reported_result_ids: set[int] = set()
        self._reported_result_keys: set[tuple[str, str]] = set()
        self._enrich_requests = 0
        self.issue_counts: dict[str, int] = {}

    def start(
        self, username: str = "", id_type: str = "username", *args, **kwargs
    ) -> None:
        logger.debug("Maigret search started for %s (%s)", username, id_type)

    def update(self, result: Any, is_similar: bool = False, *args, **kwargs) -> None:
        if self.cancel_event.is_set():
            return
        self._reported_result_ids.add(id(result))
        self._reported_result_keys.add(
            (
                str(getattr(result, "site_name", "") or ""),
                str(getattr(result, "site_url_user", "") or ""),
            )
        )

        status_obj = getattr(result, "status", None)
        status_name = (
            getattr(status_obj, "name", "UNKNOWN") if status_obj else "UNKNOWN"
        )

        url_user = getattr(result, "site_url_user", "") or ""
        site_name = getattr(result, "site_name", "Unknown")
        query_time = getattr(result, "query_time", None)
        context_str = getattr(result, "context", None)
        tags = getattr(result, "tags", []) or []
        ids_data = getattr(result, "ids_data", None)

        # Typed error classification: MaigretCheckResult.error carries a
        # CheckError (type = vocabulary like "Bot protection"/"Rate limited");
        # site.protection tags provide the fallback heuristic. Bot-class
        # failures render with the dedicated "WAF" status result_card
        # already styles; everything else stays "Error".
        err = getattr(result, "error", None)
        error_type = getattr(err, "type", None) if err is not None else None
        if error_type is not None and not isinstance(error_type, str):
            error_type = str(error_type)
        site_obj = self.sites_lookup.get(site_name)
        url_main = (
            getattr(site_obj, "url_main", "") or getattr(result, "url_main", "") or ""
        )
        protection = (
            list(getattr(site_obj, "protection", []) or []) if site_obj else []
        )
        kw_status = getattr(result, "keyword_match_status", None)
        keyword_hit = getattr(kw_status, "name", "") == "KEYWORD_FOUND"
        confidence = str(getattr(result, "confidence", "") or "").strip().lower()
        badge = classify_error(error_type, protection)
        target = self.target or (
            getattr(self.progress, "username", "") if self.progress else ""
        )

        status_str = (
            "Claimed"
            if status_name == "CLAIMED"
            else (
                "Available"
                if status_name in ("AVAILABLE", "ILLEGAL")
                else ("WAF" if badge == "bot" else "Error")
            )
        )

        # Full site metadata is only meaningful for a claimed profile; copying
        # every site's definition into every not-found row bloated history
        # snapshots by ~10 MB per query. Failed rows keep the typed error and
        # keyword evidence below.
        extra: dict = {
            "is_similar": bool(is_similar),
        }
        if getattr(result, "username", None):
            extra["checked_username"] = result.username
        keywords = list(getattr(result, "keywords", []) or [])
        if keywords:
            extra["keywords"] = keywords
        if kw_status is not None:
            extra["keyword_match_status"] = getattr(kw_status, "name", str(kw_status))
        if confidence:
            extra["confidence"] = confidence
        if err is not None:
            extra["error"] = {
                "type": getattr(err, "type", None),
                "description": getattr(err, "desc", None)
                or getattr(err, "description", None),
            }
        if status_str == "Claimed" and site_obj is not None:
            extra.update(_json_safe(vars(site_obj)) or {})
        if target:
            extra["scanned_target"] = target

        sr = SiteResult(
            site_name=site_name,
            url_main=url_main,
            url_user=url_user,
            status=status_str,
            http_status="",
            query_time=query_time,
            context=context_str,
            tags=tags,
            ids_data=ids_data,
            error_type=error_type,
            error_hint=_error_solution(error_type) if error_type else "",
            protection=protection,
            badge=badge,
            keyword_hit=keyword_hit,
            confidence=confidence,
            extra={key: value for key, value in extra.items() if value is not None},
            target=target,
        )
        self.collector.append(sr)

        if self.progress:
            self.progress.checked_sites += 1
            if status_str == "Claimed":
                self.progress.found.append(sr)
            elif status_str == "Available":
                self.progress.not_found.append(sr)
            else:
                self.progress.errors.append(sr)

            if self.on_progress:
                now = time.monotonic()
                # Smoothly update at most 4 times a second (250ms), or immediately on the final site
                if (now - self.last_update_time >= 0.25) or (
                    self.progress.checked_sites >= self.total
                ):
                    self.last_update_time = now
                    try:
                        self.on_progress(self.progress)
                    except Exception:
                        pass

    def reconcile(self, output_container: dict[str, Any] | None) -> int:
        """Record results Maigret put in output_container without notifying us.

        Maigret's executor returns its timeout default result directly into
        output_container when a site check outlives the outer wait, so
        query_notify.update() is never called for those sites. Reconcile them
        here so checked_sites reaches total_sites and they show as errors.
        """
        if not output_container or self.cancel_event.is_set():
            return 0
        added = 0
        for raw in output_container.values():
            if not isinstance(raw, dict):
                continue
            result = raw.get("status")
            if result is None:
                continue
            if id(result) in self._reported_result_ids:
                continue
            key = (
                str(getattr(result, "site_name", "") or ""),
                str(getattr(result, "site_url_user", "") or ""),
            )
            if key in self._reported_result_keys:
                continue
            self.update(result, bool(raw.get("is_similar", False)))
            added += 1
        return added

    def _note_issue(self, message: str) -> None:
        key = str(message).split(":")[0].strip()[:60] or "issue"
        self.issue_counts[key] = self.issue_counts.get(key, 0) + 1

    def finish(self, message: str | None = None, *args, **kwargs) -> None:
        logger.debug("Maigret search finished: %s", message)
        if self.issue_counts:
            summary = ", ".join(
                f"{name} ×{count}"
                for name, count in sorted(
                    self.issue_counts.items(), key=lambda item: -item[1]
                )[:6]
            )
            logger.info("Maigret check issues: %s", summary)
        if self._enrich_requests:
            # Deep-enrich visibility (owner rule): total mutation traffic
            # for this target, surfaced after every pass.
            logger.info(
                "Deep enrichment: %d mutation request(s)", self._enrich_requests
            )

    def warning(
        self, message: str = "", symbol: str = "-", advice: Any = None, *args, **kwargs
    ) -> None:
        self._note_issue(message)
        logger.debug("Maigret warning: %s", message)

    def info(self, message: str = "", symbol: str = "*", *args, **kwargs) -> None:
        logger.debug("Maigret info: %s", message)

    def success(self, message: str = "", symbol: str = "+", *args, **kwargs) -> None:
        logger.debug("Maigret success: %s", message)

    def enrich(
        self,
        message: str = "",
        symbol: str = "*",
        verbose_only: bool = False,
        *args,
        **kwargs,
    ) -> None:
        self._enrich_requests += 1
        logger.debug("Maigret enrich: %s", message)

    def error(self, message: str = "", *args, **kwargs) -> None:
        self._note_issue(message)
        logger.debug("Maigret error: %s", message)


def parse_usernames(raw: str) -> list[str]:
    """Parse comma/space separated list of usernames and expand {?} wildcards."""
    if "," in raw:
        items = [i.strip() for i in raw.split(",")]
    else:
        items = raw.split()

    resolved = []
    checksymbols = ["_", "-", "."]
    for item in items:
        item = item.strip()
        if not item:
            continue
        if "{?}" in item:
            resolved.extend(item.replace("{?}", symb) for symb in checksymbols)
        else:
            resolved.append(item)

    seen = set()
    unique = []
    for item in resolved:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


def _collect_recursive_targets(
    containers: dict[str, Any],
    db: Any,
    already: list[str],
    ignore_ids: tuple[str, ...] = (),
) -> dict[str, str]:
    """Extract secondary scan candidates ({id: id_type}) from primary passes.

    Values come from output_container, populated when is_parsing_enabled
    (extract_info) is on. Dedupe against everything already scanned and skip
    malformed or internal numeric username tokens (for example a platform's
    numeric Facebook ID stored in a profile field).
    """
    from maigret.maigret import extract_ids_from_results

    seen = {a.lower() for a in already}
    ignored = {str(item).lower() for item in ignore_ids}
    discovered: dict[str, str] = {}
    for container in containers.values():
        if not container:
            continue
        try:
            found = extract_ids_from_results(container, db)
        except Exception as exc:
            logger.warning("Recursive ID extraction failed: %s", exc)
            continue
        for raw_id, raw_type in found.items():
            id_type = str(raw_type or "username")
            value = str(raw_id).strip()
            if not value or any(ch.isspace() or ord(ch) < 32 for ch in value):
                continue
            if len(value) > 128:
                continue
            if id_type.lower() == "username" and value.isdigit():
                continue
            key = value.lower()
            if key in seen or key in ignored:
                continue
            seen.add(key)
            discovered[value] = id_type
    return discovered


async def _await_with_cancel(coro, cancel_event: threading.Event):
    """Await a Maigret scan but cancel its native task when asked.

    Checking the event only between targets left the engine sending requests
    for the whole site list after the UI said "cancelled". Cancelling the
    Maigret task tears down its aiohttp work instead of letting it drain.
    """
    task = asyncio.ensure_future(coro)
    try:
        while not task.done():
            if cancel_event.is_set():
                task.cancel()
                break
            await asyncio.sleep(0.2)
        return await task
    except asyncio.CancelledError:
        # Outer worker-loop teardown must not leave the Maigret task running.
        if not task.done():
            task.cancel()
        with contextlib.suppress(BaseException):
            await task
        raise


def _run_maigret_worker_thread(
    targets: list[str],
    sites_to_scan: dict[str, Any],
    proxy: str | None,
    timeout: int,
    max_conns: int,
    dns_res: str,
    extract_info: bool,
    retry_count: int,
    cancel_event: threading.Event,
    on_progress_cb: Callable[[SearchProgress], None],
    db: Any | None = None,
    recursive: bool = False,
    deep_enrich: bool = False,
    keywords: list[str] | None = None,
    cookies_path: str | None = None,
    i2p_proxy: str | None = None,
    check_domains: bool = False,
    cloudflare_bypass: dict | None = None,
    ignore_ids: tuple[str, ...] = (),
    after_primary: Callable[[str, Any], None] | None = None,
    id_type: str = "username",
) -> SearchProgress | None:
    """Run Maigret scan inside an isolated background OS thread with its own event loop.

    Keeping this off the main thread ensures 100% UI responsiveness for Flet.
    """
    worker_loop = asyncio.new_event_loop()
    asyncio.set_event_loop(worker_loop)

    total_sites = len(sites_to_scan)
    engine_log = _CountingLogger("maigret.scan")

    async def _runner():
        from core.state import state as app_state

        n_primary = len(targets)

        # Layer-6 DNS pre-warm on the worker loop (never the main Flet loop):
        # resolve the scan's domains ahead of the request flood so aiohttp's
        # per-connector lookups mostly hit the warm OS resolver cache.
        # Bounded and best-effort — can't block or fail the scan itself.
        try:
            from services.cache_service import prewarm_dns

            await prewarm_dns(
                [
                    (name, getattr(site, "url_main", "") or "")
                    for name, site in sites_to_scan.items()
                ]
            )
        except Exception as exc:
            logger.debug("DNS pre-warm skipped: %s", exc)

        # Per-target output containers, kept for the optional recursive
        # discovery pass (they carry ids_usernames/ids_links when parsing on).
        containers: dict[str, Any] = {}
        # One visible result set for the whole session. Every primary target
        # (comma/space lists, {?} variants) is merged into this object, so no
        # target is ever dropped.
        initial_targets = list(targets)
        aggregate = SearchProgress(
            username=initial_targets[0] if initial_targets else "",
            total_sites=total_sites * max(1, len(initial_targets)),
            is_running=True,
        )

        for tgt in targets:
            if cancel_event.is_set():
                break

            on_progress_cb(aggregate)

            query_notify = _MaigretQueryNotify(
                total=aggregate.total_sites,
                cancel_event=cancel_event,
                progress=aggregate,
                on_progress=on_progress_cb,
                sites_lookup=sites_to_scan,
                target=tgt,
            )

            output_container: dict[str, Any] = {}
            containers[tgt] = output_container

            try:
                await _await_with_cancel(
                    maigret_search(
                        username=tgt,
                        site_dict=sites_to_scan,
                        logger=engine_log,
                        query_notify=query_notify,
                        proxy=proxy,
                        timeout=timeout,
                        max_connections=max_conns,
                        no_progressbar=True,
                        dns_resolver=dns_res,
                        is_parsing_enabled=extract_info,
                        is_enrich_enabled=deep_enrich,
                        retries=retry_count,
                        output_container=output_container,
                        id_type=id_type,
                        keywords=keywords,
                        cookies=cookies_path,
                        i2p_proxy=i2p_proxy,
                        check_domains=check_domains,
                        cloudflare_bypass=cloudflare_bypass,
                    ),
                    cancel_event,
                )
            except asyncio.CancelledError:
                aggregate.is_cancelled = True
                if cancel_event.is_set():
                    break
                raise
            except Exception as exc:
                logger.exception("Maigret search encountered an error: %s", exc)
                raise

            # Maigret's executor returns timed-out sites directly into
            # output_container without calling query_notify.update(). Add
            # those rows before publishing progress so the scan reaches 100%
            # and the dropped timeout sites are visible in Errors.
            reconciled = 0
            try:
                reconciled = query_notify.reconcile(output_container)
            except Exception:
                logger.exception("Progress reconciliation failed for %s", tgt)
            if reconciled:
                logger.info(
                    "Progress reconciled for %s: %d site result(s) not reported by Maigret",
                    tgt,
                    reconciled,
                )

            on_progress_cb(aggregate)
            if after_primary and not cancel_event.is_set():
                # Owner: history must register the moment the PRIMARY pass
                # finishes; the final save after the review pass upserts it.
                try:
                    after_primary(tgt, aggregate)
                except Exception:
                    logger.exception("Primary-completion hook failed for %s", tgt)

        # ── Recursive discovery pass (state.recursive_search, opt-in) ────
        # Discover IDs from the claimed profiles and present them for review.
        # Never rescan the whole database automatically: the user chooses a
        # candidate in the review sheet, which starts a normal visible scan.
        if recursive and db is not None and containers and not cancel_event.is_set():
            discovered = _collect_recursive_targets(
                containers, db, targets, ignore_ids
            )
            candidates = [
                {"value": value, "id_type": id_type}
                for value, id_type in discovered.items()
            ]
            app_state.recursive_targets = len(candidates)
            app_state.recursive_new_ids = tuple(discovered)
            app_state.recursive_candidates = candidates
            app_state.recursive_found = 0
            app_state.recursive_errors = 0
            app_state.recursive_current = ""
            if discovered:
                logger.info(
                    "Recursive discovery: %d ID(s) ready for review: %s",
                    len(discovered),
                    ", ".join(
                        f"{k}({v})" for k, v in list(discovered.items())[:10]
                    ),
                )
            else:
                logger.info(
                    "Recursive discovery: primary pass done, no new IDs found"
                )
            on_progress_cb(aggregate)

        # Terminal-grade completion trail (owner diagnoses from device logs):
        # one line when the WHOLE pipeline (primary + review collection) ends.
        if engine_log.counts:
            issue_summary = ", ".join(
                f"{name} ×{count}"
                for name, count in sorted(
                    engine_log.counts.items(), key=lambda item: -item[1]
                )[:6]
            )
            logger.info("Maigret check issues: %s", issue_summary)
        aggregate.is_running = False
        if cancel_event.is_set():
            aggregate.is_cancelled = True
        logger.info(
            "Scan worker finished: %d primary target(s), recursive=%s, "
            "%d target(s), %d discovered ID(s) for review",
            n_primary,
            "on" if recursive else "off",
            len(targets),
            app_state.recursive_targets if recursive else 0,
        )
        return aggregate

    try:
        return worker_loop.run_until_complete(_runner())
    finally:
        pending = asyncio.all_tasks(worker_loop)
        for task in pending:
            task.cancel()
        if pending:
            with contextlib.suppress(Exception):
                worker_loop.run_until_complete(
                    asyncio.gather(*pending, return_exceptions=True)
                )
        worker_loop.close()


@dataclass
class _SitesSnapshot:
    """Plain, fully-built site database data produced off the event loop."""

    db: Any
    sites_dict: dict[str, Any]
    total: int
    sites_cache: list[str]
    sites_tags_map: dict[str, Any]
    sites_popular: list[str]
    sites_all_tags: list[tuple[str, int]]
    sites_tag_index: dict[str, list[str]] | None
    adult_sites_total: int
    db_source_key: tuple[Any, ...] | None = None


_SITE_OVERRIDE_PATTERNS = (
    re.compile(
        r"^Site (?P<site>.+) overrides engine (?P<engine>.+) field (?P<field>\S+)$"
    ),
    re.compile(r"^Engine (?P<engine>.+) overrides (?P<field>\S+) for site (?P<site>.+)$"),
)


class _SiteOverrideWarningFilter(logging.Filter):
    """Suppress per-site shared-engine override warnings and count them.

    Maigret's JSON loader logs one WARNING for every site that customizes a
    shared engine field (e.g. MediaWikiJson url/url_probe). That is schema
    normalization noise, not a failure: count it and report one summary after
    the parse instead of flooding the in-app terminal. Every other warning or
    error passes through untouched.
    """

    def __init__(self):
        super().__init__()
        self.total = 0
        self.groups: dict[tuple[str, str], int] = {}

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno != logging.WARNING:
            return True
        message = record.getMessage()
        for pattern in _SITE_OVERRIDE_PATTERNS:
            match = pattern.match(message)
            if not match:
                continue
            key = (
                match.group("engine").strip(),
                match.group("field").strip(),
            )
            self.total += 1
            self.groups[key] = self.groups.get(key, 0) + 1
            return False
        return True


@contextlib.contextmanager
def _capture_maigret_site_overrides():
    warning_filter = _SiteOverrideWarningFilter()
    sites_logger = logging.getLogger("maigret.sites")
    sites_logger.addFilter(warning_filter)
    try:
        yield warning_filter
    finally:
        sites_logger.removeFilter(warning_filter)


def _format_site_override_summary(warning_filter: _SiteOverrideWarningFilter) -> str:
    groups = sorted(
        warning_filter.groups.items(),
        key=lambda item: (-item[1], item[0][0].lower(), item[0][1].lower()),
    )
    shown = ", ".join(
        f"{engine}.{field} ×{count}" for (engine, field), count in groups[:6]
    )
    if len(groups) > 6:
        shown += f", +{len(groups) - 6} more"
    return (
        f"{warning_filter.total} shared-engine site override warning(s) aggregated"
        + (f" ({shown})" if shown else "")
    )


def _db_source_key(path_arg: str) -> tuple[Any, ...] | None:
    """Identity of the local DB source; remote manifests are never reused."""
    if "://" in path_arg:
        return None
    try:
        stat = os.stat(path_arg)
    except OSError:
        return None
    return (path_arg, stat.st_mtime_ns, stat.st_size)


def _load_sites_snapshot(
    *,
    manifest: str,
    use_local_db: bool,
    ignore_exclusions: bool,
    nsfw_enabled: bool,
    scan_depth: str,
    unhealthy: tuple[str, ...],
    include_tags: tuple[str, ...],
    exclude_tags: tuple[str, ...],
    existing_db: Any | None = None,
    existing_db_key: tuple[Any, ...] | None = None,
    force: bool = False,
) -> _SitesSnapshot:
    """Load, rank, index and package the Maigret database in a worker thread.

    The function reads only its arguments and local files; it never touches
    Flet or observable state, so the UI event loop stays free while the
    multi-second parse, ranking and index build run. When only filter/ranking
    settings changed, the already-loaded read-only database is reused instead
    of unpickling the compiled DB again.
    """
    from services import cache_service
    from services.storage_service import get_storage_dir

    if manifest:
        path_arg = manifest
        logger.info("Using custom manifest database: %s", path_arg)
    elif use_local_db:
        # Bundled Database ON → the database packaged with this Maigret
        # release, never an older downloaded copy.
        path_arg = _resolve_local_db()
    else:
        synced_path = get_storage_dir() / "synced_data.json"
        if synced_path.exists():
            path_arg = str(synced_path)
            logger.info("Using synced database: %s", path_arg)
        else:
            logger.info("No synced database present — falling back to bundled database")
            path_arg = _resolve_local_db()

    source_key = _db_source_key(path_arg)
    if (
        not force
        and existing_db is not None
        and source_key is not None
        and source_key == existing_db_key
    ):
        logger.info("Reusing loaded Maigret database for updated filters")
        db = existing_db
    else:
        logger.info("Loading Maigret site database...")
        # Layer-1 cache: reuse the pickled database when the source manifest is
        # unchanged (hybrid mtime-then-SHA256 validation in cache_service).
        # Falls back to a full parse on any miss.
        cached = cache_service.try_load_compiled_db(path_arg)
        if cached is not None:
            db = cached
        else:
            with _capture_maigret_site_overrides() as overrides:
                db = MaigretDatabase().load_from_path(path_arg)
            if overrides.total:
                logger.info("Maigret DB: %s", _format_site_override_summary(overrides))
            cache_service.save_compiled_db(path_arg, db)

    # Build sites dict according to NSFW & exclusion settings and scan depth
    from core.constants import depth_limit

    # Maigret has no `nsfw` tag. Its adult tag is `porn`, so that is
    # the only honest thing to filter.
    excluded_tags = [] if nsfw_enabled else ["porn"]
    include = [tag for tag in include_tags if tag]
    user_excluded = [tag for tag in exclude_tags if tag]
    excluded_tags.extend(
        tag
        for tag in user_excluded
        if tag.lower() not in {existing.lower() for existing in excluded_tags}
    )

    # Adult census over the sites a username scan can actually reach
    # (enabled, username-typed), not every porn-tagged DB entry.
    try:
        adult_sites = db.ranked_sites_dict(
            disabled=ignore_exclusions,
            excluded_tags=user_excluded,
            tags=["porn"],
            id_type="username",
        )
        adult_sites_total = len(adult_sites)
    except Exception as exc:
        logger.warning("Adult tag census failed: %s", exc)
        adult_sites_total = 0

    top_limit = depth_limit(scan_depth)
    ranking_args = {
        "disabled": ignore_exclusions,
        "excluded_tags": excluded_tags,
        "id_type": "username",
    }
    if include:
        ranking_args["tags"] = include
    # `None` = the whole loaded database: use maigret's own default
    # (no sentinel literal) instead of a huge top value.
    if top_limit is not None:
        ranking_args["top"] = top_limit
    sites_dict = db.ranked_sites_dict(**ranking_args)

    # P3-6: drop sites the sampled DB-health panel flagged on the last run
    # (persisted by the controller, cleared by a healthy run).
    unhealthy_lower = {n.lower() for n in unhealthy}
    if unhealthy_lower:
        removed = sum(1 for k in sites_dict if k.lower() in unhealthy_lower)
        if removed:
            sites_dict = {
                k: v for k, v in sites_dict.items() if k.lower() not in unhealthy_lower
            }
            logger.info("DB health: excluding %d flagged site(s)", removed)

    names = sorted(sites_dict.keys(), key=str.lower)
    # Ranked top slice for the "Top-ranked" preset — derived from the live
    # ordering, never a hardcoded list of site names and never truncated to
    # an arbitrary count.
    popular = list(sites_dict)
    # Full tag census: Sites chips are generated from the database itself
    # (categories, niches and country codes alike). Site tag collections are
    # read-only after load, so reuse them instead of allocating 31k copies
    # (that copying also pushed Python's cyclic GC into a stop-the-world
    # pause on the UI thread during a background load).
    tags_map: dict[str, Any] = {}
    tag_counts: dict[str, int] = {}
    for name, site_obj in sites_dict.items():
        site_tags = getattr(site_obj, "tags", None) or ()
        tags_map[name] = site_tags
        for tag in site_tags:
            key = str(tag).strip()
            if key:
                tag_counts[key] = tag_counts.get(key, 0) + 1
    all_tags = sorted(
        tag_counts.items(), key=lambda item: (-item[1], item[0].lower())
    )

    # Layer-5 cache: inverted tag -> names index so SitesScreen chip
    # filtering is an O(1) bucket lookup instead of an O(N) scan.
    try:
        indices = cache_service.build_sites_indices(sites_dict)
        cache_service.save_sites_indices(indices)
        tag_index = indices["by_tag"]
    except Exception as exc:
        logger.warning("Failed to build site tag index: %s", exc)
        tag_index = None

    return _SitesSnapshot(
        db=db,
        sites_dict=sites_dict,
        total=len(sites_dict),
        sites_cache=names,
        sites_tags_map=tags_map,
        sites_popular=popular,
        sites_all_tags=all_tags,
        sites_tag_index=tag_index,
        adult_sites_total=adult_sites_total,
        db_source_key=source_key,
    )


class SherlockService:
    """Runs high-performance username OSINT searches powered by the live Maigret database."""

    def __init__(self):
        self._cancel_event = asyncio.Event()
        self._thread_cancel = threading.Event()
        self._search_task: asyncio.Task | None = None
        self._progress: SearchProgress | None = None
        self._db: Any | None = None
        self._db_source_key: tuple[Any, ...] | None = None
        self._sites_dict: dict[str, Any] = {}
        self._total_sites: int = 0
        self._last_config: tuple | None = None
        # Several startup widgets can request the database at once (home
        # targets, sites screen, settings). Serialize the expensive load and
        # re-check after waiting so they share one parse instead of racing.
        self._load_lock = asyncio.Lock()

    @property
    def is_available(self) -> bool:
        return _MAIGRET_AVAILABLE

    @staticmethod
    def _site_load_config(state) -> tuple:
        return (
            state.custom_manifest.strip() if state.custom_manifest else "",
            state.use_local_db,
            state.ignore_exclusions,
            state.nsfw_enabled,
            state.scan_depth,
            tuple(state.unhealthy_sites or ()),
            tuple(str(tag) for tag in (state.include_tags or ()) if tag),
            tuple(str(tag) for tag in (state.exclude_tags or ()) if tag),
        )

    async def load_sites(self, force: bool = False) -> int:
        """Load site database. Returns total number of sites available."""
        if not _MAIGRET_AVAILABLE:
            return 0

        from core.state import state

        config = self._site_load_config(state)
        if not force and self._sites_dict and self._last_config == config:
            return self._total_sites

        async with self._load_lock:
            # A concurrent caller may have finished this exact config while
            # this task waited for the lock.
            if not force and self._sites_dict and self._last_config == config:
                return self._total_sites
            state.sites_loading = True
            state.sites_error = ""
            try:
                return await self._load_sites_unlocked(force)
            finally:
                state.sites_loading = False

    async def _load_sites_unlocked(self, force: bool = False) -> int:
        """Actual database load; callers hold `_load_lock`."""
        if not _MAIGRET_AVAILABLE:
            return 0

        from core.state import state

        config = self._site_load_config(state)
        if not force and self._sites_dict and self._last_config == config:
            return self._total_sites

        try:
            snapshot = await asyncio.to_thread(
                _load_sites_snapshot,
                manifest=config[0],
                use_local_db=config[1],
                ignore_exclusions=config[2],
                nsfw_enabled=config[3],
                scan_depth=config[4],
                unhealthy=config[5],
                include_tags=config[6],
                exclude_tags=config[7],
                existing_db=self._db,
                existing_db_key=self._db_source_key,
                force=force,
            )
        except Exception as e:
            logger.error("Failed to load site database: %s", e)
            state.sites_error = "Couldn't load the site database. Tap Retry to try again."
            return 0

        # Install service pointers and the plain state snapshot on the main
        # loop. Plain site fields skip Flet's observable wrapping/copying, and
        # bumping sites_version last re-renders subscribed screens once with
        # the complete snapshot.
        self._db = snapshot.db
        self._db_source_key = snapshot.db_source_key
        self._sites_dict = snapshot.sites_dict
        self._total_sites = snapshot.total
        self._last_config = config

        state.sites_total = snapshot.total
        state.sites_cache = snapshot.sites_cache
        state.sites_tags_map = snapshot.sites_tags_map
        state.sites_popular = snapshot.sites_popular
        state.sites_all_tags = snapshot.sites_all_tags
        state.adult_sites_total = snapshot.adult_sites_total
        state.sites_tag_index = snapshot.sites_tag_index
        state.sites_version += 1
        state.sites_error = ""
        logger.info("Loaded %d Maigret sites", self._total_sites)
        return self._total_sites

    async def search(
        self,
        username: str,
        on_progress: Callable[[SearchProgress], None],
        timeout: int = 10,
        after_primary: Callable[[str, int, int], None] | None = None,
        id_type: str = "username",
    ) -> SearchProgress:
        """Run Maigret search on an isolated worker thread with active settings filters."""
        if not _MAIGRET_AVAILABLE:
            raise RuntimeError("Maigret search engine is not available")

        from core.state import state

        id_type = str(id_type or "username").strip().lower() or "username"
        ignored = {str(item).lower() for item in (getattr(state, "ignore_ids", None) or [])}
        if id_type == "username":
            targets = parse_usernames(username)
            if ignored:
                targets = [t for t in targets if t.lower() not in ignored]
            if getattr(state, "permute_usernames", False) and len(targets) > 1:
                # Maigret --permute (strict): combinations of the supplied names.
                from maigret.permutator import Permute

                targets = list(
                    Permute(
                        dict.fromkeys(targets, "username")
                    ).gather(method="strict")
                )
        else:
            target_clean = username.strip()
            targets = (
                [target_clean]
                if target_clean and target_clean.lower() not in ignored
                else []
            )
        state.search_targets = targets
        state.target_results = {}
        if not targets:
            raise RuntimeError("No valid usernames specified for scanning")

        # Ensure sites database is loaded
        if not self._sites_dict:
            await self.load_sites()

        if id_type == "username":
            sites_to_scan = dict(self._sites_dict)
        else:
            if self._db is None:
                raise RuntimeError("Maigret site database is not available")
            excluded_tags = [] if state.nsfw_enabled else ["porn"]
            excluded_tags.extend(
                tag
                for tag in (getattr(state, "exclude_tags", None) or [])
                if tag and tag.lower() not in {item.lower() for item in excluded_tags}
            )
            try:
                sites_to_scan = self._db.ranked_sites_dict(
                    disabled=state.ignore_exclusions,
                    excluded_tags=excluded_tags,
                    id_type=id_type,
                )
            except Exception as exc:
                raise RuntimeError(
                    f"No sites available for identifier type '{id_type}': {exc}"
                ) from exc
        # The Sites picker selects username-typed sites; applying it to an
        # email/phone/other identifier scope can arbitrarily narrow or zero it.
        if id_type == "username" and state.selected_sites:
            selected_set = {s.lower() for s in state.selected_sites}
            sites_to_scan = {
                k: v for k, v in sites_to_scan.items() if k.lower() in selected_set
            }

        total_sites = len(sites_to_scan)
        if total_sites == 0:
            raise RuntimeError("No sites selected or available for scanning")

        self._cancel_event.clear()
        # A fresh token per run. The previous scan keeps its own (set) token
        # while its worker drains; clearing a shared event here could revive a
        # cancelled scan and run two workers against one engine.
        thread_cancel = threading.Event()
        self._thread_cancel = thread_cancel

        proxy = getattr(state, "proxy_url", "") or None
        max_conns = getattr(state, "max_connections", 50)
        dns_res = getattr(state, "dns_resolver", "threaded")
        # On Android / mobile platforms, always use ThreadedResolver (getaddrinfo via OS netd).
        # aiodns / c-ares requires /etc/resolv.conf which does not exist on Android,
        # causing [Could not contact DNS servers] for all major platforms.
        is_mobile = False
        try:
            from flet import context

            if context.page and hasattr(context.page, "platform"):
                is_mobile = context.page.platform.is_mobile()
        except Exception:
            pass
        if is_mobile or not dns_res:
            dns_res = "threaded"
        extract_info = getattr(state, "extract_info", True)
        retry_count = getattr(state, "retries", 0)
        recursive = bool(getattr(state, "recursive_search", False))
        # P3-3/P3-7/P3-9 knobs (is_mobile computed above for DNS).
        deep_enrich = bool(getattr(state, "deep_enrich", False))
        raw_kw = (getattr(state, "search_keywords", "") or "").strip()
        keywords = [k.strip() for k in raw_kw.split(",") if k.strip()] or None
        cookies_path = (getattr(state, "cookies_path", "") or "").strip() or None
        i2p_proxy = (getattr(state, "i2p_proxy", "") or "").strip() or None
        # Domain checks use aiodns — dead on Android (/etc/resolv.conf).
        check_domains = bool(getattr(state, "check_domains", False)) and not is_mobile
        cf_url = (getattr(state, "cloudflare_bypass_url", "") or "").strip()
        cloudflare_bypass = (
            {
                "trigger_protection": [
                    "cf_js_challenge",
                    "cf_firewall",
                    "webgate",
                ],
                "modules": [
                    {"name": "flaresolverr", "method": "json_api", "url": cf_url}
                ],
                "session_prefix": "sherlock",
            }
            if cf_url
            else None
        )

        # Bridge the worker-thread primary-completion hook to the caller's
        # (query, found, total) signature — main saves history through it.
        def _after_primary(tgt: str, prog: SearchProgress) -> None:
            if after_primary is not None:
                after_primary(username, len(prog.found), prog.total_sites)

        # Execute on isolated background thread
        res = await asyncio.to_thread(
            _run_maigret_worker_thread,
            targets=targets,
            sites_to_scan=sites_to_scan,
            proxy=proxy,
            timeout=timeout,
            max_conns=max_conns,
            dns_res=dns_res,
            extract_info=extract_info,
            retry_count=retry_count,
            cancel_event=thread_cancel,
            on_progress_cb=on_progress,
            db=self._db,
            recursive=recursive,
            deep_enrich=deep_enrich,
            keywords=keywords,
            cookies_path=cookies_path,
            i2p_proxy=i2p_proxy,
            check_domains=check_domains,
            cloudflare_bypass=cloudflare_bypass,
            ignore_ids=tuple(ignored),
            after_primary=_after_primary if after_primary else None,
            id_type=id_type,
        )

        for tgt in targets:
            if tgt not in state.target_results:
                state.target_results[tgt] = SearchProgress(
                    username=tgt,
                    total_sites=total_sites,
                    is_cancelled=True,
                )
            elif thread_cancel.is_set() and state.target_results[tgt].is_running:
                state.target_results[tgt].is_running = False
                state.target_results[tgt].is_cancelled = True

        return res or SearchProgress(username=username, total_sites=total_sites)

    async def update_database(self) -> dict:
        """Download Maigret's latest site database and verify its signature.

        Uses the shared proxy-aware client, checks the published SHA-256,
        writes `synced_data.json` atomically, then reloads the DB (the
        compiled cache re-keys on the new source hash).
        """
        import hashlib

        from services.http_client import get_client
        from services.storage_service import get_storage_dir

        meta_url = (
            "https://raw.githubusercontent.com/soxoj/maigret/main/"
            "maigret/resources/db_meta.json"
        )
        try:
            client = get_client()
            meta_resp = await client.get(meta_url, timeout=30.0)
            meta_resp.raise_for_status()
            meta = meta_resp.json()
            data_url = meta.get("data_url")
            expected = meta.get("data_sha256")
            if not data_url or not expected:
                return {"error": "database metadata is incomplete"}

            data_resp = await client.get(data_url, timeout=180.0)
            data_resp.raise_for_status()
            raw = data_resp.content
            actual = hashlib.sha256(raw).hexdigest()
            if actual != expected:
                logger.error(
                    "Database signature mismatch: expected %s, got %s",
                    expected,
                    actual,
                )
                return {"error": "database signature mismatch — download rejected"}

            dest = get_storage_dir() / "synced_data.json"
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(".tmp")
            tmp.write_bytes(raw)
            tmp.replace(dest)
            logger.info(
                "Site database updated: %s sites (%s)",
                meta.get("sites_count", "?"),
                meta.get("updated_at", "unknown date"),
            )
            # The freshly downloaded database is now the active source; the
            # controller persists the matching setting value.
            from core.state import state

            state.use_local_db = False
            await self.load_sites(force=True)
            return {
                "updated": True,
                "sites": int(meta.get("sites_count", 0) or 0),
                "updated_at": str(meta.get("updated_at", "")),
                "sites_total": self._total_sites,
            }
        except Exception as exc:
            logger.exception("Database update failed")
            return {"error": str(exc)}

    async def database_stats(self) -> str:
        """Maigret's own site-database statistics as Markdown."""
        if self._db is None:
            await self.load_sites()
        if self._db is None:
            return ""
        return await asyncio.to_thread(self._db.get_db_stats, True)

    async def run_db_health(self, sample_size: int | None = 25) -> dict:
        """Database health probe for N random enabled sites, or the whole DB.

        ``None`` probes every enabled site (slow, user-initiated). Never
        auto-disables: results come back for the controller to surface and
        persist as an exclusion hint consumed by load_sites().
        """
        if not _MAIGRET_AVAILABLE:
            return {"error": "maigret unavailable"}
        import random as _random

        from maigret.checking import self_check

        from core.state import state

        if self._db is None:
            await self.load_sites()
        if self._db is None:
            return {"error": "site database unavailable"}
        try:
            # MaigretDatabase.sites is a LIST (on-device crash this fixes:
            # "'list' object has no attribute 'values'").
            raw_sites = self._db.sites
            iterable = raw_sites.values() if hasattr(raw_sites, "values") else raw_sites
            candidates = [
                s for s in iterable if not getattr(s, "disabled", False)
            ]
            if not candidates:
                return {"error": "no enabled sites to check"}
            if sample_size is None or sample_size >= len(candidates):
                sample = list(candidates)
            else:
                sample = _random.sample(candidates, sample_size)
            site_data = {s.name: s for s in sample}
            logger.info(
                "DB health: probing %d/%d sites...", len(site_data), len(candidates)
            )
            probe_log = _CountingLogger("sherlock.db_health")
            res = await self_check(
                self._db,
                site_data,
                probe_log,
                silent=True,
                max_connections=10,
                no_progressbar=True,
                dns_resolver="threaded",
                proxy=(getattr(state, "proxy_url", "") or "") or None,
                cookies=(getattr(state, "cookies_path", "") or "") or None,
            )
            if probe_log.counts:
                issue_summary = ", ".join(
                    f"{name} ×{count}"
                    for name, count in sorted(
                        probe_log.counts.items(), key=lambda item: -item[1]
                    )[:6]
                )
                logger.info("DB health issues: %s", issue_summary)
            results = res.get("results", []) if isinstance(res, dict) else []
            flagged = [r for r in results if r.get("issues")]
            summary = {
                "sample": len(site_data),
                "total": len(candidates),
                "ok": len(site_data) - len(flagged),
                "flagged": len(flagged),
                "unhealthy": [r.get("site_name", "?") for r in flagged],
                "details": [
                    {
                        "site": r.get("site_name", "?"),
                        "issues": list(r.get("issues") or []),
                        "recommendations": list(r.get("recommendations") or []),
                    }
                    for r in flagged
                ],
                "recommendations": [
                    f"{r.get('site_name', '?')}: {rec}"
                    for r in flagged
                    for rec in (r.get("recommendations") or [])
                ],
            }
            logger.info(
                "DB health: %d/%d OK · %d flagged%s",
                summary["ok"],
                summary["sample"],
                summary["flagged"],
                (" — " + ", ".join(summary["unhealthy"][:8])) if flagged else "",
            )
            return summary
        except Exception as exc:
            # Visible failure path (owner rule) — the settings layer also
            # snackbars this, so it can never be a silently eaten task.
            logger.exception("DB health check failed")
            return {"error": f"DB health check failed: {exc}"}

    def cancel(self) -> None:
        """Cancel a running search."""
        self._cancel_event.set()
        self._thread_cancel.set()
        if self._search_task and not self._search_task.done():
            self._search_task.cancel()
        if self._progress:
            self._progress.is_cancelled = True
            self._progress.is_running = False

        from core.state import state

        for prog in state.target_results.values():
            if prog.is_running:
                prog.is_running = False
                prog.is_cancelled = True
