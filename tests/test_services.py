"""Tests for SherlockService — parse_usernames, SearchProgress accumulation."""

from services.sherlock_service import SearchProgress, SiteResult, parse_usernames


class TestParseUsernames:
    def test_single_username(self):
        assert parse_usernames("john") == ["john"]

    def test_comma_separated(self):
        assert parse_usernames("john,jane") == ["john", "jane"]

    def test_space_separated(self):
        assert parse_usernames("john jane") == ["john", "jane"]

    def test_wildcard_expansion(self):
        result = parse_usernames("user{?}")
        assert "user_" in result
        assert "user-" in result
        assert "user." in result

    def test_comma_with_wildcard(self):
        result = parse_usernames("admin, user{?}")
        assert "admin" in result
        assert "user_" in result

    def test_dedup(self):
        result = parse_usernames("john john jane")
        assert result.count("john") == 1
        assert "jane" in result

    def test_empty_string(self):
        assert parse_usernames("") == []

    def test_whitespace_only(self):
        assert parse_usernames("   ") == []


class TestSearchProgress:
    def test_initial_state(self):
        sp = SearchProgress(username="test")
        assert sp.username == "test"
        assert sp.total_sites == 0
        assert sp.checked_sites == 0
        assert sp.found == []
        assert sp.not_found == []
        assert sp.errors == []
        assert sp.is_running is False
        assert sp.is_cancelled is False

    def test_accumulate_found(self):
        sp = SearchProgress(username="test", total_sites=10)
        sr = SiteResult(
            site_name="GitHub",
            url_main="github.com",
            url_user="github.com/test",
            status="Claimed",
            http_status="200",
        )
        sp.found.append(sr)
        sp.checked_sites += 1
        assert len(sp.found) == 1
        assert sp.checked_sites == 1

    def test_accumulate_not_found(self):
        sp = SearchProgress(username="test", total_sites=10)
        sr = SiteResult(
            site_name="FakeSite",
            url_main="fakesite.com",
            url_user="",
            status="Available",
            http_status="",
        )
        sp.not_found.append(sr)
        assert len(sp.not_found) == 1

    def test_accumulate_errors(self):
        sp = SearchProgress(username="test", total_sites=10)
        sr = SiteResult(
            site_name="Timeout",
            url_main="timeout.com",
            url_user="",
            status="Error",
            http_status="408",
        )
        sp.errors.append(sr)
        assert len(sp.errors) == 1


class TestSiteResult:
    def test_fields(self):
        sr = SiteResult(
            site_name="GitHub",
            url_main="https://github.com",
            url_user="https://github.com/test",
            status="Claimed",
            http_status="200",
            query_time=0.12,
        )
        assert sr.site_name == "GitHub"
        assert sr.status == "Claimed"
        assert sr.query_time == 0.12


def test_concurrent_database_loads_share_one_parse(monkeypatch):
    """Home/Sites/Settings can all request the DB on the same first frame."""
    import asyncio

    from core.state import state
    from services.sherlock_service import SherlockService

    async def scenario():
        service = SherlockService()
        calls = []

        async def fake_load(force=False):
            calls.append(1)
            await asyncio.sleep(0.02)
            service._sites_dict = {"one": object()}
            service._total_sites = 1
            service._last_config = (
                state.custom_manifest.strip() if state.custom_manifest else "",
                state.use_local_db,
                state.ignore_exclusions,
                state.nsfw_enabled,
                state.scan_depth,
                tuple(state.unhealthy_sites or ()),
            )
            return 1

        monkeypatch.setattr(service, "_load_sites_unlocked", fake_load)
        results = await asyncio.gather(*(service.load_sites() for _ in range(4)))
        assert results == [1, 1, 1, 1]
        assert len(calls) == 1

    asyncio.run(scenario())


def test_username_cancel_stops_the_maigret_task(monkeypatch):
    """The UI must not report 'cancelled' while Maigret keeps scanning."""
    import asyncio
    import threading

    import services.cache_service as cache_service
    import services.sherlock_service as service_module

    started = threading.Event()

    async def fake_prewarm(_sites):
        return None

    async def fake_maigret(**_kwargs):
        started.set()
        await asyncio.sleep(30)

    monkeypatch.setattr(cache_service, "prewarm_dns", fake_prewarm)
    monkeypatch.setattr(service_module, "maigret_search", fake_maigret)

    cancel = threading.Event()
    result = {}

    def run_worker():
        result["progress"] = service_module._run_maigret_worker_thread(
            targets=["alice"],
            sites_to_scan={"site": object()},
            proxy=None,
            timeout=1,
            max_conns=1,
            dns_res="threaded",
            extract_info=False,
            retry_count=0,
            cancel_event=cancel,
            on_progress_cb=lambda _progress: None,
        )

    worker = threading.Thread(target=run_worker, daemon=True)
    worker.start()
    assert started.wait(2.0)
    cancel.set()
    worker.join(3.0)

    assert not worker.is_alive(), "cancelled Maigret task is still running"
    assert result["progress"].is_cancelled is True


def test_new_username_run_does_not_revive_the_old_token(monkeypatch):
    """The exact 11:25 bug: clearing a shared token revived the old scan."""
    import asyncio
    import threading

    import services.sherlock_service as service_module

    captured = {}

    def fake_worker(**kwargs):
        captured.update(kwargs)
        return service_module.SearchProgress(username="alice", total_sites=1)

    monkeypatch.setattr(service_module, "_run_maigret_worker_thread", fake_worker)
    service = service_module.SherlockService()
    service._sites_dict = {"site": object()}
    from core.state import state

    state.selected_sites = []
    old = threading.Event()
    old.set()
    service._thread_cancel = old

    asyncio.run(service.search("alice", on_progress=lambda _progress: None))

    assert captured["cancel_event"] is not old
    assert old.is_set(), "the old run's cancellation must stay set"
    assert captured["cancel_event"].is_set() is False
