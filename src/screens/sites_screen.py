"""SitesScreen — select/deselect which networks get scanned.

The category chips are generated from the live database's tag census (every
tag, with its site count), and the "Top-ranked" preset uses the loaded
Alexa ordering. Selection taps patch only the touched row and the counter —
they never rebuild the ~10k-row list.
"""

from __future__ import annotations

import asyncio
import logging

import flet as ft
from flet import Control

from components.empty_state import EmptyState
from components.native_ad import build_native_ad, insert_list_ads
from core import tokens
from core.constants import AD_LIST_EVERY
from core.geo_utils import get_country_by_tag
from core.theme import AppColors
from hooks.use_debounce import use_debounce
from state.app_state import AppStateCtx
from state.controller_ctx import ControllerMethodsCtx

logger = logging.getLogger("SitesScreen")


def _tag_label(tag: str, count: int) -> str:
    country = get_country_by_tag(tag)
    if country is not None:
        return f"{country.flag} {country.name} ({count})"
    return f"{tag.replace('_', ' ').title()} ({count})"


def _check_icon(checked: bool) -> ft.Icon:
    return ft.Icon(
        ft.Icons.CHECK_BOX_ROUNDED if checked else ft.Icons.CHECK_BOX_OUTLINE_BLANK_ROUNDED,
        size=tokens.ICON_SM,
        color=AppColors.PRIMARY if checked else ft.Colors.ON_SURFACE_VARIANT,
    )


