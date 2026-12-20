"""Use cases of managing staff in the bundled identity provider (ADR 0095).

Every operation first asks the matrix (``staff.manage`` or ``staff.reset_password``, organisation
level), then applies the rules of ``app.domain.staff_directory``: an admin sees and changes only
people with at least one grant inside their scope, never grants a role they could not hold, and
never changes their own roles or disables themselves. Each change is audited in the same step,
with role names and places and never a name or an address. The provider's own message is never
passed on.

    invite(principal, new, grants)       staff.manage, mail with the link of ADR 0095 point 3
    set_grants(principal, subject, ...)  staff.manage
    set_enabled(principal, subject, on)  staff.manage, and the person works nowhere else
    set_email(principal, subject, new)   staff.manage, the same, and the person holds no more
                                         than the admin; the own address always
    send_reset(principal, subject)       staff.reset_password
    pending(principal)                   staff.view, invited people who never logged in
    state()                              whether the directory works, for System status
    retired_suffixes()                   replaced platform suffixes and who still carries them
    release_unused_suffixes()            let go of the ones nobody carries (the worker)
"""

from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, replace
from datetime import datetime

from app.domain.admin import AdminService, record_change, require
from app.domain.audit import Outcome
from app.domain.authorization import (
    Grant,
    Permission,
    Principal,
    Reason,
    Role,
    Scope,
    scope_for,
)
from app.domain.entitlements import Directory, parse_entitlements
from app.domain.errors import DomainError, ErrorCode
from app.domain.form_fields import normalise_email
from app.domain.login_domains import accounts_carrying
from app.domain.ports import Clock, StaffDirectory, UnitOfWork
from app.domain.staff_directory import (
    AddressChange,
    DirectoryError,
    DirectoryRefusal,
    DirectoryState,
    DirectoryUser,
    NewStaffMember,
    StaffAction,
    exceeds_own_rights,
    in_scope,
    plan_entitlements,
    refusal_of,
)
from app.domain.user_names import (
    DEFAULT_SUFFIX,
    candidates,
    organisation_label,
    propose_local_part,
    user_name,
    valid_local_part,
)

_SECONDS_PER_DAY = 86_400

_ERRORS = {
    "conflict": ErrorCode.STAFF_ADDRESS_IN_USE,
    "mail": ErrorCode.STAFF_MAIL_FAILED,
    "not_found": ErrorCode.STAFF_NOT_FOUND,
}
"""Provider failure codes with a meaning of their own; every other one is "unavailable"."""

_ERROR_FIELDS = {"conflict": "email"}
"""The input a provider failure is about: a conflict is the address someone else has."""


@dataclass(frozen=True)
class DirectorySettings:
    """The live settings of the directory, read at each call.

    Attributes:
        enabled: ``staff_directory_enabled``.
        prefix: The entitlement prefix (``oidc_entitlement_prefix``).
        invite_expiry_days: ``staff_invite_expiry_days``.
        login_suffix: ``bundled_idp_login_suffix`` (ADR 0106).
    """

    enabled: bool
    prefix: str
    invite_expiry_days: int
    login_suffix: str = DEFAULT_SUFFIX


@dataclass(frozen=True)
class RetiredSuffixUse:
    """A replaced platform suffix and how many accounts still carry it (ADR 0106 point 10).

    Attributes:
        suffix: The suffix; a domain name of the platform.
        since: When the setting stopped using it.
        accounts: How many user names are on it, or ``None`` when the directory cannot say.
    """

    suffix: str
    since: datetime
    accounts: int | None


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


