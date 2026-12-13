"""Email OSINT service — UserScanner validators with progress & cancellation."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from typing import Any

from services import user_scanner_email
from services.user_scanner_email import EmailModule

logger = logging.getLogger("email_service")

EMAIL_FORMAT = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b")

_RATE_LIMITED_RE = re.compile(
    r"\b(?:403|429)\b"
    r"|rate.?limit"
    r"|waf|cloudflare|datadome|captcha"
    r"|forbidden|bot challenge"
    r"|ip (?:has been |may be )?flagged"
    r"|registration attempt has been blocked"
    r"|blocked by \w+ waf",
    re.IGNORECASE,
)

_PROXY_KEYS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)

_modules_lock = threading.Lock()
_module_cache: dict[tuple[bool, bool], list[EmailModule]] = {}


def _is_rate_limited(message: str | None) -> bool:
    return bool(_RATE_LIMITED_RE.search(message or ""))


def validate_email(email: str) -> bool:
    return bool(EMAIL_FORMAT.fullmatch(email))


class EmailResult:
    """Single email check result from one UserScanner validator."""

    def __init__(
        self,
        name: str,
        domain: str = "",
        method: str = "",
        exists: bool | None = None,
        rate_limit: bool = False,
        frequent_rate_limit: bool = False,
        unavailable: bool = False,
        email_recovery: str | None = None,
        phone_number: str | None = None,
        others: dict | None = None,
    ):
        self.name = name
        self.domain = domain
        self.method = method
        self.exists = exists
        self.rate_limit = rate_limit
        self.frequent_rate_limit = frequent_rate_limit
        self.unavailable = unavailable
        self.email_recovery = email_recovery
        self.phone_number = phone_number
        self.others = others or {}


class EmailSearchProgress:
    """Aggregate progress for an email search across all validators."""

    def __init__(
        self,
        email: str,
        total_modules: int = 0,
        checked_modules: int = 0,
        found: list[EmailResult] | None = None,
        not_found: list[EmailResult] | None = None,
        rate_limited: list[EmailResult] | None = None,
        unavailable: list[EmailResult] | None = None,
        is_running: bool = False,
        is_cancelled: bool = False,
    ):
        self.email = email
        self.total_modules = total_modules
        self.checked_modules = checked_modules
        self.found = found or []
        self.not_found = not_found or []
        self.rate_limited = rate_limited or []
        self.unavailable = unavailable or []
        self.is_running = is_running
        self.is_cancelled = is_cancelled


def _domain_from(name: str, url: str | None) -> str:
    if url:
        try:
            from urllib.parse import urlparse

            host = urlparse(str(url)).netloc.lower()
            if host:
                return host.removeprefix("www.")
        except Exception:
            pass
    base = str(name or "").split(".")[0].strip().lower().replace(" ", "")
    return f"{base}.com" if base else ""


def _first(value):
    if isinstance(value, (list, tuple)):
        return value[0] if value else None
    if isinstance(value, str):
        text = value.strip()
        # UserScanner normalizes extra values to strings, so a list may
        # arrive as "['a@b.com']". Read the first element back out.
        if text.startswith("[") and text.endswith("]"):
            with contextlib.suppress(Exception):
                import ast

                parsed = ast.literal_eval(text)
                if isinstance(parsed, (list, tuple)) and parsed:
                    return parsed[0]
        return text or None
    return None


def _phone_from(extra: dict) -> str | None:
    for key in ("phone", "phone_masked", "phone_number", "phoneNumber"):
        v = _first(extra.get(key))
        if v:
            return str(v)
    v = _first(extra.get("phone_numbers") or extra.get("phones"))
    return str(v) if v else None


def _recovery_from(extra: dict) -> str | None:
    for key in (
        "email",
        "emails",
        "recovery_email",
        "emailrecovery",
        "public_email",
        "contact_email",
    ):
        v = _first(extra.get(key))
        if v:
            return str(v)
    v = _first(extra.get("public_emails") or extra.get("verified_emails"))
    return str(v) if v else None


def _status_name(result: Any) -> str:
    status = getattr(result, "status", None)
    name = getattr(status, "name", "")
    if name:
        return str(name).upper()
    label = ""
    if hasattr(status, "to_label"):
        with contextlib.suppress(Exception):
            label = str(status.to_label(is_email=True))
    return {
        "Registered": "TAKEN",
        "Not Registered": "AVAILABLE",
        "Error": "ERROR",
        "Skipped": "SKIPPED",
    }.get(label, str(status or "").upper())


def _reason_of(result: Any) -> str:
    getter = getattr(result, "get_reason", None)
    if callable(getter):
        with contextlib.suppress(Exception):
            return str(getter() or "")
    return str(getattr(result, "reason", "") or "")


def _map_result(item: EmailModule, result: Any) -> EmailResult:
    reason = _reason_of(result)
    extra = dict(getattr(result, "extra", None) or {})
    media = dict(getattr(result, "media", None) or {})
    url = str(getattr(result, "url", "") or "")
    status = _status_name(result)
    others = {
        "message": reason,
        "url": url,
        "extra": extra,
        "media": media,
        "category": item.category,
        "status": status,
    }
    domain = _domain_from(item.label, url)
    if status == "TAKEN":
        return EmailResult(
            name=item.label,
            domain=domain,
            exists=True,
            email_recovery=_recovery_from(extra),
            phone_number=_phone_from(extra),
            others=others,
        )
    if status == "AVAILABLE":
        return EmailResult(name=item.label, domain=domain, exists=False, others=others)
    if status == "SKIPPED":
        return EmailResult(
            name=item.label,
            domain=domain,
            exists=None,
            unavailable=True,
            others={**others, "error": reason or "Skipped"},
        )
    rate = _is_rate_limited(reason)
    return EmailResult(
        name=item.label,
        domain=domain,
        exists=None,
        rate_limit=rate,
        unavailable=not rate,
        email_recovery=_recovery_from(extra),
        phone_number=_phone_from(extra),
        others=others,
    )


def _unavailable_result(item: EmailModule, message: str) -> EmailResult:
    return EmailResult(
        name=item.label,
        domain=_domain_from(item.label, None),
        exists=None,
        unavailable=True,
        others={"error": message, "category": item.category},
    )


def _install_proxy(proxy: str):
    if not proxy:
        return lambda: None
    saved = {key: os.environ.get(key) for key in _PROXY_KEYS}
    for key in _PROXY_KEYS:
        os.environ[key] = proxy

    def _restore():
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    return _restore


class EmailService:
    """Runs UserScanner email validators with progress and cancellation."""

    def __init__(self):
        self._thread_cancel = threading.Event()
        self._progress: EmailSearchProgress | None = None
        self._tasks: list[asyncio.Task] = []
        self._worker_loop: asyncio.AbstractEventLoop | None = None
        self._run_id = 0

    @property
    def is_available(self) -> bool:
        return user_scanner_email._AVAILABLE

    def module_count(
        self, *, include_nsfw: bool = True, allow_loud: bool = False
    ) -> int:
        return user_scanner_email.module_count(include_nsfw, allow_loud)

    def loud_count(self, *, include_nsfw: bool = True) -> int:
        return user_scanner_email.loud_count(include_nsfw)

    @property
    def total_modules(self) -> int:
        return self.module_count()

    def _load_modules(
        self, include_nsfw: bool = True, allow_loud: bool = False
    ) -> list[EmailModule]:
        key = (include_nsfw, allow_loud)
        with _modules_lock:
            if key not in _module_cache:
                loaded = user_scanner_email.load_modules(include_nsfw, allow_loud)
                if not loaded:
                    raise RuntimeError(
                        "UserScanner email validator discovery returned 0 modules"
                    )
                logger.info("UserScanner: %d email validators loaded", len(loaded))
                _module_cache[key] = loaded
            return list(_module_cache[key])

    async def search(
        self,
        email: str,
        on_progress: Callable[[EmailSearchProgress], None],
        timeout: int = 10,
        concurrency: int = 15,
        proxy: str = "",
        fingerprint: str = "auto",
        retry_failed: bool = False,
        only_modules: set[str] | None = None,
        categories: set[str] | None = None,
        include_nsfw: bool = True,
        allow_loud: bool = False,
    ) -> EmailSearchProgress:
        if not user_scanner_email._AVAILABLE:
            raise RuntimeError("UserScanner is not available")
        if not validate_email(email):
            raise ValueError(f"Invalid email address: {email}")

        chosen = (fingerprint or "auto").strip()
        if chosen == "auto":
            chosen = "chrome150"
            try:
                from flet import context as _flet_context

                if _flet_context.page and hasattr(_flet_context.page, "platform"):
                    if _flet_context.page.platform.is_mobile():
                        chosen = "chrome131_android"
            except Exception:
                pass

        modules = await asyncio.to_thread(
            self._load_modules, include_nsfw, allow_loud
        )
        if categories:
            wanted_categories = {
                str(name).strip().lower().replace(" ", "_")
                for name in categories
                if str(name).strip()
            }
            modules = [
                item
                for item in modules
                if item.category.lower().replace(" ", "_") in wanted_categories
            ]
        if only_modules:
            wanted = {str(name).strip().lower() for name in only_modules}
            modules = [
                item
                for item in modules
                if item.slug.lower() in wanted or item.label.lower() in wanted
            ]
        if not modules:
            raise ValueError("No usable email platforms selected")

        self._run_id += 1
        run_id = self._run_id
        thread_cancel = threading.Event()
        self._thread_cancel = thread_cancel
        return await asyncio.to_thread(
            self._scan_in_worker,
            email,
            modules,
            timeout,
            concurrency,
            proxy,
            chosen,
            on_progress,
            retry_failed,
            thread_cancel,
            run_id,
        )

    def _scan_in_worker(
        self,
        email: str,
        modules: list[EmailModule],
        timeout: int,
        concurrency: int,
        proxy: str,
        fingerprint: str,
        on_progress: Callable[[EmailSearchProgress], None],
        retry_failed: bool = False,
        cancel_event: threading.Event | None = None,
        run_id: int = 0,
    ) -> EmailSearchProgress:
        if cancel_event is None:
            cancel_event = self._thread_cancel
        worker_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(worker_loop)
        if run_id == self._run_id:
            self._worker_loop = worker_loop

        total = len(modules)
        progress = EmailSearchProgress(
            email=email, total_modules=total, is_running=True
        )
        if run_id == self._run_id:
            self._progress = progress
        with contextlib.suppress(Exception):
            on_progress(progress)

        last_update_time = time.monotonic()
        progress_lock = asyncio.Lock()

        def _notify() -> None:
            with contextlib.suppress(Exception):
                on_progress(progress)

        async def _run_one(item: EmailModule) -> None:
            nonlocal last_update_time
            if cancel_event.is_set():
                return
            try:
                raw = await asyncio.wait_for(
                    user_scanner_email.call_module(
                        item,
                        email,
                        proxy=proxy,
                        timeout=float(timeout),
                        fingerprint=fingerprint,
                    ),
                    timeout,
                )
                result = _map_result(item, raw)
            except TimeoutError:
                result = _unavailable_result(item, "Connection timed out")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "Email validator %s failed: %s", item.label, exc
                )
                result = _unavailable_result(item, str(exc))
            async with progress_lock:
                progress.checked_modules += 1
                if result.rate_limit:
                    progress.rate_limited.append(result)
                elif result.unavailable:
                    progress.unavailable.append(result)
                elif result.exists:
                    progress.found.append(result)
                else:
                    progress.not_found.append(result)
                now = time.monotonic()
                if (
                    now - last_update_time >= 0.25
                    or progress.checked_modules == total
                ):
                    last_update_time = now
                    _notify()

        async def _runner() -> EmailSearchProgress:
            restore_proxy = _install_proxy(proxy)
            try:
                sem = asyncio.Semaphore(max(1, concurrency))

                async def _bounded(item: EmailModule):
                    async with sem:
                        await _run_one(item)

                tasks = [asyncio.create_task(_bounded(item)) for item in modules]
                if run_id == self._run_id:
                    self._tasks = tasks
                await asyncio.gather(*tasks, return_exceptions=True)
                if run_id == self._run_id:
                    self._tasks.clear()

                if retry_failed and not cancel_event.is_set():
                    retry_names = {
                        row.name
                        for row in progress.rate_limited + progress.unavailable
                    }
                    retry_items = [
                        item for item in modules if item.label in retry_names
                    ]
                    if retry_items:
                        progress.rate_limited = [
                            row
                            for row in progress.rate_limited
                            if row.name not in retry_names
                        ]
                        progress.unavailable = [
                            row
                            for row in progress.unavailable
                            if row.name not in retry_names
                        ]
                        progress.checked_modules = max(
                            0, progress.checked_modules - len(retry_items)
                        )
                        retry_sem = asyncio.Semaphore(max(1, concurrency // 2))

                        async def _retry_one(item: EmailModule):
                            async with retry_sem:
                                await _run_one(item)

                        retry_tasks = [
                            asyncio.create_task(_retry_one(item))
                            for item in retry_items
                        ]
                        if run_id == self._run_id:
                            # Track retries too, so cancel() can stop them
                            # instead of waiting out their timeouts.
                            self._tasks = retry_tasks
                        await asyncio.gather(
                            *retry_tasks, return_exceptions=True
                        )
                        if run_id == self._run_id:
                            self._tasks.clear()
            finally:
                restore_proxy()
            return progress

        try:
            return worker_loop.run_until_complete(_runner())
        except Exception as exc:
            logger.exception("Email search worker failed: %s", exc)
            raise
        finally:
            progress.is_running = False
            if cancel_event.is_set():
                progress.is_cancelled = True
            pending = [t for t in asyncio.all_tasks(worker_loop) if not t.done()]
            for task in pending:
                task.cancel()
            if pending:
                worker_loop.run_until_complete(
                    asyncio.gather(*pending, return_exceptions=True)
                )
            if run_id == self._run_id:
                self._tasks.clear()
                self._worker_loop = None
            with contextlib.suppress(Exception):
                asyncio.set_event_loop(None)
            worker_loop.close()
            with contextlib.suppress(Exception):
                on_progress(progress)

    def cancel(self):
        self._thread_cancel.set()
        loop = self._worker_loop
        tasks = [
            task
            for task in list(self._tasks)
            if not task.done()
            and (loop is None or task.get_loop() is loop)
        ]
        if loop is not None and loop.is_running():

            def _cancel_all():
                for task in tasks:
                    if not task.done():
                        task.cancel()

            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(_cancel_all)
        if self._progress and (
            self._progress.is_running or self._worker_loop is not None
        ):
            self._progress.is_cancelled = True
            self._progress.is_running = False


__all__ = [
    "EmailResult",
    "EmailSearchProgress",
    "EmailService",
    "validate_email",
]
