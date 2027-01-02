"""Maigret 0.6.8 confidence propagation: mapping → UI → cache → exports."""

from __future__ import annotations

import asyncio
import json
import zipfile
from types import SimpleNamespace

import flet as ft
import pytest

from app_shell import (
    _report_enrichments,
    _username_csv_bytes,
    _username_json_bytes,
)
from components.confidence_badge import (
    CONFIDENCE_CAVEAT,
    show_confidence_help,
)
from components.profile_detail_dialog import show_profile_detail_dialog
from components.result_card import ResultCard
from core.constants import MODE_USERNAME
from core.state import state
from main import AppController
from services import report_service
from services.report_service import (
    _confidence_label,
    generate_html_report,
    generate_markdown_report,
    generate_pdf_dossier,
    generate_xmind_case,
)
from services.sherlock_service import (
    SearchProgress,
    SiteResult,
    _MaigretQueryNotify,
)
from tests.flet_tree import walk_texts


def _claimed(confidence: str = "high", *, extra: dict | None = None) -> SiteResult:
    return SiteResult(
        site_name="GitHub",
        url_main="https://github.com",
        url_user="https://github.com/alice",
        status="Claimed",
        http_status="200",
        query_time=1.2,
        tags=["coding"],
        confidence=confidence,
        extra=dict(extra or {}),
    )


def _iter_controls(node):
    if node is None:
        return
    yield node
    for attr in ("controls", "content", "actions", "leading", "trailing"):
        value = getattr(node, attr, None)
        if isinstance(value, (list, tuple)):
            for item in value:
                yield from _iter_controls(item)
        elif value is not None and not isinstance(value, (str, int, float, bool)):
            yield from _iter_controls(value)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("high", "high"),
        ("MEDIUM", "medium"),
        (" low ", "low"),
        (None, ""),
        ("", ""),
    ],
)
def test_query_notify_maps_confidence(raw, expected):
    progress = SearchProgress(username="u", total_sites=1)
    notify = _MaigretQueryNotify(
        total=1,
        cancel_event=asyncio.Event(),
        progress=progress,
    )
    result = SimpleNamespace(
        username="u",
        site_name="GitHub",
        site_url_user="https://github.com/u",
        status=SimpleNamespace(name="CLAIMED"),
        query_time=0.2,
        context=None,
        tags=["coding"],
        ids_data=None,
        error=None,
        keywords=[],
        keyword_match_status=None,
        confidence=raw,
    )
    notify.update(result)
    found = progress.found[0]
    assert found.confidence == expected
    if expected:
        assert found.extra["confidence"] == expected
    else:
        assert "confidence" not in found.extra


@pytest.mark.parametrize(
    ("level", "summary"),
    [
        ("high", "Looks like a real profile"),
        ("medium", "Probably a real profile"),
        ("low", "Unverified — check manually"),
    ],
)
def test_result_card_shows_labelled_confidence_badge_for_claimed_only(level, summary):
    claimed = ResultCard(
        site_name="GitHub",
        status="Claimed",
        url_user="https://github.com/alice",
        confidence=level,
    )
    texts = [t.value for t in walk_texts(claimed)]
    assert "CONFIDENCE" in texts
    assert level.upper() in texts
    # Direct ResultCard calls keep the status chip unless the screen hides it.
    assert "Claimed" in texts
    tooltips = [
        str(getattr(control, "tooltip", "") or "")
        for control in _iter_controls(claimed)
    ]
    assert any(
        f"{level.title()} confidence — {summary}" in tip for tip in tooltips
    )

    hidden_status = ResultCard(
        site_name="GitHub",
        status="Claimed",
        confidence=level,
        show_status=False,
    )
    hidden_texts = [t.value for t in walk_texts(hidden_status)]
    assert "Claimed" not in hidden_texts
    assert "CONFIDENCE" in hidden_texts

    available = ResultCard(
        site_name="GitHub",
        status="Available",
        confidence=level,
    )
    available_texts = [t.value for t in walk_texts(available)]
    assert "CONFIDENCE" not in available_texts
    assert level.upper() not in available_texts


def test_confidence_help_dialog_explains_all_levels_and_caveats():
    class MockPage:
        def __init__(self):
            self.platform = ft.PagePlatform.ANDROID
            self.width = 390
            self.dialog = None

        def show_dialog(self, dlg):
            self.dialog = dlg

        def pop_dialog(self):
            self.dialog = None

    page = MockPage()
    show_confidence_help(page)
    assert isinstance(page.dialog, ft.AlertDialog)
    texts = [str(t.value) for t in walk_texts(page.dialog) if t.value is not None]
    joined = "\n".join(texts)
    assert "Confidence levels" in joined
    assert "HIGH" in joined and "MEDIUM" in joined and "LOW" in joined
    assert "Looks like a real profile" in joined
    assert "Probably a real profile" in joined
    assert "Unverified — check manually" in joined
    assert "Low does not mean fake" in joined
    assert CONFIDENCE_CAVEAT in joined
    close = [c for c in _iter_controls(page.dialog) if isinstance(c, ft.TextButton)]
    assert any(getattr(btn.content, "value", btn.content) == "Close" for btn in close)


