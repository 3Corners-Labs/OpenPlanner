"""Changing and resetting platform settings in the portal and from the host (ADR 0042 step 4).

::

    superuser / CLI ─► change(key, text) ─► editable? ─► locked by env? ─► parse within bounds
                                         ─► rules on the combination ─► store, version + 1, audit

Every change and every refusal is audited with the key; a change also with the old and the
new value (ADR 0042 §5). Setting values are numbers, rates and codes, never personal data.
``LOG_LEVEL`` set here always expires after at most ``LOG_LEVEL_MAX_EXPIRY_HOURS`` (§6).

This covers operations, retention, storage, rate limits, admin sessions, staff and the
planner, and the platform default of every class D setting. An organisation admin sets a
class D value for their own organisation (``change_organisation``, step 5); the environment
lock binds only the platform value, never an organisation (§2). The fallback mail server,
Webex and updates follow with their secrets (step 6), the login mapping with its dry run
(step 7).
"""

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from enum import Enum

from app.domain.admin import AdminService, require
from app.domain.alert_farewell import Farewell, Held
from app.domain.alert_model import AlertTarget
from app.domain.alerts import mail_targets
from app.domain.audit import AuditEvent, Outcome
from app.domain.authorization import Permission, Principal, Role, Scope, scope_for
from app.domain.errors import DomainError, ErrorCode
from app.domain.held_changes import MODE_KEY, ApprovalMode, HeldKind, has_second, loosens
from app.domain.login_domains import record_suffix_move, suffix_conflicts
from app.domain.login_mapping import LOGIN_KEYS, validate_mapping
from app.domain.organisations import organisation_by_slug
from app.domain.platform_settings import usable
from app.domain.ports import Clock, Transaction, UnitOfWork
from app.domain.protection_watch import ALERT_MAIL, APPROVAL, weakened
from app.domain.scheduling import Organisation
from app.domain.secret_shape import acceptable
from app.domain.settings_registry import (
    BY_KEY,
    LOG_LEVEL_MAX_EXPIRY_HOURS,
    TRACE_LEVEL,
    TRACE_LEVEL_MAX_HOURS,
    Kind,
    SettingClass,
    SettingSpec,
    Topic,
    is_mail_route,
    parse_rate,
)
from app.domain.staff import StaffFilter

CLI_ACTOR = "system:cli"
"""The actor of changes made on the host (ADR 0042 §10)."""

EDITABLE_TOPICS = frozenset(
    {
        Topic.OPERATIONS,
        Topic.RETENTION,
        Topic.STORAGE,
        Topic.RATE_LIMITS,
        Topic.ADMIN_SESSION,
        Topic.STAFF,
        Topic.PLANNER,
        Topic.MAIL,
        Topic.UPDATES,
        Topic.WEBEX,
        Topic.CONFIRMATION,
        Topic.PARTICIPANT_LINK,
        Topic.PROXY,
    }
)
"""The topics of class C settings the portal changes: step 4, and mail, updates and the Webex
Service App with their secrets from step 6 (sealed, ADR 0008). The login mapping follows."""

GENERATED_SECRETS = frozenset(
    {
        "webex_webhook_secret",
        "wxcc_webhook_secret",
        "webex_webhook_secret_previous",
        "wxcc_webhook_secret_previous",
    }
)
"""The installation's webhook secrets and their previous values (ADR 0124 point 8): never typed
in the portal, set in the environment (ADR 0042 inventory)."""

LOG_LEVEL = "log_level"
LOGIN_SUFFIX = "bundled_idp_login_suffix"
"""The platform suffix of the bundled provider; it may not overlap a claimed login domain."""

_PERMISSION = Permission.SETTINGS_PLATFORM_MANAGE
_ORGANISATION = Permission.SETTINGS_ORGANISATION_MANAGE
_LOGIN = Permission.SETTINGS_LOGIN_MANAGE
_TRUE = frozenset({"true", "on", "yes", "1"})
_FALSE = frozenset({"false", "off", "no", "0"})


