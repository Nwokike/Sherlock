"""Small beta badge used beside beta feature labels."""

from __future__ import annotations

import flet as ft

from core.theme import AppColors


def beta_badge() -> ft.Container:
    return ft.Container(
        content=ft.Text(
            "BETA",
            size=8,
            weight=ft.FontWeight.W_800,
            color=AppColors.WARNING,
            font_family="Outfit",
        ),
        padding=ft.Padding(5, 1, 5, 1),
        border_radius=5,
        bgcolor=ft.Colors.with_opacity(0.14, AppColors.WARNING),
        border=ft.Border.all(
            0.8, ft.Colors.with_opacity(0.45, AppColors.WARNING)
        ),
        tooltip="Beta feature",
        alignment=ft.Alignment.CENTER,
    )


__all__ = ["beta_badge"]
