"""An admin site with the bundled proxy and its two volumes in the test's own directory.

The *Proxy* sub-tab (ADR 0070, ADR 0129 step 2a) only shows its forms when the bundled proxy
runs; the certificate source and the proxy settings tests share this one setup.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from app.adapters.db.engine import create_engine
from app.adapters.db.seed import seed_demo
from app.config import Settings
from app.domain.ports import CertificateProbe
from app.main import create_app
from tests.fakes.clock import FixedClock
from tests.fakes.identity import FakeIdentityProvider
from tests.support.admin_site import Site
from tests.support.app_client import served
from tests.support.domain import NOW

HOST = "afspraak.example.nl"
"""The public name of the small installation."""


def bundled(settings: Settings, tmp_path: Path) -> Settings:
    """Return ``settings`` with the bundled proxy on a public https address and its volumes."""
    status = tmp_path / "proxy-status"
    status.mkdir(exist_ok=True)
    return settings.model_copy(
        update={
            "public_base_url": f"https://{HOST}",
            "tls_proxy_bundled": True,
            "tls_portal_certificate_dir": tmp_path / "portal-certs",
            "proxy_status_dir": status,
        }
    )


@asynccontextmanager
async def bundled_site(
    settings: Settings, admin_db: str, probe: CertificateProbe | None = None
) -> AsyncIterator[Site]:
    """Serve the seeded demo installation with ``settings`` on the public name."""
    engine = create_engine(admin_db)
    await seed_demo(engine)
    await engine.dispose()
    idp, clock = FakeIdentityProvider(), FixedClock(NOW)
    app = create_app(
        settings.model_copy(update={"database_url": admin_db}), clock, idp, certificate_probe=probe
    )
    async with served(app, f"https://{HOST}") as client:
        yield Site(app, client, idp, clock)
