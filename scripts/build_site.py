"""Build the public website, openplanner.nl, from ``site/`` into plain files (ADR 0087).

The site is one page per locale (``/`` Dutch, ``/en/`` English) rendered from
``site/templates/index.html`` with the texts of ``site/content/<locale>.json``, the release
notes per locale (``/release-notes/``, ``/en/release-notes/``; ADR 0144) rendered from
``docs/release-notes`` with ``site/templates/release-notes.html``, the trust page per
locale (``/vertrouwen/``, ``/en/trust/``; ADR 0087 point 12) rendered from the texts under
``trust`` with ``site/templates/trust.html``, plus the static files, the brand mark from the
application (one source for the logo, ADR 0060) and
what search engines and AI crawlers read: ``sitemap.xml``, ``robots.txt``, ``llms.txt`` and the
JSON-LD inside the page. Release data is baked in from a GitHub releases JSON handed over by
the workflow; the page's script refreshes it from GitHub in the visitor's browser (ADR 0110).

Run ``make site`` (output in ``site/dist/``), or::

    python -m scripts.build_site --out site/dist --releases releases.json --commit <sha>
"""

import argparse
import hashlib
import json
import shutil
import subprocess  # noqa: S404 - only for git's CalledProcessError
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, Template, select_autoescape
from markupsafe import Markup

from app.adapters.release_notes import read as read_notes
from app.domain.release_notes import Entry, Library
from scripts.release_notes import stamps

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
BRAND = ROOT / "app" / "web" / "static" / "brand"
CHAPTERS = ROOT / "e2e" / "tour" / "chapters.json"
NOTES = ROOT / "docs" / "release-notes"
LOCALES = ("nl", "en")
ORIGIN = "https://openplanner.nl"
REPOSITORY = "https://github.com/3Corners-Labs/OpenPlanner"
RECENT = 5


@dataclass(frozen=True)
class Release:
    """One GitHub release as the page shows it."""

    tag: str
    date: str
    url: str
    prerelease: bool


@dataclass(frozen=True)
class Releases:
    """The release data baked into the page: the latest of each kind and the recent list."""

    latest: Release | None
    candidate: Release | None
    recent: list[Release] = field(default_factory=list)


def parse_releases(raw: list[dict[str, Any]]) -> Releases:
    """Pick the latest release, the latest candidate and the recent list from GitHub's JSON.

    Args:
        raw: The array ``GET /repos/{owner}/{repo}/releases`` returns, newest first. Drafts
            are left out; a release without ``published_at`` is treated as a draft.

    Returns:
        The latest stable release, the latest pre-release and the first five entries.
    """
    # Newest first by the moment of publication: several candidates come out on one day, and
    # their tags do not sort as text (rc.99 against rc.104).
    published = sorted(
        (
            item
            for item in raw
            if not item.get("draft")
            and item.get("published_at")
            and str(item["html_url"]).startswith(REPOSITORY + "/releases/")
        ),
        key=lambda item: str(item["published_at"]),
        reverse=True,
    )
    releases = [
        Release(
            tag=str(item["tag_name"]),
            date=str(item["published_at"])[:10],
            url=str(item["html_url"]),
            prerelease=bool(item.get("prerelease")),
        )
        for item in published
    ]
    # A tag that is listed twice keeps its newest entry, the first one here.
    unique: dict[str, Release] = {}
    for release in releases:
        unique.setdefault(release.tag, release)
    releases = list(unique.values())
    latest = next((r for r in releases if not r.prerelease), None)
    candidate = next((r for r in releases if r.prerelease), None)
    return Releases(latest=latest, candidate=candidate, recent=releases[:RECENT])


SCENE_STILLS = {
    "book": "book",
    "mail": "confirmed",
    "trial": "trial",
    "join": "join",
    "groups": "groups",
    "staffing": "staffing",
    "agenda": "agenda",
    "agent": "claimed",
}
"""The recorded chapter (e2e/tour/chapters.json) that shows each tour scene; others stay drawn."""


@dataclass(frozen=True)
class Screen:
    """One still of the real interface from the recording, with its chapter's caption per locale."""

    key: str
    caption: dict[str, str]


