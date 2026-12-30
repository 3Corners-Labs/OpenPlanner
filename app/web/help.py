"""The manual: Markdown in ``docs/manual/{locale}/``, read on GitHub and shown in the portal.

One file per admin screen (a *topic*, ADR 0033). The first ``#`` heading is the title. A
section that explains one input starts with a marker on the line before its heading; the
portal shows that section in the input's (i) disclosure and anchors it on the help page::

    <!-- field: slot_minutes -->
    ### Duur van een afspraak

A section ends at the next heading of its level or higher, or at the next marker. The
splitter reads lines, so a manual file has no headings inside code blocks. Raw HTML is off:
the marker is removed before rendering and anything else in angle brackets is escaped.
Links to another manual file (``group-agenda.md``) become portal links (``/admin/help/...``).
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from markdown_it import MarkdownIt
from markdown_it.renderer import RendererHTML
from markdown_it.token import Token
from markdown_it.utils import EnvType, OptionsDict
from markupsafe import Markup

from app.domain.authorization import Permission

MANUAL_DIR = Path(__file__).resolve().parents[2] / "docs" / "manual"
"""The manual in the repository; the image ships it at the same place (Dockerfile)."""

FALLBACK_LOCALE = "nl"
"""Shown when a topic is missing in the admin's language (ADR 0004: Dutch default)."""

HELP_PATH = "/admin/help"
"""Where the portal shows the manual."""


@dataclass(frozen=True)
class HelpTopic:
    """One documented admin screen.

    Attributes:
        slug: File name without ``.md`` and the last part of the help URL.
        paths: The route templates of the screen; their pages link to the topic.
        permission: The screen's permission; the topic list only shows topics the admin can
            open (the matrix decides, ADR 0014).
    """

    slug: str
    paths: tuple[str, ...]
    permission: Permission


