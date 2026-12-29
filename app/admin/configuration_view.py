"""The plan of a configuration document as the plan page shows it (ADR 0099 point 13).

The page lists what applying would do, object by object, with the names of the fields and
never a value, and the refusals that stop it. It adds the warnings an admin should read before
pressing apply: deletions, objects archived instead of deleted, a changed claim value (who matches
an entitlement), a replaced Webex Service App token (the first installation's copy stops
working). Texts come from the catalogue; the kinds and fields are the document's own words,
which the admin edits in their file.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field

from app.admin.approval_gate import EMPTY_MEANS
from app.admin.forms import CODE_MESSAGES
from app.config import Settings
from app.domain.configuration_changes import ChangeAction
from app.domain.configuration_document import Scope
from app.domain.configuration_document_service import MIN_PASSPHRASE_LENGTH
from app.domain.configuration_heavy import heavy
from app.domain.configuration_plan import Plan
from app.domain.configuration_v1_names import API_CLIENT_KIND, PLATFORM_SECRET_KIND
from app.domain.configuration_v1_platform import WEBEX_SERVICE_APP
from app.domain.configuration_values import Value
from app.domain.held_changes import Line
from app.i18n import BoundGettext

DOCUMENT_KEY = "document"
"""The error key of the document block (a refusal of an export, a plan or an apply)."""
PLATFORM_HOME = "/admin/settings/package"
"""The platform's page of the block: the package tab of Advanced settings."""
PLATFORM_PREFIX = "/admin/settings/configuration"
"""Where the platform's export, plan and apply are posted."""

POOLS_WITHOUT_CODE_WARNING = "admin.configuration.warning.pools_without_code"
"""The warning that capacity pools without a code are left out of the document (ADR 0121 2f)."""

CLAIM_FIELDS = frozenset({"idp_key", "claim_value"})
"""The fields that decide who matches an entitlement: a change locks people out until the
identity provider sends the new value."""

ACTION_LABELS = {
    ChangeAction.CREATE: "admin.configuration.action.create",
    ChangeAction.UPDATE: "admin.configuration.action.update",
    ChangeAction.DELETE: "admin.configuration.action.delete",
    ChangeAction.ARCHIVE: "admin.configuration.action.archive",
}


@dataclass(frozen=True)
class ChangeRow:
    """One line of the plan table."""

    action: str
    label: str
    kind: str
    path: str
    fields: str


@dataclass(frozen=True)
class RefusalRow:
    """One refusal: where it is, which field, and why in words."""

    path: str
    field: str
    message: str


@dataclass(frozen=True)
class PlanView:
    """What the plan page shows.

    Attributes:
        changes: The table.
        refusals: What stops the plan.
        warnings: Catalogue keys of the warnings that apply, in order.
        deletes: How many objects are deleted.
        plan_hash: The hash the apply must carry.
        can_apply: Whether there is something to apply and nothing refuses it.
        counts: The number each warning names, by its key (the deletes unless it says otherwise).
    """

    changes: tuple[ChangeRow, ...]
    refusals: tuple[RefusalRow, ...]
    warnings: tuple[str, ...]
    deletes: int
    plan_hash: str
    can_apply: bool
    counts: Mapping[str, int] = field(default_factory=dict)


def plan_view(plan: Plan, _: BoundGettext) -> PlanView:
    """Describe ``plan`` for the page."""
    changes = tuple(
        ChangeRow(
            change.action.value,
            _(ACTION_LABELS[change.action]),
            change.kind,
            change.path,
            ", ".join(change.fields) if change.action is not ChangeAction.DELETE else "",
        )
        for change in plan.changes
    )
    refusals = tuple(
        RefusalRow(r.path, r.field or "", _(CODE_MESSAGES.get(r.code, "error.invalid_request")))
        for r in plan.refusals
    )
    deletes = sum(1 for c in plan.changes if c.action is ChangeAction.DELETE)
    warnings: list[str] = []
    if deletes:
        warnings.append("admin.configuration.warning.deletes")
    if any(c.action is ChangeAction.ARCHIVE for c in plan.changes):
        warnings.append("admin.configuration.warning.archives")
    if any(
        CLAIM_FIELDS & set(c.fields) for c in plan.changes if c.action is not ChangeAction.DELETE
    ):
        warnings.append("admin.configuration.warning.claims")
    if any(c.kind == PLATFORM_SECRET_KIND and c.key == (WEBEX_SERVICE_APP,) for c in plan.changes):
        warnings.append("admin.configuration.warning.webex")
    counts: dict[str, int] = {}
    if plan.left_out:
        warnings.append(POOLS_WITHOUT_CODE_WARNING)
        counts[POOLS_WITHOUT_CODE_WARNING] = plan.left_out
    return PlanView(
        changes, refusals, tuple(warnings), deletes, plan.digest, bool(changes) and plan.ok, counts
    )


