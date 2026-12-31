"""Wave D tests: text reports, graph exports, client actions, state defaults."""

from __future__ import annotations

import asyncio
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest


def _result(site="GitHub", url="https://github.com/x", tags=None):
    return SimpleNamespace(
        site_name=site,
        url_user=url,
        url_main="https://example.com",
        query_time=1.23,
        context=None,
        error_type=None,
        tags=tags or ["coding"],
    )


class TestMarkdownHtmlReports:
    """P3-5/P4-8: username-mode Markdown + HTML dossiers."""

    def test_markdown_contains_table_and_enrichment(self):
        from services.report_service import generate_markdown_report

        r = _result()
        payload = generate_markdown_report(
            "target",
            [r],
            [],
            [],
            {"https://github.com/x": {"bio": "hello", "name": "Target"}},
            5203,
            1,
        )
        assert payload is not None
        text = payload.decode("utf-8")
        assert "# Sherlock Intelligence Dossier — target" in text
        assert "github.com/x" in text
        assert "Profile Enrichment Highlights" in text
        assert "Bio: hello" in text

    def test_html_contains_gold_theme_and_links(self):
        from services.report_service import generate_html_report

        r = _result()
        err = SimpleNamespace(
            site_name="Blocked",
            url_user=None,
            url_main=None,
            query_time=None,
            context="Cloudflare challenge",
            error_type="Bot protection",
            tags=[],
        )
        payload = generate_html_report("target", [r], [], [err], {}, 5203, 1)
        assert payload is not None
        html = payload.decode("utf-8")
        assert "<table>" in html
        assert 'href="https://github.com/x"' in html
        assert "Cloudflare challenge" in html

    def test_empty_report_returns_none(self):
        from services.report_service import (
            generate_html_report,
            generate_markdown_report,
        )

        assert generate_markdown_report("t", [], [], [], {}, 0, 0) is None
        assert generate_html_report("t", [], [], [], {}, 0, 0) is None


class TestGraphExports:
    """P3-5 cypher + P4-6 pyvis viewer + P4-7 communities."""

    def test_cypher_export(self):
        from services.graph_service import build_identity_graph, export_cypher

        r = _result()
        G = build_identity_graph(
            "target",
            [r],
            {"https://github.com/x": {"email": "a@b.c", "fullname": "Some Name"}},
            [],
        )
        cy = export_cypher(G)
        assert "MERGE" in cy
        assert "LINK" in cy
        assert "shared" not in cy.splitlines()[0]  # header comment only
        assert "a@b.c" in cy  # evidence node emitted

    def test_communities_and_bridges(self):
        from services.graph_service import build_identity_graph, get_graph_analytics

        r1 = _result("GitHub", "https://github.com/x")
        r2 = _result("Reddit", "https://reddit.com/x")
        # Shared fullname links both accounts through the name evidence node.
        G = build_identity_graph(
            "target",
            [r1, r2],
            {
                "https://github.com/x": {"fullname": "Shared Person"},
                "https://reddit.com/x": {"fullname": "Shared Person"},
            },
            [],
        )
        an = get_graph_analytics(G)
        assert "communities" in an and "bridge_nodes" in an
        assert an["nodes"] >= 4
        # The shared-name node must join both accounts into one community.
        big = an["communities"][0] if an["communities"] else {"size": 1}
        assert big["size"] >= 3

    def test_pyvis_html_written(self, tmp_path):
        from services.graph_service import build_identity_graph, export_pyvis_html

        G = build_identity_graph("target", [_result()], {}, [])
        out = export_pyvis_html(G, tmp_path / "graph.html")
        assert out is not None and out.exists()
        content = out.read_text(encoding="utf-8")
        assert "network" in content.lower()
        assert len(content) > 5000  # inline CDN assets present

    def test_email_graph_has_no_unknown_account_node(self):
        from services.graph_service import build_identity_graph

        G = build_identity_graph(
            "user@example.com",
            [],
            {},
            [{"name": "gravatar", "domain": "gravatar.com", "exists": True}],
        )
        assert "target:user@example.com" in G
        assert "email_acc:gravatar.com" in G
        assert not any("Unknown" in node for node in G.nodes)

    def test_viewer_loopback_serves_only_the_token_path(self, tmp_path):
        from services.graph_service import (
            serve_graph_html,
            stop_graph_server,
        )

        html = tmp_path / "identity_graph.html"
        html.write_text("<html><body>viewer</body></html>", encoding="utf-8")
        url = serve_graph_html(html)
        assert url and url.startswith("http://127.0.0.1:")
        assert "/view/" in url

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        assert opener.open(url, timeout=2).read() == html.read_bytes()
        assert opener.open(url + "?refresh=1", timeout=2).status == 200
        with pytest.raises(urllib.error.HTTPError):
            opener.open(url.replace("/identity_graph.html", "/other"), timeout=2)

        head = urllib.request.Request(url, method="HEAD")
        assert opener.open(head, timeout=2).status == 200
        # Same path reuses the running server instead of replacing it.
        assert serve_graph_html(html) == url

        port = url.split(":")[2].split("/")[0]
        stop_graph_server()
        with pytest.raises((urllib.error.URLError, ConnectionError)):
            opener.open(f"http://127.0.0.1:{port}/", timeout=1)


