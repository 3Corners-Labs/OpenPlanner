"""The platform aggregate of the version-1 configuration document (ADR 0099 point 3).

The ``platform`` section holds what the superuser configures for the whole installation:
the class C settings, the sealed platform secrets, the machine API switch, the log
destinations, the custom roles and the holiday calendars with their days. Each kind's rules
call the functions the admin screens call (settings parsing and bounds, ``validate_draft``,
``RoleDraft``, the holiday dataclasses), so a document can do nothing the portal forbids. The
rules across objects (environment locks, the combination of settings, the login suffix, a
calendar still in use) are in ``INTEGRITY``.
"""

from collections.abc import Iterator, Mapping
from dataclasses import replace
from datetime import date

from app.domain.authorization import Permission
from app.domain.configuration_changes import (
    Change,
    ChangeAction,
    IntegrityRule,
    Refusal,
    Resolution,
    RuleContext,
)
from app.domain.configuration_checks import (
    combination_refusal,
    int_setting,
    setting_entry_check,
    strings_of,
    text_of,
)
from app.domain.configuration_schema import (
    Collection,
    Kind,
    Shape,
    boolean,
    secret,
    setting,
    strings,
    text,
)
from app.domain.configuration_tree import Entity, walk
from app.domain.configuration_v1_calendars import INTEGRITY as CALENDAR_INTEGRITY
from app.domain.configuration_v1_names import (
    API_SETTINGS_KIND,
    HOLIDAY_CALENDAR_KIND,
    HOLIDAY_KIND,
    LOG_DESTINATION_KIND,
    ORGANISATION_KIND,
    PLATFORM_KIND,
    PLATFORM_LANGUAGE_KIND,
    PLATFORM_SECRET_KIND,
    PLATFORM_SETTING_KIND,
    PLATFORM_TEXT_KIND,
    PROVIDER_DOMAIN_KIND,
    ROLE_KIND,
)
from app.domain.configuration_values import Json, Secret, Value
from app.domain.errors import DomainError, ErrorCode
from app.domain.held_changes import MODE_KEY, WAIT_KEY
from app.domain.languages import MAX_AUTONYM_LENGTH, MAX_CODE_LENGTH, clean_autonym, clean_code
from app.domain.log_destinations import (
    DEFAULT_CATEGORIES,
    LEVELS,
    SHIPPED_CATEGORIES,
    DestinationDraft,
    DestinationKind,
    categories_text,
    validate_draft,
    validate_secret,
)
from app.domain.log_events import LogCategory
from app.domain.login_domains import overlaps
from app.domain.message_texts import MAX_BODY_LENGTH, clean_global_text
from app.domain.roles import RoleDraft
from app.domain.scheduling import check_name, check_name_and_slug
from app.domain.settings_registry import BY_KEY, REGISTRY, SettingClass, SettingSpec
from app.domain.settings_service import LOGIN_SUFFIX, editable, parse

PLATFORM_MANAGE = Permission.SETTINGS_PLATFORM_MANAGE
SHIPPED_LOCALES = frozenset({"nl", "en"})
"""The languages with a catalogue of their own: always served, never a ``languages`` row."""
WEBEX_SERVICE_APP = "webex_service_app"
"""The sealed tokens of the Webex Service App, written by the Webex adapter (ADR 0007)."""

TEMPORARY_SETTINGS = frozenset({"log_level"})
"""Settings the portal only sets for a limited time (ADR 0042 §6); a document never could."""

APPROVAL_SETTINGS = frozenset({MODE_KEY, WAIT_KEY})
"""Who approves a heavy change is a choice of this installation's people (ADR 0162 step 4): a
document could otherwise end it, or choose it where nobody can approve."""

SECRET_NAMES = frozenset(
    spec.key
    for spec in REGISTRY
    if spec.class_ is SettingClass.PLATFORM and spec.secret and editable(spec)
) | {WEBEX_SERVICE_APP}
"""The names a ``secrets`` entry may have: the class C secrets the portal writes (derived
from the registry) and the Webex Service App's tokens."""


def _flag(values: Mapping[str, Value], name: str) -> bool:
    """Return a boolean field of ``values``; anything but ``true`` is false."""
    return values.get(name) is True


def editable_setting(key: str) -> SettingSpec | None:
    """Return the registry entry of a class C setting a document may change, else ``None``.

    The portal's own rule (``settings_service.editable``) with three exclusions: secrets travel
    in ``secrets``, a setting that only holds for a limited time (``log_level``) would become
    permanent, and who approves a heavy change is chosen on the installation itself.
    """
    spec = BY_KEY.get(key)
    if spec is None or spec.class_ is not SettingClass.PLATFORM or spec.secret:
        return None
    left_out = TEMPORARY_SETTINGS | APPROVAL_SETTINGS
    return spec if editable(spec) and key not in left_out else None


