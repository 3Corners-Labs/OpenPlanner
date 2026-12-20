"""Which Service App check counts for an organisation's guests, and what it found (ADR 0123 17).

An organisation whose meetings go through its own Webex connection (ADR 0131 point 4) has the
guests of its call page minted with that connection's tokens, so its own Service App check is
the one that proves the guest scopes; any other organisation's guests are minted by the
installation's Service App, whose check is on the platform's *Koppelingen*. ``GuestChecks.of`` is
the one reader of that fact: the group settings form and the configuration package both ask it
before a service may choose ``embedded``. The choice of report is
``counted_service_app_report``, on the same rule (``meets_through_own``) the meetings follow.
"""

from app.adapters.db.reports import ReportStore
from app.adapters.webex_connections import SealedWebexConnections
from app.domain.guest_access import GuestCheck, guest_check_passed
from app.domain.integration_check import counted_service_app_report
from app.domain.webex_connection import meets_through_own


class GuestChecks:
    """Reads the Service App check that counts for an organisation.

    Args:
        connections: The organisations' own Webex connections; ``None`` without a settings key,
            when no organisation can meet through its own and the installation's check counts.
        reports: Where the checks are kept.
    """

    def __init__(self, connections: SealedWebexConnections | None, reports: ReportStore) -> None:
        """Store the connections and the report store."""
        self._connections = connections
        self._reports = reports

    async def of(self, organisation_id: int | None) -> GuestCheck:
        """Return the check that counts for ``organisation_id`` and whether it minted a guest.

        ``None`` is an organisation not stored yet (one a configuration document creates): it has
        no connection of its own, so the installation's check counts.
        """
        connection = (
            await self._connections.get(organisation_id)
            if self._connections is not None and organisation_id is not None
            else None
        )
        stored = await self._reports.get(counted_service_app_report(organisation_id, connection))
        return GuestCheck(
            own=meets_through_own(connection),
            passed=guest_check_passed(stored.body if stored is not None else None),
        )