TOPICS = (
    HelpTopic(
        "overview",
        ("/admin/", "/admin/overview/add", "/admin/overview/edit"),
        Permission.DASHBOARD_VIEW,
    ),
    # ADR 0047 steps 3 and 5: the groups list and the organisation's own page.
    HelpTopic("groups", ("/admin/groups", "/admin/groups/new"), Permission.GROUP_VIEW),
    # ADR 0047 step 4: the group's first tab, with the readiness checklist.
    HelpTopic("group-overview", ("/admin/groups/{slug}",), Permission.GROUP_VIEW),
    HelpTopic(
        "organisation",
        (
            "/admin/organisations",
            "/admin/organisations/{org}",
            "/admin/organisations/new",
            "/admin/organisations/{org}/edit",
            "/admin/organisations/{org}/delete",
        ),
        Permission.ORGANISATION_VIEW,
    ),
    HelpTopic(
        "group-settings",
        ("/admin/groups/{slug}/settings", "/admin/groups/{slug}/settings/archive"),
        Permission.GROUP_EDIT,
    ),
    HelpTopic("branding", ("/admin/organisations/{org}/branding",), Permission.BRANDING_MANAGE),
    HelpTopic("rights-matrix", ("/admin/matrix",), Permission.MATRIX_VIEW),
    HelpTopic(
        "roles",
        ("/admin/roles", "/admin/roles/new", "/admin/roles/{role_id}"),
        Permission.ROLES_MANAGE,
    ),
    HelpTopic("retention", ("/admin/retention",), Permission.RETENTION_VIEW),
    # ADR 0117: how the groups are used, as counts without personal data.
    HelpTopic(
        "reports",
        ("/admin/reports", "/admin/organisations/{org}/usage", "/admin/groups/{slug}/usage"),
        Permission.REPORTS_VIEW,
    ),
    HelpTopic(
        "staff",
        (
            "/admin/staff",
            "/admin/staff/invite",
            "/admin/staff/{member_id}",
            "/admin/staff/{member_id}/screen-name",
            "/admin/staff/directory/email/form",
            "/admin/staff/directory/email",
        ),
        Permission.STAFF_VIEW,
    ),
    HelpTopic("my-sessions", ("/admin/rights/sessions",), Permission.RIGHTS_VIEW),
    # ADR 0123 step 5d: the own screen name.
    HelpTopic(
        "my-profile",
        ("/admin/rights/profile", "/admin/rights/profile/screen-name"),
        Permission.RIGHTS_VIEW,
    ),
    HelpTopic("idp-mapping", ("/admin/idp-mapping",), Permission.IDP_MAPPING_VIEW),
    HelpTopic("audit", ("/admin/audit",), Permission.AUDIT_VIEW),
    HelpTopic(
        "embedding",
        ("/admin/organisations/{org}/embedding",),
        Permission.EMBEDDING_MANAGE,
    ),
    # ADR 0121: the organisation's skill catalogue and capacity pools, one screen.
    HelpTopic(
        "organisation-skills-capacity",
        (
            "/admin/organisations/{org}/skills",
            "/admin/organisations/{org}/skills/chain",
            "/admin/organisations/{org}/skills/{skill_id}",
            "/admin/organisations/{org}/skills/{skill_id}/archive",
            "/admin/organisations/{org}/capacity/{pool_id}",
            "/admin/organisations/{org}/capacity/{pool_id}/archive",
        ),
        Permission.ORGANISATION_VIEW,
    ),
    # ADR 0122 step 4: the staffing of a counted pool, pages under the pool's own page.
    HelpTopic(
        "organisation-pool-staffing",
        (
            "/admin/organisations/{org}/capacity/{pool_id}/staffing",
            "/admin/organisations/{org}/capacity/{pool_id}/staffing/{rule_id}",
            "/admin/organisations/{org}/capacity/{pool_id}/staffing/{rule_id}/split",
            "/admin/organisations/{org}/capacity/{pool_id}/exceptions",
            "/admin/organisations/{org}/capacity/{pool_id}/exceptions/{override_id}",
        ),
        Permission.CAPACITY_MANAGE,
    ),
    HelpTopic(
        "queue",
        (
            "/admin/groups/{slug}/queue",
            "/admin/groups/{slug}/queue/{booking_id}",
            "/admin/groups/{slug}/queue/requests/{request_id}",
        ),
        Permission.QUEUE_WORK,
    ),
    HelpTopic(
        "organisation-contacts",
        ("/admin/organisations/{org}/contacts",),
        Permission.ORGANISATION_CLOSURE,
    ),
    # ADR 0083: the organisation's own identity providers (the *Login* sub-tab).
    HelpTopic(
        "organisation-login",
        (
            "/admin/organisations/{org}/login",
            "/admin/organisations/{org}/login/new",
            "/admin/organisations/{org}/login/{idp_key}",
        ),
        Permission.IDENTITY_PROVIDERS_VIEW,
    ),
    # ADR 0099: the organisation's configuration as a JSON document.
    HelpTopic(
        "organisation-configuration",
        ("/admin/organisations/{org}/configuration",),
        Permission.SETTINGS_ORGANISATION_MANAGE,
    ),
    HelpTopic("group-contacts", ("/admin/groups/{slug}/contact",), Permission.CLOSURE_MANAGE),
    HelpTopic(
        "group-closure",
        (
            "/admin/groups/{slug}/closure",
            "/admin/groups/{slug}/closure/bookings/{booking_id}/move",
        ),
        Permission.CLOSURE_MANAGE,
    ),
    HelpTopic(
        "organisation-closure",
        ("/admin/organisations/{org}/closure",),
        Permission.ORGANISATION_CLOSURE,
    ),
    HelpTopic(
        "group-booking-form",
        ("/admin/groups/{slug}/settings/form", "/admin/groups/{slug}/settings/form/{key}"),
        Permission.GROUP_EDIT,
    ),
    # ADR 0081: subjects, routing questions and the mapping to the contact center.
    HelpTopic(
        "group-routing",
        (
            "/admin/groups/{slug}/settings/routing",
            "/admin/groups/{slug}/settings/routing/subjects/{code}",
        ),
        Permission.GROUP_EDIT,
    ),
    # ADR 0121 step 2d: the flows of a service, a sub-tab of its settings.
    HelpTopic(
        "group-flows",
        (
            "/admin/groups/{slug}/flows",
            "/admin/groups/{slug}/flows/new",
            "/admin/groups/{slug}/flows/{code}",
            "/admin/groups/{slug}/flows/{code}/subjects/{subject}",
            "/admin/groups/{slug}/flows/{code}/prepare",
            "/admin/groups/{slug}/flows/{code}/publish",
            "/admin/groups/{slug}/flows/{code}/discard",
            "/admin/groups/{slug}/flows/{code}/activate",
            "/admin/groups/{slug}/flows/{code}/archive",
            "/admin/groups/{slug}/flows/{code}/delete",
        ),
        Permission.GROUP_EDIT,
    ),
    HelpTopic(
        "closure-scenarios",
        tuple(
            f"{base}/closure/scenarios{suffix}"
            for base in ("/admin/organisations/{org}", "/admin/groups/{slug}")
            for suffix in ("", "/{scenario_id}", "/{scenario_id}/contacts")
        ),
        Permission.CLOSURE_MANAGE,
    ),
    HelpTopic(
        "group-agenda",
        (
            "/admin/groups/{slug}/agenda",
            "/admin/groups/{slug}/bookings/{booking_id}",
            "/admin/groups/{slug}/agenda/week",
            "/admin/groups/{slug}/agenda/bookings/{booking_id}/move",
            "/admin/groups/{slug}/agenda/bookings/{booking_id}/cancel",
            "/admin/groups/{slug}/agenda/bookings/{booking_id}/rebook",
            "/admin/groups/{slug}/agenda/slot-rebook",
            "/admin/groups/{slug}/agenda/waiting",
            "/admin/groups/{slug}/agenda/new-bookings",
            "/admin/groups/{slug}/agenda/new-bookings/review",
            "/admin/groups/{slug}/agenda/new-bookings/cancel",
            "/admin/groups/{slug}/agenda/bookings/{booking_id}/propose",
            "/admin/groups/{slug}/agenda/slot-propose",
        ),
        Permission.BOOKINGS_VIEW,
    ),
    HelpTopic("maintenance", ("/admin/maintenance",), Permission.SYSTEM_MAINTENANCE),
    # ADR 0073, ADR 0131: the organisation's integrations, with the sender domain check.
    # ADR 0132 step 1: the contact center's setup, a sub-page of the integrations.
    HelpTopic(
        "organisation-integrations",
        (
            "/admin/organisations/{org}/integrations",
            "/admin/organisations/{org}/integrations/contact-center/provisioning",
        ),
        Permission.INTEGRATIONS_VIEW,
    ),
    # ADR 0085: the log destinations of the platform.
    HelpTopic(
        "logging",
        ("/admin/logging", "/admin/logging/new", "/admin/logging/{destination_id}"),
        Permission.LOGGING_VIEW,
    ),
    # ADR 0101: one topic for the sub-tabs of Advanced settings (Proxy: ADR 0129 step 2a).
    HelpTopic(
        "advanced-settings",
        (
            "/admin/settings",
            "/admin/settings/proxy",
            "/admin/settings/values",
            "/admin/settings/package",
        ),
        Permission.SETTINGS_PLATFORM_VIEW,
    ),
    # ADR 0063: the Data fields card on Advanced settings; no route of its own.
    HelpTopic("data-fields", (), Permission.SETTINGS_PLATFORM_VIEW),
    HelpTopic(
        "organisation-settings",
        ("/admin/organisations/{org}/settings",),
        Permission.SETTINGS_ORGANISATION_MANAGE,
    ),
    # ADR 0136 step 2: the instruction video of the test call, next to the branding and the texts.
    HelpTopic(
        "organisation-instruction",
        ("/admin/organisations/{org}/instruction",),
        Permission.BRANDING_MANAGE,
    ),
    HelpTopic(
        "global-texts",
        ("/admin/settings/texts", "/admin/settings/texts/{text_locale}"),
        Permission.TEXTS_GLOBAL_MANAGE,
    ),
    HelpTopic(
        "organisation-texts",
        ("/admin/organisations/{org}/texts", "/admin/organisations/{org}/texts/{text_locale}"),
        Permission.TEXTS_ORGANISATION_MANAGE,
    ),
    # ADR 0033: topics for the screens that had none at v0.3.0.
    HelpTopic("integrations", ("/admin/integrations",), Permission.INTEGRATIONS_MANAGE),
    HelpTopic(
        "api-clients",
        ("/admin/api", "/admin/api/clients/new", "/admin/api/clients/{client_id}"),
        Permission.API_CLIENTS_MANAGE,
    ),
    HelpTopic(
        "holidays",
        ("/admin/holidays", "/admin/holidays/{calendar}"),
        Permission.HOLIDAYS_MANAGE,
    ),
    HelpTopic("updates", ("/admin/updates",), Permission.SYSTEM_UPDATE),
    HelpTopic("approvals", ("/admin/approvals",), Permission.SETTINGS_PLATFORM_MANAGE),
    HelpTopic(
        "group-staffing",
        (
            "/admin/groups/{slug}/staffing",
            "/admin/groups/{slug}/staffing/{rule_id}",
            "/admin/groups/{slug}/staffing/{rule_id}/split",
            "/admin/groups/{slug}/exceptions",
            "/admin/groups/{slug}/exceptions/{override_id}",
            "/admin/groups/{slug}/holidays",
        ),
        Permission.SCHEDULE_MANAGE,
    ),
    HelpTopic(
        "group-reminders-messages",
        (
            "/admin/groups/{slug}/reminders",
            "/admin/groups/{slug}/reminders/{channel}/{minutes}",
            "/admin/groups/{slug}/messages",
            "/admin/groups/{slug}/messages/{text_locale}",
        ),
        Permission.REMINDERS_MANAGE,
    ),
    HelpTopic(
        "organisation-holidays",
        ("/admin/organisations/{org}/holidays",),
        Permission.HOLIDAYS_ASSIGN,
    ),
    HelpTopic("rights", ("/admin/rights",), Permission.RIGHTS_VIEW),
    # ADR 0082 point 14: the step-by-step set-up of the contact center; no route of its own, it
    # is linked from the group's contact-center fields and from the alert targets.
    HelpTopic("contact-center-setup", (), Permission.GROUP_EDIT),
)
"""Every topic of the manual; a test checks the files and the admin pages against it."""