_check_setting = setting_entry_check(editable_setting)


def _check_secret(
    merged: Mapping[str, Value], current: Mapping[str, Value] | None, context: RuleContext
) -> Mapping[str, Value]:
    """Check a platform secret: a name the portal writes, and a value the portal would take.

    A setting's secret goes through the portal's own rule (``settings_service.parse``), so it is
    kept as typed; the Service App's tokens, written by the adapter, only may not be blank.
    """
    name = text_of(merged, "name")
    if name not in SECRET_NAMES:
        raise DomainError(ErrorCode.SETTING_NOT_EDITABLE, name)
    value = merged.get("secret")
    if not isinstance(value, Secret):
        return merged
    if name == WEBEX_SERVICE_APP:  # the adapter's tokens, never typed
        plain = value.reveal().strip()
        if not plain:
            raise DomainError(ErrorCode.SETTING_INVALID, name)
        return {**merged, "secret": Secret(plain)}
    kept = parse(BY_KEY[name], value.reveal())  # a secret setting: the typed text itself
    return {**merged, "secret": Secret(str(kept))}


def _categories(text_value: str) -> frozenset[LogCategory]:
    """Read the stored comma-separated categories strictly: an unknown name is refused."""
    known = {str(category): category for category in SHIPPED_CATEGORIES}
    names = [part for part in text_value.split(",") if part]
    if any(name not in known for name in names):
        raise DomainError(ErrorCode.LOG_DESTINATION_INVALID, "categories")
    return frozenset(known[name] for name in names)


def _check_log_destination(
    merged: Mapping[str, Value], current: Mapping[str, Value] | None, context: RuleContext
) -> Mapping[str, Value]:
    """Check a log destination as the logging screen does, and return it cleaned."""
    try:
        kind = DestinationKind(text_of(merged, "kind"))
    except ValueError:
        raise DomainError(ErrorCode.LOG_DESTINATION_INVALID, "kind") from None
    name = text_of(merged, "name")
    clean = validate_draft(
        DestinationDraft(
            name=name,
            kind=kind,
            address=text_of(merged, "address"),
            index=text_of(merged, "index_name"),
            source=text_of(merged, "source"),
            min_level=text_of(merged, "min_level"),
            categories=_categories(text_of(merged, "categories")),
            include_diagnostic=_flag(merged, "include_diagnostic"),
            include_trace=_flag(merged, "include_trace"),
            ca_pem=text_of(merged, "ca_pem"),
        ),
        production=context.production,
    )
    if clean.name != name:
        raise DomainError(ErrorCode.LOG_DESTINATION_INVALID, "name")
    credential = merged.get("secret")
    if isinstance(credential, Secret):
        credential = Secret(validate_secret(kind, credential.reveal()))
    elif kind.needs_credential and (current is None or current.get("secret") is None):
        raise DomainError(ErrorCode.LOG_DESTINATION_INVALID, "secret")
    return {
        **merged,
        "kind": clean.kind.value,
        "address": clean.address,
        "index_name": clean.index,
        "source": clean.source,
        "min_level": clean.min_level,
        "categories": categories_text(clean.categories),
        "ca_pem": clean.ca_pem,
        **({"secret": credential} if credential is not None else {}),
    }


def _check_role(
    merged: Mapping[str, Value], current: Mapping[str, Value] | None, context: RuleContext
) -> Mapping[str, Value]:
    """Check a custom role: the definition's bounds, a fixed template, a free claim value."""
    claim = text_of(merged, "claim_value")
    if current is not None and current.get("template") != merged.get("template"):
        raise DomainError(ErrorCode.INVALID_CONFIGURATION, "template")
    draft = RoleDraft.create(
        template=text_of(merged, "template"),
        permissions=strings_of(merged, "permissions"),
        claim_value=claim,
        name_nl=text_of(merged, "name_nl"),
        name_en=text_of(merged, "name_en"),
    )
    if claim.casefold() in {value.casefold() for value in context.built_in_claim_values}:
        raise DomainError(ErrorCode.CLAIM_VALUE_TAKEN, "claim_value")
    permissions: list[Json] = [*sorted(p.value for p in draft.permissions)]
    return {
        **merged,
        "name_nl": draft.name_nl,
        "name_en": draft.name_en,
        "permissions": permissions,
    }


