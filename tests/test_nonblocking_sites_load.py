"""Tests for the non-blocking site database load and Sites loading UI."""

from __future__ import annotations

import asyncio
import threading
import time

import flet as ft
import pytest
from flet.components.component import Component, Renderer
from flet.components.observable import ObservableDict, ObservableList

import services.cache_service as cache_service
import services.sherlock_service as sherlock_service
from core.state import state
from screens.sites_screen import SitesScreen
from services.sherlock_service import SherlockService, _SitesSnapshot
from state.app_state import AppStateCtx
from state.controller_ctx import ControllerMethods, ControllerMethodsCtx


class _Site:
    def __init__(self, tags):
        self.tags = tags


def _snapshot() -> _SitesSnapshot:
    return _SitesSnapshot(
        db=object(),
        sites_dict={
            "Beta": _Site(["social"]),
            "Alpha": _Site(["coding", "social"]),
        },
        total=2,
        sites_cache=["Alpha", "Beta"],
        sites_tags_map={
            "Alpha": ["coding", "social"],
            "Beta": ["social"],
        },
        sites_popular=["Beta", "Alpha"],
        sites_all_tags=[("social", 2), ("coding", 1)],
        sites_tag_index={"coding": ["Alpha"], "social": ["Alpha", "Beta"]},
        adult_sites_total=1,
    )


@pytest.fixture
def site_config():
    fields = (
        "use_local_db",
        "custom_manifest",
        "scan_depth",
        "nsfw_enabled",
        "ignore_exclusions",
        "include_tags",
        "exclude_tags",
        "unhealthy_sites",
    )
    saved = {name: getattr(state, name) for name in fields}
    state.use_local_db = True
    state.custom_manifest = ""
    state.scan_depth = "all"
    state.nsfw_enabled = True
    state.ignore_exclusions = False
    state.include_tags = []
    state.exclude_tags = []
    state.unhealthy_sites = None
    yield
    for name, value in saved.items():
        setattr(state, name, value)


def _mount_sites(refresh_sites=None):
    methods = ControllerMethods()
    if refresh_sites is not None:
        methods.refresh_sites = refresh_sites
    renderer = Renderer()
    root = renderer.render(
        lambda: ControllerMethodsCtx(methods, lambda: AppStateCtx(state, SitesScreen))
    )

    def expand(node):
        if isinstance(node, Component):
            node.before_update()
            if getattr(node, "_b", None) is not None:
                yield from expand(node._b)
        elif isinstance(node, list):
            for item in node:
                yield from expand(item)
        else:
            yield node
            for child in getattr(node, "controls", None) or []:
                yield from expand(child)
            content = getattr(node, "content", None)
            if content is not None:
                yield from expand(content)
            for attr in (
                "actions",
                "leading",
                "trailing",
                "title",
                "subtitle",
                "label",
            ):
                val = getattr(node, attr, None)
                if val is not None:
                    yield from expand(val)

    return list(expand(root))


def _texts(nodes) -> list[str]:
    return [
        str(node.value)
        for node in nodes
        if isinstance(node, ft.Text) and node.value is not None
    ]


def test_load_sites_publishes_complete_plain_snapshot(monkeypatch, site_config):
    site_data = {
        "Beta": _Site(["social"]),
        "Alpha": _Site(["coding", "social"]),
    }
    ranking_calls = []
    saved_indices = []

    class FakeDB:
        def ranked_sites_dict(self, **kwargs):
            ranking_calls.append(kwargs)
            if kwargs.get("tags") == ["porn"]:
                return {"Alpha": site_data["Alpha"]}
            return dict(site_data)

    fake_db = FakeDB()
    monkeypatch.setattr(
        sherlock_service, "_resolve_local_db", lambda: "/fake/data.json"
    )
    monkeypatch.setattr(cache_service, "try_load_compiled_db", lambda _p: fake_db)
    monkeypatch.setattr(cache_service, "save_compiled_db", lambda *_a: None)
    monkeypatch.setattr(cache_service, "save_sites_indices", saved_indices.append)

    service = SherlockService()
    version_before = state.sites_version
    count = asyncio.run(service.load_sites(force=True))

    assert count == 2
    assert state.sites_total == 2
    assert state.sites_cache == ["Alpha", "Beta"]
    assert state.sites_tags_map == {
        "Beta": ["social"],
        "Alpha": ["coding", "social"],
    }
    assert state.sites_popular == ["Beta", "Alpha"]
    assert state.sites_all_tags == [("social", 2), ("coding", 1)]
    assert state.sites_tag_index == {
        "coding": ["Alpha"],
        "social": ["Alpha", "Beta"],
    }
    assert state.adult_sites_total == 1
    assert state.sites_loading is False
    assert state.sites_error == ""
    assert state.sites_version == version_before + 1

    assert service._db is fake_db
    assert set(service._sites_dict) == {"Alpha", "Beta"}
    assert len(saved_indices) == 1
    assert any(call.get("tags") == ["porn"] for call in ranking_calls)

    # Collections must stay plain so publishing 31k entries never wraps/copies.
    assert not isinstance(state.sites_cache, ObservableList)
    assert not isinstance(state.sites_popular, ObservableList)
    assert not isinstance(state.sites_all_tags, ObservableList)
    assert not isinstance(state.sites_tags_map, ObservableDict)
    assert not isinstance(state.sites_tag_index, ObservableDict)


