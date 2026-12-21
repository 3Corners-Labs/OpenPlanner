"""Reading and writing the platform aggregate of a configuration document (ADR 0099 step 2).

``read_platform`` builds the current ``platform`` object (settings, secrets, the API switch, log
destinations, custom roles, holiday calendars with their days, the languages the superuser added
and the platform's own texts) in the form the version-1 kinds
of ``app.domain.configuration_v1_platform`` expect; ``WRITERS`` apply one planned ``Change`` of
those kinds inside the caller's transaction. Secrets are opened with the ``SecretBox`` when
read and sealed again under the names the portal uses (ADR 0008). Neither side bumps the
settings version or writes an audit event: the caller does both once per apply.
"""

import json
from collections.abc import Mapping
from datetime import UTC, date, datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.crypto import SecretBox
from app.adapters.db.config_common import Writer, invalid, need_box, opened, row_or_refuse
from app.adapters.db.identity_providers import SessionSuffixLedger
from app.adapters.db.models import (
    ApiSettingsRow,
    GlobalTextRow,
    HolidayCalendarRow,
    HolidayRow,
    IntegrationCredentialRow,
    LanguageRow,
    LogDestinationRow,
    LogDestinationStatusRow,
    PlatformSettingRow,
    RoleRow,
)
from app.adapters.db.platform_settings import SECRET_PREFIX
from app.adapters.db.record_names import log_destination_secret_name as log_secret_name
from app.domain.authorization import Permission
from app.domain.configuration_changes import Change, ChangeAction
from app.domain.configuration_tree import Entity
from app.domain.configuration_v1_names import (
    API_SETTINGS_KIND,
    HOLIDAY_CALENDAR_KIND,
    HOLIDAY_KIND,
    LOG_DESTINATION_KIND,
    PLATFORM_KIND,
    PLATFORM_LANGUAGE_KIND,
    PLATFORM_SECRET_KIND,
    PLATFORM_SETTING_KIND,
    PLATFORM_TEXT_KIND,
    ROLE_KIND,
)
from app.domain.configuration_v1_platform import SECRET_NAMES, WEBEX_SERVICE_APP, editable_setting
from app.domain.configuration_values import Json, Secret, Value
from app.domain.errors import ErrorCode
from app.domain.login_domains import record_suffix_move
from app.domain.settings_registry import BY_KEY
from app.domain.settings_service import LOGIN_SUFFIX

_API_SETTINGS_ID = 1
LOGIN_SUFFIX_DEFAULT = str(BY_KEY[LOGIN_SUFFIX].default)
_PERMISSIONS = frozenset(p.value for p in Permission)


def _now() -> datetime:
    """Return the time stamped on the bookkeeping columns of a written row."""
    return datetime.now(UTC)


def _entity(kind: str, key: tuple[str, ...], fields: Mapping[str, Value]) -> Entity:
    """Return one object of the current configuration."""
    return Entity(kind, key, fields=dict(fields))


# --- reading ---------------------------------------------------------------------------------


async def read_platform(session: AsyncSession, box: SecretBox | None) -> Entity:
    """Return the current ``platform`` object with everything it holds."""
    children = {
        "settings": await _read_settings(session),
        "secrets": await _read_secrets(session, box),
        "api": (await _read_api(session),),
        "log_destinations": await _read_log_destinations(session, box),
        "roles": await _read_roles(session),
        "holiday_calendars": await _read_calendars(session),
        "languages": await _read_languages(session),
        "texts": await _read_texts(session),
    }
    return Entity(PLATFORM_KIND, (), children=children)


async def _read_settings(session: AsyncSession) -> tuple[Entity, ...]:
    """Return the stored portal values a document may hold, ordered by key."""
    rows = await session.scalars(select(PlatformSettingRow).order_by(PlatformSettingRow.key))
    found: list[Entity] = []
    for row in rows:
        if editable_setting(row.key) is None:
            continue
        try:
            value = json.loads(row.value)
        except ValueError:
            continue
        if isinstance(value, bool | int | float | str):
            found.append(_entity(PLATFORM_SETTING_KIND, (row.key,), {"value": value}))
    return tuple(found)


