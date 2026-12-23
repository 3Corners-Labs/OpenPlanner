"""The trust page of the public website keeps the rules of ADR 0087 point 12.

Per topic it says what is built, how it is tested and what is not done yet; it claims no
conformity to any norm; it is a page of the same site, linked from the main page and the footer.
"""

import re
from pathlib import Path

import pytest

from scripts import build_site
from scripts.build_site import LOCALES, load_content

TOPICS = (
    "accessib|toegankelijk",
    "personal|persoons",
    "sign-in|inloggen",
    "audit",
    "supply|herkomst",
    "report|melden",
    "pentest",
    "hosting",
)
"""The topics ADR 0087 point 12 asks for, in order, by a word of their anchor in either language."""

REPOSITORY = f"{build_site.REPOSITORY}/"

CONFORMITY = re.compile(
    r"\b(?:voldoe[nt]?\s+aan|voldeed|conform(?:eert|iteit|e)?|compliant|compliance|complies"
    r"|comply|certified|certificated|gecertificeerd|gecertifieerd|accredited|geaccrediteerd"
    r"|meets?\s+(?:the|all|every|wcag|en\s*301|iso|nen|bio|avg|gdpr|asvs|ncsc)|in\s+line\s+with|in\s+lijn\s+met|volgens\s+de\s+norm"
    r"|guaranteed|gegarandeerd|proof|-proof)\b",
    re.IGNORECASE,
)
"""Phrases that would state or promise conformity to a norm. The page says what is built."""

FRAME_CONFORMITY = re.compile(
    r"\b(?:geen\s+certificaat|not\s+a\s+certificate|niet\s+dat\s+OpenPlanner\s+aan|not\s+state)",
    re.IGNORECASE,
)
"""The few places that name certification or conformity only to say that there is none."""


def _texts(value: object) -> list[str]:
    """Every string in a content tree, except the addresses of links."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for key, item in value.items() if key != "href" for s in _texts(item)]
    if isinstance(value, list):
        return [s for item in value for s in _texts(item)]
    return []


@pytest.mark.parametrize("locale", LOCALES)
def test_every_topic_has_what_is_built_its_evidence_and_what_is_open(locale: str) -> None:
    trust = load_content(locale)["trust"]

    assert len(trust["topics"]) == len(TOPICS)
    for topic, word in zip(trust["topics"], TOPICS, strict=True):
        assert re.search(word, topic["id"]), topic["id"]
    for topic in trust["topics"]:
        assert topic["built"], topic["id"]
        assert topic["tested"], topic["id"]
        assert all(proof["href"].startswith(REPOSITORY) for proof in topic["tested"])
        assert isinstance(topic["open"], list), topic["id"]
        assert topic["sources"], topic["id"]
    assert trust["labels"]["none_open"]


def test_the_two_languages_have_the_same_topics_in_the_same_order() -> None:
    nl, en = (load_content(locale)["trust"] for locale in ("nl", "en"))

    assert [len(t["built"]) for t in nl["topics"]] == [len(t["built"]) for t in en["topics"]]
    assert [[p["href"] for p in t["tested"]] for t in nl["topics"]] == [
        [p["href"] for p in t["tested"]] for t in en["topics"]
    ]
    assert [len(t["open"]) for t in nl["topics"]] == [len(t["open"]) for t in en["topics"]]


@pytest.mark.parametrize("locale", LOCALES)
def test_the_page_claims_no_conformity_to_a_norm(locale: str) -> None:
    texts = _texts(load_content(locale)["trust"])

    claims = [
        text for text in texts if CONFORMITY.search(FRAME_CONFORMITY.sub("", text)) is not None
    ]
    assert claims == []


@pytest.mark.parametrize("locale", LOCALES)
def test_the_page_says_the_reader_judges_and_names_what_is_not_done(locale: str) -> None:
    trust = load_content(locale)["trust"]
    open_lines = " ".join(line for topic in trust["topics"] for line in topic["open"])

    # The frame at the top: no statement of conformity, and the judgement is the reader's.
    assert re.search(r"verklaart niet|does not state", trust["frame"])
    assert re.search(r"beoordeelt u zelf|for you to judge", trust["frame"])
    # The two gaps the product owner named: the screen-reader passes and the external pentest.
    assert re.search(r"NVDA", open_lines)
    assert re.search(r"(?i)penetrat", open_lines)
    assert re.search(r"security\.txt", open_lines)


@pytest.mark.parametrize(("locale", "path"), [("nl", "vertrouwen"), ("en", "en/trust")])
def test_the_page_lists_every_topic_and_leads_to_the_other_language(
    site_dist: Path, locale: str, path: str
) -> None:
    html = (site_dist / path / "index.html").read_text(encoding="utf-8")
    other = load_content("en" if locale == "nl" else "nl")["trust"]["path"]

    assert f'<html lang="{locale}">' in html
    for topic in load_content(locale)["trust"]["topics"]:
        assert f'id="{topic["id"]}"' in html
        assert f'href="#{topic["id"]}"' in html
    assert f'class="lang" href="{other}"' in html
    assert "0123456789ab" in html


def test_the_main_pages_footer_sitemap_and_llms_txt_point_to_it(site_dist: Path) -> None:
    for locale, home in (("nl", site_dist / "index.html"), ("en", site_dist / "en" / "index.html")):
        path = load_content(locale)["trust"]["path"]
        html = home.read_text(encoding="utf-8")
        # Once from the built-and-tested section, once from the footer.
        assert html.count(f'href="{path}"') >= 2, locale
    pages = (site_dist / "sitemap.xml").read_text(encoding="utf-8")
    for address in ("/vertrouwen/", "/en/trust/"):
        assert f"<loc>https://openplanner.nl{address}</loc>" in pages
    llms = (site_dist / "llms.txt").read_text(encoding="utf-8")
    assert "https://openplanner.nl/en/trust/" in llms
    assert load_content("en")["trust"]["frame"] in llms


@pytest.mark.parametrize(
    "claim",
    [
        "OpenPlanner voldoet aan WCAG 2.2 AA.",
        "Volledig AVG-conform.",
        "GDPR compliant by design.",
        "The software complies with the BIO.",
        "ISO 27001 certified.",
        "Gecertificeerd volgens de NCSC-richtlijnen.",
        "OpenPlanner meets WCAG 2.2 AA.",
        "The platform meets ISO 27001.",
    ],
)
def test_the_conformity_check_finds_a_claim(claim: str) -> None:
    assert CONFORMITY.search(FRAME_CONFORMITY.sub("", claim)) is not None
