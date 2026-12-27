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
    first_administrator(client, ...)     the operations client's invitation (ADR 0159)
    administrator_state(organisation)    whether that administrator logged in yet
    state()                              whether the directory works, for System status
    retired_suffixes()                   replaced platform suffixes and who still carries them
    release_unused_suffixes()            let go of the ones nobody carries (the worker)
"""

import asyncio
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, replace
from datetime import datetime

from app.domain.admin import AdminService, record_change, record_client_action, require
from app.domain.audit import Outcome
from app.domain.authorization import (
    ApiScope,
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
from app.domain.login_domains import accounts_carrying, domain_of, on_suffix
from app.domain.organisations import organisation_by_slug
from app.domain.ports import Clock, StaffDirectory, UnitOfWork
from app.domain.staff_directory import (
    AddressChange,
    AdministratorState,
    DirectoryError,
    DirectoryRefusal,
    DirectoryState,
    DirectoryUser,
    ManagedPerson,
    NewStaffMember,
    StaffAction,
    exceeds_own_rights,
    in_scope,
    may_set_address,
    plan_entitlements,
    refusal_of,
    works_only_here,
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

_EMAIL_CHANGED = "directory.email_changed"
_LINK_SENT = "directory.email_link_sent"
"""Audit details of an address change; ``_about`` adds the provider's id of the person."""

_ERROR_FIELDS = {"conflict": "email"}
"""The input a provider failure is about: a conflict is the address someone else has."""


