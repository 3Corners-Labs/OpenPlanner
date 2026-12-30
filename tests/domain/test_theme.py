"""Design tokens, cross-token contrast and the theme file (ADR 0041)."""

import pytest

from app.domain.errors import DomainError, ErrorCode
from app.domain.theme import (
    DERIVED,
    MAX_THEME_FILE_BYTES,
    SPECS,
    TOKENS,
    HeaderStyle,
    Theme,
    ThemeFileError,
    contrast,
    normalise,
    parse_theme_file,
    theme_file_text,
)

ACCENT = "#01689B"


def _field(error: pytest.ExceptionInfo[DomainError]) -> str | None:
    assert error.value.code is ErrorCode.INVALID_CONFIGURATION
    return error.value.field


def _line(data: str) -> int:
    with pytest.raises(ThemeFileError) as error:
        parse_theme_file(data.encode())
    assert error.value.field == "theme_file"
    return error.value.line


def test_contrast_is_symmetric_and_follows_wcag() -> None:
    assert contrast("#000000", "#FFFFFF") == pytest.approx(21.0)
    assert contrast("#FFFFFF", "#767676") == pytest.approx(contrast("#767676", "#FFFFFF"))


@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        ("color-text", "#0b0c0c", "#0B0C0C"),
        ("font-size", "18px", "18px"),
        ("font-size", "1.125rem", "1.125rem"),
        ("radius", "0px", "0px"),
        ("max-width", "75rem", "75rem"),
        ("line-height", "1.50", "1.5"),
        ("font-weight-heading", "600", "600"),
        ("shadow", "none", "none"),
        ("font-family", 'Fira Sans,  "Segoe UI", sans-serif', 'Fira Sans, "Segoe UI", sans-serif'),
        ("font-family-heading", "-apple-system, system-ui", "-apple-system, system-ui"),
    ],
)
def test_valid_values_are_normalised(name: str, value: str, expected: str) -> None:
    assert normalise(name, value) == expected


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("color-text", "black"),
        ("color-text", "#000;}"),
        ("font-size", "12px"),  # below 16 px: text never smaller than the browser default
        ("font-size", "2rem"),
        ("font-size", "17pt"),
        ("radius", "-1px"),
        ("max-width", "100vw"),
        ("line-height", "1.2"),
        ("font-weight-heading", "650"),
        ("font-weight-heading", "bold"),
        ("shadow", "0 0 9999px red"),
        ("font-family", 'url("https://evil.example/f.woff2")'),
        ("font-family", "Arial; } body { display: none"),
        ("font-family", "Arial !important"),
        ("font-family", ", ".join(["A"] * 9)),
        ("space-m", "1rem"),  # spacing is not editable
        ("target", "10px"),  # target size is not editable (WCAG 2.5.8)
        ("color-focus", "#FFFFFF"),  # focus colours are fixed
    ],
)
def test_invalid_values_and_tokens_are_refused_with_their_field(name: str, value: str) -> None:
    with pytest.raises(DomainError) as error:
        normalise(name, value)
    assert _field(error) == name.replace("-", "_")


def test_the_default_theme_passes_every_contrast_rule() -> None:
    assert Theme().contrast_failure(ACCENT, ACCENT) is None


def test_every_default_is_a_valid_value_of_its_token() -> None:
    for spec in TOKENS:
        if spec.name != "shadow":
            assert normalise(spec.name, spec.default) == spec.default


@pytest.mark.parametrize(
    ("values", "accent", "blamed"),
    [
        ({"color-text": "#999999"}, ACCENT, "color_text"),
        ({"color-page": "#333333"}, ACCENT, "color_page"),  # text on the page is unreadable
        ({"color-surface": "#5A5A5A"}, ACCENT, "color_surface"),
        ({"color-on-accent": "#000000"}, ACCENT, "color_on_accent"),
        ({"color-border-strong": "#D0D0D0"}, ACCENT, "color_border_strong"),
        ({"color-page": "#E8E8E8"}, "#2B78A8", "accent_color"),  # both changed: foreground
    ],
)
def test_contrast_rules_blame_the_changed_colour(
    values: dict[str, str], accent: str, blamed: str
) -> None:
    assert Theme.of(values).contrast_failure(accent, ACCENT) == blamed


