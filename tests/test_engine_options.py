"""Every exposed engine option must reach Maigret / the DB, or it is dead."""

from __future__ import annotations

import asyncio
import hashlib
import threading
from types import SimpleNamespace

import pytest

import services.cache_service as cache_service
import services.sherlock_service as ss
from core.state import state
from services.sherlock_service import (
    SearchProgress,
    SherlockService,
    _run_maigret_worker_thread,
)


def _site(name: str = "X", tags=()):
    return SimpleNamespace(
        name=name,
        url_main="https://x.example",
        tags=list(tags),
        disabled=False,
        protection=[],
        alexa_rank=1,
        engine_obj=None,
        cookies=None,
        headers={},
    )


@pytest.fixture(autouse=True)
def _restore_engine_state():
    """This module mutates many search settings — restore app defaults."""
    state.use_local_db = True
    yield
    state.use_local_db = True
    state.scan_depth = "all"
    state.nsfw_enabled = True
    state.ignore_exclusions = False
    state.include_tags = []
    state.exclude_tags = []
    state.ignore_ids = []
    state.permute_usernames = False
    state.timeout = 15
    state.max_connections = 50
    state.retries = 0
    state.deep_enrich = False
    state.extract_info = True
    state.search_keywords = ""
    state.cookies_path = ""
    state.i2p_proxy = ""
    state.check_domains = False
    state.cloudflare_bypass_url = ""
    state.auto_disable_unhealthy = True
    state.sort_results_az = True
    state.unhealthy_sites = None
    state.recursive_targets = 0
    state.recursive_new_ids = ()
    state.recursive_candidates = []
    state.recursive_current = ""
    state.recursive_found = 0
    state.recursive_errors = 0
    state.selected_sites = []


def _run_worker(monkeypatch, **overrides):
    captured: dict = {}

    async def fake_maigret(**kwargs):
        captured.update(kwargs)
        return {}

    async def fake_prewarm(_sites):
        return 0

    monkeypatch.setattr(ss, "maigret_search", fake_maigret)
    monkeypatch.setattr(cache_service, "prewarm_dns", fake_prewarm)

    params = {
        "targets": ["alice"],
        "sites_to_scan": {"X": _site()},
        "proxy": "http://proxy:8080",
        "timeout": 7,
        "max_conns": 12,
        "dns_res": "threaded",
        "extract_info": True,
        "retry_count": 2,
        "cancel_event": threading.Event(),
        "on_progress_cb": lambda _p: None,
        "db": SimpleNamespace(),
        "recursive": False,
        "deep_enrich": True,
        "keywords": ["target"],
        "cookies_path": "/tmp/cookies.txt",
        "i2p_proxy": "http://i2p:4444",
        "check_domains": True,
        "cloudflare_bypass": {"modules": [], "trigger_protection": []},
        "ignore_ids": (),
        "after_primary": None,
    }
    params.update(overrides)
    _run_maigret_worker_thread(**params)
    return captured


def test_worker_passes_every_maigret_option(monkeypatch):
    captured = _run_worker(monkeypatch)
    assert captured["timeout"] == 7
    assert captured["max_connections"] == 12
    assert captured["dns_resolver"] == "threaded"
    assert captured["is_parsing_enabled"] is True
    assert captured["is_enrich_enabled"] is True
    assert captured["retries"] == 2
    assert captured["keywords"] == ["target"]
    assert captured["cookies"] == "/tmp/cookies.txt"
    assert captured["proxy"] == "http://proxy:8080"
    assert captured["i2p_proxy"] == "http://i2p:4444"
    assert captured["check_domains"] is True
    assert captured["cloudflare_bypass"] == {
        "modules": [],
        "trigger_protection": [],
    }
    assert captured["no_progressbar"] is True


