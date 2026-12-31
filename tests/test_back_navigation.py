"""Android Back precedence for the single-view shell."""

from __future__ import annotations

from app_shell import _back_action


def test_back_closes_an_open_dialog_first():
    assert (
        _back_action(
            "dashboard", 0, onboarding=False, dialog_open=True
        )
        == "dialog"
    )
    # Dialog precedence holds over subviews and non-home dashboard tabs too.
    assert (
        _back_action("results", 0, onboarding=False, dialog_open=True)
        == "dialog"
    )
    assert (
        _back_action("dashboard", 1, onboarding=False, dialog_open=True)
        == "dialog"
    )


def test_back_leaves_results_and_sites_before_exiting():
    assert (
        _back_action("results", 0, onboarding=False, dialog_open=False)
        == "back"
    )
    assert _back_action("sites", 2, onboarding=False, dialog_open=False) == "back"


def test_back_returns_to_home_tab_on_settings_or_history():
    assert _back_action("dashboard", 2, onboarding=False, dialog_open=False) == "home"
    assert _back_action("dashboard", 1, onboarding=False, dialog_open=False) == "home"


def test_back_exits_only_at_the_dashboard_root_or_onboarding():
    assert _back_action("dashboard", 0, onboarding=False, dialog_open=False) == "exit"
    assert _back_action("dashboard", 0, onboarding=True, dialog_open=False) == "exit"
