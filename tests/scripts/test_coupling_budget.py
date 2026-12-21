"""The coupling budget check: what it counts, when it fails and when it only hints (ADR 0127)."""

import json
from pathlib import Path

import pytest

from scripts import coupling_budget as cb

CORE = "app/pkg/core.py"


def _tree(tmp_path: Path) -> Path:
    """Build a tiny ``app/``: ``Thing`` imported three ways, ``status`` a common name.

    ``wire`` calls four different names; ``_hidden`` is private and not measured.
    """
    app = tmp_path / "app"
    (app / "pkg").mkdir(parents=True)
    (app / "pkg" / "core.py").write_text(
        "class Thing:\n    pass\n\n\ndef wire():\n    a()\n    b.c()\n    a()\n    d(e())\n\n\n"
        "def status():\n    pass\n\n\ndef _hidden():\n    pass\n",
        encoding="utf-8",
    )
    (app / "one.py").write_text("from app.pkg.core import Thing\n\nx.status\n", encoding="utf-8")
    (app / "two.py").write_text("from app.pkg import core\n\ny = core.Thing\n", encoding="utf-8")
    (app / "pkg" / "user.py").write_text("from .core import Thing\n", encoding="utf-8")
    (app / "three.py").write_text("status = 1\nThing = 2\n", encoding="utf-8")
    (app / "four.py").write_text(
        "from app.pkg import core\n\nreply = response.Thing\n", encoding="utf-8"
    )
    return tmp_path


def _entry(symbol: str, kind: cb.Kind, ceiling: int, path: str = CORE) -> cb.Entry:
    return cb.Entry(symbol, path, kind, ceiling, "test")


def test_afferent_counts_the_files_that_import_the_symbol(tmp_path: Path) -> None:
    found = cb.measures(_tree(tmp_path))

    # one.py imports it, pkg/user.py imports it relatively, two.py reads it from its imported
    # module; three.py has its own, and four.py reads ``Thing`` of another object.
    assert found["afferent", CORE, "Thing"] == 3
    # ``x.status`` in one.py is another object's attribute, not a use of the function.
    assert found["afferent", CORE, "status"] == 0
    assert not any(symbol == "_hidden" for _, _, symbol in found)


def test_efferent_counts_different_names_called_in_the_body(tmp_path: Path) -> None:
    # a, c (the attribute of b.c), d and e; a called twice counts once.
    assert cb.measures(_tree(tmp_path))["efferent", CORE, "wire"] == 4


def test_a_measure_over_its_ceiling_fails(tmp_path: Path) -> None:
    failures, hints = cb.report(_tree(tmp_path), [_entry("Thing", "afferent", 1)])
    assert len(failures) == 1
    assert "over its ceiling" in failures[0]
    assert hints == []


def test_a_measure_far_under_its_ceiling_only_hints(tmp_path: Path) -> None:
    failures, hints = cb.report(_tree(tmp_path), [_entry("Thing", "afferent", 50)])
    assert failures == []
    assert len(hints) == 1


def test_a_missing_defining_file_fails(tmp_path: Path) -> None:
    entry = _entry("Thing", "afferent", 5, path="app/gone.py")
    failures, _ = cb.report(_tree(tmp_path), [entry])
    assert failures == ["Thing: not found in app/gone.py"]


def test_main_reports_an_unusable_budget_file_without_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "budget.json"
    bad.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(cb, "BUDGET_FILE", bad)
    assert cb.main(["--root", str(tmp_path)]) == 1
    assert "unusable" in capsys.readouterr().err


def test_a_missing_symbol_fails_instead_of_counting_zero(tmp_path: Path) -> None:
    failures, hints = cb.report(_tree(tmp_path), [_entry("Renamed", "afferent", 5)])
    assert failures == [f"Renamed: not found in {CORE}"]
    assert hints == []


def test_the_budget_file_of_the_repository_loads_and_holds_today(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    failures, _ = cb.report(root, cb.load())
    assert failures == []


@pytest.mark.parametrize(
    "raw",
    [
        {"symbol": "S", "path": "p", "kind": "bogus", "ceiling": 3, "reason": "r"},
        {"symbol": "S", "path": "p", "kind": "afferent", "ceiling": 0, "reason": "r"},
        {"symbol": "S", "path": "p", "kind": "afferent", "ceiling": 3, "reason": " "},
    ],
)
def test_an_entry_needs_a_known_kind_a_ceiling_and_a_reason(
    tmp_path: Path, raw: dict[str, object]
) -> None:
    file = tmp_path / "budget.json"
    file.write_text(json.dumps({"symbols": [raw]}), encoding="utf-8")
    with pytest.raises(ValueError, match="bad budget entry"):
        cb.load(file)


def test_the_hotspots_are_the_highest_of_each_measure_in_a_stable_order() -> None:
    found = {
        ("afferent", "app/a.py", "A"): 3,
        ("afferent", "app/b.py", "B"): 9,
        ("afferent", "app/c.py", "C"): 3,
        ("efferent", "app/a.py", "A"): 1,
    }

    ranked = cb.hotspots(found, top=2)

    assert [h.symbol for h in ranked["afferent"]] == ["B", "A"]
    assert [(h.symbol, h.value) for h in ranked["efferent"]] == [("A", 1)]


def test_without_an_app_tree_nothing_is_measured(tmp_path: Path) -> None:
    assert cb.measures(tmp_path) == {}
