"""``FileProxyLog``: the proxy's log file on its volume, read where the last read stopped."""

import os
from pathlib import Path

from app.adapters.proxy_log import READ_MAX, FileProxyLog
from app.domain.proxy_log import LOG_NAME


def append(directory: Path, text: str) -> None:
    with (directory / LOG_NAME).open("a") as file:
        file.write(text)


def test_the_first_read_starts_at_the_end_so_a_restart_passes_no_history_on(
    tmp_path: Path,
) -> None:
    append(tmp_path, "old one\nold two\n")
    source = FileProxyLog(tmp_path)

    assert source.read_new() == []
    append(tmp_path, "new\n")
    assert source.read_new() == ["new"]
    assert source.read_new() == []


def test_a_part_line_waits_for_its_newline(tmp_path: Path) -> None:
    source = FileProxyLog(tmp_path)
    source.read_new()

    append(tmp_path, "whole\nhal")
    first = source.read_new()
    append(tmp_path, "f\n")

    assert first == ["whole"]
    assert source.read_new() == ["half"]


def test_a_file_that_appears_later_is_read_from_its_start(tmp_path: Path) -> None:
    source = FileProxyLog(tmp_path)

    assert source.read_new() == []
    append(tmp_path, "first\n")
    assert source.read_new() == ["first"]


def test_a_rolled_file_is_read_from_its_start(tmp_path: Path) -> None:
    append(tmp_path, "before\n")
    source = FileProxyLog(tmp_path)
    source.read_new()

    os.rename(tmp_path / LOG_NAME, tmp_path / "proxy-1.log")  # Caddy rolls by renaming
    append(tmp_path, "after the roll, a longer line than before\n")

    assert source.read_new() == ["after the roll, a longer line than before"]


def test_lines_still_unread_in_a_rolled_file_come_first(tmp_path: Path) -> None:
    append(tmp_path, "before\n")
    source = FileProxyLog(tmp_path)
    source.read_new()
    append(tmp_path, "unread when the file rolled\n")

    os.rename(tmp_path / LOG_NAME, tmp_path / "proxy-1.log")
    append(tmp_path, "after the roll\n")

    assert source.read_new() == ["unread when the file rolled", "after the roll"]
    append(tmp_path, "next\n")
    assert source.read_new() == ["next"]


def test_a_rolled_file_is_finished_also_past_one_read(tmp_path: Path) -> None:
    append(tmp_path, "before\n")
    source = FileProxyLog(tmp_path)
    source.read_new()
    backlog = [f"line {n:06d} " + "x" * 90 for n in range(READ_MAX // 50)]  # about 2 x READ_MAX
    append(tmp_path, "".join(line + "\n" for line in backlog))

    os.rename(tmp_path / LOG_NAME, tmp_path / "proxy-1.log")
    append(tmp_path, "after the roll\n")

    assert source.read_new() == [*backlog, "after the roll"]


def test_a_line_longer_than_a_read_is_skipped_not_waited_for(tmp_path: Path) -> None:
    source = FileProxyLog(tmp_path)
    source.read_new()
    append(tmp_path, "x" * READ_MAX)

    assert source.read_new() == []
    append(tmp_path, "x" * READ_MAX)  # still the same line, a read later
    assert source.read_new() == []
    append(tmp_path, "y\nnext\n")
    assert source.read_new() == ["next"]  # no part of the long line comes out as a line


def test_the_tail_is_the_last_whole_lines_oldest_first(tmp_path: Path) -> None:
    append(tmp_path, "".join(f"line {n}\n" for n in range(10)) + "part")

    assert FileProxyLog(tmp_path).tail(3) == ["line 7", "line 8", "line 9"]
    assert FileProxyLog(tmp_path).tail(0) == []


def test_without_a_file_there_are_no_lines(tmp_path: Path) -> None:
    source = FileProxyLog(tmp_path / "missing")

    assert source.read_new() == []
    assert source.tail(5) == []