def test_search_maps_state_to_worker_and_engine(monkeypatch):
    captured: dict = {}

    def fake_worker(**kwargs):
        captured.update(kwargs)
        return SearchProgress(username="alice", total_sites=1, checked_sites=1)

    monkeypatch.setattr(ss, "_run_maigret_worker_thread", fake_worker)
    state.timeout = 9
    state.max_connections = 33
    state.retries = 3
    state.deep_enrich = True
    state.extract_info = True
    state.search_keywords = "k1, k2"
    state.cookies_path = "/tmp/c"
    state.i2p_proxy = "http://i"
    state.check_domains = True
    state.cloudflare_bypass_url = "http://flare:8191/v1"
    state.ignore_ids = []
    state.permute_usernames = False

    svc = SherlockService()
    svc._sites_dict = {"X": _site()}
    svc._db = SimpleNamespace(sites=[_site()])
    asyncio.run(svc.search("alice", on_progress=lambda _p: None, timeout=9))

    assert captured["timeout"] == 9
    assert captured["max_conns"] == 33
    assert captured["retry_count"] == 3
    assert captured["deep_enrich"] is True
    assert captured["extract_info"] is True
    assert captured["keywords"] == ["k1", "k2"]
    assert captured["cookies_path"] == "/tmp/c"
    assert captured["i2p_proxy"] == "http://i"
    assert captured["check_domains"] is True
    assert captured["cloudflare_bypass"]["modules"][0]["url"] == "http://flare:8191/v1"


def test_search_with_non_username_id_type_uses_ranked_scope(monkeypatch):
    captured: dict = {}

    class FakeDB:
        def ranked_sites_dict(self, **kwargs):
            captured["rank_args"] = kwargs
            return {"Mail": _site("Mail")}

    def fake_worker(**kwargs):
        captured["worker"] = kwargs
        return SearchProgress(username="user@example.com", total_sites=1)

    monkeypatch.setattr(ss, "_run_maigret_worker_thread", fake_worker)
    state.selected_sites = ["X"]
    state.exclude_tags = []
    state.ignore_exclusions = False
    state.nsfw_enabled = True
    svc = SherlockService()
    svc._sites_dict = {"X": _site()}
    svc._db = FakeDB()
    asyncio.run(
        svc.search(
            "user@example.com",
            on_progress=lambda _p: None,
            id_type="email",
        )
    )
    assert captured["rank_args"]["id_type"] == "email"
    assert captured["rank_args"]["disabled"] is False
    assert captured["worker"]["id_type"] == "email"
    assert captured["worker"]["targets"] == ["user@example.com"]
    # Username selected-site filter must not narrow a non-username scan.
    assert set(captured["worker"]["sites_to_scan"]) == {"Mail"}


def test_permute_expands_multiple_usernames(monkeypatch):
    captured: dict = {}

    def fake_worker(**kwargs):
        captured.update(kwargs)
        return SearchProgress(username="alice", total_sites=1)

    monkeypatch.setattr(ss, "_run_maigret_worker_thread", fake_worker)
    state.permute_usernames = True
    state.ignore_ids = []
    svc = SherlockService()
    svc._sites_dict = {"X": _site()}
    svc._db = SimpleNamespace(sites=[_site()])
    asyncio.run(svc.search("alice,bob", on_progress=lambda _p: None))
    assert "alice_bob" in captured["targets"]
    assert "bob_alice" in captured["targets"]
    state.permute_usernames = False


def test_ignore_ids_filters_targets(monkeypatch):
    monkeypatch.setattr(ss, "_run_maigret_worker_thread", lambda **k: None)
    state.ignore_ids = ["alice"]
    svc = SherlockService()
    svc._sites_dict = {"X": _site()}
    with pytest.raises(RuntimeError, match="No valid usernames"):
        asyncio.run(svc.search("alice", on_progress=lambda _p: None))
    state.ignore_ids = []


def test_load_sites_passes_tags_depth_and_adult_filter(monkeypatch):
    captured: dict = {}
    site = _site(tags=["porn", "coding"])

    class FakeDB:
        sites = [site]

        def ranked_sites_dict(self, **kwargs):
            captured.update(kwargs)
            return {"X": site}

    monkeypatch.setattr(
        cache_service, "try_load_compiled_db", lambda _path: FakeDB()
    )
    monkeypatch.setattr(cache_service, "save_compiled_db", lambda *_a: None)
    state.use_local_db = True
    state.nsfw_enabled = False
    state.include_tags = ["coding"]
    state.exclude_tags = ["dating"]
    state.scan_depth = "1000"
    state.ignore_exclusions = False
    svc = SherlockService()
    asyncio.run(svc.load_sites(force=True))

    assert captured["tags"] == ["coding"]
    assert "porn" in captured["excluded_tags"]
    assert "dating" in captured["excluded_tags"]
    assert captured["top"] == 1000
    assert state.adult_sites_total == 1


