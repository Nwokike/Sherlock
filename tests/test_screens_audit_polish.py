"""Comprehensive tests for Screen-by-Screen audit polish, engine synchronization, and modern UI controls."""

import flet as ft
from flet.components.component import Component, Renderer

from components.active_scan_banner import ActiveScans
from core.constants import MODE_EMAIL, MODE_PHONE, MODE_USERNAME
from core.state import state
from screens.history_screen import HistoryScreen
from screens.home_screen import (
    HomeScreen,
    _features_username,
    _steps_email,
    _steps_username,
)
from screens.onboarding_screen import _SLIDES, OnboardingScreen
from screens.results_screen import ResultsScreen
from screens.settings_screen import SettingsScreen
from screens.sites_screen import SitesScreen
from services.email_service import EmailSearchProgress
from services.phone_service import (
    PhoneMetadata,
    PhoneResult,
    PhoneSearchProgress,
    build_metadata,
)
from services.sherlock_service import SearchProgress, SiteResult
from state.app_state import AppStateCtx
from state.controller_ctx import ControllerMethods, ControllerMethodsCtx


def _mount_screen(comp_fn):
    methods = ControllerMethods()
    renderer = Renderer()
    root_comp = renderer.render(
        lambda: ControllerMethodsCtx(methods, lambda: AppStateCtx(state, comp_fn))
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
            for ch in getattr(node, "controls", None) or []:
                yield from expand(ch)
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
                "segments",
            ):
                val = getattr(node, attr, None)
                if val is not None:
                    yield from expand(val)

    return list(expand(root_comp))


def _extract_texts(nodes) -> list[str]:
    return [str(n.value) for n in nodes if hasattr(n, "value") and n.value is not None]


# ── 1. OnboardingScreen Tests ──────────────────────────────────────────


def test_onboarding_slide_copy_and_disclaimer():
    slide3 = _SLIDES[2]
    assert "PDF dossiers" in slide3["body"]
    assert "XMind mind maps" in slide3["body"]
    assert "Excel" not in slide3["body"]

    nodes = _mount_screen(lambda: OnboardingScreen())
    texts = _extract_texts(nodes)
    assert any("responsible OSINT use" in t for t in texts)
    assert any("Terms of Service" in t for t in texts)


# ── 2. HomeScreen Tests ────────────────────────────────────────────────


def test_home_screen_features_copy_and_quick_chips():
    # Username mode chips
    state.search_mode = MODE_USERNAME
    state.scan_depth = "all"
    state.nsfw_enabled = True
    state.recursive_search = False
    state.ignore_exclusions = False
    state.sites_total = 10335

    nodes = _mount_screen(lambda: HomeScreen())
    texts = _extract_texts(nodes)

    assert any("PDF dossiers" in t for t in texts)
    assert any("XMind mind maps" in t for t in texts)
    # Counts come from the live DB, not a hardcoded "5.2k".
    assert any("Scope: All 10,335" in t for t in texts)
    assert any("Hunt Across 10,335 Networks" in t for t in texts)
    assert any("Adult (porn): ON" in t for t in texts)
    assert any("Recursive: OFF" in t for t in texts)
    assert any("Disabled Sites: OFF" in t for t in texts)

    # Email mode chips
    state.search_mode = MODE_EMAIL
    state.email_fingerprint = "auto"
    state.email_allow_loud = False

    nodes_email = _mount_screen(lambda: HomeScreen())
    texts_email = _extract_texts(nodes_email)
    assert any("TLS: Auto (device class)" in t for t in texts_email)
    assert any("Loud checks: OFF" in t for t in texts_email)
    assert any("Timeout" in t for t in texts_email)
    assert any("Concurrency:" in t for t in texts_email)


# ── 3. ResultsScreen Tests ─────────────────────────────────────────────


def test_active_scans_stacks_both_live_modes():
    state.username_searching = True
    state.email_searching = True
    state.is_searching = True
    state.current_username = "alice"
    state.email_current = "a@b.co"
    state.username_progress = SearchProgress(
        username="alice", total_sites=100, checked_sites=5, is_running=True
    )
    state.email_progress = EmailSearchProgress(
        email="a@b.co", total_modules=181, checked_modules=10, is_running=True
    )
    nodes = _mount_screen(lambda: ActiveScans())
    texts = _extract_texts(nodes)
    assert any("alice" in text for text in texts)
    assert any("a@b.co" in text for text in texts)