def test_a_yellow_accent_with_dark_text_on_it_still_needs_link_contrast() -> None:
    theme = Theme.of({"color-on-accent": "#000000"})
    assert theme.contrast_failure("#FFBF47", ACCENT) == "accent_color"


def test_a_theme_resolves_defaults_and_overrides() -> None:
    theme = Theme.of({"radius": "0px"})
    assert theme.resolved("radius") == "0px"
    assert theme.resolved("radius-small") == "6px"
    assert theme.resolved("color-error") == "#C22A1E"
    assert theme.get("radius-small") is None


def test_a_theme_file_with_root_and_comments_is_read() -> None:
    parsed = parse_theme_file(
        b"/* Acme Voorbeeld */\n"
        b":root {\n"
        b"  --booking-color-accent: #154273;\n"
        b"  --booking-radius: 0px; /* square */\n"
        b'  --booking-font-family: "Fira Sans", sans-serif\n'
        b"}\n"
    )
    assert parsed.accent == "#154273"
    assert parsed.theme == Theme.of({"radius": "0px", "font-family": '"Fira Sans", sans-serif'})


def test_a_theme_file_without_wrapper_or_accent_is_read() -> None:
    parsed = parse_theme_file(b"--booking-line-height: 1.8;")
    assert parsed.accent is None
    assert parsed.theme.get("line-height") == "1.8"


@pytest.mark.parametrize(
    ("text", "line"),
    [
        (":root {\n  --booking-radius: 0px;\n}\nbody { display: none; }\n", 4),
        (":root {\n  --booking-radius: 0px;\n  color: red;\n}", 3),
        (":root {\n  --booking-space-m: 0;\n}", 2),
        (":root {\n  --booking-color-text: #000 !important;\n}", 2),
        ('@import url("https://evil.example/x.css");\n--booking-radius: 0px;', 1),
        (":root {\n\n  --booking-radius: url(x);\n}", 3),
        ("input[value^='a'] { background: url(https://evil.example/a) }", 1),
        (":root {\n  --booking-radius: 0px;\n", 2),  # wrapper not closed
        ("/* never closed\n--booking-radius: 0px;", 1),
        (":root {\n  --booking-color-accent: red;\n}", 2),
    ],
)
def test_anything_but_allowed_declarations_is_refused_with_its_line(text: str, line: int) -> None:
    assert _line(text) == line


@pytest.mark.parametrize(
    "data",
    [b"", b"   \n", b"\xff\xfe--booking-radius: 0px;", b"--booking-radius: 0px;" * 400],
)
def test_empty_oversized_or_non_utf8_files_are_refused_as_a_whole(data: bytes) -> None:
    assert len(b"--booking-radius: 0px;" * 400) > MAX_THEME_FILE_BYTES
    with pytest.raises(ThemeFileError) as error:
        parse_theme_file(data)
    assert error.value.line == 0


def test_the_downloaded_file_reads_back_as_the_same_theme() -> None:
    theme = Theme.of({"color-text": "#0B0C0C", "radius": "0px", "shadow": "none"})
    text = theme_file_text("#154273", theme)

    parsed = parse_theme_file(text.encode())

    assert "  --booking-radius: 0px;" in text
    assert "  /* --booking-radius-small: 6px; */" in text
    assert parsed.accent == "#154273"
    assert parsed.theme == theme


# --- ADR 0153 step 1: header choices and five more colours --------------------------------


@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        ("line-height", "1.3", "1.3"),
        ("logo-height", "128px", "128px"),
        ("logo-height", "2rem", "2rem"),
        ("header-line-width", "0px", "0px"),
        ("logo-position", "centre", "centre"),
        ("logo-edge", "top", "top"),
        ("color-heading", "#154273", "#154273"),
        ("color-link", "#01689b", "#01689B"),
    ],
)
def test_the_header_choices_and_new_colours_are_tokens(
    name: str, value: str, expected: str
) -> None:
    assert normalise(name, value) == expected


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("logo-height", "31px"),
        ("logo-height", "129px"),
        ("header-line-width", "9px"),
        ("logo-position", "right"),
        ("logo-position", "center; } body { display: none"),
        ("logo-edge", "bottom"),
        ("color-footer-background", "#FFFFFF"),  # the footer is the product's line
    ],
)
def test_header_choices_outside_their_closed_set_are_refused(name: str, value: str) -> None:
    with pytest.raises(DomainError) as error:
        normalise(name, value)
    assert _field(error) == name.replace("-", "_")


