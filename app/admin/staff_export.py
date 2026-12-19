"""The rows of the staff export for an access review (ADR 0046 point 6, step 2d).

    people (inside the viewer's scope) ─► one row per grant ─► ``to_csv``

An access review asks "who may do what, where": so the file has one row per grant (a role on an
organisation or on a group), and one row without a place for a role that has none (the
superuser's). The columns are the list's, in text: no ids, no personal data the list does not
show to the same viewer. An erased person is written as such, without name or address. The
shared writer (``app.domain.csv_export``) does the escaping, so a name that starts with ``=``
cannot run as a formula in a spreadsheet.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from app.domain.authorization import Role
from app.domain.csv_export import Cell
from app.domain.staff import StaffMember, StaffStatus
from app.i18n import BoundGettext
from app.web.authz_labels import ROLE_LABELS

COLUMNS = (
    "admin.staff.export.column.name",
    "admin.staff.export.column.email",
    "admin.staff.export.column.status",
    "admin.staff.export.column.provider",
    "admin.staff.export.column.role",
    "admin.staff.export.column.organisation",
    "admin.staff.export.column.group",
    "admin.staff.export.column.first_login",
    "admin.staff.export.column.last_login",
    "admin.staff.export.column.last_seen",
    "admin.staff.export.column.dormant",
    "admin.staff.export.column.unrecognised",
)
"""The catalogue keys of the header cells, in file order."""

STATUS_LABELS = {
    StaffStatus.ACTIVE: "admin.staff.export.status.active",
    StaffStatus.SUSPENDED: "admin.staff.export.status.suspended",
    StaffStatus.ERASED: "admin.staff.export.status.erased",
}
"""The catalogue key of each status, written out so the key scan finds it."""


def header(_: BoundGettext) -> list[str]:
    """Return the translated header row."""
    return [_(key) for key in COLUMNS]


def rows(
    members: list[StaffMember],
    names: tuple[dict[str, str], dict[str, str]],
    dormant_before: datetime,
    zone: ZoneInfo,
    _: BoundGettext,
) -> list[list[Cell]]:
    """Return one row per grant of every person, in the list's order.

    Args:
        members: The people the viewer may see, each with only the memberships in scope.
        names: Organisation and group names by slug (unknown slugs are written as the slug).
        dormant_before: A last login before this moment counts as dormant.
        zone: The time zone the moments are written in (ISO 8601, with the offset).
        _: The translator of the viewer's locale.
    """
    organisations, groups = names
    out: list[list[Cell]] = []
    for member in members:
        erased = member.status is StaffStatus.ERASED
        common: list[Cell] = [
            _("admin.staff.erased_name") if erased else member.display_name,
            "" if erased else member.email or "",
            _(STATUS_LABELS[member.status]),
            member.provider or _("admin.staff.platform_provider"),
        ]
        times: list[Cell] = [
            _moment(member.first_seen_at, zone),
            _moment(member.last_login_at, zone),
            _moment(member.last_seen_at, zone),
            _("admin.staff.export.yes" if not erased and member.last_login_at < dormant_before
              else "admin.staff.export.no"),
            len(member.refused),
        ]  # fmt: skip
        for role, organisation, group in _grants(member):
            place: list[Cell] = [
                organisations.get(organisation, organisation) if organisation else "",
                groups.get(group, group) if group else "",
            ]
            out.append([*common[:4], _role(role, _), *place, *times])
    return out


def _grants(member: StaffMember) -> list[tuple[str, str, str]]:
    """Return ``(role, organisation, group)`` per grant; a role with no place has empty ones."""
    grants = [(m.role, m.organisation, m.group or "") for m in member.memberships]
    placed = {role for role, _, _ in grants}
    grants += [
        (role.value, "", "") for role in Role if role in member.roles and role.value not in placed
    ]
    return grants or [("", "", "")]


def _role(key: str, _: BoundGettext) -> str:
    """Return the label of a built-in role, or the key of a custom one."""
    try:
        return _(ROLE_LABELS[Role(key)]) if key else ""
    except ValueError:
        return key


def _moment(at: datetime, zone: ZoneInfo) -> str:
    """Return ``at`` as ISO 8601 in ``zone`` to the minute."""
    return at.astimezone(zone).isoformat(timespec="minutes")
