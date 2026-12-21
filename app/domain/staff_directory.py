"""Managing staff in the bundled identity provider: the rules, not the transport (ADR 0095).

The portal may create, change and disable people in a provider that offers the
``StaffDirectory`` capability (``app.domain.ports``). What it writes is the entitlement claim
of ADR 0049, and two rules keep that safe:

* an admin only ever changes values inside their own ``staff.manage`` scope, and only grants
  roles that scope may hold (``refusal_of``): nobody grants more than they hold themselves;
* everything outside that scope, or that this installation cannot read, is carried over
  untouched (``plan_entitlements``), so editing a colleague who also works elsewhere never
  removes the other grants.

    wish (Grants) ──refusal_of──► allowed?  ──plan_entitlements(existing)──► new claim values
"""

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from app.domain.authorization import (
    ADMIN_ONLY_PERMISSIONS,
    LEVELS,
    MATRIX,
    REACH,
    Grant,
    Level,
    Permission,
    Principal,
    Reach,
    Role,
    Scope,
    Target,
    decide,
    scope_for,
)
from app.domain.entitlements import Directory, entitlement_value, parse_entitlements
from app.domain.web_transport import BUNDLED_REALM_PATH

CREATED_EVENT = "staff.directory.created"
"""Audit event: a person was created at the identity provider."""

ENTITLEMENTS_EVENT = "staff.directory.entitlements_set"
"""Audit event: the roles and places of a person were changed."""

ENABLED_EVENT = "staff.directory.enabled_set"
"""Audit event: a person was enabled or disabled."""

PASSWORD_RESET_EVENT = "staff.directory.password_reset_sent"  # noqa: S105  # nosec B105 - an event name
"""Audit event: a password reset or invitation link was sent."""

ADMIN_URL_PATTERN = re.compile(
    r"^(?P<host>https?://[^/]+(?:/[^/]+)*?)/admin/realms/(?P<realm>[^/]+)$"
)
"""``KEYCLOAK_ADMIN_URL``: the realm's admin API, for example
``http://keycloak:8080/admin/realms/openplanner``."""

_BUILT_IN = {role.value: role for role in Role}


class StaffAction(StrEnum):
    """What a person is asked to do through an emailed link; fixed, never configurable."""

    UPDATE_PASSWORD = "update_password"  # noqa: S105  # nosec B105 - an action name
    VERIFY_EMAIL = "verify_email"


class AddressChange(StrEnum):
    """What asking for a new address of a person came to."""

    CHANGED = "changed"
    LINK_SENT = "link_sent"
    UNCHANGED = "unchanged"


class DirectoryState(StrEnum):
    """Whether the portal can manage staff at the platform provider (ADR 0106 point 3).

    ``ABSENT`` is a provider without a directory, by design (ADR 0095 point 1); ``INCOMPLETE``
    is the bundled provider with some of its directory settings missing, which is a fault.
    """

    CONNECTED = "connected"
    UNREACHABLE = "unreachable"
    SWITCHED_OFF = "switched_off"
    INCOMPLETE = "incomplete"
    ABSENT = "absent"


class ProviderKind(StrEnum):
    """Whose identity provider is the platform's, for System status (ADR 0095 point 6)."""

    BUNDLED = "bundled"
    OWN = "own"
    NONE = "none"


def provider_kind(discovery_url: str | None, *, directory_configured: bool = False) -> ProviderKind:
    """Return which provider the platform logs in with.

    The bundled provider is recognised by its realm in the discovery URL, or by one of the
    directory settings being set (ADR 0106 point 3); any other address is an own provider.

    Args:
        discovery_url: ``OIDC_DISCOVERY_URL``; ``None`` or empty when no provider is set.
        directory_configured: Whether a ``KEYCLOAK_*`` directory setting is present.

    Returns:
        The kind of the platform's provider.
    """
    if BUNDLED_REALM_PATH in (discovery_url or "") or directory_configured:
        return ProviderKind.BUNDLED
    return ProviderKind.OWN if discovery_url else ProviderKind.NONE


