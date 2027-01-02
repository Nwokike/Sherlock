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
from core.constants import AD_LIST_EVERY, AD_NATIVE_UNIT_ID

try:
    import flet_ads as fta
except ImportError:  # pragma: no cover - flet-ads is an Android/iOS dependency
    fta = None

logger = logging.getLogger(__name__)

_MISSING_UNIT_LOGGED = False
# Inline list ads must reuse controls across renders; otherwise every scroll /
# progress tick would construct and request a fresh NativeAd platform view.
_POOL: dict[tuple[str, str], Control] = {}


def _empty(key: str | None = None) -> Control:
    return ft.Container(width=0, height=0, key=key)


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


def build_native_ad(
    page: ft.Page | None = None,
    *,
    size: str = "medium",
    key: str | None = None,
) -> Control:
    """Build a theme-matched NativeAd, or a zero-size control when inactive.

    ``page`` is optional; during component rendering it is resolved via
    ``flet.context.page``. ``size`` is ``"medium"`` or ``"small"``.
    """
    global _MISSING_UNIT_LOGGED

    page = _resolve_page(page)
    if not page or not hasattr(page, "platform"):
        return _empty(key)
    if getattr(page, "web", False):
        return _empty(key)
    try:
        if not page.platform.is_mobile():
            return _empty(key)
    except Exception:
        return _empty(key)

    if fta is None or not AD_NATIVE_UNIT_ID:
        if not _MISSING_UNIT_LOGGED:
            logger.info(
                "NativeAd hidden: native unit ID is not configured or flet_ads is unavailable"
            )
            _MISSING_UNIT_LOGGED = True
        return _empty(key)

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
        return _empty(key)

    # Layout-only wrapper for spacing/centering on tablets — no bgcolor,
    # border, radius or blur, so the ad itself remains part of the app.
    return ft.Container(
        content=ad,
        key=key,
        alignment=ft.Alignment.CENTER,
        padding=ft.Padding(
            tokens.SPACE_XL,
            tokens.SPACE_SM,
            tokens.SPACE_XL,
            tokens.SPACE_SM,
        ),
    )


def _mobile_page(page: ft.Page | None) -> ft.Page | None:
    """Resolved page only when native ads can render on it."""
    resolved = _resolve_page(page)
    if not resolved or not hasattr(resolved, "platform"):
        return None
    if getattr(resolved, "web", False):
        return None
    try:
        if not resolved.platform.is_mobile():
            return None
    except Exception:
        return None
    return resolved


def pooled_native_ad(
    slot: str,
    page: ft.Page | None = None,
    *,
    size: str = "small",
) -> Control:
    """One NativeAd per inline slot, reused until its slot/size changes."""
    resolved = _resolve_page(page)
    if _mobile_page(resolved) is None:
        return build_native_ad(resolved, size=size)

    size_key = str(size).lower()
    if size_key not in ("medium", "small"):
        size_key = "medium"
    key = (slot, size_key)
    ad = _POOL.get(key)
    if ad is None:
        ad = build_native_ad(resolved, size=size_key, key=f"ad:{slot}")
        # Never cache the zero-size placeholder: a missing unit / fta / transient
        # construction failure must not stay pinned to this slot for the session.
        if not (
            isinstance(ad, ft.Container)
            and ad.width == 0
            and ad.height == 0
            and ad.content is None
        ):
            _POOL[key] = ad
    return ad


def clear_ad_pool() -> None:
    """Drop every pooled native ad (page/service teardown)."""
    _POOL.clear()


def insert_list_ads(
    rows: list[Control],
    *,
    slot_prefix: str,
    every: int = AD_LIST_EVERY,
    page: ft.Page | None = None,
    first: str = "small",
) -> list[Control]:
    """DDGS history cadence: one ad after every `every` rows when the list is
    longer than `every`, plus an ad after the last row (so short lists still
    get one ad). Sizes alternate starting from `first`.
    """
    every = max(int(every or AD_LIST_EVERY), 1)
    total = len(rows)
    if not total:
        return []
    start = "small" if str(first).lower() == "small" else "medium"
    other = "medium" if start == "small" else "small"
    out: list[Control] = []
    ad_index = 0
    for position, row in enumerate(rows, start=1):
        out.append(row)
        if position == total or (total > every and position % every == 0):
            size = start if ad_index % 2 == 0 else other
            out.append(
                pooled_native_ad(
                    f"{slot_prefix}-{ad_index}", page=page, size=size
                )
            )
            ad_index += 1
    return out