@dataclass(frozen=True)
class Recording:
    """The recorded walkthrough on the page (ADR 0087 step 3), from ``static/media/tour.json``."""

    version: str
    recorded: str
    seconds: int
    screens: tuple[Screen, ...] = ()

    @property
    def stills(self) -> dict[str, Screen]:
        """The still that replaces each tour scene's drawing; a scene without one keeps it."""
        by_chapter = {screen.key: screen for screen in self.screens}
        return {
            scene: by_chapter[chapter]
            for scene, chapter in SCENE_STILLS.items()
            if chapter in by_chapter
        }


def recording(media: Path, chapters: Path = CHAPTERS) -> Recording | None:
    """Return the recording in ``media`` when video, poster, captions and metadata are all there.

    The ``site`` job downloads them from the newest release that carries them (tour.yml); a
    local build has none, and the page then says the recording is still to come. The stills
    (``tour-<chapter>.jpg``) listed in ``tour.json`` replace the drawn scenes of the tour
    (``SCENE_STILLS``), captioned with the chapter's text; a still whose file or chapter is
    missing is left out, so that scene keeps its drawing.
    """
    needed = ("tour.webm", "tour.jpg", "tour.nl.vtt", "tour.en.vtt", "tour.json")
    if not all((media / name).is_file() for name in needed):
        return None
    meta = json.loads((media / "tour.json").read_text(encoding="utf-8"))
    texts = {
        c["key"]: {locale: str(c[locale]) for locale in LOCALES}
        for c in json.loads(chapters.read_text(encoding="utf-8"))["chapters"]
    }
    screens = tuple(
        Screen(key=key, caption=texts[key])
        for key in (str(k) for k in meta.get("screens", []))
        if key in texts and (media / f"tour-{key}.jpg").is_file()
    )
    return Recording(
        version=str(meta.get("version", "")),
        recorded=str(meta.get("recorded", "")),
        seconds=int(meta.get("seconds", 0)),
        screens=screens,
    )


VERSIONED = ("site.css", "site.js")
"""The stylesheet and script every page links to. Their address carries a hash of their
content, so a browser that kept an older copy (the host lets it, for an hour) fetches the new one
with the first page of a new build instead of mixing new HTML with old styles."""


def asset_versions(static: Path) -> dict[str, str]:
    """Map each of ``VERSIONED`` to its address under ``static/`` with a content hash."""
    return {
        name: f"static/{name}?v={hashlib.sha256((static / name).read_bytes()).hexdigest()[:12]}"
        for name in VERSIONED
    }


def brand_mark() -> Markup:
    """The application's mark (ADR 0060), inline so CSS can colour and animate its parts.

    The file is the product's own and has no script or external reference (ADR 0060 §5);
    the fixed fills are left in place and the site's stylesheet overrides them by token.
    """
    svg = (BRAND / "mark.svg").read_text(encoding="utf-8").strip()
    if "<script" in svg or "href=" in svg:
        msg = "mark.svg must stay a plain drawing (ADR 0060 §5)"
        raise ValueError(msg)
    tagged = svg.replace("<svg ", '<svg class="mark" aria-hidden="true" focusable="false" ', 1)
    return Markup(tagged)  # noqa: S704 - the product's own file, checked above


def load_content(locale: str) -> dict[str, Any]:
    """Read ``site/content/<locale>.json``."""
    with (SITE / "content" / f"{locale}.json").open(encoding="utf-8") as handle:
        content: dict[str, Any] = json.load(handle)
    return content


def structured_data(content: dict[str, Any], releases: Releases | None) -> list[dict[str, Any]]:
    """The JSON-LD blocks of a page: the software, its publisher and the questions it answers.

    Search engines and AI assistants read these before the prose. Every value comes from the
    locale's content so the two languages never drift from the page.
    """
    software: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "SoftwareApplication",
        "name": "OpenPlanner",
        "applicationCategory": "BusinessApplication",
        "operatingSystem": "Linux (Docker)",
        "url": ORIGIN + content["path"],
        "inLanguage": content["lang"],
        "description": content["meta"]["description"],
        "license": "https://joinup.ec.europa.eu/collection/eupl/eupl-text-eupl-12",
        "isAccessibleForFree": True,
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "EUR"},
        "codeRepository": REPOSITORY,
        "featureList": [item["title"] for item in content["features"]["items"]],
        "publisher": {"@type": "Organization", "name": "3Corners", "url": "https://3corners.nl"},
    }
    if releases and releases.latest:
        software["softwareVersion"] = releases.latest.tag.lstrip("v")
        software["releaseNotes"] = releases.latest.url
    faq = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": item["name"],
                "acceptedAnswer": {"@type": "Answer", "text": item["text"]},
            }
            for item in content["integrations"]["items"]
        ],
    }
    return [software, faq]