class DirectoryRefusal(StrEnum):
    """Why a requested grant is not written; a code, never user-facing text."""

    UNSUPPORTED_ROLE = "unsupported_role"
    SHAPE = "shape"
    ABOVE_OWN_RIGHTS = "above_own_rights"
    OUT_OF_SCOPE = "out_of_scope"
    UNKNOWN_TARGET = "unknown_target"


class DirectoryError(Exception):
    """The identity provider's directory refused or could not be reached.

    Attributes:
        code: A short code (``unreachable``, ``refused``, ``not_found``, ``conflict``); never
            personal data and never the provider's own message.
    """

    def __init__(self, code: str) -> None:
        """Remember the code."""
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class DirectoryUser:
    """A person as the provider holds them.

    Attributes:
        id: The provider's stable identifier, equal to the ``sub`` of their ID token.
        username: Login name.
        email: Address the invitation and reset links go to.
        first_name: Given name.
        last_name: Family name.
        enabled: Whether the person can log in.
        entitlements: Their entitlement claim values, as stored.
        email_verified: Whether the person confirmed ``email`` through a link mailed to it; an
            address that an admin just set is not, until they do. Not confirmed unless the
            provider says so: mail that needs a confirmed address then stays unsent.
    """

    id: str
    username: str = field(repr=False)
    email: str = field(repr=False)
    first_name: str = field(repr=False)
    last_name: str = field(repr=False)
    enabled: bool = True
    entitlements: frozenset[str] = frozenset()
    email_verified: bool = False


@dataclass(frozen=True)
class NewStaffMember:
    """What the portal asks the provider to create.

    Attributes:
        email: The person's own address: invitation, reset and calendar mail go there.
        first_name: Given name.
        last_name: Family name.
        username: The user name they log in with (ADR 0106, ``app.domain.user_names``);
            empty means the address, as before ADR 0106.
    """

    email: str = field(repr=False)
    first_name: str = field(repr=False)
    last_name: str = field(repr=False)
    username: str = field(default="", repr=False)


def refusal_of(scope: Scope, grant: Grant, *, superuser: bool) -> DirectoryRefusal | None:
    """Return why ``grant`` may not be written by someone with ``scope``, or ``None``.

    Args:
        scope: The acting admin's ``staff.manage`` scope.
        grant: The role and target wished for.
        superuser: Whether the acting admin holds the superuser role; only they grant it.
    """
    role = _BUILT_IN.get(grant.role)
    if role is None:
        return DirectoryRefusal.UNSUPPORTED_ROLE
    reach = REACH[role]
    wanted = {
        Reach.EVERYTHING: (False, False),
        Reach.ORGANISATIONS: (True, False),
        Reach.GROUPS: (True, True),
    }[reach]
    if (grant.organisation is not None, grant.group is not None) != wanted:
        return DirectoryRefusal.SHAPE
    if role is Role.SUPERUSER:
        return None if superuser and scope.everything else DirectoryRefusal.ABOVE_OWN_RIGHTS
    if not scope.contains(grant.organisation, grant.group):
        return DirectoryRefusal.OUT_OF_SCOPE
    return None


_ANY_GROUP = "\x00any-group"
"""A group slug no group can have (slugs hold no control characters)."""


def exceeds_own_rights(principal: Principal, grant: Grant) -> bool:
    """Whether ``grant`` gives rights the acting admin does not hold at its target.

    ``refusal_of`` looks at the target (scope and shape); this looks at the role: every
    permission of the granted role must be one the admin holds on that same target, by the
    matrix (a custom role of the admin is clipped to its permissions). Otherwise a role with
    ``staff.manage`` could hand out a role with more (release audit v0.4.0). Global permissions
    (platform views such as the log or the platform settings) are left out: they carry no
    organisation's data, and the built-in auditor holds some an organisation admin does not,
    yet an organisation admin may grant that role (ADR 0039). The exception is a permission for
    administrators only (``ADMIN_ONLY_PERMISSIONS``): an admin who does not hold it, such as the
    evaluation admin of ADR 0137, cannot hand it out through another role.
    """
    role = _BUILT_IN.get(grant.role)
    if role is None:
        return True
    for permission in MATRIX[role]:
        level = LEVELS[permission]
        if level is Level.GLOBAL:
            if permission in ADMIN_ONLY_PERMISSIONS and not (
                decide(principal, permission, Target.everything()).allowed
            ):
                return True
            continue
        if level is Level.ORGANISATION and grant.organisation:
            target = Target.for_organisation(grant.organisation)
        elif level is Level.GROUP and grant.organisation:
            # An organisation-wide grant carries the group permissions of every group in it.
            # A group that no organisation has stands for "any group": only a role that reaches
            # the whole organisation covers it, so a role limited to some groups cannot grant it.
            target = Target.for_group(grant.group or _ANY_GROUP, grant.organisation)
        else:
            continue  # a permission the grant's target cannot carry
        if not decide(principal, permission, target).allowed:
            return True
    return False