def test_results_screen_stable_stat_cards():
    state.reset_search()
    state.search_mode = MODE_USERNAME
    state.current_username = "alice"

    found_site = SiteResult(
        site_name="GitHub",
        url_user="https://github.com/alice",
        url_main="https://github.com",
        status="Claimed",
        http_status="200",
        query_time=0.4,
        tags=["coding"],
    )
    not_found_site = SiteResult(
        site_name="Reddit",
        url_user=None,
        url_main="https://reddit.com",
        status="Available",
        http_status="404",
        query_time=0.2,
        tags=["social"],
    )

    prog = SearchProgress(
        username="alice",
        total_sites=5203,
        checked_sites=2,
        found=[found_site],
        not_found=[not_found_site],
        errors=[],
        is_running=False,
    )
    state.search_progress = prog

    nodes = _mount_screen(lambda: ResultsScreen())
    texts = _extract_texts(nodes)
    # Stat cards should reflect 1 found, 1 not found, 5203 total
    assert "1" in texts
    assert "5203" in texts


def test_results_progress_stays_initializing_until_first_check():
    state.reset_search()
    state.search_mode = MODE_USERNAME
    state.current_username = "alice"
    state.username_searching = True
    state.username_progress = SearchProgress(
        username="alice", total_sites=32085, checked_sites=0, is_running=True
    )
    try:
        nodes = _mount_screen(lambda: ResultsScreen())
        texts = _extract_texts(nodes)
        assert "Initializing..." in texts
        assert not any("Checking 0/" in t for t in texts)
        bars = [n for n in nodes if isinstance(n, ft.ProgressBar)]
        assert bars and bars[0].value is None

        state.username_progress = SearchProgress(
            username="alice", total_sites=32085, checked_sites=1, is_running=True
        )
        nodes = _mount_screen(lambda: ResultsScreen())
        texts = _extract_texts(nodes)
        assert "Initializing..." not in texts
        assert any(t.startswith("Checking 1/32085 sites") for t in texts)
        bars = [n for n in nodes if isinstance(n, ft.ProgressBar)]
        assert bars and bars[0].value == 1 / 32085
    finally:
        state.username_searching = False
        state.reset_search()


def test_phone_and_email_progress_stay_initializing_at_zero():
    state.reset_search()
    state.search_mode = MODE_PHONE
    state.phone_current = "+2348031234567"
    state.phone_searching = True
    phone = PhoneSearchProgress("+2348031234567", "NG")
    phone.metadata = build_metadata("+2348031234567")
    phone.total = 5
    phone.checked = 0
    phone.is_running = True
    state.phone_progress = phone
    try:
        texts = _extract_texts(_mount_screen(lambda: ResultsScreen()))
        assert "Initializing..." in texts
        assert not any("Checking 0/" in t for t in texts)

        phone.checked = 1
        texts = _extract_texts(_mount_screen(lambda: ResultsScreen()))
        assert "Initializing..." not in texts
        assert any(t.startswith("Checking 1/5 platforms") for t in texts)

        state.search_mode = MODE_EMAIL
        state.email_current = "a@b.co"
        state.email_searching = True
        state.email_progress = EmailSearchProgress(
            email="a@b.co", total_modules=169, checked_modules=0, is_running=True
        )
        texts = _extract_texts(_mount_screen(lambda: ResultsScreen()))
        assert "Initializing..." in texts
        assert not any("Checking 0/" in t for t in texts)
    finally:
        state.phone_searching = False
        state.email_searching = False
        state.reset_search()


# ── 4. SettingsScreen Tests ────────────────────────────────────────────