@ft.component
def SitesScreen() -> Control:
    state = ft.use_context(AppStateCtx)
    controller = ft.use_context(ControllerMethodsCtx)

    # Bumped after every site-database load — re-runs the init effect.
    _ = state.sites_version

    search_query, set_search_query = ft.use_state("")
    debounced_query = use_debounce(search_query, 200)
    selected_tag, set_selected_tag = ft.use_state("all")
    # Selection lives in a ref: tapping a row patches that row only instead
    # of re-rendering the whole 10k-row component. `version` forces a full
    # rebuild for bulk actions (select all/none/tag scope).
    checked_ref = ft.use_ref({})
    version, set_version = ft.use_state(0)
    stats_ref = ft.use_ref(None)
    _ = version
    # Render in chunks: a 10k-row control tree built at once freezes the
    # first frame. Every network remains reachable as the list scrolls.
    visible_count, set_visible_count = ft.use_state(150)

    def _init_states():
        """(Re)build selection from the observed site-name cache.

        Manual toggles are preserved across re-inits; only freshly added
        names get their initial value (checked unless the user has a custom
        selection that excludes them).
        """
        available = sorted(state.sites_cache or [], key=str.lower)
        if not available:
            return
        selected_lower = {s.lower() for s in (state.selected_sites or []) if s}
        current = dict(checked_ref.current or {})
        new_states = {}
        for name in available:
            if name in current:
                new_states[name] = current[name]
            elif selected_lower:
                new_states[name] = name.lower() in selected_lower
            else:
                new_states[name] = True
        if new_states != current:
            checked_ref.current = new_states
            set_version(version + 1)

    ft.use_effect(_init_states, [state.sites_version])
    # A new filter starts from the first chunk again.
    ft.use_effect(
        lambda: set_visible_count(150),
        [debounced_query, selected_tag, state.sites_version],
    )

    def _get_stats() -> str:
        states = checked_ref.current or {}
        checked = sum(1 for value in states.values() if value)
        return f"{checked} of {len(states)} selected"

    def _persist(states: dict):
        """Persist the selection via the controller (single storage owner)."""
        checked_list = sorted(
            [name for name, checked in states.items() if checked],
            key=str.lower,
        )
        all_selected = bool(states) and len(checked_list) == len(states)
        asyncio.create_task(
            controller.save_selected_sites([] if all_selected else checked_list)
        )

    def _refresh_stats():
        if stats_ref.current is not None:
            try:
                stats_ref.current.value = _get_stats()
                stats_ref.current.update()
            except Exception:
                set_version(version + 1)

    def _toggle_row(name: str, icon: ft.Icon):
        states = checked_ref.current or {}
        new_value = not states.get(name, False)
        states[name] = new_value
        icon.icon = (
            ft.Icons.CHECK_BOX_ROUNDED
            if new_value
            else ft.Icons.CHECK_BOX_OUTLINE_BLANK_ROUNDED
        )
        icon.color = AppColors.PRIMARY if new_value else ft.Colors.ON_SURFACE_VARIANT
        try:
            icon.update()
        except Exception:
            set_version(version + 1)
        _refresh_stats()
        _persist(states)

    def _apply_all(new_states: dict):
        checked_ref.current = new_states
        _persist(new_states)
        set_version(version + 1)

    def _select_all():
        _apply_all(dict.fromkeys(checked_ref.current or {}, True))

    def _select_none():
        _apply_all(dict.fromkeys(checked_ref.current or {}, False))

    def _select_popular():
        states = checked_ref.current or {}
        popular = {name.lower() for name in (state.sites_popular or [])}
        if not popular:
            _notify_scope("Popular ranking is still loading")
            return
        _apply_all({name: name.lower() in popular for name in states})

    def _scope_to_filter():
        """Set the scan scope to exactly the current category filter."""
        states = checked_ref.current or {}
        if selected_tag == "all":
            new_states = dict.fromkeys(states, True)
            msg = "Scope: all networks"
        else:
            tag_index = getattr(state, "sites_tag_index", None) or {}
            bucket = set(tag_index.get(selected_tag.lower(), []))
            if not bucket:
                bucket = {
                    name
                    for name, site_tags in (
                        getattr(state, "sites_tags_map", {}) or {}
                    ).items()
                    if selected_tag.lower() in [t.lower() for t in site_tags]
                }
            if not bucket:
                _notify_scope(f'No "{selected_tag}" sites in this database')
                return
            new_states = {name: name in bucket for name in states}
            msg = f"Scope: {selected_tag} — {sum(new_states.values())} networks"
        _apply_all(new_states)
        _notify_scope(msg)

    def _notify_scope(message: str):
        try:
            from flet import context

            from core.notify import show_snack

            show_snack(context.page, message)
        except Exception:
            pass

    # ── Tag chips from the live census (every tag, not a fixed list) ────
    tag_options: list[tuple[str, str]] = [("all", "All Networks")]
    for tag, count in state.sites_all_tags or []:
        tag_options.append((tag, _tag_label(tag, count)))

    checked_states = checked_ref.current or {}
    if not checked_states and state.sites_cache:
        # Show the cached database on the first frame instead of a loading
        # placeholder; the effect above still tracks later reloads.
        available = sorted(state.sites_cache or [], key=str.lower)
        selected_lower = {
            s.lower() for s in (state.selected_sites or []) if s
        }
        checked_ref.current = {
            name: (
                name.lower() in selected_lower if selected_lower else True
            )
            for name in available
        }
        checked_states = checked_ref.current
    query = debounced_query.strip().lower()
    tag_index = getattr(state, "sites_tag_index", None) or {}
    tags_map = getattr(state, "sites_tags_map", {}) or {}
    tag_bucket: set[str] | None = None
    if selected_tag != "all" and selected_tag.lower() in tag_index:
        tag_bucket = set(tag_index[selected_tag.lower()])

    items = []
    filtered_names: list[tuple[str, bool]] = []
    # checked_states preserves the sorted order built above; avoid re-sorting
    # 31k names on every partial-row render/scroll.
    for name, is_checked in checked_states.items():
        if query and query not in name.lower():
            continue
        if selected_tag != "all":
            if tag_bucket is not None:
                if name not in tag_bucket:
                    continue
            elif selected_tag.lower() not in [
                t.lower() for t in tags_map.get(name, [])
            ]:
                continue
        filtered_names.append((name, is_checked))

    visible_names = filtered_names[:visible_count]
    for name, is_checked in visible_names:
        icon = _check_icon(is_checked)
        items.append(
            ft.Container(
                content=ft.Row(
                    controls=[
                        icon,
                        ft.Text(
                            name,
                            size=tokens.FONT_MD,
                            weight=ft.FontWeight.W_500,
                        ),
                    ],
                    spacing=tokens.SPACE_MD,
                ),
                key=f"site:{name}",
                padding=ft.Padding(
                    left=tokens.SPACE_MD,
                    right=tokens.SPACE_XL,
                    top=tokens.SPACE_SM,
                    bottom=tokens.SPACE_SM,
                ),
                border=ft.Border.only(
                    bottom=ft.BorderSide(
                        width=0.5,
                        color=ft.Colors.with_opacity(
                            tokens.OPACITY_SUBTLE, ft.Colors.OUTLINE
                        ),
                    )
                ),
                on_click=lambda e, n=name, ic=icon: _toggle_row(n, ic),
            )
        )

    category_chips = ft.Container(
        content=ft.Row(
            controls=[
                ft.Chip(
                    label=ft.Text(label, size=11, font_family="Outfit"),
                    selected=selected_tag == tag_key,
                    show_checkmark=False,
                    on_select=lambda e, k=tag_key: set_selected_tag(k),
                )
                for tag_key, label in tag_options
            ],
            scroll=ft.ScrollMode.HIDDEN,
            spacing=tokens.SPACE_XS,
        ),
        padding=ft.Padding(
            left=tokens.SPACE_XL,
            right=tokens.SPACE_XL,
            top=tokens.SPACE_XS,
            bottom=tokens.SPACE_XS,
        ),
    )

    search_bar = ft.Container(
        content=ft.TextField(
            value=search_query,
            hint_text="Search networks...",
            prefix_icon=ft.Icons.SEARCH_ROUNDED,
            text_size=tokens.FONT_SM,
            content_padding=tokens.SPACE_SM,
            height=44,
            on_change=lambda e: set_search_query(e.control.value),
        ),
        padding=ft.Padding(
            left=tokens.SPACE_XL,
            right=tokens.SPACE_XL,
            top=tokens.SPACE_SM,
            bottom=tokens.SPACE_SM,
        ),
    )

    bulk_actions = ft.Container(
        content=ft.Row(
            controls=[
                ft.TextButton(
                    "Select All",
                    on_click=lambda e: _select_all(),
                    style=ft.ButtonStyle(color=ft.Colors.PRIMARY),
                ),
                ft.TextButton(
                    "Deselect All",
                    on_click=lambda e: _select_none(),
                    style=ft.ButtonStyle(color=ft.Colors.ON_SURFACE_VARIANT),
                ),
                ft.TextButton(
                    "Top-ranked",
                    on_click=lambda e: _select_popular(),
                    style=ft.ButtonStyle(color=ft.Colors.PRIMARY),
                    tooltip="Select the highest-ranked networks in the live database",
                ),
                ft.TextButton(
                    "Scope to Filter"
                    if selected_tag != "all"
                    else "Scope: All Networks",
                    on_click=lambda e: _scope_to_filter(),
                    style=ft.ButtonStyle(color=ft.Colors.PRIMARY),
                    tooltip="Scan only the networks shown by the current category filter",
                ),
            ],
            alignment=ft.MainAxisAlignment.START,
            spacing=tokens.SPACE_XS,
            wrap=True,
        ),
        padding=ft.Padding(
            left=tokens.SPACE_MD,
            right=tokens.SPACE_MD,
            top=0,
            bottom=tokens.SPACE_XS,
        ),
    )

    stats_header = ft.Container(
        content=ft.Row(
            controls=[
                ft.Text(
                    _get_stats(),
                    ref=stats_ref,
                    size=tokens.FONT_XS,
                    color=ft.Colors.with_opacity(
                        tokens.OPACITY_DIM, ft.Colors.ON_SURFACE
                    ),
                    weight=ft.FontWeight.W_500,
                ),
            ],
            alignment=ft.MainAxisAlignment.CENTER,
        ),
        padding=ft.Padding(0, tokens.SPACE_XS, 0, tokens.SPACE_SM),
    )

    async def _on_refresh(_e=None):
        if controller.refresh_sites:
            await controller.refresh_sites()

    def _on_scroll(e):
        if visible_count >= len(filtered_names):
            return
        if e.pixels >= max(0.0, e.max_scroll_extent - 500):
            set_visible_count(
                min(len(filtered_names), visible_count + 200)
            )

    footer = ft.Container(
        key="sites-footer",
        content=ft.Text(
            (
                f"All {len(filtered_names):,} networks shown"
                if len(visible_names) >= len(filtered_names)
                else f"Showing {len(visible_names):,} of {len(filtered_names):,} networks"
            ),
            size=tokens.FONT_XS,
            color=ft.Colors.with_opacity(tokens.OPACITY_DIM, ft.Colors.ON_SURFACE),
            text_align=ft.TextAlign.CENTER,
        ),
        padding=ft.Padding(0, tokens.SPACE_MD, 0, tokens.SPACE_XXL),
        alignment=ft.Alignment.CENTER,
    )

    def _retry_load(_e=None):
        asyncio.create_task(controller.refresh_sites())

    if not checked_states:
        if state.sites_loading or (not state.sites_error and not state.sites_version):
            body = ft.Container(
                content=EmptyState(
                    title="Loading networks...",
                    message="Fetching the social network database.",
                    icon=ft.Icons.HUB_ROUNDED,
                ),
                expand=True,
            )
        elif state.sites_error:
            body = ft.Container(
                content=EmptyState(
                    title="Couldn't load networks",
                    message=state.sites_error,
                    icon=ft.Icons.CLOUD_OFF_ROUNDED,
                    action_label="Retry",
                    on_action=_retry_load,
                ),
                expand=True,
            )
        else:
            body = ft.Container(
                content=EmptyState(
                    title="No networks found",
                    message="The active site database is empty.",
                    icon=ft.Icons.SEARCH_OFF_ROUNDED,
                    action_label="Retry",
                    on_action=_retry_load,
                ),
                expand=True,
            )
    elif not filtered_names:
        filter_msg = (
            f'No networks match "{debounced_query}"'
            if debounced_query
            else f"No networks in category '{selected_tag}'"
        )
        body = ft.Container(
            content=EmptyState(
                title="No networks found",
                message=filter_msg,
                icon=ft.Icons.SEARCH_OFF_ROUNDED,
            ),
            expand=True,
        )
    else:
        body = ft.RefreshIndicator(
            content=ft.ListView(
                controls=[
                    *insert_list_ads(
                        items,
                        slot_prefix="sites",
                        every=AD_LIST_EVERY,
                    ),
                    footer,
                ],
                spacing=0,
                expand=True,
                build_controls_on_demand=True,
                on_scroll=_on_scroll,
                scroll_interval=150,
            ),
            on_refresh=_on_refresh,
            color=AppColors.PRIMARY,
            expand=True,
        )

    controls = [
        search_bar,
        category_chips,
        bulk_actions,
        stats_header,
        body,
    ]
    if not items:
        # Empty / loading / error / no-match screens keep one pinned Small ad.
        controls.append(build_native_ad(size="small"))
    return ft.Column(
        controls=controls,
        expand=True,
        spacing=0,
    )
