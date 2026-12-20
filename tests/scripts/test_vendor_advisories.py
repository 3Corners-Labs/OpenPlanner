"""The weekly advisory check of the vendored SDK (ADR 0123 point 3, step 2b)."""

import http.client
from pathlib import Path

import pytest

from scripts.vendor_advisories import advisories, main
from tests.support.vendored import write_vendored

FOLDER = "app/web/static/vendor/webex"


def _root(tmp_path: Path, version: str = "3.13.0") -> Path:
    write_vendored(tmp_path / FOLDER, name="webex", version=version)
    return tmp_path


def test_the_query_names_the_npm_package_and_the_pinned_version() -> None:
    asked: list[dict[str, object]] = []

    def ask(query: dict[str, object]) -> dict[str, object]:
        asked.append(query)
        return {}

    assert advisories("webex", "3.13.0", ask) == []
    assert asked == [{"package": {"name": "webex", "ecosystem": "npm"}, "version": "3.13.0"}]


def test_no_advisory_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(_root(tmp_path), lambda _: {}) == 0
    assert "no known advisory" in capsys.readouterr().out


def test_an_advisory_fails_and_is_named(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    answer: dict[str, object] = {"vulns": [{"id": "GHSA-bbbb"}, {"id": "GHSA-aaaa"}]}

    assert main(_root(tmp_path), lambda _: answer) == 1
    assert "GHSA-aaaa, GHSA-bbbb" in capsys.readouterr().err


def test_every_page_of_the_answer_is_read() -> None:
    pages: dict[object, dict[str, object]] = {
        None: {"vulns": [], "next_page_token": "two"},
        "two": {"vulns": [{"id": "GHSA-late"}]},
    }

    def ask(query: dict[str, object]) -> dict[str, object]:
        return pages[query.get("page_token")]

    assert advisories("webex", "3.13.0", ask) == ["GHSA-late"]


def test_an_answer_that_never_ends_is_not_a_pass(tmp_path: Path) -> None:
    assert main(_root(tmp_path), lambda _: {"vulns": [], "next_page_token": "again"}) == 2


def test_a_broken_reply_is_no_answer(tmp_path: Path) -> None:
    def ask(query: dict[str, object]) -> dict[str, object]:
        raise http.client.IncompleteRead(b"")

    assert main(_root(tmp_path), ask) == 2


def test_a_withdrawn_advisory_no_longer_counts(tmp_path: Path) -> None:
    answer: dict[str, object] = {
        "vulns": [{"id": "GHSA-gone", "withdrawn": "2026-12-01T00:00:00Z"}]
    }

    assert main(_root(tmp_path), lambda _: answer) == 0


def _two_packages(tmp_path: Path) -> Path:
    write_vendored(tmp_path / FOLDER, name="webex", version="3.13.0")
    write_vendored(tmp_path / "app/web/static/vendor/other", name="other", version="1.0.0")
    return tmp_path


def test_one_unanswered_question_neither_hides_an_advisory_nor_stops_the_sweep(
    tmp_path: Path,
) -> None:
    asked: list[object] = []

    def ask(query: dict[str, object]) -> dict[str, object]:
        package = query["package"]
        asked.append(package)
        if isinstance(package, dict) and package["name"] == "other":
            raise OSError("unreachable")
        return {"vulns": [{"id": "GHSA-aaaa"}]}

    assert main(_two_packages(tmp_path), ask) == 1
    assert len(asked) == 2


def test_no_answer_is_not_a_pass(tmp_path: Path) -> None:
    def ask(query: dict[str, object]) -> dict[str, object]:
        raise OSError("unreachable")

    assert main(_root(tmp_path), ask) == 2


WRONG_SHAPES: list[object] = [
    {"vulns": "none"},
    {"vulns": ""},
    [],
    {"vulns": [{"summary": "no id"}]},
]


@pytest.mark.parametrize("answer", WRONG_SHAPES)
def test_an_answer_of_the_wrong_shape_is_not_a_pass(tmp_path: Path, answer: object) -> None:
    def ask(query: dict[str, object]) -> dict[str, object]:
        return answer  # type: ignore[return-value]  # the database may answer anything

    assert main(_root(tmp_path), ask) == 2
