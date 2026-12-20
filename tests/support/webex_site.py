"""Helpers the tests of an organisation's own Webex connection share (ADR 0131).

A connected organisation and the card's buttons, for the tests of its webhook address, its
rotation and its checks; they live here because no test imports a test module.
"""

from tests.support.admin_site import SAME_ORIGIN, SUPER, Site
from tests.support.contact_center_site import PAGE

WEBEX_FORM = {
    "wx_client_id": "Webex-client",
    "wx_client_secret": "webex-secret-value",
    "wx_refresh_token": "webex-refresh-value",
    "wx_api_base_url": "",
}
"""The card's form with a complete connection."""


async def connect_webex(site: Site) -> None:
    """Log in as the superuser and save a complete Webex connection for ``demo``."""
    await site.login_as(SUPER)
    saved = await site.client.post(f"{PAGE}/webex", data=WEBEX_FORM, headers=SAME_ORIGIN)
    assert saved.status_code == 303