def _credential_text(name: str, plaintext: str) -> str | None:
    """Return the secret of a credential row as the document holds it, or ``None``."""
    try:
        opened = json.loads(plaintext)
    except ValueError:
        return None
    if name == WEBEX_SERVICE_APP:
        return json.dumps(opened, sort_keys=True) if isinstance(opened, dict) else None
    if isinstance(opened, dict) and isinstance(opened.get("value"), str):
        return str(opened["value"])
    return None


def _secret_key(record: str) -> str | None:
    """Return the document name of a credential row, or ``None`` if a document does not hold it."""
    if record == WEBEX_SERVICE_APP:
        return record
    key = record.removeprefix(SECRET_PREFIX)
    held = record.startswith(SECRET_PREFIX) and key in SECRET_NAMES and key != WEBEX_SERVICE_APP
    return key if held else None


async def _read_secrets(session: AsyncSession, box: SecretBox | None) -> tuple[Entity, ...]:
    """Return the sealed platform secrets that are set, opened; none without a settings key."""
    if box is None:
        return ()
    rows = await session.scalars(
        select(IntegrationCredentialRow).order_by(IntegrationCredentialRow.name)
    )
    found: list[Entity] = []
    for row in rows:
        key = _secret_key(row.name)
        if key is None:
            continue
        secret = opened(box, row.name, row.nonce, row.ciphertext)
        text = None if secret is None else _credential_text(key, secret.reveal())
        if text is not None:
            found.append(_entity(PLATFORM_SECRET_KIND, (key,), {"secret": Secret(text)}))
    return tuple(found)


async def _read_api(session: AsyncSession) -> Entity:
    """Return the machine API switches (both off when never saved)."""
    row = await session.get(ApiSettingsRow, _API_SETTINGS_ID)
    return _entity(
        API_SETTINGS_KIND,
        (),
        {
            "enabled": bool(row.enabled) if row else False,
            "docs_public": bool(row.docs_public) if row else False,
        },
    )


async def _read_log_destinations(
    session: AsyncSession, box: SecretBox | None
) -> tuple[Entity, ...]:
    """Return the log destinations, ordered by name; a set credential is opened."""
    rows = await session.scalars(select(LogDestinationRow).order_by(LogDestinationRow.name))
    found: list[Entity] = []
    for row in rows:
        fields: dict[str, Value] = {
            "kind": row.kind,
            "address": row.address,
            "index_name": row.index_name,
            "source": row.source,
            "min_level": row.min_level,
            "categories": row.categories,
            "include_diagnostic": row.include_diagnostic,
            "include_trace": row.include_trace,
            "enabled": row.enabled,
            "ca_pem": row.ca_pem,
        }
        secret = opened(box, log_secret_name(row.id), row.secret_nonce, row.secret_ciphertext)
        if secret is not None:
            fields["secret"] = secret
        found.append(_entity(LOG_DESTINATION_KIND, (row.name,), fields))
    return tuple(found)


async def _read_roles(session: AsyncSession) -> tuple[Entity, ...]:
    """Return the custom roles, ordered by claim value; unknown permissions are dropped."""
    rows = await session.scalars(select(RoleRow).order_by(RoleRow.claim_value))
    return tuple(
        _entity(
            ROLE_KIND,
            (row.claim_value,),
            {
                "template": row.template,
                "name_nl": row.name_nl,
                "name_en": row.name_en,
                "permissions": [*sorted(p for p in row.permissions.split() if p in _PERMISSIONS)],
            },
        )
        for row in rows
    )


async def _read_calendars(session: AsyncSession) -> tuple[Entity, ...]:
    """Return the holiday calendars with their days, ordered by slug and date."""
    calendars = (
        await session.scalars(select(HolidayCalendarRow).order_by(HolidayCalendarRow.slug))
    ).all()
    holidays = await session.scalars(select(HolidayRow).order_by(HolidayRow.day))
    days: dict[int, list[Entity]] = {}
    for holiday in holidays:
        days.setdefault(holiday.calendar_id, []).append(
            _entity(HOLIDAY_KIND, (holiday.day.isoformat(),), {"name": holiday.name})
        )
    return tuple(
        Entity(
            HOLIDAY_CALENDAR_KIND,
            (calendar.slug,),
            fields={"name": calendar.name},
            children={"days": tuple(days.get(calendar.id, ()))},
        )
        for calendar in calendars
    )