def document_lines(plan: Plan) -> list[Line]:
    """Return what a document does, for who approves it (ADR 0162).

    A heavy change is shown field by field with its values, a secret only by its name. The rest
    of the document, which would not wait by itself, is shown as the plan page shows it. At the end
    the lines are made again and compared, so nothing the document does is left out.
    """
    lines: list[Line] = []
    watched = {id(change) for change in heavy(plan.changes)}
    for change in plan.changes:
        label = ACTION_LABELS[change.action]
        what = f"{change.kind} {'/'.join(change.address)}".strip()
        names = "" if change.action is ChangeAction.DELETE else ", ".join(change.fields)
        if not names or id(change) not in watched:
            lines.append(Line(label, f"{what}: {names}" if names else what, about=True))
            continue
        filled_in = sorted(change.values) if change.action is ChangeAction.CREATE else []
        for name in dict.fromkeys((*change.fields, *filled_in)):  # what it leaves out counts too
            if name not in change.secrets:
                after, before = _shown(change.values.get(name)), _shown(change.was.get(name))
                empty = EMPTY_MEANS.get(name, "") if change.kind == API_CLIENT_KIND else ""
                lines.append(Line(label, after, before, detail=f"{what}: {name}", empty=empty))
            elif name in change.fields:
                lines.append(Line(label, secret=True, detail=f"{what}: {name}"))
    return lines


def _shown(value: Value) -> str | bool:
    """Return a field's value as a line shows it."""
    if isinstance(value, bool | str):
        return value
    if value is None or value == []:
        return ""
    return str(json.dumps(value, ensure_ascii=False, default=str))


def organisation_home(org: str) -> str:
    """Return the page of organisation ``org``'s configuration block."""
    return f"/admin/organisations/{org}/configuration"


@dataclass(frozen=True)
class DocumentBlock:
    """What the export and upload forms of the block need.

    Attributes:
        prefix: Where the forms post (``/export``, ``/plan`` and ``/apply`` follow).
        home: The page the block sits on, where an apply returns to.
        error: The refusal in words, if the last action was refused.
        min_length: The shortest passphrase a sealed export takes.
        max_mb: The largest document accepted.
        platform: Whether this is the platform's block (else an organisation's).
        can_seal: Whether the admin may export with secrets (platform rights only).
        can_plain: Whether the admin may also export them in clear text: ``can_seal`` and the
            host allows it (ADR 0099 point 8a).
    """

    prefix: str
    home: str
    error: str | None
    min_length: int
    max_mb: int
    platform: bool
    can_seal: bool
    can_plain: bool


def block_home(scope: Scope) -> str:
    """Return the page the block of ``scope`` sits on."""
    return PLATFORM_HOME if scope.is_platform else organisation_home(str(scope.organisation))


def document_block(
    settings: Settings, scope: Scope, *, can_seal: bool, error: str | None = None
) -> DocumentBlock:
    """Return the block for ``scope``; the one place that tells the two scopes apart."""
    home = block_home(scope)
    return DocumentBlock(
        PLATFORM_PREFIX if scope.is_platform else home,
        home,
        error,
        MIN_PASSPHRASE_LENGTH,
        settings.configuration_package_max_mb,
        scope.is_platform,
        can_seal,
        can_seal and settings.configuration_plaintext_export_allowed,
    )
