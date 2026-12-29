"""What a configuration document takes away from those who watch (ADR 0162).

A document changes log destinations, alert targets and mail servers in bulk, past the services
of their screens. This module reads the planned changes and answers which of them weaken a
protection, by the rules of ``app.domain.protection_watch``, so the portal and a document cannot
drift.
"""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field

from app.domain.alert_model import AlertChannelKind
from app.domain.configuration_changes import Change, ChangeAction
from app.domain.configuration_tree import Address, Entity, walk
from app.domain.configuration_v1_names import (
    EMAIL_CHANNEL_KIND,
    LOG_DESTINATION_KIND,
    ORGANISATION_ALERT_TARGET_KIND,
    ORGANISATION_KIND,
    PLATFORM_ALERT_TARGET_KIND,
    PLATFORM_SECRET_KIND,
    PLATFORM_SETTING_KIND,
)
from app.domain.configuration_values import Value
from app.domain.log_destinations import parse_categories
from app.domain.protection_watch import (
    ALERT_MAIL,
    ALERT_TARGET,
    BY_DOCUMENT,
    LOG_DESTINATION,
    ORGANISATION_DELETED,
    Reach,
    gets_less,
)
from app.domain.settings_registry import is_mail_route

_TARGET_KINDS = (PLATFORM_ALERT_TARGET_KIND, ORGANISATION_ALERT_TARGET_KIND)
_WATCHED = (LOG_DESTINATION_KIND, ORGANISATION_KIND, EMAIL_CHANNEL_KIND, *_TARGET_KINDS)
_SETTING_KINDS = (PLATFORM_SETTING_KIND, PLATFORM_SECRET_KIND)

type Place = tuple[str | None, tuple[str, ...]]
"""An alert target: its organisation's slug (``None``: the platform), its kind and address."""


@dataclass(frozen=True)
class Loss:
    """One protection a document weakens.

    Attributes:
        reason: The reason of the signal, from ``protection_watch``.
        what: Which protection; the audit events of the same apply name the object.
        organisation: Whose it is; ``None`` for the platform's.
        told: The alert targets that may stop getting the alerts because of it. They hold an
            address, for the last message only: never logged.
    """

    reason: str
    what: str
    organisation: str | None
    told: tuple[Place, ...] = field(default=(), repr=False)


def losses(current: Entity, changes: Iterable[Change]) -> list[Loss]:
    """Return what ``changes`` take away from the installation as it is now."""
    changes = tuple(changes)
    gone = {c.address for c in changes if _deletes(c) and c.kind == ORGANISATION_KIND}
    before = _Before({(e.kind, a): e for a, e in walk(current) if e.kind in _WATCHED}, gone)
    found = (_loss(change, before) for change in changes)
    return [loss for loss in found if loss is not None]


@dataclass(frozen=True)
class _Before:
    """The watched objects as they are now, and the organisations the document deletes."""

    objects: Mapping[tuple[str, Address], Entity]
    gone: Collection[Address]

    def of(self, change: Change) -> Entity | None:
        """Return the object a change is about, if it exists."""
        return self.objects.get((change.kind, change.address))

    def mail_targets(self, organisation: str | None) -> tuple[Place, ...]:
        """Return who gets alerts through this mail server (``Farewell.hold_mail``)."""
        own = {address[0] for kind, address in self.objects if kind == EMAIL_CHANNEL_KIND}
        places: list[Place] = [
            (None if kind == PLATFORM_ALERT_TARGET_KIND else address[0], entity.key)
            for (kind, address), entity in self.objects.items()
            if kind in _TARGET_KINDS and entity.key[0] == AlertChannelKind.EMAIL
        ]
        return tuple(
            (slug, key)
            for slug, key in places
            if slug == organisation or (organisation is None and slug not in own)
        )


def _deletes(change: Change) -> bool:
    """Whether the change removes its object."""
    return change.action is ChangeAction.DELETE


def _loss(change: Change, before: _Before) -> Loss | None:
    """Return what one change takes away, or ``None``."""
    entity = before.of(change)
    if change.kind in _SETTING_KINDS and is_mail_route(change.key[0]):
        return _mail_server(None, before)
    if change.kind == EMAIL_CHANNEL_KIND and change.address[:1] not in before.gone:
        return _mail_server(change.organisation, before)
    if entity is None:
        return None
    if change.kind == LOG_DESTINATION_KIND:
        return _destination(change, entity)
    if change.kind in _TARGET_KINDS and change.address[:1] not in before.gone:
        return _alert_target(change)
    if change.kind == ORGANISATION_KIND and _deletes(change) and entity.children.get(_TARGETS):
        return Loss(ALERT_TARGET, ORGANISATION_DELETED, None)
    return None


_TARGETS = "alert_targets"
"""The collection of an organisation's alert targets in the document."""


def _mail_server(organisation: str | None, before: _Before) -> Loss | None:
    """Return the loss of a mail server that alerts travel by."""
    told = before.mail_targets(organisation)
    return Loss(ALERT_MAIL, f"mail_server.{BY_DOCUMENT}", organisation, told) if told else None


def _destination(change: Change, before: Entity) -> Loss | None:
    """Return the loss of a running log destination that is stopped or gets less."""
    stops = _deletes(change) or change.values.get("enabled") is False
    if not before.fields.get("enabled") or not (
        stops or gets_less(change.fields, _reach(before.fields), _reach(change.values))
    ):
        return None
    return Loss(LOG_DESTINATION, f"log_destination.{BY_DOCUMENT}", None)


def _alert_target(change: Change) -> Loss | None:
    """Return the loss of a target that is deleted, or gets only outages from now on."""
    what = f"alert_target.{BY_DOCUMENT}"
    if _deletes(change):
        told = ((change.organisation, change.key),)
        return Loss(ALERT_TARGET, what, change.organisation, told)
    if "min_level" in change.fields and change.values["min_level"] == "outage":
        return Loss(ALERT_TARGET, what, change.organisation)
    return None


def _reach(fields: Mapping[str, Value]) -> Reach:
    """Return which lines a destination with these document fields gets."""
    return Reach(
        str(fields.get("min_level", "info")),
        frozenset(map(str, parse_categories(str(fields.get("categories", ""))))),
        bool(fields.get("include_diagnostic")),
        bool(fields.get("include_trace")),
    )
