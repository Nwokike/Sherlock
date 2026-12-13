"""Multi-select settings fields and email defaults."""

from __future__ import annotations


def test_pivot_review_is_on_by_default():
    from core.state import AppState

    assert AppState.email_cross_scan is True


def test_multi_select_field_summarizes_empty_and_selected():
    from components.multi_select_field import multi_select_field

    field = multi_select_field(
        title="Email Categories",
        options=["Dev", "Social"],
        selected=[],
        on_apply=lambda _values: None,
        empty_label="All categories (2)",
    )
    assert field.value == "All categories (2)"
    assert field.read_only is True

    selected = multi_select_field(
        title="Email Categories",
        options=["Dev", "Social", "Shopping"],
        selected=["Dev", "Social"],
        on_apply=lambda _values: None,
    )
    assert selected.value.startswith("2 selected")
    assert "Dev" in selected.value and "Social" in selected.value


def test_multi_select_options_are_real_installed_names():
    from components.multi_select_field import multi_select_field
    from services import user_scanner_email as us

    categories = us.category_names(True, False)
    modules = us.module_names(True, False)
    field = multi_select_field(
        title="Only Email Modules",
        options=modules,
        selected=[],
        on_apply=lambda _values: None,
        searchable=True,
        empty_label=f"All active validators ({len(modules)})",
    )
    assert "womanlog" in modules
    assert field.value == f"All active validators ({len(modules)})"
    assert "Women Health" in categories


def test_multi_select_tap_toggles_and_applies():
    from types import SimpleNamespace

    import flet as ft

    from components.multi_select_field import multi_select_field
    from tests.flet_tree import walk

    applied: list[list[str]] = []
    field = multi_select_field(
        title="Email Categories",
        options=["Dev", "Social", "Shopping"],
        selected=["Dev"],
        on_apply=applied.append,
        searchable=True,
    )

    class _Page:
        def __init__(self):
            self.dialog = None

        def show_dialog(self, dialog):
            self.dialog = dialog

        def pop_dialog(self):
            self.dialog = None

    page = _Page()
    field.on_click(SimpleNamespace(page=page))
    sheet = page.dialog
    assert isinstance(sheet, ft.BottomSheet)

    boxes = [node for node in walk(sheet) if isinstance(node, ft.Checkbox)]
    assert {box.label for box in boxes} == {"Dev", "Social", "Shopping"}
    social = next(box for box in boxes if box.label == "Social")
    social.value = True
    social.on_change(SimpleNamespace(control=social))

    done = next(
        node
        for node in walk(sheet)
        if isinstance(node, ft.FilledButton)
        and isinstance(node.content, str)
        and node.content == "Done"
    )
    done.on_click(None)
    assert applied == [["Dev", "Social"]]
    assert page.dialog is None