def test_database_update_verifies_hash(monkeypatch, tmp_path):
    payload = b'{"sites": {}}'
    digest = hashlib.sha256(payload).hexdigest()

    class Resp:
        def __init__(self, data=None, content=b""):
            self._data = data
            self.content = content

        def raise_for_status(self):
            return None

        def json(self):
            return self._data

    class Client:
        async def get(self, url, timeout=None):
            if url.endswith("db_meta.json"):
                return Resp(
                    {
                        "data_url": "https://example.test/data.json",
                        "data_sha256": digest,
                        "sites_count": 2,
                        "updated_at": "2026-01-01",
                    }
                )
            return Resp(content=payload)

    import services.http_client as http_client
    import services.storage_service as storage

    monkeypatch.setattr(http_client, "get_client", lambda: Client())
    monkeypatch.setattr(storage, "get_storage_dir", lambda: tmp_path)
    svc = SherlockService()
    loads = []

    async def fake_load(force=False):
        loads.append(force)
        svc._total_sites = 2
        return 2

    monkeypatch.setattr(svc, "load_sites", fake_load)
    result = asyncio.run(svc.update_database())
    assert result["updated"] is True
    assert result["sites"] == 2
    assert (tmp_path / "synced_data.json").read_bytes() == payload
    assert loads == [True]
    assert state.use_local_db is False


def test_controller_database_update_persists_downloaded_choice():
    from main import AppController

    class Page:
        pass

    class Storage:
        def __init__(self):
            self.writes = []

        async def set(self, key, value):
            self.writes.append((key, value))

    class Svc:
        async def update_database(self):
            return {"updated": True, "sites_total": 5, "sites": 5}

    controller = AppController(Page())
    controller.sherlock_service = Svc()
    controller.storage = Storage()
    controller._show_snack = lambda *a, **k: None
    controller._controller_methods = SimpleNamespace(refresh_sites=None)
    result = asyncio.run(controller.update_database())
    assert result["updated"] is True
    assert controller.storage.writes == [("sherlock_local_db", "false")]


def test_bundled_db_ignores_stale_synced_copy(monkeypatch, tmp_path):
    import services.storage_service as storage

    bundled = tmp_path / "bundled.json"
    bundled.write_text("{}", encoding="utf-8")
    synced = tmp_path / "synced_data.json"
    synced.write_text("{}", encoding="utf-8")
    site = _site()
    paths = []

    class FakeDB:
        sites = [site]

        def ranked_sites_dict(self, **kwargs):
            return {"X": site}

    monkeypatch.setattr(ss, "_resolve_local_db", lambda: str(bundled))
    monkeypatch.setattr(storage, "get_storage_dir", lambda: tmp_path)
    monkeypatch.setattr(
        cache_service,
        "try_load_compiled_db",
        lambda path: paths.append(path) or FakeDB(),
    )
    monkeypatch.setattr(cache_service, "save_compiled_db", lambda *_a: None)
    monkeypatch.setattr(
        cache_service, "build_sites_indices", lambda _sites: {"by_tag": {}}
    )
    monkeypatch.setattr(cache_service, "save_sites_indices", lambda *_a: None)
    state.use_local_db = True
    state.custom_manifest = ""
    state.scan_depth = "all"
    state.nsfw_enabled = True
    state.ignore_exclusions = False
    state.unhealthy_sites = None
    count = asyncio.run(SherlockService().load_sites(force=True))
    assert count == 1
    assert paths == [str(bundled)]


def test_synced_db_used_only_when_bundled_toggle_is_off(monkeypatch, tmp_path):
    import services.storage_service as storage

    bundled = tmp_path / "bundled.json"
    bundled.write_text("{}", encoding="utf-8")
    synced = tmp_path / "synced_data.json"
    synced.write_text("{}", encoding="utf-8")
    site = _site()
    paths = []

    class FakeDB:
        sites = [site]

        def ranked_sites_dict(self, **kwargs):
            return {"X": site}

    monkeypatch.setattr(ss, "_resolve_local_db", lambda: str(bundled))
    monkeypatch.setattr(storage, "get_storage_dir", lambda: tmp_path)
    monkeypatch.setattr(
        cache_service,
        "try_load_compiled_db",
        lambda path: paths.append(path) or FakeDB(),
    )
    monkeypatch.setattr(cache_service, "save_compiled_db", lambda *_a: None)
    monkeypatch.setattr(
        cache_service, "build_sites_indices", lambda _sites: {"by_tag": {}}
    )
    monkeypatch.setattr(cache_service, "save_sites_indices", lambda *_a: None)
    state.use_local_db = False
    state.custom_manifest = ""
    state.scan_depth = "all"
    state.nsfw_enabled = True
    state.ignore_exclusions = False
    state.unhealthy_sites = None
    asyncio.run(SherlockService().load_sites(force=True))
    assert paths == [str(synced)]


