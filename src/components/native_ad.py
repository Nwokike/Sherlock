"""NativeAd — canonical native ad builder (mobile only).

Uses Flet Ads 1.2's ``NativeAd`` templates so ads sit directly in the app's
layout with the app's theme colors instead of a glass/boxed banner wrapper.
``Medium`` is the largest native template Flet exposes; ``Small`` renders the
compact row. Callers choose the size per placement (scrollable slots alternate
Medium/Small; pinned bottom slots use Small).

The builder is intentionally safe on every platform: desktop/web and an
empty ``AD_NATIVE_UNIT_ID`` return a zero-size control.
"""

from __future__ import annotations

import logging
from functools import lru_cache

import flet as ft
from flet import Control

from core import tokens
from core.constants import AD_NATIVE_UNIT_ID

try:
    import flet_ads as fta
except ImportError:  # pragma: no cover - flet-ads is an Android/iOS dependency
    fta = None

logger = logging.getLogger(__name__)

_MISSING_UNIT_LOGGED = False


def _empty() -> Control:
    return ft.Container(width=0, height=0)


def _resolve_page(page: ft.Page | None) -> ft.Page | None:
    if page is not None:
        return page
    try:
        from flet import context

        return context.page
    except Exception:
        return None


@lru_cache(maxsize=2)
def _handlers(size_key: str):
    """Stable callbacks per size so a rebuilt control compares equal.

    Flet diffs rebuilt controls field-by-field; returning the same function
    objects each render means a parent re-render does not re-patch the live
    NativeAd's handlers.
    """

    def _on_load(e):
        logger.info(
            "NativeAd(%s) loaded — response=%s adapter=%s",
            size_key,
            getattr(e, "response_id", None),
            getattr(e, "adapter", None),
        )

    def _on_error(e):
        logger.warning(
            "NativeAd(%s) load error — message=%s code=%s domain=%s",
            size_key,
            getattr(e, "message", None) or getattr(e, "data", e),
            getattr(e, "code", None),
            getattr(e, "domain", None),
        )

    return _on_load, _on_error


def _native_style(size: str):
    template_type = (
        fta.NativeAdTemplateType.SMALL
        if str(size).lower() == "small"
        else fta.NativeAdTemplateType.MEDIUM
    )
    return fta.NativeAdTemplateStyle(
        template_type=template_type,
        bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST,
        primary_text_style=fta.NativeAdTemplateTextStyle(
            color=ft.Colors.ON_SURFACE,
            size=15,
            font_style=fta.NativeAdTemplateFontStyle.BOLD,
        ),
        secondary_text_style=fta.NativeAdTemplateTextStyle(
            color=ft.Colors.ON_SURFACE_VARIANT,
            size=12,
        ),
        tertiary_text_style=fta.NativeAdTemplateTextStyle(
            color=ft.Colors.ON_SURFACE_VARIANT,
            size=12,
        ),
        call_to_action_text_style=fta.NativeAdTemplateTextStyle(
            color=ft.Colors.ON_PRIMARY,
            bgcolor=ft.Colors.PRIMARY,
            size=12,
            font_style=fta.NativeAdTemplateFontStyle.BOLD,
        ),
    )


def build_native_ad(page: ft.Page | None = None, *, size: str = "medium") -> Control:
    """Build a theme-matched NativeAd, or a zero-size control when inactive.

    ``page`` is optional; during component rendering it is resolved via
    ``flet.context.page``. ``size`` is ``"medium"`` or ``"small"``.
    """
    global _MISSING_UNIT_LOGGED

    page = _resolve_page(page)
    if not page or not hasattr(page, "platform"):
        return _empty()
    if getattr(page, "web", False):
        return _empty()
    try:
        if not page.platform.is_mobile():
            return _empty()
    except Exception:
        return _empty()

    if fta is None or not AD_NATIVE_UNIT_ID:
        if not _MISSING_UNIT_LOGGED:
            logger.info(
                "NativeAd hidden: native unit ID is not configured or flet_ads is unavailable"
            )
            _MISSING_UNIT_LOGGED = True
        return _empty()

    size_key = str(size).lower()
    if size_key not in ("medium", "small"):
        size_key = "medium"

    on_load, on_error = _handlers(size_key)

    try:
        ad = fta.NativeAd(
            unit_id=AD_NATIVE_UNIT_ID,
            template_style=_native_style(size_key),
            on_load=on_load,
            on_error=on_error,
        )
    except Exception as exc:
        logger.warning("Failed to construct NativeAd(%s): %s", size_key, exc)
        return _empty()

    # Layout-only wrapper for spacing/centering on tablets — no bgcolor,
    # border, radius or blur, so the ad itself remains part of the app.
    return ft.Container(
        content=ad,
        alignment=ft.Alignment.CENTER,
        padding=ft.Padding(
            tokens.SPACE_XL,
            tokens.SPACE_SM,
            tokens.SPACE_XL,
            tokens.SPACE_SM,
        ),
    )