_BY_SLUG = {t.slug: t for t in TOPICS}
_BY_PATH = {path: t for t in TOPICS for path in t.paths}


def topic(slug: str) -> HelpTopic | None:
    """Return the topic called ``slug``, if any."""
    return _BY_SLUG.get(slug)


def topic_for_path(route_path: str) -> HelpTopic | None:
    """Return the topic of a route template such as ``/admin/groups/{slug}/settings``."""
    return _BY_PATH.get(route_path)


class ManualError(ValueError):
    """A manual file breaks the conventions of this module (a bug in the repository)."""


@dataclass(frozen=True)
class HelpSection:
    """The explanation of one input.

    Attributes:
        key: The input's name, from the marker.
        heading: The section's heading as written.
        html: The body below the heading, rendered.
    """

    key: str
    heading: str
    html: Markup


@dataclass(frozen=True)
class HelpPage:
    """One topic in one language, ready for a template.

    Attributes:
        slug: The topic.
        locale: The language the text is in (may be the fallback).
        title: The first heading.
        html: The whole page below the title; marked headings carry ``id="field-<key>"``.
        sections: The marked sections by input name, in page order.
        topic_links: Topics this page links to, for the link check.
    """

    slug: str
    locale: str
    title: str
    html: Markup
    sections: Mapping[str, HelpSection] = field(default_factory=dict)
    topic_links: tuple[str, ...] = ()

    def more(self, key: str) -> Markup | None:
        """Return the explanation of input ``key`` for its (i) disclosure, if written."""
        section = self.sections.get(key)
        return section.html if section else None

    def link(self, key: str) -> str:
        """Return the help page URL anchored at input ``key``."""
        return f"{HELP_PATH}/{self.slug}#field-{key}"