def test_bundled_toggle_off_falls_back_when_synced_missing(monkeypatch, tmp_path):
    import services.storage_service as storage

    bundled = tmp_path / "bundled.json"
    bundled.write_text("{}", encoding="utf-8")
    site = _site()
    paths = []

    class FakeDB:
        sites = [site]

        def ranked_sites_dict(self, **kwargs):
            return {"X": site}

    monkeypatch.setattr(ss, "_resolve_local_db", lambda: str(bundled))
    monkeypatch.setattr(storage, "get_storage_dir", lambda: tmp_path)
    monkeypatch.setattr(
        cache_service,
        "try_load_compiled_db",
        lambda path: paths.append(path) or FakeDB(),
    )
    monkeypatch.setattr(cache_service, "save_compiled_db", lambda *_a: None)
    monkeypatch.setattr(
        cache_service, "build_sites_indices", lambda _sites: {"by_tag": {}}
    )
    monkeypatch.setattr(cache_service, "save_sites_indices", lambda *_a: None)
    state.use_local_db = False
    state.custom_manifest = ""
    state.scan_depth = "all"
    state.nsfw_enabled = True
    state.ignore_exclusions = False
    state.unhealthy_sites = None
    asyncio.run(SherlockService().load_sites(force=True))
    assert paths == [str(bundled)]


def test_database_update_rejects_bad_hash(monkeypatch, tmp_path):
    class Resp:
        def __init__(self, data=None, content=b""):
            self._data = data
            self.content = content

        def raise_for_status(self):
            return None

        def json(self):
            return self._data

    class Client:
        async def get(self, url, timeout=None):
            if url.endswith("db_meta.json"):
                return Resp(
                    {
                        "data_url": "https://example.test/data.json",
                        "data_sha256": "0" * 64,
                    }
                )
            return Resp(content=b"tampered")

    import services.http_client as http_client
    import services.storage_service as storage

    monkeypatch.setattr(http_client, "get_client", lambda: Client())
    monkeypatch.setattr(storage, "get_storage_dir", lambda: tmp_path)
    result = asyncio.run(SherlockService().update_database())
    assert "error" in result
    assert not (tmp_path / "synced_data.json").exists()


def test_database_stats_returns_maigret_markdown():
    svc = SherlockService()
    svc._db = SimpleNamespace(get_db_stats=lambda markdown: "# Sites\n\nstats")

    async def no_load(force=False):
        return 0

    svc.load_sites = no_load
    assert asyncio.run(svc.database_stats()).startswith("# Sites")


def test_auto_disable_off_keeps_existing_exclusions():
    from main import AppController

    class Page:
        pass

    controller = AppController(Page())
    controller._show_snack = lambda *a, **k: None

    class Svc:
        async def run_db_health(self, sample_size=25):
            return {
                "sample": 1,
                "total": 1,
                "ok": 0,
                "flagged": 1,
                "unhealthy": ["Bad"],
                "details": [],
            }

    controller.sherlock_service = Svc()
    state.auto_disable_unhealthy = False
    state.unhealthy_sites = ["existing"]
    asyncio.run(controller.run_db_health())
    assert state.unhealthy_sites == ["existing"]
    state.auto_disable_unhealthy = True


