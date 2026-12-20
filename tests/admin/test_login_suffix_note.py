"""The platform suffix's row says what a change does and who still carries the old one.

ADR 0106 point 10: a changed suffix affects new accounts only; the old one keeps routing to the
platform provider until no account carries it.
"""

from collections.abc import AsyncIterator

import pytest

from app.config import Settings
from app.domain.staff_directory import DirectoryUser
from tests.fakes.staff_directory import FakeStaffDirectory
from tests.support.admin_site import SAME_ORIGIN, SUPER, Site, running_site

NOTE = "alleen voor nieuwe accounts"


def _named(user_id: str, username: str) -> DirectoryUser:
    return DirectoryUser(user_id, username, f"{user_id}@x.test", "A", "B")


@pytest.fixture
async def with_directory(settings: Settings, admin_db: str) -> AsyncIterator[Site]:
    directory = FakeStaffDirectory(
        [
            _named("kc-1", "jan@demo.openplanner.internal"),
            _named("kc-2", "els@openplanner.internal"),
            _named("kc-3", "kim@demo.medewerkers.internal"),
        ]
    )
    async with running_site(settings, admin_db, directory=directory) as site:
        yield site


async def _change(site: Site, suffix: str) -> None:
    changed = await site.client.post(
        "/admin/settings/bundled_idp_login_suffix", data={"value": suffix}, headers=SAME_ORIGIN
    )
    assert changed.status_code == 303


async def _row(site: Site) -> str:
    text = (await site.client.get("/admin/settings/values")).text
    return text.split('id="setting-bundled_idp_login_suffix"')[1].split('id="setting-', 1)[0]


async def test_the_row_says_a_change_applies_to_new_accounts_only(with_directory: Site) -> None:
    await with_directory.login_as(SUPER)

    row = await _row(with_directory)

    assert NOTE in row
    assert "Accounts met" not in row


async def test_after_a_change_the_old_suffix_is_listed_with_its_accounts(
    with_directory: Site,
) -> None:
    await with_directory.login_as(SUPER)
    await _change(with_directory, "medewerkers.internal")

    row = await _row(with_directory)

    assert NOTE in row
    assert "Accounts met openplanner.internal: 2" in row


async def test_without_a_directory_the_count_is_unknown(settings: Settings, admin_db: str) -> None:
    async with running_site(settings, admin_db) as site:
        await site.login_as(SUPER)
        await _change(site, "medewerkers.internal")

        row = await _row(site)

    assert "Accounts met openplanner.internal: onbekend" in row
