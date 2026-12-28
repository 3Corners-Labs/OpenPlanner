"""The style sheets stay one system: tokens, not values of their own (ADR 0161).

A colour, a size or an override that one component sets for itself escapes every rule that is kept
in one place: the contrast rules of the themes, dark, more contrast, forced colours. These rules
hold for every style sheet of the application and the widget, so no page needs its own test. The
public website has its own look and its own style sheet, and is not held here.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "app" / "web" / "static"
WIDGET = ROOT / "widget" / "src" / "styles.css"
SHEETS = [*sorted(STATIC.glob("*.css")), WIDGET]

COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?|oklch)\(")
DECLARATION = re.compile(r"(?:^|[;{])\s*(--)?([\w-]+)\s*:([^;{}]*)")
FALLBACK = re.compile(r"var\(\s*--[\w-]+\s*,[^()]*\)")
SIZE = re.compile(r"^[\d.]+(?:rem|px|em)$")

FONT_SIZES = {
    *("0.72rem", "0.8rem", "0.85rem", "0.875rem", "0.9rem", "0.95rem", "1rem", "1.05rem"),
    *("1.1rem", "1.15rem", "1.25rem", "1.5rem", "1.75rem", "10px", "11px", "16px"),
}
"""The fixed text sizes of the portal. More than it needs: take one from here, never add one. The
sizes in px are those of the charts, whose drawing scales as a whole."""


def _read(sheet: Path) -> str:
    """Return the style sheet without its comments."""
    return re.sub(r"/\*.*?\*/", "", sheet.read_text(), flags=re.S)


def _declarations(css: str) -> list[tuple[str, str]]:
    """Return every declaration that is not a token, as property and value."""
    return [(m[2], m[3].strip()) for m in DECLARATION.finditer(css) if not m[1]]


@pytest.mark.parametrize("sheet", SHEETS, ids=lambda p: p.name)
def test_colours_are_tokens(sheet: Path) -> None:
    own = [
        f"{name}: {value}"
        for name, value in _declarations(_read(sheet))
        if COLOUR.search(FALLBACK.sub("", value))
    ]

    assert own == [], "use a token, or add one at the top of the style sheet"


def test_every_token_that_is_used_exists() -> None:
    css = {sheet: _read(sheet) for sheet in SHEETS}
    defined = {t for text in css.values() for t in re.findall(r"(--[\w-]+)\s*:", text)}
    missing = {
        f"{sheet.name}: {token}"
        for sheet, text in css.items()
        for token in re.findall(r"var\(\s*(--[\w-]+)\s*\)", text)
        if token not in defined
    }

    assert missing == set()


@pytest.mark.parametrize("sheet", SHEETS, ids=lambda p: p.name)
def test_nothing_wins_from_the_settings_of_the_person(sheet: Path) -> None:
    """EN 301 549 clause 9.7: a person's own colours and text settings win from ours."""
    css = _read(sheet)

    assert "!important" not in css
    assert "forced-color-adjust" not in css


@pytest.mark.parametrize("sheet", SHEETS, ids=lambda p: p.name)
def test_motion_is_only_for_who_did_not_ask_for_less(sheet: Path) -> None:
    """Motion is added for the rest, never taken away: a forgotten exception then moves nothing."""
    allowed = re.compile(
        r"@media \(prefers-reduced-motion: no-preference\) \{.*?^\}", re.DOTALL | re.MULTILINE
    )
    outside = [
        f"{name}: {value}"
        for name, value in _declarations(allowed.sub("", _read(sheet)))
        if name.startswith(("animation", "transition")) or value == "smooth"
    ]

    assert outside == []


def test_a_grid_that_fills_its_width_also_fits_a_narrow_box() -> None:
    """A track of 16rem is wider than a card at 320 px: its fields then run through the padding."""
    tracks = [
        value
        for sheet in SHEETS
        for _, value in _declarations(_read(sheet))
        if re.search(r"auto-fi(?:t|ll), minmax\((?!min\(100%, )", value)
    ]

    assert tracks == []


# Names in the templates without a rule: hooks for a script or a test, or names left over. The list
# only gets shorter: a form with a name that no sheet knows looks fine in the code and has no
# layout.
WITHOUT_RULE = {
    "admin--kiosk",
    "agenda-table",
    "agenda-week",
    "brand-mark",
    "calendar",
    "call-bar__devices",
    "call-devices__self",
    "call-echo",
    "call-needs",
    "call-notices",
    "chart__bar",
    "contact-block",
    "contact-block__heading",
    "data-table__row--problem",
    "flow-choice",
    "layout-list__title",
    "legend__swatch--free",
    "report-export",
    "setting--error",
    "settings-group",
    "settings-topic",
    "subject-choice",
    "wb__fragment",
    "week-zone",
    "widget-alert",
}


def test_a_class_in_a_template_has_a_rule() -> None:
    known = {name for sheet in SHEETS for name in re.findall(r"\.([a-zA-Z][\w-]*)", _read(sheet))}
    used = set()
    for template in STATIC.parents[1].rglob("*.html"):
        text = re.sub(r"\{#.*?#\}", "", template.read_text(encoding="utf-8"), flags=re.DOTALL)
        text = re.sub(r"\{%.*?%\}", " ", text, flags=re.DOTALL)
        text = re.sub(r"\{\{.*?\}\}", "{}", text, flags=re.DOTALL)
        for value in re.findall(r'class="([^"]*)"', text):
            # A name with a value in it (`chip--{{ tone }}`) is decided at run time.
            used |= {name for name in value.split() if "{}" not in name}

    assert used - known - WITHOUT_RULE == set(), "take a class that has a rule, or write one"
    assert WITHOUT_RULE - (used - known) == set(), "no longer needed: remove it from the list"


def test_the_portal_takes_its_text_sizes_from_the_list() -> None:
    used = {
        value
        for name, value in _declarations(_read(STATIC / "admin.css"))
        if name == "font-size" and SIZE.match(value)
    }

    assert used - FONT_SIZES == set(), "take the nearest size of the list"
    assert FONT_SIZES - used == set(), "no longer used: remove it from the list"


def test_the_widget_starts_from_the_same_values_as_the_booking_page() -> None:
    page = dict(re.findall(r"(--booking-[\w-]+):\s*([^;]+);", _read(STATIC / "site.css"))[::-1])
    defaults = re.findall(r"--_[\w-]+:\s*var\((--booking-[\w-]+),\s*([^;]+)\);", _read(WIDGET))

    def plain(value: str) -> str:
        return re.sub(r"var\(--(?:_|booking-(?:color-)?)([\w-]+)\)", r"\1", value)

    different = {
        token: (value, page[token])
        for token, value in defaults
        if token in page and plain(value) != plain(page[token])
    }

    assert defaults
    assert different == {}