def test_worker_reconciles_unreported_maigret_timeout_results(monkeypatch):
    def _claimed(site: str):
        return SimpleNamespace(
            username="alice",
            site_name=site,
            site_url_user=f"https://{site.lower()}.example/alice",
            status=SimpleNamespace(name="CLAIMED"),
            query_time=0.1,
            context=None,
            ids_data=None,
            tags=[],
            error=None,
            keywords=[],
            keyword_match_status=None,
        )

    def _timeout(site: str):
        return SimpleNamespace(
            username="alice",
            site_name=site,
            site_url_user="",
            status=SimpleNamespace(name="UNKNOWN"),
            query_time=None,
            context=None,
            ids_data=None,
            tags=[],
            error=SimpleNamespace(type="Request failed", desc="Request failed"),
            keywords=[],
            keyword_match_status=None,
        )

    async def fake_maigret(**kwargs):
        claimed = _claimed("X")
        kwargs["query_notify"].update(claimed)
        # Maigret's executor returns timeout defaults straight into
        # output_container without calling query_notify.update().
        kwargs["output_container"]["X"] = {"status": claimed}
        kwargs["output_container"]["Y"] = {"status": _timeout("Y")}
        return {}

    async def fake_prewarm(_sites):
        return 0

    monkeypatch.setattr(ss, "maigret_search", fake_maigret)
    monkeypatch.setattr(cache_service, "prewarm_dns", fake_prewarm)
    result = _run_maigret_worker_thread(
        targets=["alice"],
        sites_to_scan={"X": _site("X"), "Y": _site("Y")},
        proxy=None,
        timeout=5,
        max_conns=2,
        dns_res="threaded",
        extract_info=True,
        retry_count=0,
        cancel_event=threading.Event(),
        on_progress_cb=lambda _p: None,
        db=SimpleNamespace(),
        recursive=False,
        deep_enrich=False,
        keywords=None,
        cookies_path=None,
        i2p_proxy=None,
        check_domains=False,
        cloudflare_bypass=None,
        ignore_ids=(),
        after_primary=None,
    )
    assert result.checked_sites == 2
    assert result.total_sites == 2
    assert [row.site_name for row in result.found] == ["X"]
    assert [row.site_name for row in result.errors] == ["Y"]
    assert result.errors[0].error_type == "Request failed"


def test_recursive_discoveries_are_reviewed_not_auto_scanned(monkeypatch):
    calls: list[dict] = []

    async def fake_maigret(**kwargs):
        calls.append(kwargs)
        kwargs["output_container"]["X"] = {
            "ids_usernames": {"bob": "username"},
            "ids_links": [],
        }
        return {}

    async def fake_prewarm(_sites):
        return 0

    monkeypatch.setattr(ss, "maigret_search", fake_maigret)
    monkeypatch.setattr(cache_service, "prewarm_dns", fake_prewarm)
    db = SimpleNamespace(extract_ids_from_url=lambda _url: {})
    result = _run_maigret_worker_thread(
        targets=["alice"],
        sites_to_scan={"X": _site()},
        proxy=None,
        timeout=5,
        max_conns=2,
        dns_res="threaded",
        extract_info=True,
        retry_count=0,
        cancel_event=threading.Event(),
        on_progress_cb=lambda _p: None,
        db=db,
        recursive=True,
        deep_enrich=False,
        keywords=None,
        cookies_path=None,
        i2p_proxy=None,
        check_domains=False,
        cloudflare_bypass=None,
        ignore_ids=(),
        after_primary=None,
    )
    # Primary scan only: discovered IDs are stored for the review sheet and
    # never scanned automatically.
    assert [call["username"] for call in calls] == ["alice"]
    assert result.username == "alice"
    assert state.recursive_targets == 1
    assert state.recursive_new_ids == ("bob",)
    assert state.recursive_candidates == [{"value": "bob", "id_type": "username"}]
    assert state.recursive_found == 0


def test_recursive_discoveries_do_not_merge_duplicate_rows(monkeypatch):
    calls: list[str] = []
    progress_ticks: list = []

    def _result(site: str, user: str):
        return SimpleNamespace(
            username=user,
            site_name=site,
            site_url_user=f"https://{site.lower()}.example/{user}",
            status=SimpleNamespace(name="CLAIMED"),
            query_time=0.1,
            context=None,
            ids_data=None,
            tags=[],
            error=None,
            keywords=[],
            keyword_match_status=None,
        )

    async def fake_maigret(**kwargs):
        calls.append(kwargs["username"])
        kwargs["output_container"]["X"] = {
            "ids_usernames": {"bob": "username"},
            "ids_links": [],
        }
        kwargs["query_notify"].update(_result("X", kwargs["username"]))
        return {}

    async def fake_prewarm(_sites):
        return 0

    monkeypatch.setattr(ss, "maigret_search", fake_maigret)
    monkeypatch.setattr(cache_service, "prewarm_dns", fake_prewarm)

    result = _run_maigret_worker_thread(
        targets=["alice"],
        sites_to_scan={"X": _site()},
        proxy=None,
        timeout=5,
        max_conns=2,
        dns_res="threaded",
        extract_info=True,
        retry_count=0,
        cancel_event=threading.Event(),
        on_progress_cb=progress_ticks.append,
        db=SimpleNamespace(),
        recursive=True,
        deep_enrich=False,
        keywords=None,
        cookies_path=None,
        i2p_proxy=None,
        check_domains=False,
        cloudflare_bypass=None,
        ignore_ids=(),
        after_primary=None,
    )

    assert calls == ["alice"]
    assert result.username == "alice"
    assert [row.site_name for row in result.found] == ["X"]
    assert [row.target for row in result.found] == ["alice"]
    assert state.recursive_found == 0
    assert all(
        tick.username == "alice" for tick in progress_ticks if tick.total_sites == 1
    )