def test_settings_screen_all_engine_parameters_and_segmented_enrichment():
    state.enrichment_mode = "full"
    nodes = _mount_screen(lambda: SettingsScreen())
    texts = _extract_texts(nodes)

    # The About card reports the runtime version/build (package info when
    # available, build constants in tests).
    expected_version_str = (
        f"Version {state.app_version} · build {state.app_build}"
    )
    assert any(expected_version_str in t for t in texts)
    # Kiri family rows (Proot/Asase shape).
    assert any("onyeka@kiri.ng" in t for t in texts)
    assert any("Rate 5 stars" in t for t in texts)
    assert any("More apps from Kiri" in t for t in texts)
    assert any("Colab, KTV Player, Proot Distro and more" in t for t in texts)
    assert not any("Colab, Shell" in t for t in texts)

    # Check Email parameters — every control maps to a UserScanner option.
    assert not any("Detection Method Filter" in t for t in texts)
    assert not any("Adobe probe" in t for t in texts)
    assert any("TLS Fingerprint" in t for t in texts)
    assert any("Retry Blocked Checks" in t for t in texts)
    assert any("Email Concurrency" in t for t in texts)
    assert any("Loud Checks" in t for t in texts)
    assert any("Retry Blocked Checks" in t for t in texts)
    assert any("Review Pivots After Email" in t for t in texts)
    assert any("Pivot Links" in t for t in texts)
    assert any("Pivot Emails" in t for t in texts)
    assert any("Profile Photos in Email PDF" in t for t in texts)
    # Categories/modules are tappable pickers, not comma-separated text.
    fields = [n for n in nodes if isinstance(n, ft.TextField)]
    assert any(
        f.label == "Email Categories" and f.read_only is True for f in fields
    )
    assert any(
        f.label == "Only Email Modules" and f.read_only is True for f in fields
    )

    # Check Maigret scan parameters
    assert any("Recursive OSINT Search" in t for t in texts)
    assert any("Profile Data Extraction" in t for t in texts)
    assert any("Include Adult Sites" in t for t in texts)
    assert any("Include Disabled Sites" in t for t in texts)
    assert any("Request Retries" in t for t in texts)
    assert any("DNS Resolver Mode" in t for t in texts)
    assert any("Network Concurrency" in t for t in texts)

    # Check Enrichment SegmentedButton options rendered
    assert any("Basic" in t for t in texts)
    assert any("Full" in t for t in texts)


# ── 5. SitesScreen Tests ───────────────────────────────────────────────


def test_sites_screen_category_chips_and_empty_state():
    state.sites_cache = ["GitHub", "Twitter", "Reddit"]
    state.sites_tags_map = {
        "GitHub": ["coding"],
        "Twitter": ["social"],
        "Reddit": ["social"],
    }
    state.sites_total = 3
    # The chip row is generated from the live tag census, not a fixed list.
    state.sites_all_tags = [("social", 2), ("coding", 1)]
    state.sites_version += 1

    nodes = _mount_screen(lambda: SitesScreen())
    texts = _extract_texts(nodes)

    assert any("All Networks" in t for t in texts)
    assert any("Social (2)" in t for t in texts)
    assert any("Coding (1)" in t for t in texts)


def test_sites_screen_renders_the_10k_list_in_chunks():
    state.sites_cache = [f"Site{i:04d}" for i in range(300)]
    state.sites_tags_map = {}
    state.sites_total = 300
    state.sites_all_tags = []
    state.sites_version += 1

    nodes = _mount_screen(lambda: SitesScreen())
    texts = _extract_texts(nodes)
    assert any("Showing 150 of 300 networks" in t for t in texts)
    # Exactly the first chunk is materialized, not all 300 rows.
    assert any("Site0000" in t for t in texts)
    assert not any("Site0299" in t for t in texts)


# ── 6. HistoryScreen Tests ─────────────────────────────────────────────


def test_history_screen_render():
    state.history = [
        {
            "query": "torvalds",
            "mode": MODE_USERNAME,
            "found": 42,
            "total": 5203,
            "timestamp": "2026-09-01 12:00",
        },
        {
            "query": "user@example.com",
            "mode": MODE_EMAIL,
            "found": 5,
            "total": 121,
            "timestamp": "2026-09-01 11:30",
        },
    ]

    nodes = _mount_screen(lambda: HistoryScreen())
    texts = _extract_texts(nodes)

    assert any("torvalds" in t for t in texts)
    assert any("user@example.com" in t for t in texts)
    assert any("42/5203 matches" in t for t in texts)


# ── 7. Results sorting + recursive outcome ─────────────────────────────


def _set_results_state(found):
    state.search_mode = MODE_USERNAME
    state.is_searching = False
    state.search_progress = SearchProgress(
        username="alice",
        total_sites=len(found),
        checked_sites=len(found),
        found=found,
        is_running=False,
    )
    state.recursive_search = True
    state.recursive_targets = 0
    state.recursive_new_ids = ()
    state.recursive_candidates = []
    state.sort_results_az = True


def _first_index(texts, needle):
    return next(i for i, text in enumerate(texts) if needle in text)


