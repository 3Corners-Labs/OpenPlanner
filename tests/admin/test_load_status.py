"""The *Database load* part of System status (ADR 0036 point 4)."""

from app.domain.db_load import BUCKETS, LoadCell, hour_of
from tests.support.admin_site import AUDITOR, SUPER, Site, site_uow


async def _cell(site: Site, *, writes: int = 100, busy: int = 0, bucket: int = 2) -> None:
    buckets = [0] * BUCKETS
    buckets[bucket] = writes - busy
    cell = LoadCell(hour_of(site.clock.now()), "web", writes, busy, 20 * writes, 80, tuple(buckets))
    async with site_uow(site).locked() as tx:
        await tx.add_load_cells([cell])


async def _part(site: Site, lang: str = "nl") -> str:
    text = (await site.client.get(f"/admin/settings?lang={lang}")).text
    return text.split('id="load-heading"')[1].split('id="address-heading"')[0]


async def test_without_writes_the_part_says_so_and_does_not_warn(site: Site) -> None:
    await site.login_as(AUDITOR)

    part = await _part(site)

    assert "Nog geen schrijfacties gemeten" in part
    assert "chip--warning" not in part


async def test_fast_writes_show_their_numbers_without_a_warning(site: Site) -> None:
    await _cell(site)
    await site.login_as(AUDITOR)

    part = await _part(site, "en")

    assert "<dd>100</dd>" in part
    assert "up to 50 ms" in part
    assert "80 ms" in part
    assert "chip--warning" not in part


async def test_a_busy_timeout_warns_with_its_count(site: Site) -> None:
    await _cell(site, busy=3)
    await site.login_as(SUPER)

    part = await _part(site, "en")

    assert 'role="alert"' in part
    assert "3 writes gave up waiting" in part


async def test_a_slow_95th_percentile_warns_with_the_limit(site: Site) -> None:
    await _cell(site, bucket=8)  # 2.5 to 5 s
    await site.login_as(SUPER)

    part = await _part(site, "en")

    assert 'role="alert"' in part
    assert "longer than 1000 ms" in part