def test_multi_target_results_are_aggregated(monkeypatch):
    calls: list[str] = []
    ticks: list[int] = []

    def _result(site: str, user: str):
        return SimpleNamespace(
            username=user,
            site_name=site,
            site_url_user=f"https://{site.lower()}.example/{user}",
            status=SimpleNamespace(name="CLAIMED"),
            query_time=0.1,
            context=None,
            ids_data=None,
            tags=[],
            error=None,
            keywords=[],
            keyword_match_status=None,
        )

    async def fake_maigret(**kwargs):
        calls.append(kwargs["username"])
        kwargs["query_notify"].update(
            _result(f"S_{kwargs['username']}", kwargs["username"])
        )
        return {}

    async def fake_prewarm(_sites):
        return 0

    monkeypatch.setattr(ss, "maigret_search", fake_maigret)
    monkeypatch.setattr(cache_service, "prewarm_dns", fake_prewarm)

    result = _run_maigret_worker_thread(
        targets=["alice", "bob"],
        sites_to_scan={"X": _site()},
        proxy=None,
        timeout=5,
        max_conns=2,
        dns_res="threaded",
        extract_info=True,
        retry_count=0,
        cancel_event=threading.Event(),
        on_progress_cb=lambda p: ticks.append(len(p.found)),
        db=SimpleNamespace(),
        recursive=False,
        deep_enrich=False,
        keywords=None,
        cookies_path=None,
        i2p_proxy=None,
        check_domains=False,
        cloudflare_bypass=None,
        ignore_ids=(),
        after_primary=None,
    )

    assert calls == ["alice", "bob"]
    assert result.username == "alice"
    assert [row.target for row in result.found] == ["alice", "bob"]
    assert result.checked_sites == 2
    assert result.total_sites == 2
    # The visible row count only grows; the list never flaps between targets.
    assert ticks == sorted(ticks)
    assert ticks[-1] == 2


def test_recursive_respects_ignored_ids(monkeypatch):
    calls: list[str] = []

    async def fake_maigret(**kwargs):
        calls.append(kwargs["username"])
        if len(calls) == 1:
            kwargs["output_container"]["X"] = {
                "ids_usernames": {"bob": "username"},
                "ids_links": [],
            }
        return {}

    async def fake_prewarm(_sites):
        return 0

    monkeypatch.setattr(ss, "maigret_search", fake_maigret)
    monkeypatch.setattr(cache_service, "prewarm_dns", fake_prewarm)
    _run_maigret_worker_thread(
        targets=["alice"],
        sites_to_scan={"X": _site()},
        proxy=None,
        timeout=5,
        max_conns=2,
        dns_res="threaded",
        extract_info=True,
        retry_count=0,
        cancel_event=threading.Event(),
        on_progress_cb=lambda _p: None,
        db=SimpleNamespace(extract_ids_from_url=lambda _url: {}),
        recursive=True,
        deep_enrich=False,
        keywords=None,
        cookies_path=None,
        i2p_proxy=None,
        check_domains=False,
        cloudflare_bypass=None,
        ignore_ids=("bob",),
        after_primary=None,
    )
    assert calls == ["alice"]
    assert state.recursive_targets == 0


def test_ai_catalog_reads_models_from_endpoint(monkeypatch):
    import services.ai_catalog as ai_catalog

    class Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"data": [{"id": "b-model"}, {"id": "a-model"}, {"id": "a-model"}]}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, headers=None):
            assert url.endswith("/models")
            assert headers["Authorization"] == "Bearer key"
            return Resp()

    monkeypatch.setattr(ai_catalog, "_client", lambda: Client())
    models = asyncio.run(ai_catalog.fetch_models("key", "https://api.example/v1"))
    assert models == ["a-model", "b-model"]


def test_ai_catalog_requires_key():
    import services.ai_catalog as ai_catalog

    with pytest.raises(ValueError, match="API key"):
        asyncio.run(ai_catalog.fetch_models("", "https://api.example/v1"))