def test_results_sort_toggle_controls_order():
    found = [
        SiteResult("Zulu", "https://z", "https://z/alice", "Claimed", "200"),
        SiteResult("Alpha", "https://a", "https://a/alice", "Claimed", "200"),
    ]
    _set_results_state(found)
    state.sort_results_az = True
    texts = _extract_texts(_mount_screen(lambda: ResultsScreen()))
    assert _first_index(texts, "Alpha") < _first_index(texts, "Zulu")

    state.sort_results_az = False
    texts = _extract_texts(_mount_screen(lambda: ResultsScreen()))
    # Maigret's arrival order is preserved when sorting is off.
    assert _first_index(texts, "Zulu") < _first_index(texts, "Alpha")
    state.sort_results_az = True


def test_results_list_renders_in_chunks():
    found = [
        SiteResult(f"Site{i:04d}", "https://x", f"https://x/{i}", "Claimed", "200")
        for i in range(300)
    ]
    _set_results_state(found)
    texts = _extract_texts(_mount_screen(lambda: ResultsScreen()))
    assert any("Showing 150 of 300 results" in text for text in texts)
    assert any("Site0000" in text for text in texts)
    assert not any("Site0299" in text for text in texts)


def test_results_report_recursive_outcome():
    _set_results_state(
        [SiteResult("Alpha", "https://a", "https://a/alice", "Claimed", "200")]
    )
    texts = _extract_texts(_mount_screen(lambda: ResultsScreen()))
    assert any("Recursive: no new IDs found in this scan" in text for text in texts)

    state.recursive_targets = 2
    state.recursive_new_ids = ("bob", "carol")
    state.recursive_candidates = [
        {"value": "bob", "id_type": "username"},
        {"value": "carol", "id_type": "username"},
    ]
    nodes = _mount_screen(lambda: ResultsScreen())
    texts = _extract_texts(nodes)
    assert any("2 discovered ID(s) ready to review" in text for text in texts)
    assert any(getattr(node, "content", None) == "Review" for node in nodes)
    state.recursive_candidates = []


def test_zero_platform_counts_read_naturally():
    assert _features_username(0)[0]["title"] == "Hunt Across Social Networks"
    assert "every platform" in _steps_username(0)[1][2]
    assert "every platform" in _steps_email(0)[1][2]
    assert "Every Networks" not in _features_username(0)[0]["title"]


def test_home_header_names_the_three_modes():
    texts = _extract_texts(_mount_screen(lambda: HomeScreen()))
    assert "Username, Email & Phone OSINT" in texts


def test_email_results_still_offer_export():
    from types import SimpleNamespace

    from app_shell import _build_appbar
    from services.email_service import EmailSearchProgress

    state.search_mode = MODE_EMAIL
    state.search_progress = EmailSearchProgress(email="a@b.co", is_running=False)
    try:
        bar = _build_appbar(
            "results",
            0,
            SimpleNamespace(go_home=lambda: None, close_dialog=lambda: None),
        )
        tips = [action.tooltip for action in bar.actions]
        assert "Export" in tips
        # Username-only actions stay out of email mode.
        assert "Copy URLs" not in tips
    finally:
        state.search_mode = MODE_USERNAME
        state.search_progress = None


def test_home_phone_mode_has_phone_workflow():
    state.search_mode = MODE_PHONE
    state.phone_region = "NG"
    state.phone_timeout = 15
    state.phone_concurrency = 5
    nodes = _mount_screen(lambda: HomeScreen())
    texts = _extract_texts(nodes)
    joined = "\n".join(texts)
    assert "Phone" in joined
    assert "BETA" in joined
    assert "Type a phone number with country code" in joined
    assert "Scan Phone" in joined

    # The chips under the search bar are options, not marketing copy.
    chip_labels = [
        node.label.value
        for node in nodes
        if isinstance(node, ft.Chip) and isinstance(node.label, ft.Text)
    ]
    assert "15s Timeout" in chip_labels
    assert "Concurrency: 5" in chip_labels
    assert "Category: All" not in chip_labels
    assert "Modules: All" not in chip_labels
    assert "Loud checks: OFF" not in chip_labels
    assert "phonsint checks" not in chip_labels
    assert "Silent by default" not in chip_labels


def test_phone_settings_expose_region_scope_timeout_and_concurrency():
    state.search_mode = MODE_PHONE
    nodes = _mount_screen(lambda: SettingsScreen())
    texts = _extract_texts(nodes)
    joined = "\n".join(texts)
    assert "PHONE INTELLIGENCE" in joined
    assert "BETA" in joined
    assert "Default Phone Region" in joined
    assert "Phone Check Timeout" in joined
    assert "Phone Concurrency" in joined
    assert "Allow Loud Checks" not in joined
    field_labels = [
        node.label
        for node in nodes
        if isinstance(node, ft.TextField) and node.label
    ]
    assert "Phone Categories" in field_labels
    assert "Only Phone Modules" in field_labels


