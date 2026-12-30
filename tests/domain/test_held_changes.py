"""The rules of a heavy change that waits (ADR 0162 step 4)."""

from dataclasses import replace
from datetime import timedelta

import pytest

from app.domain.authorization import Role
from app.domain.held_changes import (
    MODE_KEY,
    WAIT_KEY,
    ApprovalMode,
    HeldChange,
    HeldKind,
    HeldRequest,
    HeldState,
    Line,
    has_second,
    loosens,
    new_stop_link,
    next_try,
    stop_token,
    told_platform,
    two_people,
)
from app.domain.staff import StaffMember, StaffStatus
from app.domain.tokens import token_matches
from tests.support.domain import NOW
from tests.support.heavy_changes import person

KEY, OLD_KEY = b"k" * 32, b"o" * 32
DAY = timedelta(days=1)


def change(mode: ApprovalMode = ApprovalMode.ONE_ADMINISTRATOR, **update: object) -> HeldChange:
    made = HeldChange(1, HeldKind.API_ENABLE, None, mode, DAY, "a", NOW, "salt", "hash")
    return replace(made, **update)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("one", "other", "expected"),
    [
        (person("a", "a@voorbeeld.nl"), person("b", "b@voorbeeld.nl"), True),
        (person("a", "a@voorbeeld.nl"), person("a", "b@voorbeeld.nl"), False),
        (person("a", "a@voorbeeld.nl"), person("b", " A@Voorbeeld.NL"), False),
        (person("a", None), person("b", "b@voorbeeld.nl"), False),
        (person("a", "a@voorbeeld.nl"), person("b", None), False),
        (None, person("b", "b@voorbeeld.nl"), False),
    ],
)
def test_two_accounts_are_two_people_only_with_two_known_addresses(
    one: StaffMember | None, other: StaffMember | None, expected: bool
) -> None:
    assert two_people(one, other) is expected


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        (person("b", "b@voorbeeld.nl"), True),
        (person("b", "b@voorbeeld.nl", status=StaffStatus.SUSPENDED), False),
        (person("b", "b@voorbeeld.nl", Role.ORG_ADMIN), False),
        (person("b", "a@voorbeeld.nl"), False),
    ],
)
def test_a_second_person_is_an_active_superuser_with_another_address(
    other: StaffMember, expected: bool
) -> None:
    me = person("a", "a@voorbeeld.nl")

    assert has_second([me, other], "a") is expected
    assert has_second([other], "a") is False


def test_the_wait_runs_from_the_first_message_that_arrived() -> None:
    assert change().ripe_at is None
    assert change(told_at=NOW + DAY).ripe_at == NOW + 2 * DAY
    assert change(ApprovalMode.TWO_PEOPLE, told_at=NOW).ripe_at is None


def test_it_lapses_after_the_open_period_from_when_it_could_last_move() -> None:
    assert change().lapses_at(DAY) == NOW + DAY
    assert change(told_at=NOW).lapses_at(DAY) == NOW + 2 * DAY
    assert change(told_at=NOW, approved_at=NOW + 3 * DAY).lapses_at(DAY) == NOW + 4 * DAY


def test_a_closed_change_holds_nothing_any_more() -> None:
    over = change(request=HeldRequest("/admin/x", "a=b")).closed(HeldState.STOPPED, NOW)

    assert (over.request, over.state, over.closed_at) == (None, HeldState.STOPPED, NOW)


def test_what_a_change_holds_never_shows_in_its_representation() -> None:
    held = HeldRequest("/admin/x", "token=geheim", (Line("l", "geheim", "geheim"),), b"geheim")

    assert "geheim" not in repr(held)
    assert "salt" not in repr(change(salt="saltvalue")).replace("salt=", "")


def test_a_stop_link_is_hexadecimal_and_survives_a_key_rotation() -> None:
    salt, stored = new_stop_link((OLD_KEY,))

    token = stop_token((KEY, OLD_KEY), salt, stored)

    assert token_matches(token, stored)
    assert set(token) <= set("0123456789abcdef")
    assert not token_matches(stop_token((KEY,), salt, stored), stored)


@pytest.mark.parametrize(
    ("key", "old", "new", "expected"),
    [
        (MODE_KEY, "two_people", "one_administrator", True),
        (MODE_KEY, "one_administrator", "two_people", False),
        (MODE_KEY, "none", "one_administrator", False),
        (WAIT_KEY, 24, 23, True),
        (WAIT_KEY, 24, "24", False),
        (WAIT_KEY, 24, "48", False),
        ("another", 2, 1, False),
    ],
)
def test_fewer_people_or_a_shorter_wait_is_looser(
    key: str, old: object, new: object, expected: bool
) -> None:
    assert loosens(key, old, new) is expected


def test_a_failed_message_is_tried_again_with_a_last_wait_that_repeats() -> None:
    waits = [next_try(tries, NOW) - NOW for tries in (1, 2, 3, 9)]

    assert waits == [timedelta(minutes=m) for m in (1, 5, 15, 15)]


def test_only_a_recipient_of_the_platform_starts_the_wait() -> None:
    assert told_platform((1, 2), [2])
    assert not told_platform((1,), [2])
