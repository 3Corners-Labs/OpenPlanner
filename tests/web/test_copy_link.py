"""The copy-link island (ADR 0117 point 20, ADR 0118): one custom element, no markup sinks."""

from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "app" / "web" / "static"


def test_the_island_selects_the_field_when_the_clipboard_is_refused() -> None:
    script = (STATIC / "copy-link.js").read_text(encoding="utf-8")

    assert "customElements.define('op-copy-link'" in script
    assert "navigator.clipboard" in script
    assert "field.select()" in script  # the fallback: the address stays selected
    assert "textContent" in script
    assert "innerHTML" not in script


def test_the_island_has_no_words_of_its_own() -> None:
    script = (STATIC / "copy-link.js").read_text(encoding="utf-8")

    assert "dataset.done" in script
    assert "dataset.selected" in script
    assert "'Copied" not in script
    assert "Gekopieerd" not in script


def test_a_second_insertion_does_not_add_a_second_handler() -> None:
    script = (STATIC / "copy-link.js").read_text(encoding="utf-8")

    assert "if (this.ready) return;" in script
    assert script.count("addEventListener") == 1
