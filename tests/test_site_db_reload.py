"""Filter-only site reloads reuse the loaded DB; DB-parse warnings & health logs stay quiet."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

import services.cache_service as cache_service
import services.sherlock_service as sherlock_service
from core.state import state
from services.sherlock_service import (
    SherlockService,
    _capture_maigret_site_overrides,
    _format_site_override_summary,
    _load_sites_snapshot,
)


class _Site:
    def __init__(self, name: str, tags: tuple[str, ...] = ("social",)):
        self.name = name
        self.tags = list(tags)
        self.disabled = False


class _FakeDB:
    def __init__(self, serial: int):
        self.serial = serial
        self.rank_calls: list[dict] = []
        self.sites = [_Site("Alpha", ("coding", "social")), _Site("Beta")]

    def ranked_sites_dict(self, **kwargs):
        self.rank_calls.append(dict(kwargs))
        if kwargs.get("tags") == ["porn"]:
            return {"Adult": _Site("Adult", ("porn",))}
        return {"Alpha": self.sites[0], "Beta": self.sites[1]}


@pytest.fixture(autouse=True)
def _site_state():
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


def _patch_loader(monkeypatch, tmp_path):
    db_path = tmp_path / "data.json"
    db_path.write_text("{}", encoding="utf-8")
    created: list[_FakeDB] = []

    def fake_try_load(path):
        db = _FakeDB(len(created) + 1)
        created.append(db)
        return db

    monkeypatch.setattr(sherlock_service, "_resolve_local_db", lambda: str(db_path))
    monkeypatch.setattr(cache_service, "try_load_compiled_db", fake_try_load)
    monkeypatch.setattr(cache_service, "save_compiled_db", lambda *_a: None)
    monkeypatch.setattr(
        cache_service, "build_sites_indices", lambda _sites: {"by_tag": {}}
    )
    monkeypatch.setattr(cache_service, "save_sites_indices", lambda *_a: None)
    return db_path, created


def test_filter_only_changes_reuse_loaded_db_and_apply_tags(monkeypatch, tmp_path):
    _, created = _patch_loader(monkeypatch, tmp_path)

    async def scenario():
        service = SherlockService()
        assert await service.load_sites() == 2
        assert len(created) == 1
        first_db = service._db
        first_key = service._db_source_key
        assert first_db is created[0]
        assert first_key is not None

        state.nsfw_enabled = False
        assert await service.load_sites() == 2
        assert len(created) == 1
        assert service._db is first_db
        assert "porn" in created[0].rank_calls[-1]["excluded_tags"]

        # Tag filters are part of the config fingerprint; a change must
        # actually re-rank (previously skipped because they were omitted).
        state.include_tags = ["coding"]
        assert await service.load_sites() == 2
        assert len(created) == 1
        assert created[0].rank_calls[-1]["tags"] == ["coding"]

        state.exclude_tags = ["dating"]
        assert await service.load_sites() == 2
        assert len(created) == 1
        assert "dating" in created[0].rank_calls[-1]["excluded_tags"]

        state.scan_depth = "1000"
        assert await service.load_sites() == 2
        assert created[0].rank_calls[-1]["top"] == 1000

        state.ignore_exclusions = True
        assert await service.load_sites() == 2
        assert created[0].rank_calls[-1]["disabled"] is True

        state.unhealthy_sites = ["Beta"]
        assert await service.load_sites() == 1
        assert len(created) == 1
        assert state.sites_cache == ["Alpha"]

    asyncio.run(scenario())


def test_source_change_force_and_remote_manifest_reload_db(monkeypatch, tmp_path):
    db_path, created = _patch_loader(monkeypatch, tmp_path)

    async def scenario():
        service = SherlockService()
        assert await service.load_sites() == 2
        assert len(created) == 1

        assert await service.load_sites(force=True) == 2
        assert len(created) == 2
        assert service._db is created[1]
        assert service._db_source_key is not None

        # Same path, changed source file => source key changes and reloads.
        db_path.write_text('{"changed": true}', encoding="utf-8")
        state.nsfw_enabled = False
        assert await service.load_sites() == 2
        assert len(created) == 3
        assert service._db is created[2]

        # Remote manifests have no local source identity and always reload.
        state.custom_manifest = "https://example.test/data.json"
        assert await service.load_sites() == 2
        assert len(created) == 4
        assert service._db_source_key is None
        state.nsfw_enabled = True
        assert await service.load_sites() == 2
        assert len(created) == 5

    asyncio.run(scenario())


def test_failed_filter_refresh_preserves_previous_db_and_key(monkeypatch, tmp_path):
    _patch_loader(monkeypatch, tmp_path)

    async def scenario():
        service = SherlockService()
        assert await service.load_sites() == 2
        old_db = service._db
        old_key = service._db_source_key
        old_total = service._total_sites

        def boom(**_kwargs):
            raise RuntimeError("disk unavailable")

        monkeypatch.setattr(sherlock_service, "_load_sites_snapshot", boom)
        state.nsfw_enabled = False
        assert await service.load_sites() == 0
        assert service._db is old_db
        assert service._db_source_key == old_key
        assert service._total_sites == old_total
        assert "Retry" in state.sites_error

    asyncio.run(scenario())


def test_site_override_warning_filter_only_aggregates_known_warnings(caplog):
    with caplog.at_level(logging.WARNING, logger="maigret.sites"):
        with _capture_maigret_site_overrides() as overrides:
            sites_logger = logging.getLogger("maigret.sites")
            sites_logger.warning("Site Wiki overrides engine MediaWikiJson field url")
            sites_logger.warning(
                "Site Wiki overrides engine MediaWikiJson field url_probe"
            )
            sites_logger.warning(
                "Engine Mastodon overrides errors.url for site foxes.day"
            )
            sites_logger.warning("Real site warning that must stay")

    assert overrides.total == 3
    assert overrides.groups[("MediaWikiJson", "url")] == 1
    assert overrides.groups[("MediaWikiJson", "url_probe")] == 1
    assert overrides.groups[("Mastodon", "errors.url")] == 1
    messages = [record.getMessage() for record in caplog.records]
    assert any("Real site warning that must stay" in message for message in messages)
    assert not any("overrides engine" in message for message in messages)
    assert not any("overrides errors.url" in message for message in messages)
    summary = _format_site_override_summary(overrides)
    assert "3 shared-engine site override warning(s)" in summary
    assert "MediaWikiJson.url" in summary


def test_fresh_json_parse_logs_one_override_summary(monkeypatch, tmp_path, caplog):
    db_path = tmp_path / "data.json"
    db_path.write_text("{}", encoding="utf-8")
    fake_db = _FakeDB(1)

    class FakeMaigretDatabase:
        def load_from_path(self, _path):
            sites_logger = logging.getLogger("maigret.sites")
            sites_logger.warning("Site Wiki overrides engine MediaWikiJson field url")
            sites_logger.warning("Unrelated warning stays visible")
            return fake_db

    monkeypatch.setattr(sherlock_service, "MaigretDatabase", FakeMaigretDatabase)
    monkeypatch.setattr(sherlock_service, "_resolve_local_db", lambda: str(db_path))
    monkeypatch.setattr(cache_service, "try_load_compiled_db", lambda _path: None)
    monkeypatch.setattr(cache_service, "save_compiled_db", lambda *_a: None)
    monkeypatch.setattr(
        cache_service, "build_sites_indices", lambda _sites: {"by_tag": {}}
    )
    monkeypatch.setattr(cache_service, "save_sites_indices", lambda *_a: None)

    with caplog.at_level(logging.INFO, logger="services.sherlock_service"):
        snapshot = _load_sites_snapshot(
            manifest="",
            use_local_db=True,
            ignore_exclusions=False,
            nsfw_enabled=True,
            scan_depth="all",
            unhealthy=(),
            include_tags=(),
            exclude_tags=(),
        )

    assert snapshot.db is fake_db
    messages = [record.getMessage() for record in caplog.records]
    assert any("Unrelated warning stays visible" in message for message in messages)
    assert not any("overrides engine" in message for message in messages)
    summaries = [
        message
        for message in messages
        if "shared-engine site override warning(s) aggregated" in message
    ]
    assert len(summaries) == 1
    assert "MediaWikiJson.url" in summaries[0]


def test_db_health_per_site_info_is_debug_and_warnings_are_summarised(
    monkeypatch, caplog
):
    async def fake_self_check(db, site_data, probe_logger, *args, **kwargs):
        probe_logger.info("Checking Site...")
        probe_logger.info({"Site": "raw result dict"})
        probe_logger.log(logging.INFO, "log-level info line")
        probe_logger.warning("Error while searching Site: timeout")
        return {"results": [{"site_name": "Site", "issues": [], "recommendations": []}]}

    import maigret.checking as checking

    monkeypatch.setattr(checking, "self_check", fake_self_check)
    svc = SherlockService()
    svc._db = SimpleNamespace(sites=[SimpleNamespace(name="Site", disabled=False)])
    with caplog.at_level(logging.INFO, logger="services.sherlock_service"):
        summary = asyncio.run(svc.run_db_health(sample_size=10))

    assert summary["ok"] == 1
    assert summary["flagged"] == 0
    messages = [record.getMessage() for record in caplog.records]
    assert not any("Checking Site..." in message for message in messages)
    assert not any("raw result dict" in message for message in messages)
    assert not any("log-level info line" in message for message in messages)
    assert any(
        "DB health issues:" in message and "×1" in message for message in messages
    )
    assert any("DB health: 1/1 OK" in message for message in messages)