def llms_text(contents: dict[str, dict[str, Any]], releases: Releases | None) -> str:
    """``llms.txt``: the site in Markdown for AI tools, with the links that carry the facts.

    The format (llmstxt.org) is a title, a blockquote summary, sections of links. English
    first, Dutch after it, so a model that reads only the top gets the full picture.
    """
    en, nl = contents["en"], contents["nl"]
    lines = [
        "# OpenPlanner",
        "",
        f"> {en['meta']['description']}",
        "",
        "OpenPlanner is open source (EUPL-1.2), written in Python (FastAPI, SQLite) with a",
        "server-rendered admin portal and a vanilla-JavaScript booking widget. Every design",
        "decision is an Architecture Decision Record in the repository with its build status.",
        "",
        "## Key facts",
        "",
    ]
    lines += [f"- {item['title']}: {item['text']}" for item in en["features"]["items"]]
    lines += ["", "## Integrations", ""]
    lines += [
        f"- {item['name']} ({item['tag']}): {item['text']} [{item['link']}]({item['href']})"
        for item in en["integrations"]["items"]
    ]
    lines += ["", "## Enterprise", ""]
    lines += [f"- {item['title']}: {item['text']}" for item in en["enterprise"]["items"]]
    status = en["standards"]["status"]
    lines += ["", "## Built and tested", ""]
    lines += [
        f"- {item['name']} ({status[item['status']]}): {item['what']} "
        f"[{item['link']}]({item['href']})"
        for item in en["standards"]["items"]
    ]
    trust = en["trust"]
    lines += ["", f"## Trust: {trust['title']}", "", trust["frame"], ""]
    lines += [
        f"- {topic['title']}: {topic['summary']} Not done yet: "
        + (" ".join(topic["open"]) or trust["labels"]["none_open"])
        for topic in trust["topics"]
    ]
    lines += ["", f"Details per topic, with the tests and documents: {ORIGIN}{trust['path']}"]
    lines += ["", "## Automatic updates", ""]
    lines += [f"- {line}" for line in en["standards"]["update"]]
    lines += ["", "## Roadmap (decided, not built yet)", ""]
    lines += [f"- {item['title']}: {item['text']}" for item in en["roadmap"]["items"]]
    if releases and releases.latest:
        lines += [
            "",
            "## Releases",
            "",
            f"- Latest release: {releases.latest.tag} ({releases.latest.date}): "
            f"{releases.latest.url}",
        ]
    iv = en["involved"]
    lines += ["", "## Get involved", "", iv["lead"], ""]
    lines += [
        f"- {path['title']}: {path['text']} "
        + ", ".join(f"[{link['label']}]({link['href']})" for link in path["links"])
        for path in iv["paths"]
    ]
    lines += [
        "",
        "## Documentation",
        "",
        f"- [Repository]({REPOSITORY})",
        f"- [README]({REPOSITORY}#readme)",
        f"- [Installation guide]({REPOSITORY}/blob/main/docs/install.md)",
        f"- [Architecture]({REPOSITORY}/blob/main/docs/architecture.md)",
        f"- [Architecture Decision Records]({REPOSITORY}/tree/main/docs/adr)",
        f"- [Embedding the widget]({REPOSITORY}/blob/main/docs/widget.md)",
        f"- [Machine API for bots]({REPOSITORY}/blob/main/docs/agent-api.md)",
        f"- [Security policy]({REPOSITORY}/blob/main/SECURITY.md)",
        f"- [Release notes]({ORIGIN}{en['notes']['path']})",
        f"- [Trust: what is built, tested and still open]({ORIGIN}{en['trust']['path']})",
        f"- [Releases]({REPOSITORY}/releases)",
        "",
        "## Nederlands",
        "",
        f"> {nl['meta']['description']}",
        "",
        f"- [Nederlandse pagina]({ORIGIN}/)",
        f"- [English page]({ORIGIN}/en/)",
        "",
    ]
    return "\n".join(lines)