def _check_calendar(
    merged: Mapping[str, Value], current: Mapping[str, Value] | None, context: RuleContext
) -> Mapping[str, Value]:
    """Check a holiday calendar: a display name and a slug as organisations have them."""
    check_name_and_slug(text_of(merged, "name"), text_of(merged, "slug"))
    return merged


def _check_holiday(
    merged: Mapping[str, Value], current: Mapping[str, Value] | None, context: RuleContext
) -> Mapping[str, Value]:
    """Check a holiday: an ISO date written in full, and a name."""
    day = text_of(merged, "day")
    try:
        valid = date.fromisoformat(day).isoformat() == day
    except ValueError:
        valid = False
    if not valid:
        raise DomainError(ErrorCode.INVALID_CONFIGURATION, "day")
    check_name(text_of(merged, "name"))
    return merged


def _check_language(
    merged: Mapping[str, Value], current: Mapping[str, Value] | None, context: RuleContext
) -> Mapping[str, Value]:
    """Check a language as the Texts screen adds it: a code the platform has data for.

    The code is held to the shape of a locale code and to be written as the portal stores it;
    a shipped language is no row; the name is one plain line.
    """
    code = text_of(merged, "code")
    if clean_code(code) != code or code in SHIPPED_LOCALES:
        raise DomainError(ErrorCode.INVALID_CONFIGURATION, "code")
    if context.language_name(code) is None:
        raise DomainError(ErrorCode.INVALID_CONFIGURATION, "code")
    return {**merged, "autonym": clean_autonym(text_of(merged, "autonym"))}


def _check_platform_text(
    merged: Mapping[str, Value], current: Mapping[str, Value] | None, context: RuleContext
) -> Mapping[str, Value]:
    """Check a platform text as the Texts screen saves it, against the shipped Dutch text.

    The key must be one of the catalogue and the text keeps exactly the Dutch text's
    placeholders. The language is checked with the rules across objects, because the document
    may add it.
    """
    key = text_of(merged, "key")
    source = context.source_texts.get(key)
    if source is None:
        raise DomainError(ErrorCode.INVALID_CONFIGURATION, "key")
    return {**merged, "text": clean_global_text(key, text_of(merged, "text"), source)}