def test_site_collections_are_plain_and_only_version_notifies():
    events = []
    dispose = state.subscribe(lambda _sender, field: events.append(field))
    try:
        state.sites_cache = ["B", "A"]
        state.sites_tags_map = {"A": ["x"]}
        state.sites_tag_index = {"x": ["A"]}
        state.sites_popular = ["B", "A"]
        state.sites_all_tags = [("x", 1)]
        assert events == []
        state.sites_version += 1
        assert events[-1] == "sites_version"
    finally:
        dispose()
    assert type(state.sites_cache) is list
    assert type(state.sites_tags_map) is dict


def test_load_sites_runs_in_worker_and_tracks_loading(monkeypatch, site_config):
    started = threading.Event()
    release = threading.Event()

    def fake_snapshot(**_kwargs):
        started.set()
        release.wait(2.0)
        return _snapshot()

    monkeypatch.setattr(sherlock_service, "_load_sites_snapshot", fake_snapshot)

    async def scenario():
        service = SherlockService()
        start = time.perf_counter()
        task = asyncio.create_task(service.load_sites(force=True))
        for _ in range(100):
            if started.is_set():
                break
            await asyncio.sleep(0.005)
        assert started.is_set(), "worker thread did not start"
        assert state.sites_loading is True
        assert state.sites_total == 0

        release.set()
        count = await task
        elapsed = time.perf_counter() - start

        assert count == 2
        assert elapsed < 1.0, "load blocked the event loop"
        assert state.sites_loading is False
        assert state.sites_total == 2
        assert state.sites_cache == ["Alpha", "Beta"]

    asyncio.run(scenario())


def test_load_failure_preserves_previous_snapshot_and_sets_error(
    monkeypatch, site_config
):
    monkeypatch.setattr(
        sherlock_service, "_load_sites_snapshot", lambda **_kwargs: _snapshot()
    )
    service = SherlockService()
    assert asyncio.run(service.load_sites(force=True)) == 2

    previous_db = service._db
    previous_dict = service._sites_dict
    previous_cache = state.sites_cache

    def boom(**_kwargs):
        raise RuntimeError("disk unavailable")

    monkeypatch.setattr(sherlock_service, "_load_sites_snapshot", boom)
    assert asyncio.run(service.load_sites(force=True)) == 0

    assert state.sites_loading is False
    assert "retry" in state.sites_error.lower()
    assert state.sites_cache is previous_cache
    assert state.sites_total == 2
    assert service._db is previous_db
    assert service._sites_dict is previous_dict


def test_sites_screen_shows_loading_state_while_database_loads():
    state.sites_cache = []
    state.sites_loading = True
    state.sites_error = ""
    nodes = _mount_sites()
    texts = _texts(nodes)
    assert any("Loading networks..." in text for text in texts)
    assert not any("Couldn't load" in text for text in texts)


def test_sites_screen_shows_empty_database_instead_of_loading_forever():
    state.sites_cache = []
    state.sites_loading = False
    state.sites_error = ""
    state.sites_version = 1
    nodes = _mount_sites()
    texts = _texts(nodes)
    assert any("No networks found" in text for text in texts)
    assert not any("Loading networks..." in text for text in texts)


def test_sites_screen_shows_retry_after_failed_load():
    state.sites_cache = []
    state.sites_loading = False
    state.sites_error = "Couldn't load the site database. Tap Retry to try again."
    calls = []

    async def refresh_sites():
        calls.append("refresh")

    nodes = _mount_sites(refresh_sites)
    texts = _texts(nodes)
    assert any("Couldn't load networks" in text for text in texts)

    retry_button = next(
        button
        for button in nodes
        if isinstance(button, ft.FilledButton)
        and isinstance(button.content, ft.Text)
        and button.content.value == "Retry"
    )

    async def click_retry():
        retry_button.on_click(None)
        await asyncio.sleep(0)

    asyncio.run(click_retry())
    assert calls == ["refresh"]