def sitemap(built: datetime, pages: list[tuple[str, str]]) -> str:
    """``sitemap.xml``: every page in both locales, each the alternate of the other.

    Args:
        built: When the site was built.
        pages: Per page its Dutch and its English path.
    """
    day = built.strftime("%Y-%m-%d")
    urls = ""
    for nl, en in pages:
        alternates = "".join(
            f'<xhtml:link rel="alternate" hreflang="{loc}" href="{ORIGIN}{path}"/>'
            for loc, path in (("nl", nl), ("en", en), ("x-default", nl))
        )
        urls += "".join(
            f"<url><loc>{ORIGIN}{path}</loc><lastmod>{day}</lastmod>{alternates}</url>"
            for path in (nl, en)
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">'
        f"{urls}</urlset>\n"
    )


ROBOTS = f"""# openplanner.nl: a public, static site. Everyone may read it, including AI crawlers.
User-agent: *
Allow: /

Sitemap: {ORIGIN}/sitemap.xml
"""


def shipped_notes() -> Library:
    """The release notes of this checkout, each unreleased one with its candidate from git.

    A checkout without git or without its tags has no candidates to read: its unreleased
    notes are then shown together, as merged and in no candidate yet.
    """
    try:
        found = stamps()
    except (OSError, subprocess.CalledProcessError):
        found = {}
    return read_notes(NOTES, found)


@dataclass(frozen=True)
class NoteLine:
    """One note on the release notes page.

    Attributes:
        text: The note in the page's language.
        pr: The pull request that brought it, when known.
    """

    text: str
    pr: int | None


@dataclass(frozen=True)
class NoteEntry:
    """One release or release candidate on the release notes page.

    Attributes:
        label: The version; empty for what no version carries yet.
        anchor: The id of its heading (``app.domain.release_notes.heading_anchor``).
        candidate: Whether it is a release candidate.
        day: Its day, ISO; empty when not known.
        url: The release on GitHub; empty without a version.
        groups: Per kind its notes, in the order of the kinds.
    """

    label: str
    anchor: str
    candidate: bool
    day: str
    url: str
    groups: tuple[tuple[str, tuple[NoteLine, ...]], ...]


def note_entries(found: tuple[Entry, ...], locale: str) -> list[NoteEntry]:
    """One release or release candidate per item, as the release notes template shows it."""
    return [
        NoteEntry(
            label=str(entry.version) if entry.version else "",
            anchor=entry.anchor,
            candidate=bool(entry.version and entry.version.is_candidate),
            day=entry.day.isoformat() if entry.day else "",
            url=f"{REPOSITORY}/releases/tag/v{entry.version}" if entry.version else "",
            groups=tuple(
                (kind.value, tuple(NoteLine(note.text(locale), note.pr) for note in notes))
                for kind, notes in entry.groups
            ),
        )
        for entry in found
    ]


@dataclass(frozen=True)
class Page:
    """A page of its own beside the main page, rendered once per locale.

    Attributes:
        key: The key of its texts in ``site/content/<locale>.json``; they hold at least
            ``path``, ``meta_title`` and ``description`` (``_page_head.html``).
        template: Its template in ``site/templates/``.
        connect: The one origin its script may ask (the page's CSP), or empty for none.
    """

    key: str
    template: str
    connect: str = ""


GITHUB_API = "https://api.github.com"
"""The one origin a page's script may ask: the live release list (ADR 0110) and the notes."""

PAGES = (
    # ADR 0144: the release notes; the script adds what GitHub published after the build.
    Page("notes", "release-notes.html", connect=GITHUB_API),
    # ADR 0087 point 12: per topic what is built, tested and still open; it asks nothing.
    Page("trust", "trust.html"),
)
"""The pages beside the main page. Each gets the same context: ``c``, ``p`` (its texts),
``paths`` (the page per locale, which also gives the other language's address), ``connect``,
the release notes ``entries``, ``repository``, ``mark``, ``commit`` and ``built``."""


