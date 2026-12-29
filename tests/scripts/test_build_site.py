"""The public website builds from site/ and keeps the rules of ADR 0087."""

import hashlib
import json
import re
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path

import pytest

import scripts.build_site as build_site
from app.domain.release_notes import Kind, Library, Note, Notes
from app.domain.updates import Version
from scripts.build_site import (
    LOCALES,
    ROOT,
    SITE,
    NoteEntry,
    NoteLine,
    Recording,
    Releases,
    Screen,
    build,
    llms_text,
    load_content,
    note_entries,
    parse_releases,
    recording,
    sitemap,
)

RAW_RELEASES = [
    {
        "tag_name": "v0.4.0-rc.3",
        "published_at": "2026-10-31T21:00:00Z",
        "html_url": "https://github.com/3Corners-Labs/OpenPlanner/releases/tag/v0.4.0-rc.3",
        "prerelease": True,
    },
    {
        "tag_name": "v0.3.0",
        "published_at": "2026-10-20T10:00:00Z",
        "html_url": "https://github.com/3Corners-Labs/OpenPlanner/releases/tag/v0.3.0",
        "prerelease": False,
    },
    {
        "tag_name": "v0.4.0-rc.2",
        "published_at": "2026-10-30T21:00:00Z",
        "html_url": "https://github.com/3Corners-Labs/OpenPlanner/releases/tag/v0.4.0-rc.2",
        "prerelease": True,
    },
    {
        "tag_name": "v0.2.0",
        "published_at": "2026-10-01T10:00:00Z",
        "html_url": "https://github.com/3Corners-Labs/OpenPlanner/releases/tag/v0.2.0",
        "prerelease": False,
    },
    {
        "tag_name": "v9.9.9",
        "published_at": None,
        "html_url": "https://x/draft",
        "prerelease": False,
        "draft": True,
    },
]


POLICY = (
    "content=\"default-src 'self';{connect} img-src 'self' data:; media-src 'self'; "
    "style-src 'self'; script-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'\""
)
"""The whole policy of every page (ADR 0087 point 3); only the one origin it may ask differs."""


class _Page(HTMLParser):
    """Collects what the checks below need: tags with attributes, headings, scripts."""

    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, dict(attrs)))

    def find(self, tag: str) -> list[dict[str, str | None]]:
        return [a for t, a in self.tags if t == tag]