def test_new_colours_follow_the_tokens_they_derive_from() -> None:
    theme = Theme.of({"color-text": "#0B0C0C", "color-background": "#FAFAFA"})
    assert theme.effective("color-heading", ACCENT) == "#0B0C0C"
    assert theme.effective("color-link", "#154273") == "#154273"
    assert theme.effective("color-header-background", ACCENT) == "#FAFAFA"
    assert theme.effective("color-header-text", ACCENT) == "#0B0C0C"
    assert theme.effective("color-text", ACCENT) == "#0B0C0C"
    assert Theme.of({"color-link": "#154273"}).effective("color-link", ACCENT) == "#154273"


def test_a_filled_header_derives_from_the_accent() -> None:
    theme = Theme()
    assert theme.effective("color-header-background", "#154273", HeaderStyle.ACCENT) == "#154273"
    assert theme.effective("color-header-text", "#154273", HeaderStyle.ACCENT) == "#FFFFFF"


def test_the_subtle_accent_is_the_mix_the_stylesheet_computes() -> None:
    # color-mix(in srgb, #01689B 8%, #FFFFFF): each channel 8 % of the way from white.
    assert Theme().effective("color-accent-subtle", ACCENT) == "#EBF3F7"


def test_the_logo_height_follows_the_header_style_until_it_is_set() -> None:
    assert Theme().derived("logo-height", ACCENT) == "40px"
    assert Theme().derived("logo-height", ACCENT, HeaderStyle.LOGO) == "56px"
    assert Theme().derived("radius", ACCENT) is None  # a plain default, nothing to follow


@pytest.mark.parametrize(
    ("values", "header", "blamed"),
    [
        ({"color-heading": "#AAAAAA"}, HeaderStyle.STANDARD, "color_heading"),
        ({"color-link": "#8FCAE7"}, HeaderStyle.STANDARD, "color_link"),
        (
            {"color-header-background": "#154273"},
            HeaderStyle.STANDARD,
            "color_header_background",
        ),
        ({"color-header-text": "#FFFFFF"}, HeaderStyle.STANDARD, "color_header_text"),
        ({"color-header-text": "#FFFFFF"}, HeaderStyle.LOGO, "color_header_text"),
        ({"color-header-text": "#01689B"}, HeaderStyle.ACCENT, "color_header_text"),
        ({"color-accent-subtle": "#01689B"}, HeaderStyle.STANDARD, "color_accent_subtle"),
        # Muted text (#545454) and a link of its own sit on the subtle accent too.
        ({"color-accent-subtle": "#B4B4B4"}, HeaderStyle.STANDARD, "color_accent_subtle"),
        (
            {"color-accent-subtle": "#DDEFF8", "color-link": "#3F7F9F"},
            HeaderStyle.STANDARD,
            "color_link",
        ),
    ],
)
def test_the_new_colours_have_contrast_rules(
    values: dict[str, str], header: HeaderStyle, blamed: str
) -> None:
    assert Theme.of(values).contrast_failure(ACCENT, ACCENT, header) == blamed


def test_a_dark_header_with_light_text_and_two_brand_colours_is_accepted() -> None:
    theme = Theme.of(
        {
            "color-header-background": "#154273",
            "color-header-text": "#FFFFFF",
            "color-heading": "#154273",
            "color-link": "#01689B",
            "color-accent-subtle": "#DDEFF8",
            "color-page": "#EEF7FB",
        }
    )
    assert theme.contrast_failure(ACCENT, ACCENT) is None


def test_an_accent_that_passed_before_is_not_refused_for_its_own_subtle_mix() -> None:
    # #717171 is just 4.5:1 on the page and less on its own 8 % mix; that mix is not a new rule.
    assert Theme().contrast_failure("#717171", ACCENT) is None
    assert contrast("#717171", Theme().effective("color-accent-subtle", "#717171")) < 4.5


