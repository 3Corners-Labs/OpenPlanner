"""Range requests for a file held in memory: what is answered with 206, 416 or the whole file."""

import pytest
from starlette.requests import Request

from app.web.byte_ranges import byte_range, ranged_response

DATA = bytes(range(100))


def _request(range_header: str | None) -> Request:
    headers = [(b"range", range_header.encode())] if range_header else []
    return Request({"type": "http", "method": "GET", "headers": headers})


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
        ("bytes=9-3", False),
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