_REFUSED_INVITATIONS = frozenset({ErrorCode.ORGANISATION_IN_USE, ErrorCode.STAFF_ADDRESS_IN_USE})
"""Refusals of ``first_administrator`` for the audit log: what a leaked secret would run into."""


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
        self._inviting = asyncio.Lock()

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
        return self._working()

    def _working(self) -> StaffDirectory:
        """Return the directory.

        Raises:
            DomainError: ``staff_directory_unavailable`` without one, or when it is switched off.
        """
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
        places = await self._directory_of_places()
        values = _planned([], grants, scope, self._settings().prefix, places)
        user = await self._create_account(directory, new, grants, places, local_part)
        await _guard(directory.set_entitlements(user.id, values))
        await self._change(principal, Permission.STAFF_MANAGE, grants, _created(grants))
        await self._mail(directory, user.id, StaffAction.UPDATE_PASSWORD)

    async def _create_account(
        self,
        directory: StaffDirectory,
        new: NewStaffMember,
        grants: Collection[Grant],
        places: Directory,
        local_part: str = "",
    ) -> DirectoryUser:
        """Create the account with its user name, without rights yet; the caller decided it may.

        Raises:
            DomainError: As ``invite``.
        """
        new = replace(new, email=await self._free_address(directory, new.email))
        username = await _free_user_name(
            directory,
            local_part or propose_local_part(new.first_name, new.last_name),
            organisation_label(grants, places),
            self._settings().login_suffix,
            numbered=not local_part,
        )
        return await _guard(directory.create_user(replace(new, username=username)))

    async def first_administrator(
        self, client_id: str, organisation: str, new: NewStaffMember, *, resend: bool = False
    ) -> AdministratorState:
        """Invite the first administrator of an empty organisation for the operations client.

        No permission is checked here: the route needs the scope ``organisations:manage``. What
        keeps the client away from participants is the rule of ADR 0159 point 9: the organisation
        has no team, nobody holds a role in it and nobody ever logged in with one. Repeating the
        call for the same address changes nothing and finishes an attempt that stopped halfway.

        Args:
            client_id: The operations client, for the audit log.
            organisation: The slug of the organisation.
            new: The person; the user name follows the proposal of ``invite``.
            resend: Mail the invitation again to a person who has not logged in yet.

        Raises:
            DomainError: ``staff_directory_unavailable``, ``organisation_not_found``,
                ``organisation_in_use``, ``staff_address_in_use``, ``invalid_configuration`` or
                ``staff_mail_failed`` (the person exists; repeat the call with ``resend``).
        """
        try:
            async with self._inviting:  # two calls at once must not both find it empty
                return await self._invite_first(client_id, organisation, new, resend)
        except DomainError as error:
            if error.code in _REFUSED_INVITATIONS:
                await self._client_action(client_id, organisation, "directory", error.code)
            raise

    async def _invite_first(
        self, client_id: str, organisation: str, new: NewStaffMember, resend: bool
    ) -> AdministratorState:
        """Do the work of ``first_administrator`` for one caller at a time."""
        directory = self._working()
        async with self._uow.read() as tx:
            found = await organisation_by_slug(tx, organisation)
            teams = await tx.count_groups(found.id)
            scope = Scope(organisations=frozenset({organisation}))
            seen = await tx.list_grant_holders(scope)
        users = await _guard(directory.list_users())
        places = await self._directory_of_places()
        staff = self._staff_of(users, scope, places)
        grant = Grant(Role.ORG_ADMIN.value, organisation)
        address = new.email.strip().casefold()
        for person in staff:
            if grant in person.grants and person.user.email.casefold() == address:
                return await self._repeated(directory, client_id, organisation, person, resend)
        if staff or teams or seen:
            raise DomainError(ErrorCode.ORGANISATION_IN_USE)
        values = _planned([], [grant], scope, self._settings().prefix, places)
        user = await self._unfinished(users, address) or await self._create_account(
            directory, new, [grant], places
        )
        await _guard(directory.set_entitlements(user.id, values))
        await self._client_action(client_id, organisation, _created([grant]))
        await self._mail(directory, user.id, StaffAction.UPDATE_PASSWORD)
        return AdministratorState.INVITED

    async def _repeated(
        self,
        directory: StaffDirectory,
        client_id: str,
        organisation: str,
        person: ManagedPerson,
        resend: bool,
    ) -> AdministratorState:
        """Return where the administrator stands; mail again if asked and still useful."""
        state = await self._standing(person.user)
        if resend and state is AdministratorState.INVITED:
            await self._mail(directory, person.user.id, StaffAction.UPDATE_PASSWORD)
            detail = _about("directory.invitation_sent", person)
            await self._client_action(client_id, organisation, detail)
        return state

    async def administrator_state(self, organisation: str) -> AdministratorState | None:
        """Return where the organisation's administrators stand: the furthest of them.

        ``None`` when there is no working directory to ask. No permission is checked here, as in
        ``first_administrator``.
        """
        if not self.available:
            return None
        grant = Grant(Role.ORG_ADMIN.value, organisation)
        scope = Scope(organisations=frozenset({organisation}))
        users = await _guard(self._working().list_users())
        staff = self._staff_of(users, scope, await self._directory_of_places())
        states = {await self._standing(p.user) for p in staff if grant in p.grants}
        for state in (
            AdministratorState.ACTIVE,
            AdministratorState.INVITED,
            AdministratorState.DISABLED,
        ):
            if state in states:
                return state
        return AdministratorState.NONE

    async def _standing(self, user: DirectoryUser) -> AdministratorState:
        """Return whether an administrator is switched off, logged in before, or still invited."""
        if not user.enabled:
            return AdministratorState.DISABLED
        if await self._has_logged_in(user.id):
            return AdministratorState.ACTIVE
        return AdministratorState.INVITED

    def _staff_of(
        self, users: Collection[DirectoryUser], scope: Scope, places: Directory
    ) -> list[ManagedPerson]:
        """Return who of ``users`` holds a role inside ``scope``."""
        people = (self._person(user, scope, places) for user in users)
        return [person for person in people if person.grants]

    async def _unfinished(
        self, users: Collection[DirectoryUser], address: str
    ) -> DirectoryUser | None:
        """Return the account an earlier attempt left behind: no rights and never logged in."""
        for user in users:
            if user.email.casefold() == address and user.enabled and not user.entitlements:
                return None if await self._has_logged_in(user.id) else user
        return None

    async def _client_action(
        self, client_id: str, organisation: str, detail: str, refused: ErrorCode | None = None
    ) -> None:
        """Audit what the operations client did or was refused: codes and ids, never a name."""
        async with self._uow.locked() as tx:
            await record_client_action(
                tx,
                self._clock.now(),
                client_id,
                ApiScope.ORGANISATIONS_MANAGE,
                organisation,
                detail,
                refused=refused,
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
        detail = "directory.enabled" if enabled else "directory.disabled"
        if not works_only_here(principal, person):
            await self._refuse(principal, person, detail)
        await _guard(directory.set_enabled(subject, enabled))
        await self._change(principal, Permission.STAFF_MANAGE, person.grants, detail)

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
        has, while it is still unconfirmed, sends the link again; when a stored address shows
        that the portal's own half of the change failed the first time (``_settle_address``),
        that half is done then.

        Returns:
            Whether the address changed (also when asking again finished the change), only the
            link was sent again, or nothing happened.

        Raises:
            DomainError: ``not_permitted`` (also for a person who works elsewhere or holds more
                than the admin), ``staff_not_found``, ``staff_directory_unavailable``,
                ``invalid_configuration`` or ``staff_address_in_use`` naming ``email``, or
                ``staff_mail_failed`` when the address changed and the mail could not be sent.
        """
        directory, person = await self._address_holder(principal, subject)
        user = person.user
        same = email.strip().casefold() == user.email.casefold()
        if same and user.email_verified:
            return AddressChange.UNCHANGED
        if not same:
            address = await self._free_address(directory, email, user.username)
            await _guard(directory.set_email(subject, address))
        if await self._settle_address(principal, person, repeated=same):
            if user.enabled:
                await self._mail_link(directory, subject)
            return AddressChange.CHANGED
        if not user.enabled:
            return AddressChange.UNCHANGED
        await self._mail_link(directory, subject)
        await self._change(
            principal, Permission.STAFF_MANAGE, person.grants, _about(_LINK_SENT, person)
        )
        return AddressChange.LINK_SENT

    async def _settle_address(
        self, principal: Principal, person: ManagedPerson, *, repeated: bool
    ) -> bool:
        """Do the portal's half of an address change in one transaction; say whether it did.

        The half is: empty the address the person's last login stored (ADR 0117 step 10b; it
        is the old one, the digest must not keep going there, and the next login after the
        person confirmed the new address stores that one) and audit the change. Together, so
        an emptied address always has its audit event.

        ``repeated`` is the request for the address the person already has. There is something
        to do then only while a stored address is still there, which is how a half that failed
        the first time shows; the repair exists so the digest stops going to the old mailbox.
        It does not see a failed half of a person without a stored address (their audit event
        is lost, as after a failed audit write of the other directory actions), and it also
        runs, and audits the change under this admin, for an address that became unconfirmed
        at the provider itself.
        """
        async with self._uow.locked() as tx:
            member = await tx.get_staff(person.user.id)
            stale = member if member is not None and member.email else None
            if repeated and stale is None:
                return False
            if stale is not None:
                await tx.save_staff(replace(stale, email=None, email_at=None))
            await record_change(
                tx,
                self._clock.now(),
                principal,
                Permission.STAFF_MANAGE,
                _organisation_of(person.grants),
                None,
                _about(_EMAIL_CHANGED, person),
            )
        return True

    async def _free_address(
        self, directory: StaffDirectory, email: str, own_user_name: str = ""
    ) -> str:
        """Return ``email`` trimmed, when it is an address that is nobody's user name.

        The provider also logs a person in by their address, so an address equal to a
        colleague's user name would answer that colleague's login, now or after a later
        invitation. Refused are therefore an address under a login suffix (the current one or
        a replaced one: those names receive no mail) and an address that is someone else's
        user name (accounts of before ADR 0106 have their address as name; names are lower
        case at the provider).

        Raises:
            DomainError: ``invalid_configuration`` or ``staff_address_in_use``, naming ``email``.
        """
        address = normalise_email(email, "email", ErrorCode.INVALID_CONFIGURATION)
        if address.casefold() == own_user_name.casefold():
            return address
        async with self._uow.read() as tx:
            retired = [r.suffix for r in await tx.retired_login_suffixes()]
        if on_suffix(domain_of(address), (self._settings().login_suffix, *retired)):
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "email")
        if await _guard(directory.user_name_taken(address.lower())):
            raise DomainError(ErrorCode.STAFF_ADDRESS_IN_USE, "email")
        return address

    async def _mail_link(self, directory: StaffDirectory, subject: str) -> None:
        """Mail the link that confirms an address; the invitation for who never logged in."""
        known = await self._has_logged_in(subject)
        await self._mail(
            directory, subject, StaffAction.VERIFY_EMAIL if known else StaffAction.UPDATE_PASSWORD
        )

    async def _mail(self, directory: StaffDirectory, subject: str, action: StaffAction) -> None:
        """Have the provider mail the person a link for ``action``, valid as the setting says."""
        lifespan = self._settings().invite_expiry_days * _SECONDS_PER_DAY
        await _guard(directory.send_actions_email(subject, [action], lifespan))

    async def send_reset(self, principal: Principal, subject: str) -> None:
        """Mail a person a link to choose a new password.

        Raises:
            DomainError: ``not_permitted``, ``staff_not_found``, ``staff_directory_unavailable``
                or ``staff_mail_failed``.
        """
        directory = await self._ready(principal, Permission.STAFF_RESET_PASSWORD)
        person = await self._find(principal, directory, Permission.STAFF_RESET_PASSWORD, subject)
        await self._mail(directory, subject, StaffAction.UPDATE_PASSWORD)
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

    async def address_holder(self, principal: Principal, subject: str) -> ManagedPerson:
        """Return the person whose address ``principal`` may change; audit a refusal.

        Raises:
            DomainError: ``not_permitted`` (also for a person the admin may not become, see
                ``may_set_address``), ``staff_not_found`` or ``staff_directory_unavailable``.
        """
        return (await self._address_holder(principal, subject))[1]

    async def _address_holder(
        self, principal: Principal, subject: str
    ) -> tuple[StaffDirectory, ManagedPerson]:
        """Return the directory and the person of ``address_holder``."""
        directory = await self._ready(principal, Permission.STAFF_MANAGE)
        person = await self._find(principal, directory, Permission.STAFF_MANAGE, subject)
        if not may_set_address(principal, person):
            await self._refuse(principal, person, _EMAIL_CHANGED)
        return directory, person

    async def _refuse(self, principal: Principal, person: ManagedPerson, detail: str) -> None:
        """Audit and refuse a change to the whole account of a person who is not the admin's.

        Raises:
            DomainError: ``not_permitted``, always.
        """
        await self._admin.record(
            principal.subject,
            Permission.STAFF_MANAGE.value,
            Outcome.DENIED,
            Reason.OUT_OF_SCOPE.value,
            _organisation_of(person.grants),
            detail=_about(detail, person),
        )
        raise DomainError(ErrorCode.NOT_PERMITTED)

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
        async with self._uow.locked() as tx:
            await record_change(
                tx, self._clock.now(), principal, permission, _organisation_of(grants), None, detail
            )


def _about(detail: str, person: ManagedPerson) -> str:
    """Return an audit detail that says whose account it is: the provider's id, never a name."""
    return f"{detail}:{person.user.id}"


def _organisation_of(grants: Collection[Grant]) -> str | None:
    """Return the one organisation the grants are in, or ``None`` for none or several."""
    organisations = {g.organisation for g in grants if g.organisation}
    return next(iter(organisations)) if len(organisations) == 1 else None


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
        # The provider logs in by address too, and looks there first: a name that somebody
        # holds as their address would answer that person's login.
        if not (
            await _guard(directory.user_name_taken(name))
            or await _guard(directory.address_taken(name))
        ):
            return name
    raise DomainError(ErrorCode.STAFF_USER_NAME_IN_USE, "user_name")


async def _guard[T](call: Awaitable[T]) -> T:
    """Await a provider call; turn its failure code into a domain error, with its input."""
    try:
        return await call
    except DirectoryError as error:
        code = _ERRORS.get(error.code, ErrorCode.STAFF_DIRECTORY_UNAVAILABLE)
        raise DomainError(code, _ERROR_FIELDS.get(error.code)) from error