PLATFORM_SETTING = Kind(
    PLATFORM_SETTING_KIND,
    key=("key",),
    permission=PLATFORM_MANAGE,
    tables=frozenset({"platform_settings"}),
    fields=(text("key", required=True, max_length=64), setting("value")),
    check=_check_setting,
    derived=frozenset({"platform_settings.updated_at", "platform_settings.expires_at"}),
    description="The portal value of one class C setting.",
)
PLATFORM_SECRET = Kind(
    PLATFORM_SECRET_KIND,
    key=("name",),
    permission=PLATFORM_MANAGE,
    tables=frozenset({"integration_credentials"}),
    fields=(
        text("name", required=True, max_length=64),
        secret("secret", columns=("nonce", "ciphertext")),
    ),
    check=_check_secret,
    derived=frozenset({"integration_credentials.updated_at"}),
    description="A sealed platform secret: a class C secret setting or the Webex Service App.",
)
API_SETTINGS = Kind(
    API_SETTINGS_KIND,
    permission=Permission.API_CLIENTS_MANAGE,
    tables=frozenset({"api_settings"}),
    fields=(boolean("enabled", default=False), boolean("docs_public", default=False)),
    derived=frozenset({"api_settings.updated_at"}),
    description="The superuser's switches for the machine API.",
)
LOG_DESTINATION = Kind(
    LOG_DESTINATION_KIND,
    key=("name",),
    permission=Permission.LOGGING_MANAGE,
    tables=frozenset({"log_destinations"}),
    fields=(
        text("name", required=True, max_length=80),
        text("kind", required=True, choices=tuple(kind.value for kind in DestinationKind)),
        text("address", required=True, max_length=500),
        text("index_name", default="", max_length=120),
        text("source", default="", max_length=120),
        text("min_level", default="info", choices=LEVELS),
        text("categories", default=categories_text(DEFAULT_CATEGORIES), max_length=64),
        boolean("include_diagnostic", default=False),
        boolean("include_trace", default=False),
        boolean("enabled", default=False),
        text("ca_pem", default=""),
        secret("secret", columns=("secret_nonce", "secret_ciphertext")),
    ),
    check=_check_log_destination,
    derived=frozenset(
        {"log_destinations.created_at", "log_destinations.updated_at", "log_destinations.tested_at"}
    ),
    description="A place where copies of the log lines go.",
)
ROLE = Kind(
    ROLE_KIND,
    key=("claim_value",),
    permission=Permission.ROLES_MANAGE,
    tables=frozenset({"roles"}),
    fields=(
        text("claim_value", required=True, max_length=128),
        text("template", required=True, max_length=32),
        text("name_nl", required=True, max_length=80),
        text("name_en", required=True, max_length=80),
        strings("permissions"),
    ),
    check=_check_role,
    derived=frozenset({"roles.version"}),
    description="A custom role: a copy of a built-in template within its bounds.",
)
HOLIDAY = Kind(
    HOLIDAY_KIND,
    key=("day",),
    permission=Permission.HOLIDAYS_MANAGE,
    tables=frozenset({"holidays"}),
    fields=(text("day", required=True, max_length=10), text("name", required=True, max_length=200)),
    check=_check_holiday,
    description="One closed date of a holiday calendar.",
)
HOLIDAY_CALENDAR = Kind(
    HOLIDAY_CALENDAR_KIND,
    key=("slug",),
    permission=Permission.HOLIDAYS_MANAGE,
    tables=frozenset({"holiday_calendars"}),
    fields=(
        text("slug", required=True, max_length=64),
        text("name", required=True, max_length=200),
    ),
    collections=(Collection("days", HOLIDAY, Shape.MAP),),
    check=_check_calendar,
    description="A reusable set of closed days.",
)
PLATFORM_LANGUAGE = Kind(
    PLATFORM_LANGUAGE_KIND,
    key=("code",),
    permission=Permission.TEXTS_GLOBAL_MANAGE,
    tables=frozenset({"languages"}),
    fields=(
        text("code", required=True, max_length=MAX_CODE_LENGTH),
        text("autonym", required=True, max_length=MAX_AUTONYM_LENGTH),
        boolean("enabled", default=False),
    ),
    check=_check_language,
    description="A language beyond the shipped Dutch and English, named in itself.",
)
PLATFORM_TEXT = Kind(
    PLATFORM_TEXT_KIND,
    key=("locale", "key"),
    permission=Permission.TEXTS_GLOBAL_MANAGE,
    tables=frozenset({"global_texts"}),
    fields=(
        text("locale", required=True, max_length=MAX_CODE_LENGTH),
        text("key", required=True, max_length=128),
        text("text", required=True, max_length=MAX_BODY_LENGTH),
    ),
    check=_check_platform_text,
    description="The platform's own text of one catalogue key in one language.",
)
PLATFORM = Kind(
    PLATFORM_KIND,
    permission=PLATFORM_MANAGE,
    tables=frozenset({"settings_version"}),
    deletable=False,
    collections=(
        Collection("settings", PLATFORM_SETTING, Shape.MAP),
        Collection("secrets", PLATFORM_SECRET, Shape.MAP),
        Collection("api", API_SETTINGS, Shape.SINGLE),
        Collection("log_destinations", LOG_DESTINATION, Shape.ENTITIES),
        Collection("roles", ROLE, Shape.ENTITIES),
        Collection("holiday_calendars", HOLIDAY_CALENDAR, Shape.ENTITIES),
        Collection("languages", PLATFORM_LANGUAGE, Shape.ENTITIES),
        Collection("texts", PLATFORM_TEXT, Shape.MAP),
    ),
    derived=frozenset({"settings_version.version"}),
    description="What the superuser configures for the whole installation.",
)


def _touched(resolution: Resolution, *kinds: str) -> list[Change]:
    """Return the changes (writes and deletions) of objects of the given kinds."""
    return [c for c in (*resolution.changes, *resolution.deletions) if c.kind in kinds]


def _setting_values(resolution: Resolution) -> dict[str, object]:
    """Return the portal values of the class C settings as the resulting tree holds them."""
    return {
        entity.key[0]: entity.fields["value"]
        for _, entity in walk(resolution.resulting, PLATFORM_SETTING_KIND)
        if "value" in entity.fields
    }


def _locked(resolution: Resolution) -> Iterator[Refusal]:
    """Refuse a change to a setting or secret the environment locks (ADR 0042)."""
    for change in _touched(resolution, PLATFORM_SETTING_KIND, PLATFORM_SECRET_KIND):
        if change.key[0] in resolution.usage.locked_settings:
            yield Refusal(change.path, ErrorCode.SETTING_LOCKED, change.key[0])


def _combination(resolution: Resolution) -> Iterator[Refusal]:
    """Refuse settings that break a rule together (ADR 0042), as the portal's change does."""
    if _touched(resolution, PLATFORM_SETTING_KIND):
        found = combination_refusal(
            resolution, _setting_values(resolution), "platform.settings", "settings"
        )
        if found is not None:
            yield found