async def _read_languages(session: AsyncSession) -> tuple[Entity, ...]:
    """Return the languages the superuser added, ordered by code."""
    rows = await session.scalars(select(LanguageRow).order_by(LanguageRow.code))
    return tuple(
        _entity(
            PLATFORM_LANGUAGE_KIND,
            (row.code,),
            {"autonym": row.autonym, "enabled": bool(row.enabled)},
        )
        for row in rows
    )


async def _read_texts(session: AsyncSession) -> tuple[Entity, ...]:
    """Return the platform's own texts, ordered by language and key."""
    rows = await session.scalars(
        select(GlobalTextRow).order_by(GlobalTextRow.locale, GlobalTextRow.key)
    )
    return tuple(
        _entity(PLATFORM_TEXT_KIND, (row.locale, row.key), {"text": row.text}) for row in rows
    )


# --- writing ---------------------------------------------------------------------------------


def _json_scalar(value: Value, field: str) -> Json:
    """Return a plain JSON value of a change, refusing a secret or a file."""
    if isinstance(value, Secret) or not (
        value is None or isinstance(value, bool | int | float | str | list | dict)
    ):
        raise invalid(field)
    return value


async def _write_setting(session: AsyncSession, box: SecretBox | None, change: Change) -> None:
    """Store, change or reset (delete = the default) the portal value of a setting."""
    key = change.key[0]
    old = await _stored_suffix(session) if key == LOGIN_SUFFIX else None
    if change.action is ChangeAction.DELETE:
        await session.execute(delete(PlatformSettingRow).where(PlatformSettingRow.key == key))
        await _suffix_moved(session, key, old, LOGIN_SUFFIX_DEFAULT)
        return
    value = _json_scalar(change.values["value"], "value")
    await session.merge(
        PlatformSettingRow(key=key, value=json.dumps(value), updated_at=_now(), expires_at=None)
    )
    await _suffix_moved(session, key, old, value)


async def _stored_suffix(session: AsyncSession) -> object:
    """Return the platform suffix the portal holds now: its stored value or the default."""
    row = await session.get(PlatformSettingRow, LOGIN_SUFFIX)
    return json.loads(row.value) if row is not None else LOGIN_SUFFIX_DEFAULT


async def _suffix_moved(session: AsyncSession, key: str, old: object, new: object) -> None:
    """Remember the platform suffix a document replaces (ADR 0106 point 10).

    The same rule as ``SettingsService``, for the one writer that does not go through it.
    """
    if key != LOGIN_SUFFIX:
        return
    await record_suffix_move(SessionSuffixLedger(session), str(old), str(new), _now())


def _credential_name(key: str) -> str:
    """Return the record name a platform secret is sealed under."""
    return key if key == WEBEX_SERVICE_APP else SECRET_PREFIX + key


async def _write_secret(session: AsyncSession, box: SecretBox | None, change: Change) -> None:
    """Seal, replace or remove (delete, or an explicit null) a platform secret."""
    key = change.key[0]
    name = _credential_name(key)
    value = change.values.get("secret")
    if change.action is ChangeAction.DELETE or value is None:
        await session.execute(
            delete(IntegrationCredentialRow).where(IntegrationCredentialRow.name == name)
        )
        return
    if not isinstance(value, Secret):
        raise invalid("secret")
    sealer = need_box(box)
    if key == WEBEX_SERVICE_APP:
        try:
            payload = json.loads(value.reveal())
        except ValueError:
            raise invalid("secret") from None
        if not isinstance(payload, dict):
            raise invalid("secret")
    else:
        payload = {"value": value.reveal()}
    nonce, ciphertext = sealer.seal(name, json.dumps(payload).encode())
    await session.merge(
        IntegrationCredentialRow(name=name, nonce=nonce, ciphertext=ciphertext, updated_at=_now())
    )


