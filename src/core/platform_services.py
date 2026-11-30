"""One shared instance per Flet service for the whole session.

Flet 1.1 auto-registers a `Service` when it is constructed inside a live page.
Constructing a new Clipboard/UrlLauncher/Share/Haptic/FilePicker per tap
registers a new service with the client every time; keeping one instance per
type avoids that churn and gives callers a stable object to reach.
"""

from __future__ import annotations

import flet as ft

__all__ = [
    "clipboard",
    "file_picker",
    "haptic",
    "reset",
    "share",
    "url_launcher",
]

_instances: dict[type, ft.Service] = {}


def _shared(service_type: type[ft.Service]) -> ft.Service:
    instance = _instances.get(service_type)
    if instance is None:
        instance = service_type()
        _instances[service_type] = instance
    return instance


def clipboard() -> ft.Clipboard:
    return _shared(ft.Clipboard)


def url_launcher() -> ft.UrlLauncher:
    return _shared(ft.UrlLauncher)


def share() -> ft.Share:
    return _shared(ft.Share)


def haptic() -> ft.HapticFeedback:
    return _shared(ft.HapticFeedback)


def file_picker() -> ft.FilePicker:
    return _shared(ft.FilePicker)


def reset() -> None:
    """Drop cached services (tests only — page-bound objects must not leak)."""
    _instances.clear()