def editable(spec: SettingSpec) -> bool:
    """Return whether the portal and the CLI may change ``spec``'s platform value."""
    if spec.class_ is SettingClass.ORGANISATION:
        return not spec.secret
    if spec.key in GENERATED_SECRETS:
        return False
    return spec.class_ is SettingClass.PLATFORM and spec.topic in EDITABLE_TOPICS


def parse(spec: SettingSpec, raw: str) -> object:
    """Turn submitted text into the registry's value, within the portal bounds.

    Raises:
        DomainError: ``setting_invalid`` with the key as field (never the text).
    """
    if spec.secret:  # kept as typed: a password may start or end with a space
        if not acceptable(raw, header_value=spec.header_value):
            raise DomainError(ErrorCode.SETTING_INVALID, spec.key)
        return raw
    text = raw.strip()
    value: object
    try:
        if not text:
            value = None
        elif spec.kind is Kind.INT:
            value = int(text)
        elif spec.kind is Kind.FLOAT:
            value = float(text)
        elif spec.kind is Kind.BOOL:
            value = _bool(text.lower())
        elif spec.kind is Kind.ENUM:
            value = next((c for c in spec.choices if c.lower() == text.lower()), text)
        elif spec.kind is Kind.RATE:
            rate = parse_rate(text)
            value = f"{rate[0]}/{rate[1]}" if rate else text
        else:
            value = text
    except ValueError:
        raise DomainError(ErrorCode.SETTING_INVALID, spec.key) from None
    if not usable(spec, value):
        raise DomainError(ErrorCode.SETTING_INVALID, spec.key)
    return value


def _bool(text: str) -> bool:
    """Read a yes/no value.

    Raises:
        ValueError: For anything else.
    """
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise ValueError(text)


def _known(key: str) -> str:
    """Return ``key`` for the audit detail if it is a registered setting, else ``unknown``."""
    return key if key in BY_KEY else "unknown"


def _text(value: object) -> str:
    """Write a value for the audit detail: plain, never more than a short token."""
    if value is None:
        return "empty"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)[:64]


class _Reset(Enum):
    """What removing a portal value did."""

    NOTHING = "nothing"
    """There was no value."""
    SAME = "same"
    """The value it falls back to is the same one."""
    CHANGED = "changed"