async def _write_api(session: AsyncSession, box: SecretBox | None, change: Change) -> None:
    """Store the machine API switches in their single row, or remove it (all off)."""
    if change.action is ChangeAction.DELETE:
        await session.execute(delete(ApiSettingsRow).where(ApiSettingsRow.id == _API_SETTINGS_ID))
        return
    row = await session.get(ApiSettingsRow, _API_SETTINGS_ID)
    if row is None:
        row = ApiSettingsRow(id=_API_SETTINGS_ID, enabled=False, docs_public=False)
        session.add(row)
    names = _written(change)
    if "enabled" in names:
        row.enabled = bool(change.values["enabled"])
    if "docs_public" in names:
        row.docs_public = bool(change.values["docs_public"])
    row.updated_at = _now()


def _written(change: Change) -> tuple[str, ...]:
    """Return the names a change writes: all given ones on create, the listed ones on update."""
    if change.action is ChangeAction.CREATE:
        return tuple(change.values)
    return change.fields


_LOG_FIELDS = (
    "kind",
    "address",
    "index_name",
    "source",
    "min_level",
    "categories",
    "include_diagnostic",
    "include_trace",
    "enabled",
    "ca_pem",
)
_RESETS_TEST = frozenset({"kind", "address", "ca_pem", "secret"})


async def _log_row(session: AsyncSession, name: str) -> LogDestinationRow:
    """Return the destination called ``name``.

    Raises:
        DomainError: ``log_destination_not_found``.
    """
    return await row_or_refuse(
        session,
        select(LogDestinationRow).where(LogDestinationRow.name == name),
        ErrorCode.LOG_DESTINATION_NOT_FOUND,
    )


async def _write_log_destination(
    session: AsyncSession, box: SecretBox | None, change: Change
) -> None:
    """Create, change or delete a log destination, sealing its credential under its id."""
    name = change.key[0]
    if change.action is ChangeAction.DELETE:
        row = await _log_row(session, name)
        await session.execute(
            delete(LogDestinationStatusRow).where(LogDestinationStatusRow.destination_id == row.id)
        )
        await session.delete(row)
        return
    names = _written(change)
    now = _now()
    if change.action is ChangeAction.CREATE:
        row = LogDestinationRow(name=name, created_at=now, updated_at=now)
        row.kind = row.address = row.min_level = row.categories = ""
        session.add(row)
    else:
        row = await _log_row(session, name)
    for field in _LOG_FIELDS:
        if field in names:
            setattr(row, field, change.values[field])
    row.updated_at = now
    if _RESETS_TEST & set(names):
        row.tested_at = None
    await session.flush()
    if "secret" in names:
        value = change.values.get("secret")
        if value is None:
            row.secret_nonce = row.secret_ciphertext = None
        elif isinstance(value, Secret):
            row.secret_nonce, row.secret_ciphertext = need_box(box).seal(
                log_secret_name(row.id), value.reveal().encode()
            )
        else:
            raise invalid("secret")
    await session.flush()


async def _role_row(session: AsyncSession, claim_value: str) -> RoleRow:
    """Return the custom role with ``claim_value``.

    Raises:
        DomainError: ``role_not_found``.
    """
    return await row_or_refuse(
        session,
        select(RoleRow).where(RoleRow.claim_value == claim_value),
        ErrorCode.ROLE_NOT_FOUND,
    )


async def _write_role(session: AsyncSession, box: SecretBox | None, change: Change) -> None:
    """Create, change (the version goes up) or delete a custom role."""
    claim = change.key[0]
    if change.action is ChangeAction.DELETE:
        await session.delete(await _role_row(session, claim))
        return
    names = _written(change)
    if change.action is ChangeAction.CREATE:
        row = RoleRow(
            claim_value=claim, template="", name_nl="", name_en="", permissions="", version=1
        )
        session.add(row)
    else:
        row = await _role_row(session, claim)
        row.version += 1
    for field in ("template", "name_nl", "name_en"):
        if field in names:
            setattr(row, field, str(change.values[field]))
    if "permissions" in names:
        listed = change.values["permissions"]
        if not isinstance(listed, list):
            raise invalid("permissions")
        row.permissions = " ".join(sorted(str(p) for p in listed))
    await session.flush()


