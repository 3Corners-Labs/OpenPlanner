"""The settings document on the shared volume and the proxy's report (ADR 0129 step 2)."""

from pathlib import Path

import pytest

from app.adapters.proxy_volume import MAX_REPORT_BYTES, FileProxyVolume


@pytest.fixture
def volume(tmp_path: Path) -> FileProxyVolume:
    return FileProxyVolume(tmp_path / "portal-certs", tmp_path / "proxy-status")


def test_the_document_is_written_whole_and_readable_by_the_proxy(
    volume: FileProxyVolume, tmp_path: Path
) -> None:
    volume.write_document("version=1\nserial=ab\n")

    written = tmp_path / "portal-certs" / "proxy-settings"
    assert written.read_text() == "version=1\nserial=ab\n"
    assert written.stat().st_mode & 0o777 == 0o644
    assert not (tmp_path / "portal-certs" / "proxy-settings.tmp").exists()


def test_an_unchanged_document_is_not_written_again(
    volume: FileProxyVolume, tmp_path: Path
) -> None:
    volume.write_document("version=1\n")
    written = tmp_path / "portal-certs" / "proxy-settings"
    before = written.stat().st_mtime_ns
    written.chmod(0o444)  # a second write would fail; an unchanged one does not try

    volume.write_document("version=1\n")

    assert written.stat().st_mtime_ns == before


def test_a_volume_that_cannot_be_written_is_logged_not_raised(tmp_path: Path) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("not a directory")

    FileProxyVolume(blocked, tmp_path).write_document("version=1\n")  # no exception


def test_the_report_is_read_as_the_proxy_wrote_it(volume: FileProxyVolume, tmp_path: Path) -> None:
    status = tmp_path / "proxy-status"
    status.mkdir()
    (status / "state").write_text("version=1\nresult=applied\n")

    assert volume.read_report() == "version=1\nresult=applied\n"


def test_no_report_and_a_report_far_too_large_are_none(
    volume: FileProxyVolume, tmp_path: Path
) -> None:
    assert volume.read_report() is None
    status = tmp_path / "proxy-status"
    status.mkdir()
    (status / "state").write_text("x" * (MAX_REPORT_BYTES + 1))

    assert volume.read_report() is None