class SettingsService:
    """Use cases of changing class C settings.

    Args:
        uow: Opens database transactions.
        clock: Current time.
        admin: Authorises the superuser and audits refusals.
        locked: Returns the keys the environment locks (never changed here).
        combination: Returns the rule that the proposed portal values break together (the
            cross-field rules of the settings), or ``None``.
        organisation_combination: The same for one organisation's proposed class D values
            over the platform values; defaults to ``combination`` on those values alone.
        environment_value: Returns the environment's value of a key, for ``adopt``.
        production: Whether ``ENVIRONMENT=prod``: the values of ``PRODUCTION_REFUSED`` are
            then refused as invalid (ADR 0067).
        farewell: Tells who gets alerts through the platform's mail server that it changes (ADR
            0162), read at each change; the host command has no senders and passes none.
        confirmed: Whether a recipient of these alert targets confirmed that the alerts arrive,
            for the choice of one administrator (ADR 0162 step 4).
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        admin: AdminService,
        *,
        locked: Callable[[], Collection[str]],
        combination: Callable[[Mapping[str, object]], str | None],
        organisation_combination: Callable[[int, Mapping[str, object]], str | None] | None = None,
        environment_value: Callable[[str], object] = lambda _: None,
        production: bool = False,
        farewell: Callable[[], Farewell | None] = lambda: None,
        confirmed: Callable[[Sequence[AlertTarget]], bool] = lambda _: False,
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._admin = admin
        self._locked = locked
        self._combination = combination
        self._environment_value = environment_value
        self._production = production
        self._farewell = farewell
        self._confirmed = confirmed
        self._organisation_combination = organisation_combination or (
            lambda _, proposed: combination(proposed)
        )

    # --- superuser -----------------------------------------------------------------------

    async def waits_as(self, wanted: Iterable[tuple[str, str | None]]) -> HeldKind | None:
        """Return the heavy change a form of settings is, or ``None`` (ADR 0162 step 4).

        Each item is a key and its text, or ``None`` to use the default. The text is read as
        ``change`` reads it, so another spelling of the same value is the same change. A form
        with a text that ``change`` refuses does not wait: it is refused at once.
        """
        async with self._uow.read() as tx:
            stored = await tx.platform_settings()
        found: list[HeldKind | None] = []
        for key, raw in wanted:
            if key not in BY_KEY:
                continue
            try:
                new = self.wanted(key, raw)
            except DomainError:
                return None
            found.append(self._heavy(stored, key, new))
        return next((kind for kind in found if kind is not None), None)

    def wanted(self, key: str, raw: str | None) -> object:
        """Return the value that ``raw`` stands for; ``None`` is the value without a portal value.

        Raises:
            DomainError: ``setting_invalid``.
        """
        return self._fallback(key) if raw is None else parse(BY_KEY[key], raw)

    async def change(
        self,
        principal: Principal,
        key: str,
        raw: str,
        *,
        hours: int | None = None,
        approved: bool = False,
    ) -> None:
        """Change a setting in the portal; ``hours`` is the expiry of ``LOG_LEVEL``.

        Raises:
            DomainError: ``not_permitted``, ``setting_not_editable``, ``setting_locked``,
                ``setting_invalid``, ``setting_expiry``, ``setting_combination`` or
                ``approval_required`` (``waits_as``, and not ``approved``).
        """
        await self.change_all(principal, [(key, raw, hours)], approved=approved)

    async def change_all(
        self,
        principal: Principal,
        wanted: Sequence[tuple[str, str, int | None]],
        *,
        approved: bool = False,
    ) -> None:
        """Change the settings of one form, each a key, its text and its hours, in this order.

        The first refusal stops; what came before it stays. Who
        gets alerts through a mail server that moves is told once, by the server from before the
        first change. ``approved`` says that a form that ``waits_as`` a heavy change waited for it.

        Raises:
            DomainError: As ``change``.
        """
        require(await self._admin.authorize(principal, _PERMISSION))
        held = await self._hold(*(key for key, _, _ in wanted))
        moved = False
        try:
            for key, raw, hours in wanted:
                try:
                    other = await self._change(
                        principal.subject, key, raw, hours, approved=approved
                    )
                except DomainError as error:
                    await self._refused(principal.subject, error, f"set:{_known(key)}")
                    raise
                moved = moved or (other and is_mail_route(key))
        finally:
            if moved:
                await self._tell(held)

    async def reset(self, principal: Principal, key: str, *, approved: bool = False) -> bool:
        """Remove the portal value, so the default applies; return whether there was one.

        Raises:
            DomainError: ``not_permitted``, ``setting_not_editable``, ``setting_locked``,
                ``setting_combination`` or ``approval_required``, as ``change``.
        """
        require(await self._admin.authorize(principal, _PERMISSION))
        held = await self._hold(key)
        try:
            done = await self._reset(principal.subject, key, approved=approved)
        except DomainError as error:
            await self._refused(principal.subject, error, f"reset:{_known(key)}")
            raise
        if done is _Reset.CHANGED:
            await self._tell(held)
        return done is not _Reset.NOTHING

    async def _hold(self, *keys: str) -> list[Held]:
        """Return who gets alerts through the mail server as it is before ``keys`` change."""
        farewell = self._farewell()
        moves = any(is_mail_route(key) for key in keys)
        return await farewell.hold_mail(None) if farewell and moves else []

    async def _tell(self, held: list[Held]) -> None:
        """Send them a last message by the old route."""
        if held and (farewell := self._farewell()) is not None:
            await farewell.tell(held, None, ALERT_MAIL)

    # --- login mapping (§8) ---------------------------------------------------------------

    async def change_login_mapping(
        self, principal: Principal, values: Mapping[str, str], *, trial: Principal
    ) -> None:
        """Save a new login mapping, but only if the dry run kept the superuser (ADR 0042 §8).

        ``trial`` is what the new mapping made of the superuser's own fresh login: it must be
        the same person and still a superuser, else nobody could change it back from the
        portal. A key the environment locks refuses the whole change.

        Raises:
            DomainError: ``not_permitted``, ``setting_locked``, ``setting_invalid`` or
                ``login_lockout``.
        """
        require(await self._admin.authorize(principal, _LOGIN))
        try:
            found = validate_mapping(values)
            locked = self._locked()
            for key in LOGIN_KEYS:
                if key in locked:
                    raise DomainError(ErrorCode.SETTING_LOCKED, key)
            if trial.subject != principal.subject or Role.SUPERUSER not in trial.roles:
                raise DomainError(ErrorCode.LOGIN_LOCKOUT)
            now = self._clock.now()
            async with self._uow.locked() as tx:
                stored = await tx.platform_settings()
                for key, value in found.items():
                    old = stored.get(key, BY_KEY[key].default)
                    if old == value:
                        continue
                    await tx.save_platform_setting(key, value, now, None)
                    detail = f"set:{key}:{_text(old)}->{_text(value)}"
                    await _audit(tx, now, principal.subject, detail, _LOGIN)
                await tx.bump_settings_version()
        except DomainError as error:
            await self._refused(principal.subject, error, "login_mapping", _LOGIN)
            raise

    # --- organisation admin --------------------------------------------------------------

    async def organisations(self, principal: Principal) -> list[Organisation]:
        """Return the organisations whose settings ``principal`` may change, by slug."""
        async with self._uow.read() as tx:
            return await tx.list_organisations(scope_for(principal, _ORGANISATION))

    async def organisation(self, principal: Principal, slug: str) -> Organisation:
        """Return one organisation whose settings ``principal`` may change.

        Raises:
            DomainError: ``not_permitted`` or ``organisation_not_found``.
        """
        require(await self._admin.authorize(principal, _ORGANISATION, organisation_slug=slug))
        async with self._uow.read() as tx:
            return await organisation_by_slug(tx, slug)

    async def change_organisation(
        self, principal: Principal, organisation: str, key: str, raw: str
    ) -> None:
        """Set one organisation's value of a class D setting.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found``,
                ``setting_not_editable``, ``setting_invalid`` or ``setting_combination``.
        """
        require(
            await self._admin.authorize(principal, _ORGANISATION, organisation_slug=organisation)
        )
        try:
            spec = _class_d(key)
            value = parse(spec, raw)
            now = self._clock.now()
            async with self._uow.locked() as tx:
                organisation_id = (await organisation_by_slug(tx, organisation)).id
                stored = (await tx.organisation_settings()).get(organisation_id, {})
                if self._organisation_combination(organisation_id, {**stored, key: value}):
                    raise DomainError(ErrorCode.SETTING_COMBINATION, key)
                old = stored.get(key, spec.default)
                await tx.save_organisation_setting(organisation_id, key, value, now)
                await tx.bump_settings_version()
                detail = f"set:{key}:{_text(old)}->{_text(value)}"
                await _audit(tx, now, principal.subject, detail, _ORGANISATION, organisation)
        except DomainError as error:
            await self._refused(
                principal.subject, error, f"set:{_known(key)}", _ORGANISATION, organisation
            )
            raise

    async def reset_organisation(self, principal: Principal, organisation: str, key: str) -> bool:
        """Remove one organisation's value, so the platform value applies; return whether set.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found``,
                ``setting_not_editable`` or ``setting_combination``.
        """
        require(
            await self._admin.authorize(principal, _ORGANISATION, organisation_slug=organisation)
        )
        try:
            _class_d(key)
            now = self._clock.now()
            async with self._uow.locked() as tx:
                organisation_id = (await organisation_by_slug(tx, organisation)).id
                stored = (await tx.organisation_settings()).get(organisation_id, {})
                if key not in stored:
                    return False
                rest = {k: v for k, v in stored.items() if k != key}
                if self._organisation_combination(organisation_id, rest):
                    raise DomainError(ErrorCode.SETTING_COMBINATION, key)
                await tx.delete_organisation_setting(organisation_id, key)
                await tx.bump_settings_version()
                detail = f"reset:{key}:{_text(stored[key])}"
                await _audit(tx, now, principal.subject, detail, _ORGANISATION, organisation)
            return True
        except DomainError as error:
            await self._refused(
                principal.subject, error, f"reset:{_known(key)}", _ORGANISATION, organisation
            )
            raise

    # --- host ----------------------------------------------------------------------------

    async def change_host(self, key: str, raw: str, *, hours: int | None = None) -> None:
        """Change a setting from the host CLI, audited as ``system:cli``.

        Raises:
            DomainError: As ``change``, apart from ``not_permitted``.
        """
        spec = BY_KEY.get(key)
        if spec is not None and spec.secret:  # ADR 0042 §10: secrets never through the CLI
            raise DomainError(ErrorCode.SETTING_NOT_EDITABLE, key)
        await self._change(CLI_ACTOR, key, raw, hours, host=True)

    async def reset_host(self, key: str) -> bool:
        """Remove one portal value from the host; return whether there was one.

        Raises:
            DomainError: ``setting_not_editable``, ``setting_locked`` or
                ``setting_combination``.
        """
        return await self._reset(CLI_ACTOR, key, host=True) is not _Reset.NOTHING

    async def reset_all_host(self) -> int:
        """Remove every portal value this step can change; return how many were removed."""
        async with self._uow.read() as tx:
            stored = await tx.platform_settings()
        keys = [k for k in stored if k in BY_KEY and editable(BY_KEY[k])]
        removed = 0
        for key in keys:
            removed += await self._reset(CLI_ACTOR, key, host=True) is not _Reset.NOTHING
        return removed

    # --- shared --------------------------------------------------------------------------

    def _spec(self, key: str, *, host: bool = False) -> SettingSpec:
        """Return the entry of a key this caller may change.

        The login mapping changes in the portal only after a dry run
        (``change_login_mapping``); the host may set or reset it directly to recover (§8).

        Raises:
            DomainError: ``setting_not_editable`` or ``setting_locked``.
        """
        spec = BY_KEY.get(key)
        allowed = spec is not None and (editable(spec) or (host and key in LOGIN_KEYS))
        if spec is None or not allowed:
            raise DomainError(ErrorCode.SETTING_NOT_EDITABLE, key if spec else None)
        if key in self._locked():
            raise DomainError(ErrorCode.SETTING_LOCKED, key)
        return spec

    async def _change(
        self,
        actor: str,
        key: str,
        raw: str,
        hours: int | None,
        *,
        host: bool = False,
        approved: bool = False,
    ) -> bool:
        """Validate and store one value, then audit it; return whether it is another value."""
        spec = self._spec(key, host=host)
        value = parse(spec, raw)
        if not spec.secret and not usable(spec, value, production=self._production):
            raise DomainError(ErrorCode.SETTING_INVALID, key)
        free = host or approved
        now = self._clock.now()
        expires = self._expiry(spec, hours, now)
        if spec.secret:
            await self._seal(actor, spec, str(value), "set", free=free)
            return True
        async with self._uow.locked() as tx:
            stored = await tx.platform_settings()
            self._check_approved(stored, key, value, free=free)
            if value == TRACE_LEVEL and expires is not None:
                cap = self._trace_cap(stored)
                if expires > now + timedelta(hours=cap):
                    raise DomainError(ErrorCode.SETTING_EXPIRY, key)
            if self._combination({**stored, key: value}):
                raise DomainError(ErrorCode.SETTING_COMBINATION, key)
            if key == LOGIN_SUFFIX and suffix_conflicts(
                str(value), await tx.list_login_domains(Scope(everything=True))
            ):
                # ADR 0106 point 9: the suffix never overlaps an organisation's login domain.
                raise DomainError(ErrorCode.IDP_DOMAIN_TAKEN, key)
            old = stored.get(key, spec.default)
            if not host:
                await self._check_choice(tx, actor, key, old, value)
            await tx.save_platform_setting(key, value, now, expires)
            await _suffix_moved(tx, key, old, value, now)
            await tx.bump_settings_version()
            await _audit(tx, now, actor, f"set:{key}:{_text(old)}->{_text(value)}")
            if old != value:
                await _mail_moved(tx, now, actor, key)
                await _approval_moved(tx, now, actor, key, old, value)
        return bool(old != value)

    async def _seal(
        self, actor: str, spec: SettingSpec, value: str, verb: str, *, free: bool = True
    ) -> None:
        """Seal one secret and audit that it was set, never its value.

        Raises:
            DomainError: ``setting_no_key`` without ``SETTINGS_ENCRYPTION_KEY``, or
                ``approval_required``.
        """
        now = self._clock.now()
        async with self._uow.locked() as tx:
            self._check_approved(await tx.platform_settings(), spec.key, value, free=free)
            if not await tx.secrets_available():
                raise DomainError(ErrorCode.SETTING_NO_KEY, spec.key)
            await tx.save_platform_secret(spec.key, value, now)
            await tx.bump_settings_version()
            await _audit(tx, now, actor, f"{verb}:{spec.key}:secret")
            if verb == "set":
                await _mail_moved(tx, now, actor, spec.key)

    async def _reset(
        self, actor: str, key: str, *, host: bool = False, approved: bool = False
    ) -> _Reset:
        """Remove the stored value of ``key``, then audit it."""
        spec = self._spec(key, host=host)
        free = host or approved
        if spec.secret:
            return await self._reset_secret(actor, key, free=free)
        now = self._clock.now()
        async with self._uow.locked() as tx:
            stored = await tx.platform_settings()
            if key not in stored:
                return _Reset.NOTHING
            if self._combination({k: v for k, v in stored.items() if k != key}):
                raise DomainError(ErrorCode.SETTING_COMBINATION, key)
            fallback = self._fallback(key)
            self._check_approved(stored, key, fallback, free=free)
            if not host:
                await self._check_choice(tx, actor, key, stored[key], fallback)
            await tx.delete_platform_setting(key)
            await _suffix_moved(tx, key, stored[key], fallback, now)
            await _audit(tx, now, actor, f"reset:{key}:{_text(stored[key])}")
            changed = stored[key] != fallback
            if changed:
                await _mail_moved(tx, now, actor, key)
                await _approval_moved(tx, now, actor, key, stored[key], fallback)
            await tx.bump_settings_version()
        return _Reset.CHANGED if changed else _Reset.SAME

    def _fallback(self, key: str) -> object:
        """Return the value of a key without a portal value: the environment's, or the default."""
        value = self._environment_value(key)
        return BY_KEY[key].default if value is None else value

    def _heavy(self, stored: Mapping[str, object], key: str, new: object) -> HeldKind | None:
        """Return the heavy change that ``new`` is, while the installation has an approval.

        The mail server is one: the messages that a change waits travel by it, so whoever moves
        it decides whether they arrive. So is the first one: it can follow one that was removed.
        """

        def now(name: str) -> object:
            if name in self._locked():
                return self._fallback(name)
            return stored.get(name, self._fallback(name))

        if now(MODE_KEY) == ApprovalMode.NONE:
            return None
        if loosens(key, now(key), new):
            return HeldKind.APPROVAL_LOOSEN
        moves = is_mail_route(key) and (BY_KEY[key].secret or now(key) != new)
        return HeldKind.MAIL_SERVER_CHANGE if moves else None

    def _check_approved(
        self, stored: Mapping[str, object], key: str, new: object, *, free: bool
    ) -> None:
        """Refuse a change that needs an approval and did not get one, whatever the route did.

        It runs inside the write lock, so a choice of who approves that was just made counts.
        ``free`` is a change that was approved, or one from the host.

        Raises:
            DomainError: ``approval_required``.
        """
        if not free and self._heavy(stored, key, new) is not None:
            raise DomainError(ErrorCode.APPROVAL_REQUIRED, key)

    async def _check_choice(
        self, tx: Transaction, actor: str, key: str, old: object, new: object
    ) -> None:
        """Refuse a choice of who approves that leaves nobody who can, or that ends it.

        Switching a protection off is never the portal's (ADR 0042); the host does that. Two
        people need a second superuser with another known address; one administrator needs a
        recipient who confirmed, because the waiting time starts when one was told.

        Raises:
            DomainError: ``approval_not_off``, ``setting_no_key``, ``approval_needs_second`` or
                ``approval_needs_recipient``.
        """
        if key != MODE_KEY or old == new:
            return
        if new == ApprovalMode.NONE:
            raise DomainError(ErrorCode.APPROVAL_NOT_OFF, key)
        if not await tx.secrets_available():  # what waits is sealed
            raise DomainError(ErrorCode.SETTING_NO_KEY, key)
        if new == ApprovalMode.TWO_PEOPLE:
            staff = await tx.list_staff(Scope(everything=True), StaffFilter(role=Role.SUPERUSER))
            if not has_second(staff, actor):
                raise DomainError(ErrorCode.APPROVAL_NEEDS_SECOND, key)
        elif not self._confirmed(await tx.alert_targets_of(None)):
            raise DomainError(ErrorCode.APPROVAL_NEEDS_RECIPIENT, key)

    async def _reset_secret(self, actor: str, key: str, *, free: bool) -> _Reset:
        """Remove a sealed portal secret, then audit it without a value."""
        now = self._clock.now()
        async with self._uow.locked() as tx:
            self._check_approved(await tx.platform_settings(), key, None, free=free)
            if not await tx.delete_platform_secret(key):
                return _Reset.NOTHING
            await _audit(tx, now, actor, f"reset:{key}:secret")
            await _mail_moved(tx, now, actor, key)
            await tx.bump_settings_version()
        return _Reset.CHANGED

    async def adopt(self, principal: Principal, key: str) -> None:
        """Take a value the environment locks over into the portal (ADR 0042 §12).

        A secret is sealed by the server; the superuser never sees it. The setting stays
        locked until the operator removes the variable and restarts the containers.

        Raises:
            DomainError: ``not_permitted``, ``setting_not_editable``, ``setting_not_locked``,
                ``setting_invalid`` or ``setting_no_key``.
        """
        require(await self._admin.authorize(principal, _PERMISSION))
        try:
            await self._adopt(principal.subject, key)
        except DomainError as error:
            await self._refused(principal.subject, error, f"adopt:{_known(key)}")
            raise

    async def _adopt(self, actor: str, key: str) -> None:
        """Copy the environment's value of a locked setting into the portal."""
        spec = BY_KEY.get(key)
        if spec is None or not editable(spec):
            raise DomainError(ErrorCode.SETTING_NOT_EDITABLE, key if spec else None)
        if key not in self._locked():
            raise DomainError(ErrorCode.SETTING_NOT_LOCKED, key)
        value = self._environment_value(key)
        if spec.secret:
            if not isinstance(value, str) or not value:
                raise DomainError(ErrorCode.SETTING_INVALID, key)
            await self._seal(actor, spec, value, "adopt")
            return
        if not usable(spec, value):
            raise DomainError(ErrorCode.SETTING_INVALID, key)
        now = self._clock.now()
        async with self._uow.locked() as tx:
            old = (await tx.platform_settings()).get(key, spec.default)
            await tx.save_platform_setting(key, value, now, None)
            await _suffix_moved(tx, key, old, value, now)
            await tx.bump_settings_version()
            await _audit(tx, now, actor, f"adopt:{key}:{_text(value)}")

    def _trace_cap(self, stored: Mapping[str, object]) -> int:
        """The hours ``TRACE`` may stay on (ADR 0085 point 8): environment, portal, default."""
        value = self._environment_value(TRACE_LEVEL_MAX_HOURS) or stored.get(TRACE_LEVEL_MAX_HOURS)
        return (
            int(str(value))
            if value is not None
            else int(str(BY_KEY[TRACE_LEVEL_MAX_HOURS].default))
        )

    @staticmethod
    def _expiry(spec: SettingSpec, hours: int | None, now: datetime) -> datetime | None:
        """Return when the value lapses: only ``LOG_LEVEL``, after 1 to 24 hours.

        ``TRACE`` has a shorter cap, checked in ``_change`` once the stored settings are read.

        Raises:
            DomainError: ``setting_expiry``.
        """
        if spec.key != LOG_LEVEL:
            if hours is not None:
                raise DomainError(ErrorCode.SETTING_EXPIRY, spec.key)
            return None
        if hours is None or not 1 <= hours <= LOG_LEVEL_MAX_EXPIRY_HOURS:
            raise DomainError(ErrorCode.SETTING_EXPIRY, spec.key)
        return now + timedelta(hours=hours)

    async def _refused(
        self,
        actor: str,
        error: DomainError,
        detail: str,
        permission: Permission = _PERMISSION,
        organisation: str | None = None,
    ) -> None:
        """Audit a refused change with its code and the key, never the submitted text."""
        known = organisation if error.code is not ErrorCode.ORGANISATION_NOT_FOUND else None
        await self._admin.record(
            actor, permission.value, Outcome.DENIED, error.code.value, known, detail=detail
        )