class TestXmindUpgrade:
    """P4-9/P4-11: relationships, fold, category sheets."""

    def test_case_file_generation_with_evidence(self, tmp_path):
        from services.report_service import generate_xmind_case

        r1 = _result("GitHub", "https://github.com/x")
        r2 = _result("Reddit", "https://reddit.com/x")
        enrich = {
            "https://github.com/x": {"email": "same@evidence.io"},
            "https://reddit.com/x": {"email": "same@evidence.io"},
        }
        out = generate_xmind_case(
            "target", [r1, r2], enrich, output_path=tmp_path / "case.xmind"
        )
        assert out is not None and out.exists()
        assert out.stat().st_size > 500  # content.json + metadata written
        import xmind

        wb = xmind.load(str(out))
        titles = [sheet.getTitle() for sheet in wb.getSheets()]
        assert any(title.startswith("Sherlock —") for title in titles)


class TestClientActions:
    """P1-3: open_url_action binds only inside a live app."""

    def test_returns_none_without_page(self):
        from core.actions import open_url_action

        # Test harness has no flet page context — must be None, not raise.
        assert open_url_action("https://example.com") is None


class TestStateDefaults:
    """New Wave-D state keys exist with safe defaults."""

    def test_new_defaults(self):
        from core.state import state

        assert state.search_keywords == ""
        assert state.deep_enrich is False
        assert state.cookies_path == ""
        assert state.i2p_proxy == ""
        assert state.check_domains is False
        assert state.unhealthy_sites is None
        from core.state import AppState

        # Owner rule: headline features default ON (stored values still win).
        # Assert the CLASS default — the shared singleton may have been
        # mutated by earlier tests in the same session.
        assert AppState.recursive_search is True


class TestOnDeviceFixes:
    """Regressions from the owner's Android field report (v2.2.0)."""

    def test_pkg_loader_matches_upstream_registry(self):
        from user_scanner.core.helpers import load_categories, load_modules

        from services import user_scanner_email as us

        upstream = sum(
            len(load_modules(path)) for path in load_categories(is_email=True).values()
        )
        ours = us.load_modules(include_nsfw=True, allow_loud=True)
        assert len(ours) == upstream >= 200

    def test_empty_validator_registry_raises_loudly(self, monkeypatch):
        import services.email_service as es

        monkeypatch.setattr(es.user_scanner_email, "load_modules", lambda *_a, **_k: [])
        with es._modules_lock:
            es._module_cache.clear()
        svc = es.EmailService()
        try:
            svc._load_modules(True, False)
        except RuntimeError as exc:
            assert "0 modules" in str(exc) or "0 validators" in str(exc)
        else:
            raise AssertionError("empty registry must raise, not scan 0/0")
        finally:
            with es._modules_lock:
                es._module_cache.clear()

    def test_db_health_handles_sites_list(self, monkeypatch):
        from types import SimpleNamespace

        import maigret.checking as checking

        from services.sherlock_service import SherlockService

        async def fake_self_check(db, site_data, *args, **kwargs):
            return {
                "results": [
                    {"site_name": "GoodSite", "issues": [], "recommendations": []},
                    {
                        "site_name": "BadSite",
                        "issues": ["dead endpoint"],
                        "recommendations": [],
                    },
                ]
            }

        monkeypatch.setattr(checking, "self_check", fake_self_check)
        svc = SherlockService()
        # On-device shape: sites is a LIST (the '.values()' crash).
        svc._db = SimpleNamespace(
            sites=[
                SimpleNamespace(name="GoodSite", disabled=False),
                SimpleNamespace(name="BadSite", disabled=False),
                SimpleNamespace(name="OffSite", disabled=True),
            ]
        )
        summary = asyncio.run(svc.run_db_health(sample_size=10))
        assert "error" not in summary, summary
        assert summary["sample"] == 2  # disabled excluded
        assert summary["flagged"] == 1
        assert summary["unhealthy"] == ["BadSite"]

    def test_banner_finishing_and_followup(self):
        from components.active_scan_banner import ActiveScanBanner
        from tests.flet_tree import walk

        def texts_of(control):
            return [
                c.value
                for c in walk(control)
                if hasattr(c, "value") and isinstance(c.value, str)
            ]

        finishing = ActiveScanBanner(
            target_query="target",
            search_mode="username",
            checked=5174,
            total=5174,
            finishing=True,
        )
        assert any("Finishing" in t for t in texts_of(finishing))
        running = ActiveScanBanner(
            target_query="target", search_mode="username", checked=10, total=100
        )
        assert any("10/100" in t for t in texts_of(running))

    def test_banner_stays_initializing_until_first_check(self):
        import flet as ft

        from components.active_scan_banner import ActiveScanBanner
        from tests.flet_tree import walk

        waiting = ActiveScanBanner(
            target_query="target",
            search_mode="username",
            checked=0,
            total=32085,
        )
        texts = [
            c.value
            for c in walk(waiting)
            if hasattr(c, "value") and isinstance(c.value, str)
        ]
        assert "Initializing..." in texts
        assert not any("0/32085" in t for t in texts)
        bars = [c for c in walk(waiting) if isinstance(c, ft.ProgressBar)]
        assert bars and bars[0].value is None

        first = ActiveScanBanner(
            target_query="target", search_mode="username", checked=1, total=100
        )
        texts = [
            c.value
            for c in walk(first)
            if hasattr(c, "value") and isinstance(c.value, str)
        ]
        assert any("1/100" in t for t in texts)
        bars = [c for c in walk(first) if isinstance(c, ft.ProgressBar)]
        assert bars and bars[0].value == 1 / 100