def test_the_theme_file_carries_the_header_choices() -> None:
    theme = Theme.of({"logo-position": "centre", "logo-edge": "top", "logo-height": "120px"})
    parsed = parse_theme_file(theme_file_text(ACCENT, theme).encode())
    assert parsed.theme == theme


def _revised(
    stored: Theme,
    posted: dict[str, str | None],
    accent: str = ACCENT,
    header: HeaderStyle = HeaderStyle.STANDARD,
    previous_accent: str = ACCENT,
    previous_header: HeaderStyle = HeaderStyle.STANDARD,
) -> dict[str, str]:
    return dict(stored.revised(posted, accent, header, previous_accent, previous_header).values)


def test_a_form_leaves_out_what_is_its_default_and_keeps_what_it_did_not_post() -> None:
    stored = Theme.of({"font-family": "Georgia, serif", "radius": "4px", "shadow": "none"})

    values = _revised(stored, {"radius": "10px", "font-size": "18px", "shadow": None})

    assert values == {"font-family": "Georgia, serif", "font-size": "18px"}


def test_an_untouched_derived_token_keeps_following_when_its_source_changes() -> None:
    # A browser posts every input: the link still holds the old accent, the heading the old text.
    posted = {"color-text": "#0B0C0C", "color-link": ACCENT, "color-heading": "#1A1A1A"}

    values = _revised(Theme(), posted, accent="#154273")

    assert values == {"color-text": "#0B0C0C"}


def test_a_derived_token_is_set_by_a_value_of_its_own_and_follows_again_at_its_source() -> None:
    own = _revised(Theme(), {"color-link": "#154273"})
    assert own == {"color-link": "#154273"}

    again = _revised(Theme.of(own), {"color-link": "#154273"})
    back = _revised(Theme.of(own), {"color-link": ACCENT})

    assert again == own  # posted again: kept
    assert back == {}  # the accent's own colour: follows the accent again


def test_a_stored_override_that_equals_its_source_is_kept_when_posted_again() -> None:
    stored = Theme.of({"color-link": ACCENT})
    assert _revised(stored, {"color-link": ACCENT}) == {"color-link": ACCENT}


def test_the_headers_colours_and_the_logo_follow_the_header_style_through_a_save() -> None:
    # Standard to filled in one save: the inputs still hold the standard header's values.
    posted = {
        "color-header-background": "#FFFFFF",
        "color-header-text": "#1A1A1A",
        "logo-height": "40px",
    }
    assert _revised(Theme(), posted, header=HeaderStyle.ACCENT) == {}
    assert _revised(Theme(), {"logo-height": "56px"}, header=HeaderStyle.LOGO) == {}
    # 40 px is a choice under the logo-only header, where an unset logo is 56 px high.
    chosen = _revised(
        Theme(), {"logo-height": "40px"}, header=HeaderStyle.LOGO, previous_header=HeaderStyle.LOGO
    )
    assert chosen == {"logo-height": "40px"}


def test_every_derived_token_is_a_token() -> None:
    assert DERIVED <= SPECS.keys()
    for name in DERIVED:
        assert Theme().derived(name, ACCENT) is not None


def test_the_theme_file_shows_a_derived_token_as_pages_use_it() -> None:
    text = theme_file_text("#154273", Theme.of({"color-text": "#0B0C0C"}), HeaderStyle.LOGO)

    assert "/* --booking-color-link: #154273; */" in text
    assert "/* --booking-color-heading: #0B0C0C; */" in text
    assert "/* --booking-logo-height: 56px; */" in text
    assert parse_theme_file(text.encode()).theme == Theme.of({"color-text": "#0B0C0C"})


def test_a_revised_theme_is_checked_whoever_posts() -> None:
    with pytest.raises(DomainError):
        _revised(Theme(), {"radius": "1px; } body { display:none"})
    with pytest.raises(DomainError):
        _revised(Theme(), {"no-such-token": "1px"})


def test_a_font_weight_in_other_digits_is_refused_not_an_error() -> None:
    with pytest.raises(DomainError):
        Theme.of({"font-weight-heading": "\u00b200"})
