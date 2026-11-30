"""The brand SVG as bytes for `ft.Image`.

Flet 1.1's desktop client loads a local SVG path through the *network* loader
(`file://` has no host) and fails with "No host specified in URI". Passing the
SVG bytes keeps the artwork crisp and tintable (`color` + `SRC_IN`) exactly as
in Proot/Asase/KTV, without the path loader.
"""

from __future__ import annotations

import functools
import logging
from pathlib import Path

import flet as ft

from core.theme import AppColors, is_dark_mode

logger = logging.getLogger("BrandIcon")

__all__ = ["app_icon_image", "app_icon_svg"]


@functools.lru_cache(maxsize=1)
def app_icon_svg() -> bytes:
    src_root = Path(__file__).resolve().parents[1]
    candidates = (
        src_root / "assets" / "icon.svg",
        Path.cwd() / "src" / "assets" / "icon.svg",
        Path.cwd() / "assets" / "icon.svg",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate.read_bytes()
    logger.warning(
        "Brand SVG not found; tried %s — the header falls back to an icon",
        ", ".join(str(path) for path in candidates),
    )
    return b""


def app_icon_image(
    page: ft.Page | None = None,
    *,
    size: int = 32,
    width: int | None = None,
    height: int | None = None,
) -> ft.Image:
    """Theme-inverted brand mark: white on dark, artwork colors on light."""
    dark = is_dark_mode(page)
    return ft.Image(
        src=app_icon_svg(),
        width=width or size,
        height=height or size,
        fit=ft.BoxFit.CONTAIN,
        color=ft.Colors.WHITE if dark else None,
        color_blend_mode=ft.BlendMode.SRC_IN if dark else None,
        error_content=ft.Icon(
            ft.Icons.TRAVEL_EXPLORE_ROUNDED,
            size=max(16, size // 2),
            color=AppColors.PRIMARY,
        ),
    )