_MARKER = re.compile(r"^<!--\s*field:\s*([a-z][a-z0-9_]*)\s*-->\s*$")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_MANUAL_LINK = re.compile(r"^([a-z0-9][a-z0-9-]*)\.md(#[\w-]+)?$")
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def _markdown() -> MarkdownIt:
    """Return the renderer: CommonMark plus tables, raw HTML off, manual links rewritten."""
    md = MarkdownIt("commonmark", {"html": False}).enable("table")

    def link_open(
        renderer: RendererHTML,
        tokens: Sequence[Token],
        idx: int,
        options: OptionsDict,
        env: EnvType,
    ) -> str:
        token = tokens[idx]
        match = _MANUAL_LINK.fullmatch(str(token.attrGet("href") or ""))
        if match:
            env.setdefault("topic_links", []).append(match.group(1))
            token.attrSet("href", f"{HELP_PATH}/{match.group(1)}{match.group(2) or ''}")
        return renderer.renderToken(tokens, idx, options, env)

    md.add_render_rule("link_open", link_open)
    return md


_MD = _markdown()


def _trusted(html: str) -> Markup:
    """Mark renderer output as safe for templates.

    Only for output of ``_MD``: raw HTML is off, so every ``<`` in the source arrives
    escaped, and the only markup added here is a heading whose id matches ``_MARKER``.
    """
    return Markup(html)  # noqa: S704  # nosec B704 - see docstring; tested in test_help.py