@dataclass(frozen=True)
class ManagedPerson:
    """A person of the provider as the admin may see them.

    Attributes:
        user: The provider's record.
        grants: Their grants inside the admin's scope, readable ones only.
        works_elsewhere: Whether they hold a readable grant outside the scope, or one this
            installation cannot read (they are then not disabled from here).
    """

    user: DirectoryUser
    grants: tuple[Grant, ...]
    works_elsewhere: bool


def works_only_here(principal: Principal, person: ManagedPerson) -> bool:
    """Whether every place the person works in is inside the admin's ``staff.manage`` scope."""
    return not person.works_elsewhere or scope_for(principal, Permission.STAFF_MANAGE).everything


def may_set_address(principal: Principal, person: ManagedPerson) -> bool:
    """Whether ``principal`` may change the address of ``person`` (ADR 0095 step 6).

    The address is where a password reset goes, so whoever sets it can become the person.
    Nobody without ``staff.manage`` somewhere. With it: yes for oneself (it gives no rights)
    and for the superuser. For another person only when they work in the admin's scope, in no
    place outside it (the rule of disabling), and hold no right in scope that the admin does
    not (``exceeds_own_rights``, the rule of granting).
    """
    if scope_for(principal, Permission.STAFF_MANAGE).is_empty:
        return False
    if principal.subject == person.user.id or Role.SUPERUSER in principal.roles:
        return True
    return (
        bool(person.grants)
        and works_only_here(principal, person)
        and not any(exceeds_own_rights(principal, grant) for grant in person.grants)
    )


def in_scope(grant: Grant, scope: Scope) -> bool:
    """Whether an existing grant is one this admin may replace."""
    if grant.organisation is None:
        return scope.everything
    return scope.contains(grant.organisation, grant.group)


def plan_entitlements(
    existing: Iterable[str],
    wanted: Collection[Grant],
    scope: Scope,
    prefix: str,
    directory: Directory,
) -> list[str]:
    """Return the claim values a person should hold after the admin's change.

    Values that name a grant inside ``scope`` are replaced by ``wanted``; every other value
    (another organisation, another prefix, anything unreadable) is kept as it is.

    Raises:
        DirectoryError: With code ``unknown_target`` when a wanted grant names an organisation
            or group this installation does not know.
    """
    kept: list[str] = []
    for value in existing:
        parsed = parse_entitlements([value], prefix, directory)
        if len(parsed.grants) == 1 and in_scope(next(iter(parsed.grants)), scope):
            continue
        kept.append(value)
    added = sorted({_value_of(grant, prefix, directory) for grant in wanted})
    return kept + [value for value in added if value not in kept]


def _value_of(grant: Grant, prefix: str, directory: Directory) -> str:
    """Return the claim value of ``grant`` by the IdP values of its organisation and group."""
    if grant.organisation is None:
        return entitlement_value(prefix, grant.role)
    organisation = directory.organisation_by_slug(grant.organisation)
    if organisation is None:
        raise DirectoryError("unknown_target")
    if grant.group is None:
        return entitlement_value(prefix, grant.role, organisation.idp_key)
    group = directory.group_by_slug(grant.group)
    if group is None or group.organisation != grant.organisation:
        raise DirectoryError("unknown_target")
    return entitlement_value(prefix, grant.role, organisation.idp_key, group.idp_key)