def test_phone_quick_chips_have_no_scope_or_loud_controls():
    state.search_mode = MODE_PHONE
    nodes = _mount_screen(lambda: HomeScreen())
    chip_labels = [
        node.label.value
        for node in nodes
        if isinstance(node, ft.Chip) and isinstance(node.label, ft.Text)
    ]
    assert chip_labels == ["15s Timeout", "Concurrency: 5"]


def test_phone_results_render_all_statuses():
    metadata = PhoneMetadata(
        raw_input="+2348031234567",
        e164="+2348031234567",
        valid=True,
        possible=True,
        region_code="NG",
        region_name="Nigeria",
        country_code=234,
        national_number=8031234567,
        carrier="MTN",
        timezones=("Africa/Lagos",),
        number_type="mobile",
        national="0803 123 4567",
        international="+234 803 123 4567",
        rfc3966="tel:+234-803-123-4567",
        national_destination_code="803",
        subscriber_number="1234567",
        is_mobile=True,
    )
    progress = PhoneSearchProgress("+2348031234567", "NG")
    progress.metadata = metadata
    progress.total = 4
    progress.checked = 4
    progress.is_running = False
    progress.results = [
        PhoneResult("Facebook", "Social", "Claimed", metadata.e164),
        PhoneResult("Amazon", "Shopping", "Available", metadata.e164),
        PhoneResult("Instagram", "Social", "Error", metadata.e164, reason="blocked"),
        PhoneResult("Zoho", "Crm", "Skipped", metadata.e164, reason="not applicable"),
    ]
    state.search_mode = MODE_PHONE
    state.phone_current = metadata.e164
    state.phone_progress = progress
    state.search_progress = progress
    state.phone_searching = False
    state.is_searching = False

    texts = _extract_texts(_mount_screen(lambda: ResultsScreen()))
    joined = "\n".join(texts)
    assert "+2348031234567" in joined
    assert "Registered" in joined
    assert "Not Registered" in joined
    assert "Skipped" in joined
    assert "Facebook" in joined


def test_active_scans_stacks_phone_banner():
    state.search_mode = MODE_PHONE
    state.phone_searching = True
    state.is_searching = True
    state.phone_current = "+2348031234567"
    progress = PhoneSearchProgress("+2348031234567", "NG")
    progress.total = 5
    progress.checked = 2
    state.phone_progress = progress
    texts = _extract_texts(_mount_screen(lambda: ActiveScans()))
    assert any("+2348031234567" in text for text in texts)


def test_phone_details_use_a_phone_dossier(fake_page):
    from components.profile_detail_dialog import show_profile_detail_dialog

    metadata = build_metadata("+2348031234567")
    show_profile_detail_dialog(
        page=fake_page,
        site_name="Facebook",
        status="Claimed",
        mode="phone",
        target_query=metadata.e164,
        url_main="https://www.facebook.com",
        others={"category": "Social", "media": {}, "reason": "", "name": "Ada"},
        phone_metadata=metadata,
    )

    assert fake_page._dialogs
    dialog = fake_page._dialogs[0]
    assert dialog.title.value == "Phone Check Dossier"
    hero = dialog.content.content.controls[0]
    assert hero.controls[-1].content.value == "Registered"
    assert hero.controls[1].controls[0].controls[0].value == "Ada"


def test_settings_ai_card_is_live_router_and_all_tiers():
    state.ai_router_status = "ready"
    state.ai_router_port = 8083
    state.ai_router_url = "http://127.0.0.1:8083/v1"
    state.ai_model = "tiny-model"
    state.ai_model_rows = [
        {
            "id": "tiny-model",
            "tier": "low",
            "latency_ms": 210,
            "status": "active",
            "label": "tiny-model · low · 210ms",
        }
    ]
    texts = _extract_texts(_mount_screen(lambda: SettingsScreen()))
    joined = "\n".join(texts)
    assert "LM Router" in joined
    assert "Running on 127.0.0.1:8083" in joined
    assert "What it does" in joined
    assert "tiny-model" in joined
    # Router-only: no external endpoint fields and no manual start button.
    assert "API Key" not in joined
    assert "Base URL" not in joined
    assert "Start router" not in joined