def render_markdown(text: str) -> Markup:
    """Render Markdown that ships with the application the way the manual is rendered.

    For text from the repository only (the release notes): raw HTML is off, so anything in
    angle brackets arrives escaped.
    """
    return _trusted(_MD.render(text))


@dataclass
class _Open:
    """A marked section being collected."""

    key: str
    level: int
    heading: str
    lines: list[str] = field(default_factory=list)


def parse(slug: str, locale: str, text: str) -> HelpPage:
    """Split and render one manual file.

    Raises:
        ManualError: No title, a marker not followed by a heading, or a field marked twice.
    """
    env: dict[str, list[str]] = {}
    title: str | None = None
    parts: list[str] = []
    sections: dict[str, HelpSection] = {}
    plain: list[str] = []
    pending: str | None = None
    current: _Open | None = None

    def flush_plain() -> None:
        if plain:
            parts.append(_MD.render("\n".join(plain), env))
            plain.clear()

    def close() -> None:
        nonlocal current
        if current is None:
            return
        body = _trusted(_MD.render("\n".join(current.lines), env))
        heading = _MD.renderInline(current.heading, env)
        parts.append(f'<h{current.level} id="field-{current.key}">{heading}</h{current.level}>')
        parts.append(body)
        sections[current.key] = HelpSection(current.key, current.heading, body)
        current = None

    for line in text.splitlines():
        marker = _MARKER.match(line)
        if marker:
            close()
            flush_plain()
            if marker.group(1) in sections or marker.group(1) == pending:
                raise ManualError(f"{slug}/{locale}: field {marker.group(1)} marked twice")
            pending = marker.group(1)
            continue
        heading = _HEADING.match(line)
        if pending is not None:
            if heading is None:
                if line.strip():
                    raise ManualError(f"{slug}/{locale}: marker {pending} needs a heading")
                continue
            current = _Open(pending, len(heading.group(1)), heading.group(2))
            pending = None
            continue
        if heading and title is None and len(heading.group(1)) == 1:
            title = heading.group(2)
            continue
        if heading and current is not None and len(heading.group(1)) <= current.level:
            close()
        (current.lines if current is not None else plain).append(line)
    if pending is not None:
        raise ManualError(f"{slug}/{locale}: marker {pending} needs a heading")
    close()
    flush_plain()
    if title is None:
        raise ManualError(f"{slug}/{locale}: no title")
    return HelpPage(
        slug=slug,
        locale=locale,
        title=title,
        html=_trusted("".join(parts)),
        sections=sections,
        topic_links=tuple(env.get("topic_links", ())),
    )


class Manual:
    """The manual files under ``root``, read once per topic and language.

    Args:
        root: The directory with one folder per locale.
    """

    def __init__(self, root: Path) -> None:
        """Remember where the manual is."""
        self._root = root
        self._read = cache(self._load)

    def page(self, slug: str, locale: str) -> HelpPage | None:
        """Return topic ``slug`` in ``locale``, else in Dutch, else ``None``.

        Only plain names are looked up, so a request can never name a path.
        """
        if not (_SLUG.fullmatch(slug) and _SLUG.fullmatch(locale)):
            return None
        return self._read(slug, locale) or self._read(slug, FALLBACK_LOCALE)

    def _load(self, slug: str, locale: str) -> HelpPage | None:
        """Read and parse one file, or return ``None`` if it does not exist."""
        path = self._root / locale / f"{slug}.md"
        if not path.is_file():
            return None
        return parse(slug, locale, path.read_text(encoding="utf-8"))


@cache
def shipped_manual() -> Manual:
    """Return the manual that ships with the application."""
    return Manual(MANUAL_DIR)