def _class_d(key: str) -> SettingSpec:
    """Return the entry of a class D setting.

    Raises:
        DomainError: ``setting_not_editable`` for anything else.
    """
    spec = BY_KEY.get(key)
    if spec is None or spec.class_ is not SettingClass.ORGANISATION:
        raise DomainError(ErrorCode.SETTING_NOT_EDITABLE, key if spec else None)
    return spec


async def _suffix_moved(tx: Transaction, key: str, old: object, new: object, now: datetime) -> None:
    """Remember the platform suffix a change replaces, and forget one that is current again.

    The suffix stays reserved and routed to the platform provider while accounts carry it
    (ADR 0106 point 10); the worker lets go of it once none does.
    """
    if key != LOGIN_SUFFIX:
        return
    await record_suffix_move(tx, str(old), str(new), now)


async def _mail_moved(tx: Transaction, now: datetime, actor: str, key: str) -> None:
    """Raise the signal when a changed setting moves the mail server that alerts travel by."""
    if is_mail_route(key) and await mail_targets(tx, None):
        await tx.add_audit_event(weakened(now, actor, ALERT_MAIL, f"mail_server.{key}"))


async def _approval_moved(
    tx: Transaction, now: datetime, actor: str, key: str, old: object, new: object
) -> None:
    """Raise the signal when a heavy change gets through more easily from now on (ADR 0162)."""
    if loosens(key, old, new) or (key == MODE_KEY and new == ApprovalMode.NONE):
        await tx.add_audit_event(weakened(now, actor, APPROVAL, f"{key}.{_text(new)}"))


async def _audit(
    tx: Transaction,
    at: datetime,
    actor: str,
    detail: str,
    permission: Permission = _PERMISSION,
    organisation: str | None = None,
) -> None:
    """Record a change: platform values for the superuser only, an organisation's for its own."""
    await tx.add_audit_event(
        AuditEvent(
            at, actor, permission.value, Outcome.SUCCESS, organisation=organisation, detail=detail
        )
    )