class StaffDirectoryService:
    """Application service of staff management; inert without a directory."""

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        admin: AdminService,
        directory: StaffDirectory | None,
        settings: Callable[[], DirectorySettings],
        missing: tuple[str, ...] = (),
    ) -> None:
        """Store the collaborators.

        Args:
            uow: The unit of work.
            clock: The clock.
            admin: The admin service that asks the matrix.
            directory: The provider's directory; ``None`` for a provider without one.
            settings: The live directory settings.
            missing: Names of the directory settings the bundled provider lacks (ADR 0106
                point 3); empty when it is complete or when the provider is another one.
        """
        self._uow = uow
        self._clock = clock
        self._admin = admin
        self._directory = directory
        self._settings = settings
        self._missing = missing

    @property
    def login_suffix(self) -> str:
        """The suffix new user names get now (``bundled_idp_login_suffix``)."""
        return self._settings().login_suffix

    @property
    def missing(self) -> tuple[str, ...]:
        """Names of the settings the bundled provider's directory lacks, never their values."""
        return self._missing if self._directory is None else ()

    @property
    def available(self) -> bool:
        """Whether the provider has a directory and the superuser has not switched it off."""
        return self._directory is not None and self._settings().enabled

    async def reachable(self) -> bool:
        """Return whether the directory answers (for System status)."""
        return self._directory is not None and await self._directory.reachable()

    async def state(self) -> DirectoryState:
        """Return whether staff can be managed here, asking the provider only when it could."""
        if self._directory is None:
            return DirectoryState.INCOMPLETE if self._missing else DirectoryState.ABSENT
        if not self._settings().enabled:
            return DirectoryState.SWITCHED_OFF
        if not await self._directory.reachable():
            return DirectoryState.UNREACHABLE
        return DirectoryState.CONNECTED

    async def _user_names(self) -> list[str] | None:
        """Return every user name of the provider, or ``None`` when it cannot be asked."""
        if self._directory is None or not self._settings().enabled:
            return None
        try:
            return [user.username for user in await self._directory.list_users()]
        except Exception:  # any failed listing means "unknown", never a count
            return None

    async def retired_suffixes(self) -> list[RetiredSuffixUse]:
        """Return the replaced suffixes with the number of accounts that carry each.

        No principal: the settings page that shows it is behind ``settings.platform.view`` and
        the count holds no name. Without a working directory the count is ``None``, never 0.
        """
        async with self._uow.read() as tx:
            retired = await tx.retired_login_suffixes()
        if not retired:
            return []
        names = await self._user_names()
        current = self._settings().login_suffix
        return [
            RetiredSuffixUse(
                r.suffix,
                r.since,
                None if names is None else accounts_carrying(names, r.suffix, current),
            )
            for r in retired
        ]

    async def release_unused_suffixes(self) -> int:
        """Forget the replaced suffixes that no account carries any more; return how many.

        It asks the provider, so it does nothing when the provider cannot answer: a silent
        provider never frees a suffix that accounts may still carry.
        """
        unused = [r.suffix for r in await self.retired_suffixes() if r.accounts == 0]
        if not unused:
            return 0
        async with self._uow.locked() as tx:
            return sum([await tx.forget_login_suffix(suffix) for suffix in unused])

    async def _ready(self, principal: Principal, permission: Permission) -> StaffDirectory:
        """Authorise, then return the directory, or refuse when there is none."""
        require(await self._admin.authorize_anywhere(principal, permission))
        if self._directory is None or not self._settings().enabled:
            raise DomainError(ErrorCode.STAFF_DIRECTORY_UNAVAILABLE)
        return self._directory

    async def _directory_of_places(self) -> Directory:
        """Return the organisations and groups with their IdP values."""
        async with self._uow.read() as tx:
            return await tx.get_directory()

    def _person(self, user: DirectoryUser, scope: Scope, places: Directory) -> ManagedPerson:
        """Split a person's readable grants into those in and outside ``scope``."""
        parsed = parse_entitlements(user.entitlements, self._settings().prefix, places)
        inside = tuple(sorted((g for g in parsed.grants if in_scope(g, scope)), key=_key))
        # Refused values and values of another installation (``parsed.ignored``) are access
        # elsewhere too: this admin may not disable the whole account while they exist.
        elsewhere = len(inside) < len(parsed.grants) or bool(parsed.refused) or parsed.ignored > 0
        if not scope.everything and any(g.role == Role.SUPERUSER.value for g in parsed.grants):
            return ManagedPerson(user, (), True)  # superusers are the superuser's alone
        return ManagedPerson(user, inside, elsewhere)

    async def _find(
        self, principal: Principal, directory: StaffDirectory, permission: Permission, subject: str
    ) -> ManagedPerson:
        """Return the person, or ``staff_not_found`` when the admin may not see them."""
        scope = scope_for(principal, permission)
        user = await _guard(directory.get_user(subject))
        if user is None or user.id != subject:
            # The id is compared as typed (oneself) and reused in later calls: a spelling the
            # provider resolves to someone else's record is nobody here.
            raise DomainError(ErrorCode.STAFF_NOT_FOUND)
        person = self._person(user, scope, await self._directory_of_places())
        if not person.grants:
            raise DomainError(ErrorCode.STAFF_NOT_FOUND)
        return person

    def _refuse_wishes(self, principal: Principal, scope: Scope, grants: Collection[Grant]) -> None:
        """Refuse a grant above the admin's rights or outside their scope."""
        superuser = Role.SUPERUSER in principal.roles
        for grant in grants:
            reason = refusal_of(scope, grant, superuser=superuser)
            if reason is None and not superuser and exceeds_own_rights(principal, grant):
                reason = DirectoryRefusal.ABOVE_OWN_RIGHTS
            if reason is not None:
                raise DomainError(ErrorCode.STAFF_GRANT_REFUSED, "grant")

    async def pending(self, principal: Principal) -> list[ManagedPerson]:
        """Return invited people in scope who have not logged in yet, by address."""
        require(await self._admin.authorize_anywhere(principal, Permission.STAFF_VIEW))
        if self._directory is None or not self._settings().enabled:
            return []
        scope = scope_for(principal, Permission.STAFF_MANAGE)
        if scope.is_empty:
            return []
        places = await self._directory_of_places()
        found = []
        for user in await _guard(self._directory.list_users()):
            person = self._person(user, scope, places)
            if person.grants and not await self._has_logged_in(user.id):
                found.append(person)
        return sorted(found, key=lambda p: p.user.email)

    async def person(self, principal: Principal, subject: str) -> ManagedPerson | None:
        """Return one person for their page, or ``None`` when the admin may not manage them."""
        if self._directory is None or not self._settings().enabled:
            return None
        if scope_for(principal, Permission.STAFF_MANAGE).is_empty:
            return None
        try:
            return await self._find(principal, self._directory, Permission.STAFF_MANAGE, subject)
        except DomainError:
            return None

    async def invite(
        self,
        principal: Principal,
        new: NewStaffMember,
        grants: Collection[Grant],
        local_part: str = "",
    ) -> None:
        """Create a person with ``grants`` and mail them the link that sets their password.

        The user name is ``local_part`` (or ``first.last`` when it is empty) under the first
        grant's organisation and the platform suffix (ADR 0106 points 5 to 8).

        Raises:
            DomainError: ``not_permitted``, ``staff_directory_unavailable``,
                ``invalid_configuration`` (no grant), ``staff_grant_refused``,
                ``staff_user_name_invalid``, ``staff_user_name_in_use``,
                ``staff_address_in_use`` or ``staff_mail_failed``.
        """
        directory = await self._ready(principal, Permission.STAFF_MANAGE)
        if not grants:
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "grant")
        if local_part and not valid_local_part(local_part):
            raise DomainError(ErrorCode.STAFF_USER_NAME_INVALID, "user_name")
        scope = scope_for(principal, Permission.STAFF_MANAGE)
        self._refuse_wishes(principal, scope, grants)
        new = replace(new, email=await _free_address(directory, new.email))
        settings = self._settings()
        places = await self._directory_of_places()
        values = _planned([], grants, scope, settings.prefix, places)
        label = organisation_label(grants, places)
        username = await _free_user_name(
            directory,
            local_part or propose_local_part(new.first_name, new.last_name),
            label,
            settings.login_suffix,
            numbered=not local_part,
        )
        user = await _guard(directory.create_user(replace(new, username=username)))
        await _guard(directory.set_entitlements(user.id, values))
        await self._change(principal, Permission.STAFF_MANAGE, grants, _created(grants))
        await _guard(
            directory.send_actions_email(
                user.id,
                [StaffAction.UPDATE_PASSWORD],
                settings.invite_expiry_days * _SECONDS_PER_DAY,
            )
        )

    async def set_grants(
        self, principal: Principal, subject: str, grants: Collection[Grant]
    ) -> None:
        """Replace the person's grants inside the admin's scope by ``grants``.

        Raises:
            DomainError: As ``invite``, and ``staff_not_found`` outside the scope.
        """
        directory = await self._ready(principal, Permission.STAFF_MANAGE)
        self._not_oneself(principal, subject)
        person = await self._find(principal, directory, Permission.STAFF_MANAGE, subject)
        scope = scope_for(principal, Permission.STAFF_MANAGE)
        self._refuse_wishes(principal, scope, grants)
        values = _planned(
            person.user.entitlements,
            grants,
            scope,
            self._settings().prefix,
            await self._directory_of_places(),
        )
        await _guard(directory.set_entitlements(subject, values))
        await self._change(principal, Permission.STAFF_MANAGE, grants, "directory.grants_set")

    async def set_enabled(self, principal: Principal, subject: str, enabled: bool) -> None:
        """Enable or disable a person who works in no place outside the admin's scope.

        Raises:
            DomainError: ``not_permitted`` (also for oneself or a person who works elsewhere),
                ``staff_not_found`` or ``staff_directory_unavailable``.
        """
        directory = await self._ready(principal, Permission.STAFF_MANAGE)
        self._not_oneself(principal, subject)
        person = await self._find(principal, directory, Permission.STAFF_MANAGE, subject)
        self._only_ours(principal, person)
        await _guard(directory.set_enabled(subject, enabled))
        await self._change(
            principal,
            Permission.STAFF_MANAGE,
            person.grants,
            "directory.enabled" if enabled else "directory.disabled",
        )

    async def set_email(self, principal: Principal, subject: str, email: str) -> AddressChange:
        """Replace a person's address and mail the new one a link that confirms it.

        The address is where a password reset goes, so whoever sets it can become the person.
        An admin therefore changes it only for a person who works in no place outside their
        scope (the rule of disabling) and who holds no right there that the admin lacks (the
        rule of granting). The own address is the exception: it gives no rights, and the user
        name keeps working, so nobody locks themselves out.

        The provider holds the new address as unconfirmed until the person follows the link.
        Who never logged in gets the invitation again, because a confirmation alone leaves them
        without a password; a disabled person gets no mail. Asking for the address the person
        has, while it is still unconfirmed, sends the link again.

        Returns:
            Whether the address changed, only the link was sent again, or nothing happened.

        Raises:
            DomainError: ``not_permitted`` (also for a person who works elsewhere or holds more
                than the admin), ``staff_not_found``, ``staff_directory_unavailable``,
                ``invalid_configuration`` or ``staff_address_in_use`` naming ``email``, or
                ``staff_mail_failed`` when the address changed and the mail could not be sent.
        """
        person = await self.address_holder(principal, subject)
        directory = await self._ready(principal, Permission.STAFF_MANAGE)
        user = person.user
        if email.strip().casefold() == user.email.casefold():
            if user.email_verified or not user.enabled:
                return AddressChange.UNCHANGED
            await self._mail_link(directory, subject)
            await self._change(
                principal, Permission.STAFF_MANAGE, person.grants, "directory.email_link_sent"
            )
            return AddressChange.LINK_SENT
        address = await _free_address(directory, email, user.username)
        await _guard(directory.set_email(subject, address))
        await self._change(
            principal, Permission.STAFF_MANAGE, person.grants, "directory.email_changed"
        )
        if user.enabled:
            await self._mail_link(directory, subject)
        return AddressChange.CHANGED

    async def _mail_link(self, directory: StaffDirectory, subject: str) -> None:
        """Mail the link that confirms an address; the invitation for who never logged in."""
        known = await self._has_logged_in(subject)
        action = StaffAction.VERIFY_EMAIL if known else StaffAction.UPDATE_PASSWORD
        await _guard(
            directory.send_actions_email(
                subject, [action], self._settings().invite_expiry_days * _SECONDS_PER_DAY
            )
        )

    async def send_reset(self, principal: Principal, subject: str) -> None:
        """Mail a person a link to choose a new password.

        Raises:
            DomainError: ``not_permitted``, ``staff_not_found``, ``staff_directory_unavailable``
                or ``staff_mail_failed``.
        """
        directory = await self._ready(principal, Permission.STAFF_RESET_PASSWORD)
        person = await self._find(principal, directory, Permission.STAFF_RESET_PASSWORD, subject)
        await _guard(
            directory.send_actions_email(
                subject,
                [StaffAction.UPDATE_PASSWORD],
                self._settings().invite_expiry_days * _SECONDS_PER_DAY,
            )
        )
        await self._change(
            principal,
            Permission.STAFF_RESET_PASSWORD,
            person.grants,
            "directory.password_reset_sent",
        )

    @staticmethod
    def _not_oneself(principal: Principal, subject: str) -> None:
        """Refuse changes to oneself: a mistake would lock the admin out."""
        if principal.subject == subject:
            raise DomainError(ErrorCode.NOT_PERMITTED)

    @staticmethod
    def _works_only_here(principal: Principal, person: ManagedPerson) -> bool:
        """Return whether every place the person works in is inside the admin's scope."""
        return (
            not person.works_elsewhere or scope_for(principal, Permission.STAFF_MANAGE).everything
        )

    @classmethod
    def _only_ours(cls, principal: Principal, person: ManagedPerson) -> None:
        """Refuse a change to the whole account of a person who also works outside the scope."""
        if not cls._works_only_here(principal, person):
            raise DomainError(ErrorCode.NOT_PERMITTED)

    @classmethod
    def may_set_address(cls, principal: Principal, person: ManagedPerson) -> bool:
        """Return whether ``principal`` may change the address of ``person``.

        Yes for oneself. For another person only when they work in no place outside the
        admin's scope (the rule of disabling) and hold no right in scope that the admin does not
        (``exceeds_own_rights``, as for a grant): the address is where a password reset goes.
        """
        if principal.subject == person.user.id or Role.SUPERUSER in principal.roles:
            return True
        return cls._works_only_here(principal, person) and not any(
            exceeds_own_rights(principal, grant) for grant in person.grants
        )

    async def address_holder(self, principal: Principal, subject: str) -> ManagedPerson:
        """Return the person whose address ``principal`` may change; audit a refusal.

        Raises:
            DomainError: ``not_permitted`` (also for a person the admin may not become, see
                ``may_set_address``), ``staff_not_found`` or ``staff_directory_unavailable``.
        """
        directory = await self._ready(principal, Permission.STAFF_MANAGE)
        person = await self._find(principal, directory, Permission.STAFF_MANAGE, subject)
        if not self.may_set_address(principal, person):
            await self._admin.record(
                principal.subject,
                Permission.STAFF_MANAGE.value,
                Outcome.DENIED,
                Reason.OUT_OF_SCOPE.value,
                detail="directory.email_changed",
            )
            raise DomainError(ErrorCode.NOT_PERMITTED)
        return person

    async def _has_logged_in(self, subject: str) -> bool:
        """Return whether the person has a staff record, which their first login writes."""
        async with self._uow.read() as tx:
            return await tx.get_staff(subject) is not None

    async def _change(
        self,
        principal: Principal,
        permission: Permission,
        grants: Collection[Grant],
        detail: str,
    ) -> None:
        """Audit a change with role names and places; the organisation when there is one."""
        organisations = {g.organisation for g in grants if g.organisation}
        organisation = next(iter(organisations)) if len(organisations) == 1 else None
        async with self._uow.locked() as tx:
            await record_change(
                tx, self._clock.now(), principal, permission, organisation, None, detail
            )