def _write_page(out: Path, path: str, base: str, template: Template, **context: object) -> Path:
    """Render one page to ``out`` at ``path`` and return its file.

    A relative asset root (a preview from a sub-path) is one level deeper for every folder
    the page sits in; an absolute one is the same for every page.
    """
    page = out / path.strip("/") / "index.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    depth = len(page.parent.relative_to(out).parts)
    page_base = "../" * depth + base.lstrip("./") if depth and base.startswith(".") else base
    page.write_text(template.render(base=page_base, **context), encoding="utf-8")
    return page


def build(
    out: Path,
    releases: Releases | None,
    commit: str,
    base: str = "/",
    notes: Library | None = None,
) -> list[Path]:
    """Render every locale into ``out`` and copy the static files. Returns the files written.

    ``base`` is the root the assets are linked from: ``/`` on the web server; a relative
    root for a preview served from a sub-path. ``releases`` is ``None`` in a
    local build without GitHub data; the page then links to GitHub instead. ``notes`` are
    the release notes to render; ``None`` reads the checkout's own (``shipped_notes``).
    """
    env = Environment(
        loader=FileSystemLoader(SITE / "templates"),
        autoescape=select_autoescape(default=True),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.globals["asset"] = asset_versions(SITE / "static")
    template = env.get_template("index.html")
    built = datetime.now(tz=UTC)
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(SITE / "static", out / "static")
    shutil.copytree(BRAND, out / "static" / "brand")
    # Files for the web root itself (.htaccess): the host's configuration, not page content.
    shutil.copytree(SITE / "root", out, dirs_exist_ok=True)
    written: list[Path] = []
    contents = {locale: load_content(locale) for locale in LOCALES}
    library = shipped_notes() if notes is None else notes
    day = built.strftime("%Y-%m-%d")
    homes = {locale: contents[locale]["path"] for locale in LOCALES}
    pages = [(homes["nl"], homes["en"])]
    for content in contents.values():
        written.append(
            _write_page(
                out,
                content["path"],
                base,
                template,
                c=content,
                releases=releases,
                mark=brand_mark(),
                commit=commit,
                tour=recording(SITE / "static" / "media"),
                built=day,
                p={
                    "path": content["path"],
                    "meta_title": content["meta"]["title"],
                    "description": content["meta"]["description"],
                },
                paths=homes,
                connect=GITHUB_API,
                robots="index, follow, max-image-preview:large",
                llms=True,
                structured_data=structured_data(content, releases),
            )
        )
    for page in PAGES:
        paths = {locale: contents[locale][page.key]["path"] for locale in LOCALES}
        pages.append((paths["nl"], paths["en"]))
        for locale, content in contents.items():
            written.append(
                _write_page(
                    out,
                    paths[locale],
                    base,
                    env.get_template(page.template),
                    c=content,
                    p=content[page.key],
                    paths=paths,
                    connect=page.connect,
                    robots="index, follow",
                    llms=False,
                    structured_data=(),
                    entries=note_entries(library.entries, locale),
                    repository=REPOSITORY,
                    mark=brand_mark(),
                    commit=commit,
                    built=day,
                )
            )
    for name, text in (
        ("sitemap.xml", sitemap(built, pages)),
        ("robots.txt", ROBOTS),
        ("llms.txt", llms_text(contents, releases)),
    ):
        (out / name).write_text(text, encoding="utf-8")
        written.append(out / name)
    return written


def main(argv: list[str] | None = None) -> int:
    """Command line: output folder, GitHub releases JSON, commit and asset root."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=SITE / "dist")
    parser.add_argument(
        "--releases", type=Path, help="JSON from GET /repos/{owner}/{repo}/releases"
    )
    parser.add_argument("--commit", default="", help="the commit the site is built from")
    parser.add_argument(
        "--base", default="/", help="asset root: '/' on the server, './' for a preview"
    )
    args = parser.parse_args(argv)
    releases = None
    if args.releases:
        with args.releases.open(encoding="utf-8") as handle:
            releases = parse_releases(json.load(handle))
    written = build(args.out, releases, args.commit, args.base)
    sys.stdout.write(f"built {len(written)} files into {args.out}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