@pytest.fixture(scope="module")
def dist(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("site")
    build(out, parse_releases(RAW_RELEASES), "0123456789abcdef")
    return out


def _page(dist: Path, locale: str) -> tuple[str, _Page]:
    path = dist / ("index.html" if locale == "nl" else f"{locale}/index.html")
    html = path.read_text(encoding="utf-8")
    parser = _Page()
    parser.feed(html)
    return html, parser


def test_parse_releases_picks_latest_candidate_and_recent_and_skips_drafts_and_foreign_urls() -> (
    None
):
    releases = parse_releases(RAW_RELEASES)
    assert releases.latest is not None
    assert releases.latest.tag == "v0.3.0"
    assert releases.candidate is not None
    assert releases.candidate.tag == "v0.4.0-rc.3"
    assert [r.tag for r in releases.recent] == ["v0.4.0-rc.3", "v0.4.0-rc.2", "v0.3.0", "v0.2.0"]
    assert releases.latest.date == "2026-10-20"


def test_candidates_of_one_day_are_ordered_by_their_moment_not_by_their_tag() -> None:
    """Several candidates come out on one day; as text rc.99 would sort above rc.104."""

    def item(number: int, at: str) -> dict[str, object]:
        tag = f"v0.7.0-rc.{number}"
        url = f"https://github.com/3Corners-Labs/OpenPlanner/releases/tag/{tag}"
        return {"tag_name": tag, "html_url": url, "published_at": at, "prerelease": True}

    releases = parse_releases(
        [
            item(99, "2026-12-20T09:00:00Z"),
            item(104, "2026-12-20T17:00:00Z"),
            item(100, "2026-12-20T11:00:00Z"),
        ]
    )

    assert releases.candidate is not None
    assert releases.candidate.tag == "v0.7.0-rc.104"
    assert [r.tag for r in releases.recent] == ["v0.7.0-rc.104", "v0.7.0-rc.100", "v0.7.0-rc.99"]

    # A tag that is listed twice is shown once, as its newest entry.
    twice = parse_releases([item(99, "2026-12-20T09:00:00Z"), item(99, "2026-12-21T09:00:00Z")])
    assert [(r.tag, r.date) for r in twice.recent] == [("v0.7.0-rc.99", "2026-12-21")]


def test_both_locales_have_the_same_keys() -> None:
    def keys(value: object, prefix: str = "") -> set[str]:
        if isinstance(value, dict):
            return {
                k
                for key, inner in value.items()
                for k in ({prefix + key} | keys(inner, prefix + key + "."))
            }
        if isinstance(value, list) and value and isinstance(value[0], dict):
            return keys(value[0], prefix + "[].")
        return set()

    assert keys(load_content("nl")) == keys(load_content("en"))


@pytest.mark.parametrize("locale", LOCALES)
def test_page_is_complete_for_its_locale(dist: Path, locale: str) -> None:
    html, page = _page(dist, locale)
    assert page.find("html")[0]["lang"] == locale
    assert html.count("<h1") == 1
    assert page.find("title")
    assert page.find("main")
    alternates = [a for a in page.find("link") if a.get("rel") == "alternate"]
    assert {a["hreflang"] for a in alternates if "hreflang" in a} == {"nl", "en", "x-default"}
    assert [a for a in alternates if a.get("type") == "text/markdown"][0]["href"].endswith(
        "/llms.txt"
    )
    canonical = [a for a in page.find("link") if a.get("rel") == "canonical"][0]["href"]
    assert canonical == (
        "https://openplanner.nl/" if locale == "nl" else "https://openplanner.nl/en/"
    )
    # Every image has a text alternative (empty for the decorative mark).
    assert all("alt" in a for a in page.find("img"))
    # The release data is baked in: the latest release, the candidate and the commit.
    assert "v0.3.0" in html
    assert "v0.4.0-rc.3" in html
    assert "0123456789ab" in html
    # The structured data for search engines and AI assistants.
    assert '"@type": "SoftwareApplication"' in html
    assert '"@type": "FAQPage"' in html


@pytest.mark.parametrize("locale", LOCALES)
def test_page_loads_nothing_from_another_origin(dist: Path, locale: str) -> None:
    html, page = _page(dist, locale)
    csp = [a for a in page.find("meta") if a.get("http-equiv") == "Content-Security-Policy"][0][
        "content"
    ]
    assert csp is not None
    assert csp.startswith("default-src 'self'")
    for tag, attr in (
        ("script", "src"),
        ("link", "href"),
        ("img", "src"),
        ("source", "src"),
        ("video", "poster"),
    ):
        for attrs in page.find(tag):
            value = attrs.get(attr)
            if (
                value
                and tag != "link"
                or (
                    tag == "link" and attrs.get("rel") in ("stylesheet", "icon", "apple-touch-icon")
                )
            ):
                assert value is not None, (tag, value)
                assert not re.match(r"^(https?:)?//", value), (tag, value)
    assert "<style" not in html, "styles live in site.css, inline styles would need a CSP exception"


def test_script_sets_no_cookie_and_uses_no_storage() -> None:
    script = (SITE / "static" / "site.js").read_text(encoding="utf-8")
    for forbidden in (
        "document.cookie",
        "localStorage",
        "sessionStorage",
        "indexedDB",
        "XMLHttpRequest",
        "navigator.sendBeacon",
    ):
        assert forbidden not in script, forbidden


def test_build_writes_the_files_for_crawlers(dist: Path) -> None:
    assert (dist / "robots.txt").read_text().startswith("# openplanner.nl")
    sitemap = (dist / "sitemap.xml").read_text()
    assert "https://openplanner.nl/</loc>" in sitemap
    assert "https://openplanner.nl/en/</loc>" in sitemap
    llms = (dist / "llms.txt").read_text()
    assert llms.startswith("# OpenPlanner\n\n> ")
    assert "## Integrations" in llms
    assert "v0.3.0" in llms
    assert (dist / "static" / "brand" / "mark.svg").exists(), (
        "the brand mark comes from the application"
    )
    assert (dist / "static" / "og-nl.png").exists()
    assert (dist / "static" / "og-en.png").exists()


def test_build_without_release_data_links_to_github(tmp_path: Path) -> None:
    build(tmp_path, None, "")
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "github.com/3Corners-Labs/OpenPlanner/releases" in html
    assert "gebouwd uit commit" not in html
    assert "## Releases" not in llms_text(
        {"nl": load_content("nl"), "en": load_content("en")}, Releases(None, None)
    )


def test_content_files_are_valid_json_with_trailing_newline() -> None:
    for locale in LOCALES:
        text = (SITE / "content" / f"{locale}.json").read_text(encoding="utf-8")
        json.loads(text)
        assert text.endswith("}\n")


def test_the_latest_stable_release_is_found_behind_a_hundred_candidates() -> None:
    url = "https://github.com/3Corners-Labs/OpenPlanner/releases/tag/"
    candidates = [
        {
            "tag_name": f"v0.4.0-rc.{n}",
            "published_at": f"2026-10-31T{n % 24:02d}:00:00Z",
            "html_url": url + f"v0.4.0-rc.{n}",
            "prerelease": True,
        }
        for n in range(100)
    ]
    latest = {
        "tag_name": "v0.3.0",
        "published_at": "2026-10-30T11:19:10Z",
        "html_url": url + "v0.3.0",
        "prerelease": False,
    }
    # The workflow appends releases/latest; a duplicate of a listed release counts once.
    releases = parse_releases([*candidates, latest, latest])
    assert releases.latest is not None
    assert releases.latest.tag == "v0.3.0"
    assert sum(r.tag == "v0.3.0" for r in releases.recent) <= 1


def _built_adrs() -> set[str]:
    rows = (ROOT / "docs" / "adr-status.md").read_text(encoding="utf-8").splitlines()
    return {
        line[2:6]
        for line in rows
        if re.match(r"^\| \d{4} \|", line) and line.split("|")[3].strip().startswith("BUILT")
    }


@pytest.mark.parametrize("locale", LOCALES)
def test_roadmap_items_are_not_built_and_the_page_shows_no_adr_number(
    locale: str, site_dist: Path
) -> None:
    items = load_content(locale)["roadmap"]["items"]
    assert items
    assert {item["adr"] for item in items}.isdisjoint(_built_adrs())
    html = (site_dist / ("index.html" if locale == "nl" else "en/index.html")).read_text(
        encoding="utf-8"
    )
    body = re.sub(r"<(script|style)\b.*?</\1>", "", html, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", body)
    assert not re.search(r"\bADR'?s?\b", text), "the main page lists no ADRs"
    for item in items:
        assert item["title"] in html


def test_roadmap_is_in_llms_txt(site_dist: Path) -> None:
    first = load_content("en")["roadmap"]["items"][0]["title"]
    assert f"- {first}:" in (site_dist / "llms.txt").read_text()


@pytest.mark.parametrize("locale", LOCALES)
def test_the_footer_carries_a_disclaimer(locale: str, dist: Path) -> None:
    html, _ = _page(dist, locale)
    assert "EUPL-1.2" in load_content(locale)["footer"]["disclaimer"]
    assert 'class="foot__disclaimer"' in html


def test_the_release_section_is_refreshed_live_from_github_only(dist: Path) -> None:
    html, _ = _page(dist, "en")
    script = (SITE / "static" / "site.js").read_text(encoding="utf-8")
    assert "connect-src https://api.github.com;" in html
    assert (SITE / "root" / ".htaccess").read_text().count(
        "connect-src https://api.github.com;"
    ) == 1
    assert "data-releases" in html
    assert script.count("fetch(") == 1
    assert 'credentials: "omit"' in script
    assert 'referrerPolicy: "no-referrer"' in script
    assert "innerHTML" not in script.split("The live release list")[1].split("The interactive")[0]
    assert set(re.findall(r"https://[\w.-]+", script.split("The live release list")[1])) <= {
        "https://api.github.com",
        "https://github.com",
    }


@pytest.mark.parametrize("locale", LOCALES)
def test_every_repository_link_on_the_site_exists(locale: str) -> None:
    text = json.dumps(load_content(locale))
    paths = set(re.findall(r"OpenPlanner/(?:blob|tree)/main/([^\"#?]+)", text))
    missing = sorted(path for path in paths if not (ROOT / path).exists())
    assert missing == []


def test_every_standard_has_a_known_status() -> None:
    for locale in LOCALES:
        standards = load_content(locale)["standards"]
        assert {item["status"] for item in standards["items"]} <= set(standards["status"])


def test_the_site_shows_the_applications_own_mark(dist: Path) -> None:
    mark = (ROOT / "app" / "web" / "static" / "brand" / "mark.svg").read_text(encoding="utf-8")
    slot = re.search(r'<path d="([^"]+)"', mark)
    assert slot is not None
    html = (dist / "index.html").read_text(encoding="utf-8")
    # Header and footer: the same drawing as the admin portal, in its own colours.
    assert html.count(slot.group(1)) == 2


def test_the_web_root_gets_its_server_configuration(dist: Path) -> None:
    htaccess = (dist / ".htaccess").read_text()
    assert "Content-Security-Policy" in htaccess
    # A browser ignores frame-ancestors in the page's meta policy; only this header stops framing.
    csp = re.findall(r'Header always set Content-Security-Policy "([^"]+)"', htaccess)
    assert len(csp) == 1
    assert "frame-ancestors 'none'" in csp[0]
    hsts = re.findall(r'Header always set Strict-Transport-Security "([^"]+)"', htaccess)
    assert len(hsts) == 1, "HSTS is on now that HTTPS works (ADR 0113 step 4b)"
    max_age = int(re.search(r"max-age=(\d+)", hsts[0]).group(1))  # type: ignore[union-attr]
    assert max_age >= 31536000, "at least a year (Forum Standaardisatie, as the portal)"
    assert "preload" not in hsts[0], "no preload list without a decision"


def test_www_is_sent_to_the_apex_over_https(dist: Path) -> None:
    htaccess = (dist / ".htaccess").read_text()
    assert re.search(r"RewriteCond %\{HTTP_HOST\} \^www\\\.openplanner\\\.nl\$ \[NC\]", htaccess)
    assert "RewriteRule ^ https://openplanner.nl%{REQUEST_URI} [R=301,L]" in htaccess


def test_a_recording_counts_only_when_all_its_files_are_there(tmp_path: Path) -> None:
    assert recording(tmp_path) is None
    for name in ("tour.webm", "tour.jpg", "tour.nl.vtt", "tour.en.vtt"):
        (tmp_path / name).write_text("x")
    assert recording(tmp_path) is None, "no metadata yet"
    (tmp_path / "tour.json").write_text(
        '{"version": "v0.4.0", "recorded": "2026-11-02", "seconds": 47}'
    )
    found = recording(tmp_path)
    assert found is not None
    assert (found.version, found.recorded, found.seconds) == ("v0.4.0", "2026-11-02", 47)


@pytest.mark.parametrize("locale", LOCALES)
def test_without_a_recording_the_page_says_it_is_coming(dist: Path, locale: str) -> None:
    html, page = _page(dist, locale)
    assert not page.find("video")
    assert load_content(locale)["tour"]["video_soon"] in html


def test_the_stills_of_a_recording_follow_the_story_and_skip_what_is_missing(
    tmp_path: Path,
) -> None:
    for name in ("tour.webm", "tour.jpg", "tour.nl.vtt", "tour.en.vtt"):
        (tmp_path / name).write_text("x")
    for key in ("book", "agenda"):
        (tmp_path / f"tour-{key}.jpg").write_text("x")
    (tmp_path / "tour.json").write_text(
        json.dumps({"version": "v0.4.0", "screens": ["book", "join", "agenda", "nonsense"]})
    )
    found = recording(tmp_path)
    assert found is not None
    assert [s.key for s in found.screens] == ["book", "agenda"], (
        "join has no file, nonsense no chapter"
    )
    assert found.screens[0].caption["en"].startswith("The participant picks a day")


def test_an_older_recording_without_stills_shows_the_video_alone(tmp_path: Path) -> None:
    for name in ("tour.webm", "tour.jpg", "tour.nl.vtt", "tour.en.vtt"):
        (tmp_path / name).write_text("x")
    (tmp_path / "tour.json").write_text('{"version": "v0.4.0"}')
    found = recording(tmp_path)
    assert found is not None
    assert found.screens == ()


@pytest.mark.parametrize("locale", LOCALES)
def test_the_real_screens_are_on_the_page_with_their_captions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, locale: str
) -> None:
    screens = (Screen("book", {"nl": "Kies een tijd.", "en": "Pick a time."}),)
    monkeypatch.setattr(
        build_site, "recording", lambda _media: Recording("v0.4.0", "2026-11-01", 60, screens)
    )
    build(tmp_path, None, "0123456789abcdef")
    html, page = _page(tmp_path, locale)
    images = [a for a in page.find("img") if (a.get("src") or "").endswith("tour-book.jpg")]
    assert len(images) == 1
    assert images[0].get("alt"), "every still has a text alternative"
    assert {"nl": "Kies een tijd.", "en": "Pick a time."}[locale] in html
    assert load_content(locale)["tour"]["screens_title"] in html


def test_a_still_replaces_only_the_drawing_of_its_own_scene(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    screens = (Screen("confirmed", {"nl": "Bevestigd.", "en": "Confirmed."}),)
    monkeypatch.setattr(
        build_site, "recording", lambda _media: Recording("v0.4.0", "2026-11-01", 60, screens)
    )
    build(tmp_path, None, "0123456789abcdef")
    html, _ = _page(tmp_path, "nl")
    assert re.search(r'data-scene="mail"><img [^>]*tour-confirmed\.jpg', html), (
        "mail shows its still"
    )
    assert 'class="scene" data-scene="book"' in html, "a scene without a still keeps its drawing"
    assert 'class="scene" data-scene="mail"' not in html


def test_every_tour_scene_with_a_still_exists_in_the_page_and_the_chapters() -> None:
    chapters = {c["key"] for c in json.loads(build_site.CHAPTERS.read_text())["chapters"]}
    scenes = set(
        re.findall(
            r'call scene\("(\w+)"\)', (build_site.SITE / "templates" / "index.html").read_text()
        )
    )
    assert set(build_site.SCENE_STILLS) <= scenes
    assert set(build_site.SCENE_STILLS.values()) <= chapters


@pytest.mark.parametrize("locale", LOCALES)
def test_the_architecture_plate_names_every_part_and_flow(dist: Path, locale: str) -> None:
    html, _ = _page(dist, locale)
    plate = load_content(locale)["enterprise"]["plate"]
    for node in plate["people"] + plate["host"] + plate["systems"]:
        assert node["name"].replace("'", "&#39;") in html
    for flow in plate["flows"]:
        assert flow.replace("'", "&#39;") in html
    planned = [n for n in plate["systems"] if n.get("planned")]
    assert html.count(plate["planned"]) == len(planned), "what is not built says so (point 8)"


@pytest.mark.parametrize("locale", LOCALES)
def test_the_page_offers_three_ways_in_and_a_start_command(dist: Path, locale: str) -> None:
    html, _ = _page(dist, locale)
    content = load_content(locale)
    assert 'id="get-involved"' in html
    assert [p["key"] for p in content["involved"]["paths"]] == ["try", "run", "help"]
    assert 'href="#get-involved"' in html
    assert "./scripts/try.sh" in html
    assert "good+first+issue" in html


# The release notes pages (ADR 0144).

NOTES = Library(
    (
        Notes(
            Version(0, 6, 0),
            date(2026, 11, 14),
            (
                Note(Kind.SECURITY, "Strenger <b>.", "Stricter <b>."),
                Note(Kind.UPGRADE, "Zet eerst de schakelaar.", "Set the switch first."),
            ),
        ),
    ),
    (
        Note(Kind.FIXED, "Opgelost.", "Fixed.", 12, Version(0, 7, 0, 3), date(2026, 12, 20)),
        Note(Kind.NEW, "Wacht nog.", "Still waiting."),
    ),
)


@pytest.fixture(scope="module")
def noted(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("noted")
    build(out, None, "0123456789abcdef", notes=NOTES)
    return out


def test_the_entries_of_the_page_carry_the_locales_text_and_their_links() -> None:
    waiting, candidate, release = note_entries(NOTES.entries, "nl")

    assert waiting == NoteEntry(
        label="",
        anchor="unreleased",
        candidate=False,
        day="",
        url="",
        groups=(("new", (NoteLine("Wacht nog.", None),)),),
    )
    assert candidate == NoteEntry(
        label="0.7.0-rc.3",
        anchor="v0.7.0-rc.3",
        candidate=True,
        day="2026-12-20",
        url="https://github.com/3Corners-Labs/OpenPlanner/releases/tag/v0.7.0-rc.3",
        groups=(("fixed", (NoteLine("Opgelost.", 12),)),),
    )
    assert release.candidate is False
    assert [kind for kind, _ in release.groups] == ["upgrade", "security"]
    assert note_entries(NOTES.entries, "en")[1].groups[0][1][0].text == "Fixed."


def test_a_preview_from_a_sub_path_finds_its_assets_from_every_page(tmp_path: Path) -> None:
    build(tmp_path, None, "", base="./", notes=NOTES)

    pages = sorted(tmp_path.rglob("index.html"))
    assert len(pages) == len(LOCALES) * (1 + len(build_site.PAGES))
    for page in pages:
        depth = len(page.parent.relative_to(tmp_path).parts)
        root = "../" * depth if depth else "./"
        html = page.read_text(encoding="utf-8")
        assert f'href="{root}static/site.css?v=' in html, page


def test_the_stylesheet_and_script_addresses_change_with_their_content(tmp_path: Path) -> None:
    """A browser that kept an older stylesheet fetches the new one with the new HTML."""
    build(tmp_path, None, "", notes=NOTES)

    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    for name in build_site.VERSIONED:
        digest = hashlib.sha256((tmp_path / "static" / name).read_bytes()).hexdigest()[:12]
        assert f'"/static/{name}?v={digest}"' in html, name
    changed = tmp_path / "changed"
    changed.mkdir()
    for name in build_site.VERSIONED:
        (changed / name).write_text("/* other */", encoding="utf-8")
    assert build_site.asset_versions(changed) != build_site.asset_versions(tmp_path / "static")


def test_the_kinds_have_one_list() -> None:
    """ADR 0144: the page's headings, both languages, are the kinds of the domain, in order."""
    for locale in LOCALES:
        assert list(load_content(locale)["notes"]["labels"]["kinds"]) == [k.value for k in Kind]


@pytest.mark.parametrize(
    ("locale", "path", "other"),
    [("nl", "release-notes", "/en/release-notes/"), ("en", "en/release-notes", "/release-notes/")],
)
def test_the_release_notes_page_lists_every_version_in_its_locale(
    noted: Path, locale: str, path: str, other: str
) -> None:
    html = (noted / path / "index.html").read_text(encoding="utf-8")
    labels = load_content(locale)["notes"]["labels"]

    assert f'<html lang="{locale}">' in html
    assert f'<link rel="canonical" href="https://openplanner.nl/{path}/">' in html
    assert f'class="lang" href="{other}"' in html
    # Newest first: what waits, the candidate, the release.
    order = [
        html.index('id="unreleased"'),
        html.index('id="v0.7.0-rc.3"'),
        html.index('id="v0.6.0"'),
    ]
    assert order == sorted(order)
    assert '<a href="#v0.7.0-rc.3">0.7.0-rc.3</a>' in html
    assert f'<span class="tag">{labels["candidate"]}</span>' in html
    assert '<time datetime="2026-12-20">2026-12-20</time>' in html
    assert 'href="https://github.com/3Corners-Labs/OpenPlanner/releases/tag/v0.6.0"' in html
    assert 'href="https://github.com/3Corners-Labs/OpenPlanner/pull/12"' in html
    assert "releases/tag/vNone" not in html, "what no version carries has no release to link"
    for kind in ("upgrade", "new", "fixed", "security"):
        assert f'entry__kind--{kind}">{labels["kinds"][kind]}</h3>' in html
    assert ("Opgelost." if locale == "nl" else "Fixed.") in html
    assert "&lt;b&gt;" in html
    assert "<b>." not in html
    # The menu leads back to the main page; the script gets its labels as data.
    home = "/" if locale == "nl" else "/en/"
    assert f'href="{home}#features"' in html
    assert "data-notes data-labels='{" in html


def test_every_page_keeps_the_sites_rules(site_dist: Path) -> None:
    """Every page the build writes: one h1, no inline style, nothing from another origin, and a
    policy that lets only the main page and the release notes ask GitHub (ADR 0087 point 3,
    ADR 0110)."""
    pages = sorted(site_dist.rglob("index.html"))
    # Written out, not read from the register: only these pages carry a script hook.
    github = "https://api.github.com"
    connect = dict.fromkeys(("/", "/en/", "/release-notes/", "/en/release-notes/"), github)

    assert len(pages) == len(LOCALES) * (1 + len(build_site.PAGES))
    for page in pages:
        html = page.read_text(encoding="utf-8")
        folder = page.parent.relative_to(site_dist).as_posix()
        address = "/" if folder == "." else f"/{folder}/"
        assert html.count("<h1") == 1, address
        assert "<style" not in html, address
        assert " style=" not in html, address
        allowed = f" connect-src {connect[address]};" if address in connect else ""
        assert POLICY.format(connect=allowed) in html, address
        assert (
            re.findall(
                r'(?:src|href)="(?:https?:)?//(?!github\.com/|openplanner\.nl/|3corners\.nl")[^"]*"',
                html,
            )
            == []
        ), address
        # Every file and page the page links on this site is in the build.
        for link in re.findall(r'(?:src|href)="(/[^"#?]*)', html):
            target = site_dist / link.lstrip("/")
            assert target.is_file() or (target / "index.html").is_file(), (address, link)


def test_a_site_without_notes_says_so(tmp_path: Path) -> None:
    build(tmp_path, None, "", notes=Library())

    html = (tmp_path / "release-notes" / "index.html").read_text(encoding="utf-8")

    assert load_content("nl")["notes"]["empty"] in html
    assert "<article" not in html


def test_the_main_page_and_the_crawlers_files_point_to_the_release_notes(noted: Path) -> None:
    assert 'href="/release-notes/"' in (noted / "index.html").read_text(encoding="utf-8")
    assert 'href="/en/release-notes/"' in (noted / "en" / "index.html").read_text(encoding="utf-8")
    assert "https://openplanner.nl/en/release-notes/" in (noted / "llms.txt").read_text()
    pages = (noted / "sitemap.xml").read_text()
    for address in ("/release-notes/", "/en/release-notes/"):
        assert f"<loc>https://openplanner.nl{address}</loc>" in pages
    assert 'hreflang="en" href="https://openplanner.nl/en/release-notes/"' in pages


def test_the_sitemap_pairs_each_page_with_its_other_language() -> None:
    text = sitemap(datetime(2026, 12, 20, tzinfo=UTC), [("/a/", "/en/a/")])

    assert text.count("<url>") == 2
    assert "<loc>https://openplanner.nl/a/</loc><lastmod>2026-12-20</lastmod>" in text
    assert text.count('hreflang="x-default" href="https://openplanner.nl/a/"') == 2


def test_the_repositorys_own_notes_build_into_a_page(dist: Path) -> None:
    """The checkout's notes: every release of the changelog is a heading on the page."""
    html = (dist / "release-notes" / "index.html").read_text(encoding="utf-8")

    assert 'id="v0.6.0"' in html
    assert 'id="v0.1.0"' in html


def test_the_script_adds_later_versions_from_github_as_text_only() -> None:
    script = (SITE / "static" / "site.js").read_text(encoding="utf-8")
    part = script.split("Release notes published after the page was built")[1].split(
        "The interactive booking demo"
    )[0]

    assert "openplanner-release-notes\\/1" in part, "the block app.domain.release_notes writes"
    assert "innerHTML" not in part
    assert "insertAdjacentHTML" not in part
    assert "textContent" in part


def test_the_sites_icons_are_the_portals_own() -> None:
    """The sprite copies the admin portal's line icons; a changed portal icon fails here first."""
    root = build_site.ROOT
    admin = (root / "app" / "admin" / "templates" / "admin" / "_icons.html").read_text()
    portal = dict(
        re.findall(r'name == "([\w-]+)" %\}(.*?)(?=\{%-? ?(?:elif|else|endif))', admin, re.S)
    )
    sprite = (build_site.SITE / "templates" / "_sprite.html").read_text()
    symbols = dict(
        re.findall(r'<symbol id="i-([\w-]+)" viewBox="0 0 24 24">(.*?)</symbol>', sprite)
    )
    # The site's own icons, which the portal does not have; every other one must be the portal's.
    assert set(symbols) - set(portal) == {"github", "pause", "play", "shield"}
    for name in set(symbols) & set(portal):
        assert symbols[name] == portal[name].strip(), name
