"""QTreeWidget helpers: column setup, batched fill and selection."""

from __future__ import annotations

from limpiapro.ui import tree_helpers


def _pump(qapp, rounds=20):
    for _ in range(rounds):
        qapp.processEvents()


def test_make_tree_configures_columns(qapp):
    tree = tree_helpers.make_tree(
        None,
        [("#0", "Name", 200), ("size", "Size", 90, "e"),
         ("date", "Date", 100, "center")],
    )
    assert tree.columnCount() == 3
    assert tree.headerItem().text(0) == "Name"
    assert tree.headerItem().text(1) == "Size"


def test_fill_tree_adds_rows_children_and_metadata(qapp, monkeypatch):
    monkeypatch.setattr(tree_helpers, "app_info", lambda *a, **k: None)
    tree = tree_helpers.make_tree(None, [("#0", "Name", 200),
                                         ("col", "Col", 80)])
    specs = [
        ("Row A", ["1"], {"index": 0, "key": "a", "open": True,
                          "fg": "#ff0000"}),
        ("a", "Child A", ["2"], {"key": "c"}),
        ("Row B", ["3"], {"path": "C:\\x\\b"}),
    ]
    tree_helpers.fill_tree(tree, specs, chunk=10)

    assert tree.topLevelItemCount() == 2
    row_a = tree.topLevelItem(0)
    assert row_a.text(0) == "Row A"
    assert row_a.text(1) == "1"
    assert tree_helpers.item_data(row_a) == 0
    assert row_a.isExpanded() is True
    assert row_a.childCount() == 1
    assert row_a.child(0).text(0) == "Child A"
    row_b = tree.topLevelItem(1)
    assert tree_helpers.item_data(row_b) == "C:\\x\\b"


def test_fill_tree_batches_rows_across_timers(qapp, monkeypatch):
    monkeypatch.setattr(tree_helpers, "app_info", lambda *a, **k: None)
    tree = tree_helpers.make_tree(None, [("#0", "Name", 200)])
    specs = [(f"Row {i}", [], {"index": i}) for i in range(7)]

    tree_helpers.fill_tree(tree, specs, chunk=2)
    # First batch only: the rest arrives on the queued timers.
    assert tree.topLevelItemCount() < 7
    _pump(qapp)

    assert tree.topLevelItemCount() == 7
    assert [tree.topLevelItem(i).text(0) for i in range(7)] == [
        f"Row {i}" for i in range(7)]


def test_fill_tree_with_no_rows_clears(qapp, monkeypatch):
    monkeypatch.setattr(tree_helpers, "app_info", lambda *a, **k: None)
    tree = tree_helpers.make_tree(None, [("#0", "Name", 200)])
    tree_helpers.fill_tree(tree, [("Old", [], {})], chunk=10)
    tree_helpers.fill_tree(tree, [], chunk=10)
    assert tree.topLevelItemCount() == 0


def test_selected_one_and_many(qapp, monkeypatch):
    messages = []
    monkeypatch.setattr(tree_helpers, "app_info",
                        lambda *a, **k: messages.append(a[1]))
    tree = tree_helpers.make_tree(None, [("#0", "Name", 200)])
    data = ["zero", "one", "two"]
    tree_helpers.fill_tree(
        tree,
        [(f"Row {i}", [], {"index": i}) for i in range(3)], chunk=10)
    data_item = tree_helpers.selected_one
    tree.clearSelection()

    # Nothing selected: message + None.
    assert data_item(tree, data) is None
    assert messages[-1] == "info"
    assert tree_helpers.selected_many(tree, data) is None

    tree.topLevelItem(1).setSelected(True)
    assert data_item(tree, data) == "one"
    assert tree_helpers.selected_many(tree, data) == ["one"]

    tree.topLevelItem(2).setSelected(True)
    assert sorted(tree_helpers.selected_many(tree, data)) == ["one", "two"]


def test_selected_one_rejects_invalid_payloads(qapp, monkeypatch):
    messages = []
    monkeypatch.setattr(tree_helpers, "app_info",
                        lambda *a, **k: messages.append(a[1]))
    tree = tree_helpers.make_tree(None, [("#0", "Name", 200)])
    # UserRole holds a path string, not an index.
    tree_helpers.fill_tree(tree, [("Row", [], {"path": "C:\\x"})], chunk=10)
    tree.topLevelItem(0).setSelected(True)

    assert tree_helpers.selected_one(tree, ["zero"]) is None
    assert messages[-1] == "warning"

    assert tree_helpers.item_data(None) is None