def _login_suffix(resolution: Resolution) -> Iterator[Refusal]:
    """Refuse a login suffix that overlaps a claimed login domain, and a claim that overlaps it."""
    values = _setting_values(resolution)
    suffix = values.get(
        LOGIN_SUFFIX, resolution.context.settings.get(LOGIN_SUFFIX, BY_KEY[LOGIN_SUFFIX].default)
    )
    if not isinstance(suffix, str):
        return
    for change in _touched(resolution, PLATFORM_SETTING_KIND):
        if change.key == (LOGIN_SUFFIX,) and any(
            overlaps(domain.key[0], suffix) for _, domain in _claims(resolution.resulting)
        ):
            yield Refusal(change.path, ErrorCode.IDP_DOMAIN_TAKEN, LOGIN_SUFFIX)
    for change in _touched(resolution, PROVIDER_DOMAIN_KIND):
        if change.action.value == "create" and overlaps(change.key[0], suffix):
            yield Refusal(change.path, ErrorCode.IDP_DOMAIN_TAKEN, "domain")


def _claims(root: Entity) -> Iterator[tuple[tuple[str, ...], Entity]]:
    """Yield the claimed login domains of a tree."""
    return walk(root, PROVIDER_DOMAIN_KIND)


def _languages(resolution: Resolution) -> dict[str, bool]:
    """Return the languages the platform would have, by code, with whether each is switched on."""
    return {
        entity.key[0]: entity.fields.get("enabled") is True
        for _, entity in walk(resolution.resulting, PLATFORM_LANGUAGE_KIND)
    }


def _text_languages(resolution: Resolution) -> Iterator[Refusal]:
    """Refuse a text in a language that is neither served nor added: the document may add it."""
    known = {*SHIPPED_LOCALES, *_languages(resolution)}
    for change in resolution.changes:
        if change.kind == PLATFORM_TEXT_KIND and change.key[0] not in known:
            yield Refusal(change.path, ErrorCode.INVALID_CONFIGURATION, "locale")


def _language_limit(resolution: Resolution) -> Iterator[Refusal]:
    """Refuse a document that adds a language past ``languages_max``, as the portal does."""
    adds = any(
        c.kind == PLATFORM_LANGUAGE_KIND and c.action is ChangeAction.CREATE
        for c in resolution.changes
    )
    if adds and len(_languages(resolution)) > int_setting(resolution.context, "languages_max"):
        yield Refusal("platform.languages", ErrorCode.INVALID_CONFIGURATION, "limit")


def _language_in_use(resolution: Resolution) -> Iterator[Refusal]:
    """Refuse to switch off or remove a language an organisation has as its default.

    A language that is off already, and only renamed, is left alone: the rule is about taking
    a served language away from an organisation, as the portal's switch and delete are.
    """
    before = _languages(replace(resolution, resulting=resolution.current))
    wanted = _languages(resolution)
    defaults = {
        entity.fields.get("default_locale")
        for _, entity in walk(resolution.resulting, ORGANISATION_KIND)
    }
    removed = {c.key[0] for c in resolution.deletions if c.kind == PLATFORM_LANGUAGE_KIND}
    for change in (*resolution.changes, *resolution.deletions):
        if change.kind != PLATFORM_LANGUAGE_KIND or change.key[0] not in defaults:
            continue
        code = change.key[0]
        if code in removed or (before.get(code, False) and not wanted.get(code, False)):
            yield Refusal(change.path, ErrorCode.INVALID_CONFIGURATION, "in_use")


def _language_removal(resolution: Resolution) -> Iterator[Refusal]:
    """Refuse to remove a language that is still switched on, as the portal's delete does.

    Removal takes the language's texts along; a served language is switched off in one apply and
    removed in the next, so no visitor loses a language the same moment its texts vanish.
    """
    served = {
        entity.key[0]
        for _, entity in walk(resolution.current, PLATFORM_LANGUAGE_KIND)
        if entity.fields.get("enabled") is True
    }
    for change in resolution.deletions:
        if change.kind == PLATFORM_LANGUAGE_KIND and change.key[0] in served:
            yield Refusal(change.path, ErrorCode.INVALID_CONFIGURATION, "enabled")


def _integrity(resolution: Resolution) -> Iterator[Refusal]:
    """Run every rule across the platform's objects."""
    yield from _locked(resolution)
    yield from _combination(resolution)
    yield from _login_suffix(resolution)
    yield from _text_languages(resolution)
    yield from _language_limit(resolution)
    yield from _language_in_use(resolution)
    yield from _language_removal(resolution)


INTEGRITY: tuple[IntegrityRule, ...] = (_integrity, *CALENDAR_INTEGRITY)
"""The rules across objects of this slice: environment locks, the combination of settings,
the login suffix against claimed domains, and the calendar rules."""
