"""Read a stored check report (``integration_reports``) straight from a test database."""

from app.adapters.db.engine import create_engine
from app.adapters.db.reports import ReportStore, StoredReport


async def stored_report(database_url: str, name: str) -> StoredReport | None:
    """Return the report ``name`` stored in the database at ``database_url``, if any."""
    engine = create_engine(database_url)
    try:
        return await ReportStore(engine).get(name)
    finally:
        await engine.dispose()
