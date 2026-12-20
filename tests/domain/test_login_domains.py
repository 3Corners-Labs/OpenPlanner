"""Domains that route a login, and the reserved platform suffix (ADR 0083, ADR 0106 point 9)."""

from datetime import timedelta

import pytest

from app.domain.errors import DomainError, ErrorCode
from app.domain.identity import PLATFORM
from app.domain.login_domains import (
    MAX_DOMAINS_PER_PROVIDER,
    DomainClaim,
    DomainState,
    RetiredSuffix,
    accounts_carrying,
    checked,
    covers,
    domain_of,
    lookup_record,
    normalise_domain,
    proven_without_dns,
    refusal_of_claim,
    refusal_of_identity,
    reserved,
    retiring,
    route,
    suffix_conflicts,
    unused_suffixes,
)
from tests.fakes.dns import FakeTxtResolver
from tests.support.domain import NOW

SUFFIX = "openplanner.internal"
GRACE = timedelta(days=7)


def claim(
    domain: str, provider: str = "org-a", state: DomainState = DomainState.VERIFIED
) -> DomainClaim:
    return DomainClaim(None, provider, domain, "tok", state, NOW)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Acme.NL", "acme.nl"),
        (" mail.acme.nl. ", "mail.acme.nl"),
        ("bücher.de", "xn--bcher-kva.de"),
    ],
)
def test_domains_are_normalised(text: str, expected: str) -> None:
    assert normalise_domain(text) == expected


@pytest.mark.parametrize("text", ["", "nl", "-a.nl", "a..nl", "a b.nl", "x" * 64 + ".nl", "@a.nl"])
def test_what_is_not_a_domain_is_refused(text: str) -> None:
    with pytest.raises(DomainError) as refused:
        normalise_domain(text)
    assert refused.value.code is ErrorCode.IDP_DOMAIN_INVALID


def test_a_domain_covers_itself_and_its_subdomains_only() -> None:
    assert covers("acme.nl", "acme.nl")
    assert covers("acme.nl", "mail.acme.nl")
    assert not covers("acme.nl", "anderacme.nl")
    assert not covers("mail.acme.nl", "acme.nl")


def test_the_suffix_is_reserved_both_ways() -> None:
    assert reserved("openplanner.internal", SUFFIX)
    assert reserved("demo.openplanner.internal", SUFFIX)
    assert reserved("internal.", SUFFIX) is False
    assert reserved("example.nl", "staff.example.nl")


def test_a_claim_is_refused_on_the_suffix_on_a_taken_domain_and_past_the_limit() -> None:
    many = [claim(f"d{i}.nl") for i in range(MAX_DOMAINS_PER_PROVIDER)]

    assert refusal_of_claim("demo.openplanner.internal", "org-a", [], SUFFIX) is (
        ErrorCode.IDP_DOMAIN_RESERVED
    )
    assert refusal_of_claim(
        "acme.nl", "org-b", [claim("acme.nl", state=DomainState.PENDING)], SUFFIX
    ) is (ErrorCode.IDP_DOMAIN_TAKEN)
    assert refusal_of_claim("extra.nl", "org-a", many, SUFFIX) is ErrorCode.IDP_DOMAIN_LIMIT
    assert refusal_of_claim("extra.nl", "org-b", many, SUFFIX) is None


def test_the_suffix_cannot_overlap_a_claimed_domain() -> None:
    claims = [claim("example.nl")]

    assert suffix_conflicts("staff.example.nl", claims)
    assert suffix_conflicts("example.nl", claims)
    assert not suffix_conflicts(SUFFIX, claims)


def test_a_found_record_verifies_and_a_lost_one_lapses_after_the_grace() -> None:
    pending = claim("acme.nl", state=DomainState.PENDING)
    record = (pending.record_value,)

    verified = checked(pending, record, NOW, GRACE)
    failing = checked(verified, (), NOW + timedelta(days=1), GRACE)
    still = checked(failing, (), NOW + timedelta(days=7), GRACE)
    lapsed = checked(failing, (), NOW + timedelta(days=8), GRACE)
    back = checked(failing, record, NOW + timedelta(days=2), GRACE)

    assert (verified.state, verified.verified_at) == (DomainState.VERIFIED, NOW)
    assert (failing.state, failing.missing_since) == (DomainState.FAILING, NOW + timedelta(days=1))
    assert still.state is DomainState.FAILING
    assert lapsed.state is DomainState.LAPSED
    assert (back.state, back.missing_since) == (DomainState.VERIFIED, None)


def test_a_failed_lookup_changes_nothing_but_the_time() -> None:
    verified = claim("acme.nl")

    after = checked(verified, None, NOW + timedelta(days=30), GRACE)

    assert after.state is DomainState.VERIFIED
    assert after.checked_at == NOW + timedelta(days=30)


def test_a_pending_claim_without_record_stays_pending() -> None:
    assert checked(claim("a.nl", state=DomainState.PENDING), (), NOW, GRACE).state is (
        DomainState.PENDING
    )


def test_the_record_is_published_under_the_challenge_name() -> None:
    found = claim("acme.nl")

    assert found.record_name == "_openplanner-challenge.acme.nl"
    assert found.record_value == "openplanner-domain-verification=tok"


def test_the_domain_of_an_address() -> None:
    assert domain_of("Jan@Acme.NL") == "acme.nl"
    assert domain_of("jan") == ""


