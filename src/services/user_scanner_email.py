"""UserScanner email module catalog and transport adapter.

Only validator modules are used. UserScanner's orchestrators, MCP server, and
email-orchestrator monkeypatch are intentionally not imported.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import importlib
import inspect
import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from typing import Any

try:
    import user_scanner
    from user_scanner.core.helpers import is_loud

    _AVAILABLE = True
except ImportError:  # pragma: no cover - reported through is_available
    user_scanner = None
    is_loud = None
    _AVAILABLE = False

try:
    from curl_cffi.requests import AsyncSession

    _CURL_AVAILABLE = True
except ImportError:  # pragma: no cover
    AsyncSession = None
    _CURL_AVAILABLE = False

logger = logging.getLogger("user_scanner_email")

_session_var: contextvars.ContextVar[Any] = contextvars.ContextVar(
    "user_scanner_email_session", default=None
)
_timeout_var: contextvars.ContextVar[float] = contextvars.ContextVar(
    "user_scanner_email_timeout", default=15.0
)


async def _app_impersonate_request_async(
    url: str,
    method: str = "GET",
    warmup_url: str | None = None,
    impersonate: str = "chrome",
    **kwargs,
):
    session = _session_var.get()
    if session is None:
        raise RuntimeError("UserScanner HTTP session is not available")
    if warmup_url:
        with contextlib.suppress(Exception):
            await session.get(warmup_url, timeout=_timeout_var.get())
    kwargs.setdefault("timeout", _timeout_var.get())
    kwargs.setdefault("allow_redirects", False)
    return await session.request(method, url, **kwargs)


def _install_transport_adapter() -> None:
    if not _AVAILABLE:
        return
    import user_scanner.core.impersonate as impersonate

    impersonate.impersonate_request_async = _app_impersonate_request_async


@dataclass(frozen=True)
class EmailModule:
    slug: str
    label: str
    category: str
    module: Any
    func: Callable
    loud: bool
    uses_curl: bool


def _label(slug: str) -> str:
    return slug.capitalize().replace("_", ".")


@lru_cache(maxsize=8)
def _module_infos(include_nsfw: bool, allow_loud: bool) -> tuple:
    if not _AVAILABLE:
        return ()
    root = files("user_scanner").joinpath("email_scan")
    infos = []
    for category_dir in root.iterdir():
        if (
            not category_dir.is_dir()
            or category_dir.name.startswith(".")
            or category_dir.name.startswith("__")
        ):
            continue
        category = category_dir.name
        if category == "adult" and not include_nsfw:
            continue
        seen: set[str] = set()
        for item in category_dir.iterdir():
            name = item.name
            if name.startswith("__") or not name.endswith((".py", ".pyc")):
                continue
            if name.endswith(".py"):
                slug = name[:-3]
            else:
                # Bytecode-only distributions may name the file
                # `foo.cpython-314.pyc`; the module is still `foo`.
                slug = name[:-4].split(".", 1)[0]
            if not slug or slug in seen:
                continue
            seen.add(slug)
            label = _label(slug)
            loud = bool(is_loud(label, is_email=True))
            if loud and not allow_loud:
                continue
            infos.append(
                (
                    f"user_scanner.email_scan.{category}.{slug}",
                    slug,
                    label,
                    category,
                    loud,
                )
            )
    return tuple(sorted(infos, key=lambda item: (item[3], item[2].lower())))


def module_count(include_nsfw: bool = True, allow_loud: bool = False) -> int:
    return len(_module_infos(include_nsfw, allow_loud))


def loud_count(include_nsfw: bool = True) -> int:
    if not _AVAILABLE:
        return 0
    return sum(1 for info in _module_infos(include_nsfw, True) if info[4])


def category_names(include_nsfw: bool = True, allow_loud: bool = False) -> list[str]:
    return sorted({item[3].replace("_", " ").title() for item in _module_infos(include_nsfw, allow_loud)})


def module_names(include_nsfw: bool = True, allow_loud: bool = False) -> list[str]:
    return sorted(item[1] for item in _module_infos(include_nsfw, allow_loud))


def load_modules(
    include_nsfw: bool = True,
    allow_loud: bool = False,
    only_modules: set[str] | None = None,
) -> list[EmailModule]:
    if not _AVAILABLE:
        return []
    _install_transport_adapter()
    wanted = {
        str(name).strip().lower()
        for name in (only_modules or set())
        if str(name).strip()
    }
    loaded: list[EmailModule] = []
    for full_name, slug, label, category, loud in _module_infos(
        include_nsfw, allow_loud
    ):
        if wanted and slug.lower() not in wanted and label.lower() not in wanted:
            continue
        try:
            module = importlib.import_module(full_name)
        except Exception as exc:
            logger.warning("Failed to load UserScanner email module %s: %s", full_name, exc)
            continue
        func = getattr(module, f"validate_{slug}", None)
        if not (
            inspect.isfunction(func) or inspect.iscoroutinefunction(func)
        ):
            func = None
        if func is None:
            for attr_name in dir(module):
                if attr_name.startswith("validate_"):
                    candidate = getattr(module, attr_name)
                    if inspect.isfunction(candidate) or inspect.iscoroutinefunction(
                        candidate
                    ):
                        func = candidate
                        break
        if func is None:
            logger.warning("UserScanner email module %s has no validate_ function", full_name)
            continue
        loaded.append(
            EmailModule(
                slug=slug,
                label=label,
                category=category.replace("_", " ").title(),
                module=module,
                func=func,
                loud=loud,
                uses_curl="impersonate_request_async" in vars(module),
            )
        )
    return loaded


async def call_module(
    item: EmailModule,
    email: str,
    *,
    proxy: str,
    timeout: float,
    fingerprint: str,
) -> Any:
    session = None
    token = None
    try:
        if item.uses_curl:
            if not _CURL_AVAILABLE:
                raise RuntimeError("curl_cffi is not available")
            session = AsyncSession(
                impersonate=fingerprint,
                proxy=proxy or None,
                timeout=max(1.0, float(timeout)),
            )
            token = _session_var.set(session)
            _timeout_var.set(max(1.0, float(timeout)))
        if inspect.iscoroutinefunction(item.func):
            return await item.func(email)
        return await asyncio.to_thread(item.func, email)
    finally:
        if token is not None:
            _session_var.reset(token)
        if session is not None:
            with contextlib.suppress(Exception):
                await session.close()


__all__ = [
    "EmailModule",
    "call_module",
    "category_names",
    "load_modules",
    "loud_count",
    "module_count",
    "module_names",
]
