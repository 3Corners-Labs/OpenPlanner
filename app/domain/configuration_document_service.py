"""Export, plan and apply of a configuration document (ADR 0099 points 1, 6, 11 and 12).

The use cases behind the host command, the portal and the machine API. *Export* writes the
installation's configuration (or one organisation's) as a document, with its secrets sealed
under a passphrase or left out. *Plan* reads a document and returns, without writing, what
applying it would change and what refuses it. *Apply* plans again inside the write lock, with
the configuration read again, and writes the plan in one transaction, or nothing when anything
refuses it; the plan hash it is given must still be the plan's. Rights come from the matrix
per change (``configuration_plan``); every applied change is an audit event with its natural
key and action, never a value.
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from hashlib import sha256
from typing import Protocol

from app.domain.admin import AdminService
from app.domain.alert_farewell import Farewell, Held
from app.domain.alert_model import AlertTarget
from app.domain.audit import AuditEvent, Outcome
from app.domain.authorization import Permission, Principal, Target, decide
from app.domain.configuration_changes import (
    Change,
    ChangeAction,
    ConfigurationSnapshot,
    Refusal,
    RuleContext,
)
from app.domain.configuration_document import Document, Mode, Scope, parse_document, to_json
from app.domain.configuration_heavy import heavy
from app.domain.configuration_plan import Plan, plan_document
from app.domain.configuration_schema import Format
from app.domain.configuration_tree import Entity, any_field
from app.domain.configuration_v1 import FORMATS, V1
from app.domain.configuration_v1_names import FLOW_REVISION_KIND, GROUP_KIND
from app.domain.configuration_values import Json, Sealed
from app.domain.configuration_visibility import visible_to
from app.domain.configuration_witness import Loss, Place, losses
from app.domain.contact_center_dispatch import ContactCenterAvailable
from app.domain.errors import DomainError, ErrorCode
from app.domain.guest_access import NO_GUEST_CHECK, GuestCheckOf
from app.domain.held_changes import MODE_KEY, ApprovalMode
from app.domain.ports import Clock, UnitOfWork
from app.domain.protection_watch import weakened
from app.domain.scheduling import DispatchKind, JoinClient, Organisation

MIN_PASSPHRASE_LENGTH = 16
"""A passphrase protects every secret of a document: a protection, never a setting (ADR 0008)."""

EXPORT_DETAIL = "configuration.export"
APPLY_DETAIL = "configuration.apply"
ISSUER_KIND = "identity_provider"
DISCOVERY_FIELDS = frozenset({"discovery_url", "client_auth"})
PERSONAL_KINDS = frozenset({"platform_alert_target", "organisation_alert_target"})
"""Kinds whose natural key is an address; the audit names such an object by a short digest."""

type IssuerOf = Callable[[str, str], Awaitable[str]]
"""Fetches and checks a discovery document: (discovery URL, client auth) to the issuer."""

type OrganisationOf = Callable[[str], Awaitable[Organisation | None]]
"""Reads an organisation by its slug."""


class DocumentCodec(Protocol):
    """Turns bytes into the JSON of a document and back (``app.adapters.configuration_json``)."""

    def decode(self, data: bytes, max_bytes: int) -> object:
        """Return the JSON in ``data``; refuse what is not one document."""
        ...

    def encode(self, document: Json) -> bytes:
        """Return the text of a document."""
        ...


class DocumentSealing(Protocol):
    """Seals and opens the secrets of a document (``app.adapters.configuration_seal``)."""

    def seal(self, document: Document, passphrase: str) -> Document:
        """Return the document with its opened secrets sealed under ``passphrase``."""
        ...

    def open(self, document: Document, passphrase: str | None) -> Document:
        """Return the document with its sealed secrets opened."""
        ...

    def strip(self, document: Document) -> Document:
        """Return the document without any secret."""
        ...


@dataclass(frozen=True)
class Actor:
    """Who acts: a person with a principal, or the host (the CLI), which may do everything.

    Attributes:
        subject: The audit subject (the identity provider's subject, or ``system:cli``).
        principal: The person's rights; ``None`` for the host.
    """

    subject: str
    principal: Principal | None

    @classmethod
    def host(cls) -> "Actor":
        """Return the host (the CLI), which the matrix does not bind: an explicit choice."""
        return cls("system:cli", None)

    @classmethod
    def api_client(cls, client_id: str) -> "Actor":
        """Return an API client holding the scope ``configuration:transfer`` (ADR 0089 point 7).

        The scope covers the whole installation, so the matrix does not bind the client
        either: an explicit choice, like the host's, made by whoever granted the scope.
        """
        return cls(client_id, None)

    @property
    def needs_approval(self) -> bool:
        """Whether a heavy change of this actor waits (ADR 0162): not on the host."""
        return self != Actor.host()

    def may_change(self, permission: Permission, target: Target) -> bool:
        """Whether the actor holds ``permission`` on ``target``."""
        return self.principal is None or decide(self.principal, permission, target).allowed


@dataclass(frozen=True)
class ApplyResult:
    """What an apply did.

    Attributes:
        plan: The plan that was computed inside the write lock.
        version: The new settings version, or ``None`` when nothing was written.
    """

    plan: Plan
    version: int | None

    @property
    def applied(self) -> bool:
        """Whether the plan was written."""
        return self.version is not None


@dataclass(frozen=True)
class _OutsideRule:
    """A rule of ``ConfigurationDocumentService._outside``: read once per organisation of a plan.

    Attributes:
        applies: Whether a change (of any kind) is one the rule looks at.
        allows: Whether the organisation (by id; ``None`` when not stored yet) allows it.
        code: The refusal's code.
        field: The field the refusal names.
    """

    applies: Callable[[Change], bool]
    allows: Callable[[int | None], Awaitable[bool]]
    code: ErrorCode
    field: str


def _switches_to_contact_center(change: Change) -> bool:
    """Whether a group's change switches it to the contact center; a new group needs nothing."""
    return (
        change.kind == GROUP_KIND
        and change.action is ChangeAction.UPDATE
        and "dispatch_kind" in change.fields
        and change.values.get("dispatch_kind") == DispatchKind.CONTACT_CENTER.value
    )


def _chooses_embedded(change: Change) -> bool:
    """Whether a group's change, or a flow revision's, chooses ``embedded`` afresh.

    A change names only the fields it writes (all given ones on create), so a group or a
    revision that already holds ``embedded`` is no new choice. A flow's own client (ADR 0123
    step 12) passes the same gate as its service's: a new revision that names ``embedded`` is
    asked, also when the revision before it held it, which is stricter than the flow editor
    (that compares with the stored draft) and never lets one through that the editor refuses.
    """
    return (
        change.kind in (GROUP_KIND, FLOW_REVISION_KIND)
        and "join_client" in change.fields
        and change.values.get("join_client") == JoinClient.EMBEDDED.value
    )


class ConfigurationDocumentService:
    """Exports, plans and applies configuration documents.

    Args:
        uow: Opens database transactions.
        clock: Current time.
        admin: Writes the audit events of an export.
        codec: Turns bytes into JSON and back.
        sealing: Seals and opens secrets under a passphrase.
        installation: ``INSTALLATION_NAME``, written into an export's header.
        app_version: The running release, written into an export's header.
        context: The rules' view of the installation (limits, production flag, claim values).
        locked: The settings the environment locks.
        max_bytes: The largest document accepted (``configuration_package_max_mb``).
        max_changes: The most changes one apply may hold (``configuration_apply_max_changes``).
        issuer_of: Fetches a provider's discovery document; needed to create or move one.
        contact_center_available: Whether an organisation has a contact center reachable (ADR 0043
            point 1); a document that switches one of its groups to the contact center is
            refused where it has none, as the group's settings form does. ``None`` (the host
            command, which has no integrations) leaves the check out.
        guest_check: The Service App check that counts for an organisation's guests and what it
            found (ADR 0123 point 17, ADR 0131 point 4; ``GuestChecks.of``); a document that
            newly sets one of its groups to ``embedded`` is refused where that check minted no
            guest, as the group's settings form does. ``None`` counts as no guest minted, so a
            service built without it never lets ``embedded`` through.
        plaintext_export: Whether the host allows an export without encryption
            (``CONFIGURATION_PLAINTEXT_EXPORT_ALLOWED``, ADR 0099 point 8a); read on each use.
        formats: The format versions this release reads.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        admin: AdminService,
        codec: DocumentCodec,
        sealing: DocumentSealing,
        *,
        installation: str,
        app_version: str,
        context: Callable[[], RuleContext],
        locked: Callable[[], frozenset[str]],
        max_bytes: Callable[[], int],
        max_changes: Callable[[], int],
        issuer_of: IssuerOf | None = None,
        contact_center_available: ContactCenterAvailable | None = None,
        guest_check: GuestCheckOf | None = None,
        plaintext_export: Callable[[], bool] = lambda: False,
        formats: Mapping[str, Format] = FORMATS,
        farewell: Callable[[], Farewell | None] = lambda: None,
        approval: Callable[[], bool] = lambda: False,
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._admin = admin
        self._codec = codec
        self._sealing = sealing
        self._installation = installation
        self._app_version = app_version
        self._context = context
        self._locked = locked
        self._max_bytes = max_bytes
        self._max_changes = max_changes
        self._issuer_of = issuer_of
        self._contact_center_available = contact_center_available
        self._guest_check = guest_check
        self._plaintext_export = plaintext_export
        self._formats = formats
        self._farewell = farewell
        self._approval = approval

    async def export(
        self,
        actor: Actor,
        scope: Scope,
        passphrase: str | None,
        *,
        secrets: bool,
        plain: bool = False,
    ) -> bytes:
        """Write the configuration of ``scope`` as a document; audited.

        With ``secrets`` the passphrase seals them (see ``MIN_PASSPHRASE_LENGTH``); without, every
        secret is left out and no passphrase is needed. With ``plain`` (which includes the
        secrets) they are written in clear text and need no passphrase, when the host allows it.

        Raises:
            DomainError: ``configuration_passphrase_short``; ``integration_not_ready`` when
                secrets are wanted and the installation has no settings key;
                ``configuration_plaintext_disabled`` (audited) when ``plain`` is not allowed;
                ``invalid_configuration`` for ``plain`` together with a passphrase.
        """
        if plain and passphrase is not None:
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "plain")
        secrets = secrets or plain
        self._may_export(actor, scope, secrets=secrets)
        if plain and not self._plaintext_export():
            await self._admin.record(
                actor.subject,
                _route_permission(scope).value,
                Outcome.DENIED,
                ErrorCode.CONFIGURATION_PLAINTEXT_DISABLED.value,
                scope.organisation,
                None,
                EXPORT_DETAIL + ",secrets,plain",
            )
            raise DomainError(ErrorCode.CONFIGURATION_PLAINTEXT_DISABLED, "plain")
        if (
            secrets
            and not plain
            and (passphrase is None or len(passphrase) < MIN_PASSPHRASE_LENGTH)
        ):
            raise DomainError(ErrorCode.CONFIGURATION_PASSPHRASE_SHORT, "passphrase")
        async with self._uow.read() as tx:
            snapshot = await tx.read_configuration(
                self._clock.now(), self._locked(), secrets=secrets
            )
        if secrets and not snapshot.secrets_available:
            raise DomainError(ErrorCode.INTEGRATION_NOT_READY, "settings_key")
        unaddressable = snapshot.usage.unaddressable_in(scope.organisation)
        if unaddressable:
            # A counted pool without a code cannot be named in a document (ADR 0121 step 2f). Only
            # those of the organisations the export covers stop it, and only those are named.
            raise DomainError(ErrorCode.CONFIGURATION_POOL_WITHOUT_CODE, min(unaddressable))
        document = Document(
            format=V1.name,
            mode=Mode.MERGE,
            scope=scope,
            root=visible_to(_confined(snapshot.root, scope), V1, actor.may_change),
            digest="",
            schema=V1,
            meta={
                "installation": self._installation,
                "exported_at": self._clock.now().isoformat(),
                "app_version": self._app_version,
            },
        )
        if not plain:
            document = (
                self._sealing.seal(document, passphrase)
                if secrets and passphrase is not None
                else self._sealing.strip(document)
            )
        permission = _route_permission(scope)
        detail = EXPORT_DETAIL + (",secrets" if secrets else "") + (",plain" if plain else "")
        await self._admin.record(
            actor.subject, permission.value, Outcome.SUCCESS, "", scope.organisation, None, detail
        )
        return self._codec.encode(to_json(document, plain_secrets=plain))

    async def plan(
        self,
        actor: Actor,
        data: bytes,
        passphrase: str | None,
        *,
        scope: Scope | None = None,
    ) -> Plan:
        """Plan a document without writing anything.

        Args:
            actor: Who asks.
            data: The document.
            passphrase: Opens its sealed secrets, if it has any.
            scope: The scope the caller allows; a document of another scope is refused.

        Raises:
            DomainError: The structure codes of ``parse_document``,
                ``configuration_package_*`` and ``configuration_passphrase_*``,
                ``configuration_out_of_scope``.
        """
        document = self._read(data, scope)
        sealed = any_field(document.root, lambda value: isinstance(value, Sealed))
        plan = await self.plan_document(actor, self._sealing.open(document, passphrase))
        return replace(plan, sealed=sealed)

    async def plan_document(self, actor: Actor, document: Document) -> Plan:
        """Plan a document that is already read and whose secrets are opened.

        ``plan`` is this after decoding and opening.
        """
        async with self._uow.read() as tx:
            snapshot = await tx.read_configuration(self._clock.now(), self._locked())
        return await self._outside(self._plan(actor, document, snapshot))

    async def apply(
        self,
        actor: Actor,
        data: bytes,
        passphrase: str | None,
        plan_hash: str | None,
        *,
        scope: Scope | None = None,
        approved: bool = False,
    ) -> ApplyResult:
        """Apply a document: plan again inside the write lock, then write all or nothing.

        ``plan_hash`` is the hash of the plan the caller reviewed. It is required when the
        plan deletes or archives anything, and refused when it is not the plan's. ``approved``
        says that a document with a heavy change waited for its approval (ADR 0162 step 4).

        Raises:
            DomainError: As ``plan``; ``configuration_plan_stale`` when the hash is missing
                for a plan with deletions or no longer the plan's;
                ``configuration_too_many_changes``.
        """
        document = self._sealing.open(self._read(data, scope), passphrase)
        return await self.apply_document(actor, document, plan_hash, approved=approved)

    async def apply_document(
        self,
        actor: Actor,
        document: Document,
        plan_hash: str | None,
        *,
        approved: bool = False,
    ) -> ApplyResult:
        """Apply a document that is already read and whose secrets are opened.

        Plans again inside the write lock and writes all or nothing, as ``apply`` does after
        decoding and opening it.

        Raises:
            DomainError: ``configuration_plan_stale``, ``configuration_too_many_changes``,
                ``approval_required`` for a heavy change nobody approved.
        """
        async with self._uow.read() as tx:
            now_is = await tx.read_configuration(self._clock.now(), self._locked())
            first = self._plan(actor, document, now_is)
        first = await self._outside(first)
        if not first.ok:
            return await self._refused(actor, document, first)
        if plan_hash is not None and plan_hash != first.digest:
            await self._record_refusal(actor, document, ErrorCode.CONFIGURATION_PLAN_STALE)
            raise DomainError(ErrorCode.CONFIGURATION_PLAN_STALE)
        if not approved and actor.needs_approval and self._approval() and heavy(first.changes):
            await self._record_refusal(actor, document, ErrorCode.APPROVAL_REQUIRED)
            raise DomainError(ErrorCode.APPROVAL_REQUIRED)
        issuers, refusals = await self._issuers(first)
        if refusals:
            return await self._refused(actor, document, replace(first, refusals=refusals))
        # The plan inside the lock must be this one (its digest), so what it takes away is too.
        lost = losses(now_is.root, first.changes)
        held = await self._hold(lost)
        try:
            async with self._uow.locked() as tx:
                snapshot = await tx.read_configuration(self._clock.now(), self._locked())
                plan = await self._outside(
                    self._plan(actor, document, snapshot), tx.get_organisation
                )
                problem = self._problem(plan, first, plan_hash)
                if not approved and actor.needs_approval and heavy(plan.changes):
                    # Somebody can have chosen who approves since the check above.
                    chosen = (await tx.platform_settings()).get(MODE_KEY, ApprovalMode.NONE)
                    if chosen != ApprovalMode.NONE:
                        problem = problem or ErrorCode.APPROVAL_REQUIRED
                if plan.refusals or problem is not None:
                    result = ApplyResult(plan, None)
                elif not plan.changes:
                    result = ApplyResult(plan, snapshot.version)
                else:
                    version = await tx.apply_configuration(
                        _enriched(plan.changes, issuers, self._clock.now())
                    )
                    for change in plan.changes:
                        await tx.add_audit_event(self._event(actor, plan, change))
                    for turn, loss in enumerate(lost):
                        await tx.add_audit_event(self._weakened(actor, loss, turn))
                    result = ApplyResult(plan, version)
        except DomainError as error:
            await self._record_refusal(actor, document, error.code)
            raise
        if problem is not None:
            await self._record_refusal(actor, document, problem)
            raise DomainError(problem)
        if not result.applied:
            refusals = result.plan.refusals
            await self._record_refusal(
                actor, document, refusals[0].code if refusals else ErrorCode.INVALID_CONFIGURATION
            )
        elif (farewell := self._farewell()) is not None:
            await asyncio.gather(
                *(farewell.tell(to, loss.organisation, loss.reason) for loss, to in held)
            )
        return result

    # --- internals -----------------------------------------------------------------------

    def _weakened(self, actor: Actor, loss: Loss, turn: int) -> AuditEvent:
        """Return the signal of one protection the document weakens (ADR 0162)."""
        return weakened(
            self._clock.now(), actor.subject, loss.reason, loss.what, loss.organisation, turn
        )

    async def _hold(self, lost: Sequence[Loss]) -> list[tuple[Loss, list[Held]]]:
        """Return who may stop getting the alerts, each once, with the route of now."""
        farewell = self._farewell()
        seen: set[Place] = set()
        held = []
        for loss in lost if farewell is not None else ():
            targets: list[AlertTarget] = []
            for slug, (kind, address) in (p for p in loss.told if p not in seen):
                async with self._uow.read() as tx:
                    owner = await tx.get_organisation(slug) if slug else None
                    stored = await tx.alert_targets_of(owner.id if owner else None)
                targets += [t for t in stored if (t.kind.value, t.address) == (kind, address)]
            seen.update(loss.told)
            if farewell is not None:
                held.append((loss, await farewell.hold(targets)))
        return held

    @staticmethod
    def _may_export(actor: Actor, scope: Scope, *, secrets: bool) -> None:
        """Refuse an export the actor may not make (ADR 0099 point 11).

        A document of the platform, or any with secrets, needs the platform's manage
        permission; one of an organisation, that organisation's. What the actor may not manage
        is left out of the document (``visible_to``).
        """
        if scope.is_platform or secrets:
            allowed = actor.may_change(Permission.SETTINGS_PLATFORM_MANAGE, Target.everything())
        else:
            allowed = actor.may_change(
                Permission.SETTINGS_ORGANISATION_MANAGE,
                Target.for_organisation(str(scope.organisation)),
            )
        if not allowed:
            raise DomainError(ErrorCode.NOT_PERMITTED)

    def _read(self, data: bytes, scope: Scope | None) -> Document:
        """Decode, parse and confine a document; its sealed secrets are still sealed."""
        document = parse_document(self._codec.decode(data, self._max_bytes()), self._formats)
        if scope is not None and document.scope != scope:
            raise DomainError(ErrorCode.CONFIGURATION_OUT_OF_SCOPE, "scope")
        return document

    def _plan(self, actor: Actor, document: Document, snapshot: ConfigurationSnapshot) -> Plan:
        """Plan ``document`` against a snapshot of the configuration."""
        context = self._context()
        portal = {
            key: value
            for key, value in snapshot.settings.items()
            if key in context.settings and key not in snapshot.usage.locked_settings
        }
        return plan_document(
            document,
            snapshot.root,
            usage=snapshot.usage,
            may_change=actor.may_change,
            context=replace(
                context,
                now=self._clock.now(),
                settings={**context.settings, **portal},
                retired_suffixes=snapshot.retired_suffixes,
            ),
            settings_version=snapshot.version,
            max_changes=self._max_changes(),
        )

    def _problem(self, plan: Plan, first: Plan, plan_hash: str | None) -> ErrorCode | None:
        """Return why an otherwise valid plan may not be written, or ``None``."""
        if len(plan.changes) > self._max_changes():
            return ErrorCode.CONFIGURATION_TOO_MANY_CHANGES
        if plan.refusals:
            return None
        # An archive is a delete the object's kind turns into a keep: it needs the same reviewed
        # hash, because it takes the object out of use (ADR 0121 2b-ii).
        deletes = any(c.action in (ChangeAction.DELETE, ChangeAction.ARCHIVE) for c in plan.changes)
        if plan.digest != first.digest:
            return ErrorCode.CONFIGURATION_PLAN_STALE
        if plan_hash is None and deletes:
            return ErrorCode.CONFIGURATION_PLAN_STALE
        if plan_hash is not None and plan_hash != plan.digest:
            return ErrorCode.CONFIGURATION_PLAN_STALE
        return None

    async def _issuers(self, plan: Plan) -> tuple[dict[str, str], tuple[Refusal, ...]]:
        """Fetch the discovery documents of the providers a plan creates or moves."""
        issuers: dict[str, str] = {}
        refusals: list[Refusal] = []
        for change in plan.changes:
            if change.kind != ISSUER_KIND or change.action is ChangeAction.DELETE:
                continue
            if change.action is ChangeAction.UPDATE and not DISCOVERY_FIELDS & set(change.fields):
                continue
            if self._issuer_of is None:
                refusals.append(
                    Refusal(change.path, ErrorCode.INTEGRATION_NOT_READY, "discovery_url")
                )
                continue
            try:
                issuers["/".join(change.address)] = await self._issuer_of(
                    str(change.values["discovery_url"]), str(change.values["client_auth"])
                )
            except DomainError as error:
                refusals.append(Refusal(change.path, error.code, error.field))
        return issuers, (*plan.refusals, *refusals) if refusals else ()

    async def _outside(self, plan: Plan, organisation: OrganisationOf | None = None) -> Plan:
        """Refuse what the rules that read beyond the snapshot refuse, the settings form's own.

        A group switched to the contact center needs one reachable (ADR 0043 point 1); a group or
        a flow revision (ADR 0123 step 12) newly set to ``embedded`` needs a guest minted by the
        Service App check that counts for its organisation (ADR 0123 point 17, ADR 0131 point 4;
        the platform switch is refused in the plan itself, ``configuration_v1_group`` and
        ``configuration_v1_flow_rules``). Each answer is read once per organisation
        of the plan, and the organisation's id once for all of them. An apply asks again inside
        the write lock (``organisation`` then reads in the locked transaction), so a connection
        that went away, or a check that stopped minting, after the first plan stops the write, as
        it does for the form. An organisation the document creates (no id yet) has no contact
        center and no connection of its own, so the installation's guest check counts for it.
        """
        if not plan.ok:
            return plan
        ids: dict[str | None, int | None] = {}
        refusals: list[Refusal] = []
        find = organisation or self._find_organisation
        for rule in self._outside_rules():
            answers: dict[str | None, bool] = {}
            for change in plan.changes:
                slug = change.organisation
                if not rule.applies(change):
                    continue
                if slug not in answers:
                    if slug not in ids:
                        found = await find(slug) if slug is not None else None
                        ids[slug] = found.id if found is not None else None
                    answers[slug] = await rule.allows(ids[slug])
                if not answers[slug]:
                    refusals.append(Refusal(change.path, rule.code, rule.field))
        return replace(plan, refusals=tuple(refusals)) if refusals else plan

    def _outside_rules(self) -> list[_OutsideRule]:
        """Return the rules ``_outside`` runs; the contact center's only with its answer."""
        rules: list[_OutsideRule] = []
        available = self._contact_center_available
        if available is not None:

            async def reachable(organisation_id: int | None) -> bool:
                return organisation_id is not None and await available(organisation_id)

            rules.append(
                _OutsideRule(
                    _switches_to_contact_center,
                    reachable,
                    ErrorCode.CONTACT_CENTER_UNAVAILABLE,
                    "dispatch_kind",
                )
            )
        rules.append(
            _OutsideRule(
                _chooses_embedded,
                self._guest_minted,
                ErrorCode.INVALID_CONFIGURATION,
                "join_client",
            )
        )
        return rules

    async def _find_organisation(self, slug: str) -> Organisation | None:
        """Return the organisation with this slug, read in a transaction of its own."""
        async with self._uow.read() as tx:
            return await tx.get_organisation(slug)

    async def _guest_minted(self, organisation_id: int | None) -> bool:
        """Return whether the check that counts for the organisation minted a guest.

        Without a reader nothing did (``NO_GUEST_CHECK``), so no document sets ``embedded``.
        """
        check = await self._guest_check(organisation_id) if self._guest_check else NO_GUEST_CHECK
        return check.passed

    async def _refused(self, actor: Actor, document: Document, plan: Plan) -> ApplyResult:
        """Audit a refused apply and return its plan; a plan with too many changes raises.

        Raises:
            DomainError: ``configuration_too_many_changes``, which is a limit of the apply and
                not a flaw of one object.
        """
        code = plan.refusals[0].code
        await self._record_refusal(actor, document, code)
        if any(r.code is ErrorCode.CONFIGURATION_TOO_MANY_CHANGES for r in plan.refusals):
            raise DomainError(ErrorCode.CONFIGURATION_TOO_MANY_CHANGES)
        return ApplyResult(plan, None)

    async def _record_refusal(self, actor: Actor, document: Document, code: ErrorCode) -> None:
        """Audit that a document was not applied, with the reason code."""
        await self._admin.record(
            actor.subject,
            _route_permission(document.scope).value,
            Outcome.DENIED,
            code.value,
            document.scope.organisation,
            None,
            APPLY_DETAIL,
        )

    def _event(self, actor: Actor, plan: Plan, change: Change) -> AuditEvent:
        """Return the audit event of one applied change: its key and action, never a value."""
        permission = min(change.permissions, default=Permission.SETTINGS_PLATFORM_MANAGE)
        name = "/".join(change.address)
        if change.kind in PERSONAL_KINDS:
            name = sha256(name.encode()).hexdigest()[:12]
        detail = (
            f"{APPLY_DETAIL},plan:{plan.digest[:12]},action:{change.action.value},"
            f"kind:{change.kind},object:{name}"
        )
        return AuditEvent(
            self._clock.now(),
            actor.subject,
            permission.value,
            Outcome.SUCCESS,
            "",
            change.organisation,
            change.group,
            detail[:255],
        )


def _route_permission(scope: Scope) -> Permission:
    """Return the permission an export or apply of ``scope`` is audited under (point 11)."""
    return (
        Permission.SETTINGS_PLATFORM_MANAGE
        if scope.is_platform
        else Permission.SETTINGS_ORGANISATION_MANAGE
    )


def _confined(root: Entity, scope: Scope) -> Entity:
    """Return the part of the configuration a document of ``scope`` may hold."""
    if scope.is_platform:
        return root
    slug = scope.organisation
    organisations = tuple(o for o in root.children.get("organisations", ()) if o.key == (slug,))
    clients = tuple(
        c for c in root.children.get("api_clients", ()) if c.fields.get("organisation") == slug
    )
    children = {"organisations": organisations, "api_clients": clients}
    return replace(root, children={name: members for name, members in children.items() if members})


def _enriched(
    changes: tuple[Change, ...], issuers: Mapping[str, str], at: datetime
) -> tuple[Change, ...]:
    """Put the fetched issuers into the provider changes that need one, and the time into all."""
    out: list[Change] = []
    for change in changes:
        issuer = issuers.get("/".join(change.address)) if change.kind == ISSUER_KIND else None
        out.append(
            replace(change, values={**change.values, "issuer": issuer}, at=at)
            if issuer
            else replace(change, at=at)
        )
    return tuple(out)
