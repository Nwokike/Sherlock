"""Phone OSINT engine: offline numbering metadata + every phonsint validator.

phonsint owns the platform modules and their result model. This service adds
the app-facing model (metadata, progress, cancellation) and a cancellable
transport: phonsint's own helper runs sync curl_cffi calls in threads, so a
cancelled task could leave a request draining. Each validator gets its own
AsyncSession on the phone worker loop, with cookies isolated per platform.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import importlib
import inspect
import logging
import pkgutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

try:
    import phonenumbers

    _PHONE_NUMBERS_AVAILABLE = True
except ImportError:  # pragma: no cover - packaging failure is reported in UI
    phonenumbers = None
    _PHONE_NUMBERS_AVAILABLE = False

try:
    import phonsint
    from phonsint.core.helpers import (
        find_category,
        get_scan_func,
        get_site_name,
        is_loud,
    )
    from phonsint.core.impersonate import set_global_proxy, set_global_timeout
    from phonsint.core.parser import PhoneInfo

    _PHONSINT_AVAILABLE = True
except ImportError:  # pragma: no cover - reported by is_available
    phonsint = None
    find_category = get_scan_func = get_site_name = None
    is_loud = None
    set_global_proxy = set_global_timeout = None
    PhoneInfo = None
    _PHONSINT_AVAILABLE = False

try:
    from curl_cffi.requests import AsyncSession

    _CURL_CFFI_AVAILABLE = True
except ImportError:  # pragma: no cover
    AsyncSession = None
    _CURL_CFFI_AVAILABLE = False

logger = logging.getLogger("phone_service")

# AsyncSession is loop-bound. The context var keeps each validator's cookie
# jar isolated, while the shim preserves phonsint's own module code.
_http_session: contextvars.ContextVar[Any] = contextvars.ContextVar(
    "phone_http_session", default=None
)
_http_timeout: contextvars.ContextVar[float] = contextvars.ContextVar(
    "phone_http_timeout", default=15.0
)


async def _app_impersonate_request_async(
    url: str,
    method: str = "GET",
    warmup_url: str | None = None,
    impersonate: str = "chrome",
    **kwargs,
):
    """Drop-in phonsint transport using the cancellable AsyncSession."""
    session = _http_session.get()
    if session is None:
        raise RuntimeError("Phone HTTP session is not available")
    kwargs.setdefault("timeout", _http_timeout.get())
    kwargs.setdefault("allow_redirects", False)
    return await session.request(method, url, **kwargs)


def _install_transport_shim() -> None:
    """Make phonsint modules use the app's cancellable transport.

    The modules import `impersonate_request_async` at module load time. Call
    this before `load_modules` so every validator binds the shim.
    """
    if phonsint is None:
        return
    import phonsint.core.impersonate as impersonate

    impersonate.impersonate_request_async = _app_impersonate_request_async


@dataclass
class PhoneMetadata:
    raw_input: str
    e164: str
    valid: bool
    possible: bool
    region_code: str
    region_name: str
    country_code: int
    national_number: int
    carrier: str
    timezones: tuple[str, ...]
    number_type: str
    national: str
    international: str
    rfc3966: str
    national_destination_code: str
    subscriber_number: str
    is_mobile: bool = False
    is_fixed_line: bool = False
    is_voip: bool = False
    is_toll_free: bool = False
    is_premium_rate: bool = False
    is_shared_cost: bool = False
    is_personal_number: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "input": self.raw_input,
            "e164": self.e164,
            "valid": self.valid,
            "possible": self.possible,
            "region_code": self.region_code,
            "region": self.region_name,
            "country_code": self.country_code,
            "national_number": self.national_number,
            "carrier": self.carrier,
            "timezones": list(self.timezones),
            "number_type": self.number_type,
            "national": self.national,
            "international": self.international,
            "rfc3966": self.rfc3966,
            "national_destination_code": self.national_destination_code,
            "subscriber_number": self.subscriber_number,
            "is_mobile": self.is_mobile,
            "is_fixed_line": self.is_fixed_line,
            "is_voip": self.is_voip,
            "is_toll_free": self.is_toll_free,
            "is_premium_rate": self.is_premium_rate,
            "is_shared_cost": self.is_shared_cost,
            "is_personal_number": self.is_personal_number,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PhoneMetadata:
        return cls(
            raw_input=str(data.get("input") or data.get("e164") or ""),
            e164=str(data.get("e164") or ""),
            valid=bool(data.get("valid", True)),
            possible=bool(data.get("possible", True)),
            region_code=str(data.get("region_code") or ""),
            region_name=str(data.get("region") or ""),
            country_code=int(data.get("country_code") or 0),
            national_number=int(data.get("national_number") or 0),
            carrier=str(data.get("carrier") or ""),
            timezones=tuple(data.get("timezones") or ()),
            number_type=str(data.get("number_type") or "unknown"),
            national=str(data.get("national") or ""),
            international=str(data.get("international") or ""),
            rfc3966=str(data.get("rfc3966") or ""),
            national_destination_code=str(
                data.get("national_destination_code") or ""
            ),
            subscriber_number=str(data.get("subscriber_number") or ""),
            is_mobile=bool(data.get("is_mobile", False)),
            is_fixed_line=bool(data.get("is_fixed_line", False)),
            is_voip=bool(data.get("is_voip", False)),
            is_toll_free=bool(data.get("is_toll_free", False)),
            is_premium_rate=bool(data.get("is_premium_rate", False)),
            is_shared_cost=bool(data.get("is_shared_cost", False)),
            is_personal_number=bool(data.get("is_personal_number", False)),
        )


@dataclass
class PhoneResult:
    platform: str
    category: str
    status: str
    phone: str
    url: str = ""
    reason: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
    media: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "category": self.category,
            "status": self.status,
            "phone": self.phone,
            "url": self.url,
            "reason": self.reason,
            "extra": dict(self.extra),
            "media": dict(self.media),
        }


class PhoneSearchProgress:
    """Mutable progress shared by the worker and the Flet controller."""

    def __init__(self, phone: str, region: str | None = None):
        self.phone = phone
        self.region = region or ""
        self.metadata: PhoneMetadata | None = None
        self.results: list[PhoneResult] = []
        self.total = 0
        self.checked = 0
        self.is_running = True
        self.is_cancelled = False
        self.started = time.monotonic()

    @property
    def is_complete(self) -> bool:
        return not self.is_running


def _number_type_name(kind: int) -> str:
    if phonenumbers is None:
        return "unknown"
    names = {
        phonenumbers.PhoneNumberType.FIXED_LINE: "fixed_line",
        phonenumbers.PhoneNumberType.MOBILE: "mobile",
        phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE: "fixed_line_or_mobile",
        phonenumbers.PhoneNumberType.TOLL_FREE: "toll_free",
        phonenumbers.PhoneNumberType.PREMIUM_RATE: "premium_rate",
        phonenumbers.PhoneNumberType.SHARED_COST: "shared_cost",
        phonenumbers.PhoneNumberType.VOIP: "voip",
        phonenumbers.PhoneNumberType.PERSONAL_NUMBER: "personal_number",
        phonenumbers.PhoneNumberType.PAGER: "pager",
        phonenumbers.PhoneNumberType.UAN: "uan",
        phonenumbers.PhoneNumberType.VOICEMAIL: "voicemail",
    }
    return names.get(kind, "unknown")


def normalize_phone(raw: str, region: str | None = None) -> str:
    """Validate and return E.164 without loading geocoder/carrier data."""
    if not _PHONE_NUMBERS_AVAILABLE:
        raise RuntimeError("phonenumbers is not installed")
    cleaned = (raw or "").strip()
    if not cleaned:
        raise ValueError("Enter a phone number.")
    try:
        parsed = phonenumbers.parse(cleaned, region or None)
    except phonenumbers.NumberParseException as exc:
        raise ValueError(
            "That phone number is not valid. Add the country code (for "
            "example +234…) or choose a region."
        ) from exc
    if not phonenumbers.is_valid_number(parsed):
        raise ValueError(
            "That phone number is not valid for the selected region. "
            "Include the country code or choose the right region."
        )
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


def build_metadata(raw: str, region: str | None = None) -> PhoneMetadata:
    """Parse a number and return offline numbering-plan metadata."""
    if not _PHONE_NUMBERS_AVAILABLE:
        raise RuntimeError("phonenumbers is not installed")
    cleaned = (raw or "").strip()
    if not cleaned:
        raise ValueError("Enter a phone number.")
    try:
        parsed = phonenumbers.parse(cleaned, region or None)
    except phonenumbers.NumberParseException as exc:
        raise ValueError(
            "That phone number is not valid. Add the country code (for "
            "example +234…) or choose a region."
        ) from exc
    if not phonenumbers.is_valid_number(parsed):
        raise ValueError(
            "That phone number is not valid for the selected region. "
            "Include the country code or choose the right region."
        )

    e164 = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
    intl = phonenumbers.format_number(
        parsed, phonenumbers.PhoneNumberFormat.INTERNATIONAL
    )
    national = phonenumbers.format_number(
        parsed, phonenumbers.PhoneNumberFormat.NATIONAL
    )
    rfc3966 = phonenumbers.format_number(
        parsed, phonenumbers.PhoneNumberFormat.RFC3966
    )
    region_code = phonenumbers.region_code_for_number(parsed) or ""
    number_type = phonenumbers.number_type(parsed)
    ndc_length = phonenumbers.length_of_national_destination_code(parsed)
    significant = str(phonenumbers.national_significant_number(parsed))
    ndc = significant[:ndc_length] if ndc_length else ""
    subscriber = significant[ndc_length:] if ndc_length else significant
    region_name = ""
    carrier_name = ""
    timezones: tuple[str, ...] = ()
    try:
        from phonenumbers import carrier as carrier_mod
        from phonenumbers import geocoder as geocoder_mod
        from phonenumbers import timezone as timezone_mod

        region_name = geocoder_mod.description_for_number(parsed, "en") or ""
        carrier_name = carrier_mod.name_for_number(parsed, "en") or ""
        timezones = tuple(timezone_mod.time_zones_for_number(parsed) or ())
    except Exception as exc:
        # Metadata is best-effort; the number remains usable.
        logger.debug("Phone metadata enrichment failed: %s", exc)

    national_number = int(phonenumbers.national_significant_number(parsed) or 0)
    return PhoneMetadata(
        raw_input=raw,
        e164=e164,
        valid=True,
        possible=phonenumbers.is_possible_number(parsed),
        region_code=region_code,
        region_name=region_name,
        country_code=parsed.country_code or 0,
        national_number=national_number,
        carrier=carrier_name,
        timezones=timezones,
        number_type=_number_type_name(number_type),
        national=national,
        international=intl,
        rfc3966=rfc3966,
        national_destination_code=ndc,
        subscriber_number=subscriber,
        is_mobile=number_type
        in (
            phonenumbers.PhoneNumberType.MOBILE,
            phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE,
        ),
        is_fixed_line=number_type
        in (
            phonenumbers.PhoneNumberType.FIXED_LINE,
            phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE,
        ),
        is_voip=number_type == phonenumbers.PhoneNumberType.VOIP,
        is_toll_free=number_type == phonenumbers.PhoneNumberType.TOLL_FREE,
        is_premium_rate=number_type == phonenumbers.PhoneNumberType.PREMIUM_RATE,
        is_shared_cost=number_type == phonenumbers.PhoneNumberType.SHARED_COST,
        is_personal_number=number_type
        == phonenumbers.PhoneNumberType.PERSONAL_NUMBER,
    )


def _phone_info(metadata: PhoneMetadata) -> Any:
    if PhoneInfo is None:
        return metadata.e164
    return PhoneInfo(
        raw_input=metadata.raw_input,
        is_valid=metadata.valid,
        e164=metadata.e164,
        international_format=metadata.international,
        national_format=metadata.national,
        country_code=metadata.country_code,
        national_number=metadata.national_number,
        region_code=metadata.region_code,
    )


def _map_result(result: Any, phone: str, fallback_site: str = "") -> PhoneResult:
    label = result.status.to_label() if hasattr(result.status, "to_label") else ""
    status = {
        "Registered": "Claimed",
        "Not Registered": "Available",
        "Skipped": "Skipped",
        "Error": "Error",
    }.get(label, "Error")
    platform = str(getattr(result, "site_name", "") or fallback_site or "Unknown")
    return PhoneResult(
        platform=platform,
        category=str(getattr(result, "category", "") or ""),
        status=status,
        phone=phone,
        url=str(getattr(result, "url", "") or ""),
        reason=str(result.get_reason() if hasattr(result, "get_reason") else ""),
        extra=dict(getattr(result, "extra", {}) or {}),
        media=dict(getattr(result, "media", {}) or {}),
    )


def _phone_module_infos() -> list[Any]:
    """Every validator module in the installed phonsint package.

    Upstream's `load_modules()` walks a filesystem path. Android packages
    site-packages as `sitepackages.zip`, where `Path.glob` finds nothing and
    a phone scan would report 0 checks; package imports go through zipimport
    and work in both layouts. This mirrors the holehe-v2 loader.
    """
    if not _PHONSINT_AVAILABLE:
        return []
    import phonsint.modules as package

    try:
        return [
            info
            for info in pkgutil.walk_packages(
                package.__path__, prefix=f"{package.__name__}."
            )
            if not info.ispkg and not info.name.rsplit(".", 1)[-1].startswith("_")
        ]
    except Exception as exc:
        logger.warning("Phone validator discovery failed: %s", exc)
        return []


def _module_slug(module: Any) -> str:
    return str(getattr(module, "__name__", "")).rsplit(".", 1)[-1].lower()


def _scope_set(value: str | list[str] | tuple[str, ...] | None) -> set[str]:
    if not value:
        return set()
    items = value.split(",") if isinstance(value, str) else value
    return {
        str(item).strip().lower()
        for item in items
        if str(item).strip()
    }


def _load_phone_modules() -> list[tuple[str, Any]]:
    if not _PHONSINT_AVAILABLE:
        return []
    _install_transport_shim()
    loaded: list[tuple[str, Any]] = []
    for info in _phone_module_infos():
        try:
            module = importlib.import_module(info.name)
        except Exception as exc:
            # Per-module failures stay visible (upstream tolerates them); the
            # other validators must still run.
            logger.warning("Failed to load phone validator %s: %s", info.name, exc)
            continue
        loaded.append((find_category(module), module))
    loaded.sort(
        key=lambda item: (item[0].lower(), get_site_name(item[1]).lower())
    )
    return loaded


class PhoneService:
    """Run every phonsint validator on a dedicated worker loop."""

    def __init__(self) -> None:
        self._thread_cancel = threading.Event()
        self._progress: PhoneSearchProgress | None = None
        self._tasks: list[asyncio.Task] = []
        self._worker_loop: asyncio.AbstractEventLoop | None = None
        self._run_id = 0

    @property
    def is_available(self) -> bool:
        return _PHONSINT_AVAILABLE and _PHONE_NUMBERS_AVAILABLE and _CURL_CFFI_AVAILABLE

    def module_count(self) -> int:
        """Number of validators, read without importing or scanning."""
        return len(_phone_module_infos())

    def categories(self) -> list[str]:
        """Installed phonsint categories, read without importing validators."""
        return sorted(
            {
                info.name.rsplit(".", 2)[-2].upper()
                for info in _phone_module_infos()
                if len(info.name.rsplit(".", 2)) >= 3
            }
        )

    def module_names(self) -> list[str]:
        """Installed validator slugs, read without importing validators."""
        return sorted(
            info.name.rsplit(".", 1)[-1].lower() for info in _phone_module_infos()
        )

    def _load_phone_modules(self) -> list[tuple[str, Any]]:
        return _load_phone_modules()

    def cancel(self) -> None:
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

            try:
                loop.call_soon_threadsafe(_cancel_all)
            except RuntimeError:
                pass
        if self._progress and (
            self._progress.is_running or self._worker_loop is not None
        ):
            self._progress.is_cancelled = True
            self._progress.is_running = False

    async def search(
        self,
        raw: str,
        *,
        region: str | None = None,
        progress: PhoneSearchProgress | None = None,
        on_progress: Callable[[PhoneSearchProgress], None] | None = None,
        timeout: float = 15.0,
        concurrency: int = 5,
        allow_loud: bool = False,
        proxy: str = "",
        categories: str | list[str] | tuple[str, ...] | None = None,
        modules: str | list[str] | tuple[str, ...] | None = None,
    ) -> PhoneSearchProgress:
        if not self.is_available:
            raise RuntimeError("Phone OSINT is not available in this build.")
        if progress is None:
            progress = PhoneSearchProgress(normalize_phone(raw, region), region)
        self._progress = progress
        self._run_id += 1
        run_id = self._run_id
        thread_cancel = threading.Event()
        self._thread_cancel = thread_cancel
        return await asyncio.to_thread(
            self._scan_worker,
            progress,
            raw,
            region,
            run_id,
            thread_cancel,
            on_progress,
            timeout,
            concurrency,
            allow_loud,
            proxy,
            categories,
            modules,
        )

    def _scan_worker(
        self,
        progress: PhoneSearchProgress,
        raw: str,
        region: str | None,
        run_id: int,
        cancel_event: threading.Event,
        on_progress: Callable[[PhoneSearchProgress], None] | None,
        timeout: float,
        concurrency: int,
        allow_loud: bool,
        proxy: str,
        categories: str | list[str] | tuple[str, ...] | None,
        modules_filter: str | list[str] | tuple[str, ...] | None,
    ) -> PhoneSearchProgress:
        worker_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(worker_loop)
        if run_id == self._run_id:
            self._worker_loop = worker_loop

        async def _run() -> PhoneSearchProgress:
            metadata = build_metadata(raw, region)
            progress.phone = metadata.e164
            progress.metadata = metadata
            _notify(on_progress, progress)
            modules = self._load_phone_modules()
            wanted_categories = _scope_set(categories)
            wanted_modules = _scope_set(modules_filter)
            if wanted_categories:
                modules = [
                    (category, module)
                    for category, module in modules
                    if category.lower() in wanted_categories
                ]
            if wanted_modules:
                modules = [
                    (category, module)
                    for category, module in modules
                    if _module_slug(module) in wanted_modules
                    or get_site_name(module).lower() in wanted_modules
                ]
            progress.total = len(modules)
            _notify(on_progress, progress)
            if not modules:
                progress.is_running = False
                raise RuntimeError(
                    "No phonsint phone validators match the selected scope "
                    "in this build."
                )

            if set_global_proxy is not None:
                set_global_proxy(proxy or None)
            if set_global_timeout is not None:
                set_global_timeout(timeout)
            info = _phone_info(metadata)
            semaphore = asyncio.Semaphore(max(1, concurrency))

            async def _run_module(category: str, module: Any) -> None:
                if cancel_event.is_set():
                    return
                site_name = get_site_name(module)
                if not allow_loud and is_loud(site_name):
                    _append(
                        progress,
                        PhoneResult(
                            platform=site_name,
                            category=category,
                            status="Skipped",
                            phone=metadata.e164,
                            reason="Skipped because it may alert the target",
                        ),
                        on_progress,
                    )
                    return
                func = get_scan_func(module)
                if func is None:
                    _append(
                        progress,
                        PhoneResult(
                            platform=site_name,
                            category=category,
                            status="Error",
                            phone=metadata.e164,
                            reason="No validator function found",
                        ),
                        on_progress,
                    )
                    return
                # Upstream modules accept either PhoneInfo or the E.164
                # string; mirror that contract so future validators keep
                # working without app changes.
                parameters = list(inspect.signature(func).parameters)
                argument = (
                    info
                    if len(parameters) == 1
                    and parameters[0] in ("phone_info", "info")
                    else metadata.e164
                )
                async with semaphore:
                    if cancel_event.is_set():
                        return
                    session = None
                    token = None
                    try:
                        session = AsyncSession(
                            impersonate="chrome",
                            proxy=proxy or None,
                            timeout=max(1.0, float(timeout)),
                        )
                        token = _http_session.set(session)
                        _http_timeout.set(max(1.0, float(timeout)))
                        if inspect.iscoroutinefunction(func):
                            pending = func(argument)
                        else:
                            pending = asyncio.to_thread(func, argument)
                        raw_result = await asyncio.wait_for(
                            pending, timeout=max(1.0, float(timeout)) + 5.0
                        )
                        mapped = _map_result(raw_result, metadata.e164, site_name)
                        mapped.category = category or mapped.category
                        _append(progress, mapped, on_progress)
                    except asyncio.CancelledError:
                        raise
                    except TimeoutError:
                        _append(
                            progress,
                            PhoneResult(
                                platform=site_name,
                                category=category,
                                status="Error",
                                phone=metadata.e164,
                                reason=f"Timed out after {timeout:g}s",
                            ),
                            on_progress,
                        )
                    except Exception as exc:
                        _append(
                            progress,
                            PhoneResult(
                                platform=site_name,
                                category=category,
                                status="Error",
                                phone=metadata.e164,
                                reason=str(exc) or type(exc).__name__,
                            ),
                            on_progress,
                        )
                    finally:
                        if token is not None:
                            _http_session.reset(token)
                        if session is not None:
                            with contextlib.suppress(Exception):
                                await session.close()

            tasks = [
                asyncio.create_task(_run_module(category, module))
                for category, module in modules
            ]
            if run_id == self._run_id:
                self._tasks = tasks
            try:
                await asyncio.gather(*tasks, return_exceptions=True)
            finally:
                if run_id == self._run_id:
                    self._tasks.clear()
            progress.is_running = False
            if cancel_event.is_set():
                progress.is_cancelled = True
            _notify(on_progress, progress)
            return progress

        try:
            return worker_loop.run_until_complete(_run())
        except asyncio.CancelledError:
            progress.is_cancelled = True
            progress.is_running = False
            return progress
        except Exception:
            logger.exception("Phone scan worker failed")
            progress.is_running = False
            raise
        finally:
            progress.is_running = False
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


def _append(
    progress: PhoneSearchProgress,
    result: PhoneResult,
    on_progress: Callable[[PhoneSearchProgress], None] | None,
) -> None:
    progress.results.append(result)
    progress.checked += 1
    _notify(on_progress, progress)


def _notify(
    callback: Callable[[PhoneSearchProgress], None] | None,
    progress: PhoneSearchProgress,
) -> None:
    if callback is None:
        return
    try:
        callback(progress)
    except Exception:
        logger.debug("Phone progress callback failed", exc_info=True)


__all__ = [
    "PhoneMetadata",
    "PhoneResult",
    "PhoneSearchProgress",
    "PhoneService",
    "build_metadata",
    "normalize_phone",
]