def _key(grant: Grant) -> tuple[str, str, str]:
    """Sort grants by organisation, group and role."""
    return (grant.organisation or "", grant.group or "", grant.role)


def _created(grants: Collection[Grant]) -> str:
    """The audit detail of an invitation: the grants by key, never a name or address."""
    return "directory.created:" + ",".join(sorted(g.key for g in grants))


def _planned(
    existing: Collection[str],
    grants: Collection[Grant],
    scope: Scope,
    prefix: str,
    places: Directory,
) -> list[str]:
    """Plan the claim values, turning an unknown place into a refused grant."""
    try:
        return plan_entitlements(existing, grants, scope, prefix, places)
    except DirectoryError as error:
        raise DomainError(ErrorCode.STAFF_GRANT_REFUSED, "grant") from error


async def _free_user_name(
    directory: StaffDirectory, local_part: str, label: str | None, suffix: str, *, numbered: bool
) -> str:
    """Return the first free user name; a typed one is never numbered (ADR 0106 point 6).

    Raises:
        DomainError: ``staff_user_name_in_use`` when the typed name, or every numbered
            alternative of the proposal, is taken.
    """
    names = (
        candidates(local_part, label, suffix)
        if numbered
        else iter([user_name(local_part, label, suffix)])
    )
    for name in names:
        if not await _guard(directory.user_name_taken(name)):
            return name
    raise DomainError(ErrorCode.STAFF_USER_NAME_IN_USE, "user_name")


async def _free_address(directory: StaffDirectory, email: str, own_user_name: str = "") -> str:
    """Return ``email`` trimmed, when it is an address that is nobody else's user name.

    The provider also logs a person in by their address, so an address equal to a colleague's
    user name would answer that colleague's login. User names are lower case at the provider.

    Raises:
        DomainError: ``invalid_configuration`` or ``staff_address_in_use``, naming ``email``.
    """
    address = normalise_email(email, "email", ErrorCode.INVALID_CONFIGURATION)
    if address.casefold() != own_user_name.casefold() and await _guard(
        directory.user_name_taken(address.lower())
    ):
        raise DomainError(ErrorCode.STAFF_ADDRESS_IN_USE, "email")
    return address


async def _guard[T](call: Awaitable[T]) -> T:
    """Await a provider call; turn its failure code into a domain error, with its input."""
    try:
        return await call
    except DirectoryError as error:
        code = _ERRORS.get(error.code, ErrorCode.STAFF_DIRECTORY_UNAVAILABLE)
        raise DomainError(code, _ERROR_FIELDS.get(error.code)) from error
