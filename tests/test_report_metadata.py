"""Reports must carry the same scan metadata the on-screen dossier shows."""

from __future__ import annotations

from types import SimpleNamespace

from app_shell import _report_enrichments
from services.report_service import generate_markdown_report
from services.sherlock_service import SiteResult


def test_claimed_scan_metadata_reaches_the_report():
    result = SiteResult(
        site_name="GitHub",
        url_main="https://github.com",
        url_user="https://github.com/jane",
        status="Claimed",
        http_status="200",
        extra={"alexa_rank": 5, "site_tags": ["social"]},
        ids_data={"email": "jane@example.com"},
    )
    merged = _report_enrichments(SimpleNamespace(found=[result]), {})

    data = merged["https://github.com/jane"]
    assert data["scan_metadata"]["alexa_rank"] == 5
    assert data["extracted_ids"]["email"] == "jane@example.com"

    report = generate_markdown_report("jane", [result], enrichments=merged)
    assert report is not None
    assert b"Alexa Rank" in report
    assert b"jane@example.com" in report


def test_scan_metadata_alone_reaches_the_report():
    """Parsing-off scans have no ids_data — scan metadata must still render."""
    result = SiteResult(
        site_name="GitHub",
        url_main="https://github.com",
        url_user="https://github.com/jane",
        status="Claimed",
        http_status="200",
        extra={"alexa_rank": 5},
    )
    merged = _report_enrichments(SimpleNamespace(found=[result]), {})
    report = generate_markdown_report("jane", [result], enrichments=merged)
    assert report is not None
    assert b"Alexa Rank" in report


def test_existing_enrichment_fields_are_preserved():
    result = SiteResult(
        site_name="GitHub",
        url_main="https://github.com",
        url_user="https://github.com/jane",
        status="Claimed",
        http_status="200",
        extra={"alexa_rank": 5},
    )
    merged = _report_enrichments(
        SimpleNamespace(found=[result]),
        {"https://github.com/jane": {"fullname": "Jane Doe"}},
    )
    data = merged["https://github.com/jane"]
    assert data["fullname"] == "Jane Doe"
    assert data["scan_metadata"]["alexa_rank"] == 5
