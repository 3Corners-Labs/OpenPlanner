"""System status shows the bundled proxy's latest lines, masked (ADR 0129 step 3)."""

import json
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from app.config import Settings
from app.domain.proxy_log import LOG_NAME
from tests.support.admin_site import SUPER, Site
from tests.support.bundled_proxy import bundled, bundled_site

PAGE = "/admin/settings"


@pytest.fixture
def settings(settings: Settings, tmp_path: Path) -> Settings:
    return bundled(settings, tmp_path).model_copy(update={"proxy_log_lines_shown": 5})


@pytest.fixture
async def site(settings: Settings, admin_db: str) -> AsyncIterator[Site]:
    async with bundled_site(settings, admin_db) as site:
        yield site


def proxy_writes(tmp_path: Path, *lines: dict[str, object]) -> None:
    with (tmp_path / "proxy-status" / LOG_NAME).open("a") as file:
        file.writelines(json.dumps(line) + "\n" for line in lines)


async def test_the_latest_lines_are_shown_newest_first_and_masked(
    site: Site, tmp_path: Path
) -> None:
    proxy_writes(
        tmp_path,
        *({"level": "info", "logger": "tls.obtain", "msg": f"line {n}"} for n in range(8)),
        {
            "level": "error",
            "logger": "tls.handshake",
            "msg": "handshake from 203.0.113.9:51234 for /m/0123456789abcdef",
        },
    )
    await site.login_as(SUPER)

    text = (await site.client.get(PAGE)).text

    assert 'id="proxy-lines-heading"' in text
    assert "203.0.113.9" not in text
    assert "0123456789abcdef" not in text
    assert "handshake from caller:" in text
    assert text.index("handshake from") < text.index("line 7") < text.index("line 4")
    assert "line 3" not in text  # five lines, as the setting says
    assert 'chip--danger">Fout</span>' in text or 'chip--danger">Error</span>' in text


async def test_without_lines_the_page_says_so(site: Site) -> None:
    await site.login_as(SUPER)

    text = (await site.client.get(PAGE)).text

    assert "No lines from the proxy yet" in text or "Nog geen regels van de proxy" in text


async def test_without_the_bundled_proxy_there_is_no_block(
    settings: Settings, admin_db: str
) -> None:
    async with bundled_site(
        settings.model_copy(update={"tls_proxy_bundled": False}), admin_db
    ) as site:
        await site.login_as(SUPER)
        text = (await site.client.get(PAGE)).text

    assert 'id="proxy-lines-heading"' not in text