def test_profile_dossier_renders_confidence_notice():
    class MockPage:
        def __init__(self):
            self.platform = ft.PagePlatform.ANDROID
            self.dialog = None

        def show_dialog(self, dlg):
            self.dialog = dlg

        def pop_dialog(self):
            self.dialog = None

    page = MockPage()
    show_profile_detail_dialog(
        page=page,
        site_name="GitHub",
        status="Claimed",
        mode="username",
        target_query="alice",
        url_user="https://github.com/alice",
        query_time=0.4,
        http_status="200",
        tags=["coding"],
        confidence="high",
        extra={"confidence": "high", "bio": "Builder"},
    )
    assert page.dialog is not None
    texts = [str(t.value) for t in walk_texts(page.dialog) if t.value is not None]
    joined = "\n".join(texts)
    assert "Confidence: High" in joined
    assert "Profile data was extracted" in joined
    assert "not who the person is" in joined


def test_confidence_label_preserves_upstream_and_handles_legacy():
    assert _confidence_label(SimpleNamespace(confidence="HIGH")) == "High"
    assert _confidence_label(SimpleNamespace()) == "—"


def test_markdown_and_html_reports_include_confidence():
    result = _claimed("high")
    md = generate_markdown_report(
        "alice", [result], [], [], {}, 1, 1
    ).decode("utf-8")
    assert "| Platform | Profile URL | Confidence | Time (s) |" in md
    assert "| GitHub | https://github.com/alice | High | 1.20 |" in md

    html = generate_html_report(
        "alice", [result], [], [], {}, 1, 1
    ).decode("utf-8")
    assert "<th>Platform</th><th>Confidence</th><th>Profile URL</th>" in html
    assert "<td>High</td>" in html


def test_pdf_report_table_includes_confidence(monkeypatch):
    captured = []
    original_table = report_service.Table

    def capture_table(data, *args, **kwargs):
        captured.append(data)
        return original_table(data, *args, **kwargs)

    monkeypatch.setattr(report_service, "Table", capture_table)
    pdf = generate_pdf_dossier(
        username="alice",
        found=[_claimed("medium")],
        not_found=[],
        errors=[],
        enrichments={},
        total_sites=1,
        checked_sites=1,
    )
    assert pdf is not None and pdf.startswith(b"%PDF")
    rows = [
        row
        for table in captured
        for row in table
        if isinstance(row, (list, tuple))
        and row
        and str(row[0]) == "GitHub"
    ]
    assert rows
    assert rows[0][1] == "Medium"


def test_xmind_case_includes_confidence_labels(tmp_path):
    out = tmp_path / "case.xmind"
    path = generate_xmind_case(
        username="alice",
        found=[_claimed("high")],
        enrichments={},
        output_path=out,
    )
    assert path is not None and path.exists()
    raw = path.read_bytes()
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            raw = b"\n".join(archive.read(name) for name in archive.namelist())
    assert b"Confidence: High" in raw


def test_json_csv_and_report_metadata_include_confidence():
    progress = SearchProgress(
        username="alice",
        total_sites=1,
        checked_sites=1,
        found=[_claimed("high", extra={"confidence": "high"})],
        is_running=False,
    )
    csv_text = _username_csv_bytes(progress).decode("utf-8")
    assert "confidence" in csv_text.splitlines()[0]
    assert "GitHub" in csv_text and ",high," in csv_text

    payload = json.loads(_username_json_bytes(progress).decode("utf-8"))
    assert payload["found"][0]["confidence"] == "high"

    merged = _report_enrichments(progress, {})
    assert (
        merged["https://github.com/alice"]["scan_metadata"]["confidence"]
        == "High"
    )


def test_history_snapshot_saves_confidence():
    class Page:
        pass

    class Storage:
        def __init__(self):
            self.data = {}

        async def get(self, key):
            return self.data.get(key)

        async def set(self, key, value):
            self.data[key] = value

    controller = AppController(Page())
    controller.storage = Storage()
    state.reset_search()
    state.results_cache.clear()
    state.history = []
    state.enrichments = {}
    state.username_progress = SearchProgress(
        username="alice",
        total_sites=1,
        checked_sites=1,
        found=[_claimed("medium", extra={"confidence": "medium"})],
        not_found=[],
        errors=[],
        is_running=False,
    )
    asyncio.run(
        controller._save_to_history("alice", 1, 1, mode=MODE_USERNAME)
    )
    snapshot = state.get_cached_result(MODE_USERNAME, "alice")
    assert snapshot is not None
    assert snapshot["found"][0]["confidence"] == "medium"


def test_cached_result_restore_reads_confidence_and_handles_legacy(fake_page):
    controller = AppController(fake_page)
    controller._controller_methods = SimpleNamespace(show_results=lambda: None)
    state.results_cache.clear()
    base = {
        "query": "alice",
        "mode": MODE_USERNAME,
        "total": 1,
        "checked": 1,
        "found": [
            {
                "site_name": "GitHub",
                "url_main": "https://github.com",
                "url_user": "https://github.com/alice",
                "status": "Claimed",
                "http_status": "200",
                "query_time": 0.4,
                "tags": ["coding"],
                "confidence": "low",
                "extra": {"confidence": "low"},
            }
        ],
        "not_found": [],
        "errors": [],
    }
    state.set_cached_result(MODE_USERNAME, "alice", base)
    assert controller.open_cached_result("alice", MODE_USERNAME) is True
    assert state.search_progress.found[0].confidence == "low"

    legacy = {
        **base,
        "found": [
            {
                key: value
                for key, value in base["found"][0].items()
                if key not in ("confidence", "extra")
            }
        ],
    }
    state.set_cached_result(MODE_USERNAME, "alice", legacy)
    assert controller.open_cached_result("alice", MODE_USERNAME) is True
    assert state.search_progress.found[0].confidence == ""