def test_routing_prefers_the_reserved_suffix_then_the_longest_routing_claim() -> None:
    claims = [
        claim("acme.nl", "org-a"),
        claim("team.acme.nl", "org-b"),
        claim("pending.nl", "org-c", DomainState.PENDING),
        claim("lapsed.nl", "org-c", DomainState.LAPSED),
        claim("failing.nl", "org-d", DomainState.FAILING),
    ]

    assert route("jan@acme.nl", claims, SUFFIX) == "org-a"
    assert route("jan@x.team.acme.nl", claims, SUFFIX) == "org-b"
    assert route("jan@pending.nl", claims, SUFFIX) == PLATFORM
    assert route("jan@lapsed.nl", claims, SUFFIX) == PLATFORM
    assert route("jan@failing.nl", claims, SUFFIX) == "org-d"
    assert route("jan.jansen@demo.openplanner.internal", claims, SUFFIX) == PLATFORM
    assert route("jan@elders.nl", claims, SUFFIX) == PLATFORM
    assert route("super", claims, SUFFIX) == PLATFORM


def test_an_organisation_provider_signs_in_only_its_own_verified_addresses() -> None:
    """B3 and B4: point 15 of ADR 0083."""
    claims = [claim("acme.nl", "org-a"), claim("andere.nl", "org-b")]

    assert refusal_of_identity("jan@acme.nl", True, "org-a", claims) is None
    assert refusal_of_identity("jan@team.acme.nl", True, "org-a", claims) is None
    assert refusal_of_identity("jan@acme.nl", None, "org-a", claims) == "email_not_verified"
    assert refusal_of_identity("jan@acme.nl", False, "org-a", claims) == "email_not_verified"
    assert refusal_of_identity("jan@andere.nl", True, "org-a", claims) == "email_domain_mismatch"
    assert refusal_of_identity(None, True, "org-a", claims) == "email_domain_mismatch"
    lapsed = [claim("acme.nl", "org-a", DomainState.LAPSED)]
    assert refusal_of_identity("jan@acme.nl", True, "org-a", lapsed) == "email_domain_mismatch"


@pytest.mark.parametrize("domain", ["andere.test", "acme.example", "x.invalid", "lab.localhost"])
async def test_a_test_domain_needs_no_record_outside_production(domain: str) -> None:
    """Point 12: a lab with .test addresses works; the resolver is not even asked."""
    resolver = FakeTxtResolver()
    found = claim(domain, state=DomainState.PENDING)

    outside = await lookup_record(found, resolver, production=False)
    inside = await lookup_record(found, resolver, production=True)

    assert outside == (found.record_value,)
    assert inside == ()
    assert resolver.asked == [found.record_name]


async def test_a_real_domain_always_needs_its_record() -> None:
    resolver = FakeTxtResolver({"_openplanner-challenge.acme.nl": ("other",)})

    found = await lookup_record(claim("acme.nl"), resolver, production=False)

    assert found == ("other",)
    assert not proven_without_dns("test.nl", production=False)
    assert await lookup_record(claim("acme.nl"), None, production=False) is None


# --- the suffix that was replaced (ADR 0106 point 10) -----------------------------------------

OLD = "oud.internal"


def test_both_suffixes_route_to_the_platform_provider() -> None:
    claims = [claim("acme.nl")]
    suffixes = (SUFFIX, OLD)

    assert route("jan@demo.openplanner.internal", claims, suffixes) == PLATFORM
    assert route("jan@demo.oud.internal", claims, suffixes) == PLATFORM
    assert route("jan@acme.nl", claims, suffixes) == "org-a"
    # A single suffix still works as before.
    assert route("jan@demo.oud.internal", [claim("oud.internal")], SUFFIX) == "org-a"


def test_a_provider_may_claim_neither_suffix() -> None:
    suffixes = (SUFFIX, OLD)

    assert refusal_of_claim("demo.oud.internal", "org-a", [], suffixes) is (
        ErrorCode.IDP_DOMAIN_RESERVED
    )
    assert reserved("oud.internal", suffixes)
    assert not reserved("acme.nl", suffixes)


def test_the_suffix_that_is_replaced_is_remembered_only_when_it_changes() -> None:
    assert retiring("oud.internal", "openplanner.internal") == "oud.internal"
    assert retiring("oud.internal", "oud.internal") is None
    assert retiring("", "openplanner.internal") is None


def test_accounts_that_carry_the_old_suffix_are_counted() -> None:
    names = [
        "jan@demo.oud.internal",
        "els@oud.internal",
        "kim@demo.openplanner.internal",
        "pim@elders.example.nl",
    ]

    assert accounts_carrying(names, OLD, SUFFIX) == 2
    assert accounts_carrying(names, "ander.internal", SUFFIX) == 0


def test_an_account_under_the_current_suffix_never_carries_a_parent_suffix() -> None:
    # The suffix was moved down to a subdomain of the old one: those names are current.
    names = ["jan@demo.staff.openplanner.internal", "els@demo.openplanner.internal"]

    assert accounts_carrying(names, "openplanner.internal", "staff.openplanner.internal") == 1


def test_a_suffix_nobody_carries_any_more_is_released() -> None:
    retired = [RetiredSuffix(OLD, NOW), RetiredSuffix("ouder.internal", NOW)]
    names = ["jan@demo.oud.internal", "kim@demo.openplanner.internal"]

    assert unused_suffixes(retired, names, SUFFIX) == ["ouder.internal"]
    assert unused_suffixes(retired, [], SUFFIX) == [OLD, "ouder.internal"]