async def _calendar_row(session: AsyncSession, slug: str) -> HolidayCalendarRow:
    """Return the holiday calendar with ``slug``.

    Raises:
        DomainError: ``holiday_calendar_not_found``.
    """
    return await row_or_refuse(
        session,
        select(HolidayCalendarRow).where(HolidayCalendarRow.slug == slug),
        ErrorCode.HOLIDAY_CALENDAR_NOT_FOUND,
    )


async def _write_calendar(session: AsyncSession, box: SecretBox | None, change: Change) -> None:
    """Create, rename or delete a holiday calendar with its days."""
    slug = change.key[0]
    if change.action is ChangeAction.DELETE:
        row = await _calendar_row(session, slug)
        await session.execute(delete(HolidayRow).where(HolidayRow.calendar_id == row.id))
        await session.delete(row)
        return
    if change.action is ChangeAction.CREATE:
        session.add(HolidayCalendarRow(slug=slug, name=str(change.values["name"])))
    else:
        (await _calendar_row(session, slug)).name = str(change.values["name"])
    await session.flush()


async def _write_holiday(session: AsyncSession, box: SecretBox | None, change: Change) -> None:
    """Add, rename or remove one closed date of a calendar (the calendar is the address head)."""
    calendar = await _calendar_row(session, change.address[0])
    day = date.fromisoformat(change.key[0])
    found = await session.scalar(
        select(HolidayRow).where(HolidayRow.calendar_id == calendar.id, HolidayRow.day == day)
    )
    if change.action is ChangeAction.DELETE:
        if found is not None:
            await session.delete(found)
        return
    if found is None:
        session.add(HolidayRow(calendar_id=calendar.id, day=day, name=str(change.values["name"])))
    else:
        found.name = str(change.values["name"])
    await session.flush()


async def _write_language(session: AsyncSession, box: SecretBox | None, change: Change) -> None:
    """Add, rename, switch on or off, or delete a language; a deleted one takes its texts along."""
    code = change.key[0]
    if change.action is ChangeAction.DELETE:
        await session.execute(delete(GlobalTextRow).where(GlobalTextRow.locale == code))
        await session.execute(delete(LanguageRow).where(LanguageRow.code == code))
        return
    row = await session.get(LanguageRow, code)
    if row is None:
        row = LanguageRow(code=code, autonym="", enabled=False)
        session.add(row)
    names = _written(change)
    if "autonym" in names:
        row.autonym = str(change.values["autonym"])
    if "enabled" in names:
        row.enabled = bool(change.values["enabled"])
    await session.flush()


async def _write_text(session: AsyncSession, box: SecretBox | None, change: Change) -> None:
    """Set or remove the platform's own text of one key in one language."""
    locale, key = change.key
    if change.action is ChangeAction.DELETE:
        await session.execute(
            delete(GlobalTextRow).where(GlobalTextRow.locale == locale, GlobalTextRow.key == key)
        )
        return
    await session.merge(GlobalTextRow(locale=locale, key=key, text=str(change.values["text"])))
    await session.flush()


WRITERS: dict[str, Writer] = {
    PLATFORM_SETTING_KIND: _write_setting,
    PLATFORM_SECRET_KIND: _write_secret,
    API_SETTINGS_KIND: _write_api,
    LOG_DESTINATION_KIND: _write_log_destination,
    ROLE_KIND: _write_role,
    HOLIDAY_CALENDAR_KIND: _write_calendar,
    HOLIDAY_KIND: _write_holiday,
    PLATFORM_LANGUAGE_KIND: _write_language,
    PLATFORM_TEXT_KIND: _write_text,
}
"""The writer of every kind this module owns, by kind name."""
