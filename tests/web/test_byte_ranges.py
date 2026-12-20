"""Range requests for a file held in memory: what is answered with 206, 416 or the whole file."""

import pytest
from starlette.requests import Request

from app.web.byte_ranges import CHUNK, byte_range, ranged_response

DATA = bytes(range(100))


def _request(range_header: str | None, method: str = "GET") -> Request:
    headers = [(b"range", range_header.encode())] if range_header else []
    return Request({"type": "http", "method": method, "headers": headers})


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("bytes=0-9", (0, 9)),
        ("bytes=90-", (90, 99)),
        ("bytes=-10", (90, 99)),
        ("bytes=-500", (0, 99)),
        ("bytes=95-500", (95, 99)),
        ("bytes=100-", False),
        ("bytes=-0", False),
        ("bytes=9-3", None),
        ("bytes=0-1,5-6", None),
        ("bytes=abc", None),
        ("items=0-1", None),
        ("bytes=-", None),
        (None, None),
    ],
)
def test_the_header_is_read_as_one_range_or_not_at_all(
    header: str | None, expected: tuple[int, int] | bool | None
) -> None:
    assert byte_range(header, len(DATA)) == expected


async def _read(first: int, last: int) -> bytes:
    return DATA[first : last + 1]


async def test_a_range_is_answered_with_206_and_its_bytes() -> None:
    response = await ranged_response(
        _request("bytes=10-19"), len(DATA), "video/mp4", {"cache-control": "x"}, _read
    )
    assert response.status_code == 206
    assert response.body == DATA[10:20]
    assert response.headers["content-range"] == "bytes 10-19/100"
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["cache-control"] == "x"


async def test_without_a_range_the_whole_file_comes_and_ranges_are_offered() -> None:
    response = await ranged_response(_request(None), len(DATA), "video/mp4", {}, _read)
    assert response.status_code == 200
    assert response.body == DATA
    assert response.headers["accept-ranges"] == "bytes"


async def test_a_range_outside_the_file_is_416_with_the_size() -> None:
    response = await ranged_response(_request("bytes=200-"), len(DATA), "video/mp4", {}, _read)
    assert response.status_code == 416
    assert response.headers["content-range"] == "bytes */100"


def test_a_header_with_absurdly_many_digits_is_ignored_not_an_error() -> None:
    assert byte_range("bytes=" + "9" * 5000 + "-", len(DATA)) is None


async def test_a_head_request_reads_nothing_and_reports_the_length() -> None:
    async def never(first: int, last: int) -> bytes:
        raise AssertionError("a HEAD request must not read the file")

    response = await ranged_response(
        _request("bytes=10-19", "HEAD"), len(DATA), "video/mp4", {}, never
    )
    assert response.status_code == 206
    assert response.headers["content-length"] == "10"
    assert response.headers["content-range"] == "bytes 10-19/100"
    whole = await ranged_response(_request(None, "HEAD"), len(DATA), "video/mp4", {}, never)
    assert whole.status_code == 200
    assert whole.headers["content-length"] == "100"


async def test_an_open_ended_range_is_cut_to_a_chunk() -> None:
    big = CHUNK * 3
    asked: list[tuple[int, int]] = []

    async def read(first: int, last: int) -> bytes:
        asked.append((first, last))
        return bytes(last - first + 1)

    response = await ranged_response(_request("bytes=0-"), big, "video/mp4", {}, read)
    assert response.status_code == 206
    assert asked == [(0, CHUNK - 1)]
    assert response.headers["content-range"] == f"bytes 0-{CHUNK - 1}/{big}"


async def test_bytes_that_do_not_match_the_asked_range_are_a_503() -> None:
    async def short(first: int, last: int) -> bytes:
        return b"x"

    response = await ranged_response(_request("bytes=0-9"), len(DATA), "video/mp4", {}, short)
    assert response.status_code == 503
