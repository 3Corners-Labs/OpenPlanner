"""Provider-neutral routing validated against a provider's descriptor (ADR 0032 point 4)."""

import copy
import pickle

import pytest

from app.domain.contact_center import (
    AttributeSpec,
    ContactCenterCapabilities,
    ContactCenterKind,
    ContactCenterRouting,
    ProviderDescriptor,
    TaskKind,
    routing_field,
)
from app.domain.errors import DomainError, ErrorCode
from app.domain.job_plan import PREVIOUS_JOB_TYPES, JobType, stored_job_values
from tests.support.domain import make_group

DESCRIPTOR = ProviderDescriptor(
    kind=ContactCenterKind.WEBEX_CC,
    label_key="admin.contact_center.webex_cc",
    attributes=(
        AttributeSpec("queue", 10, True, "label.queue"),
        AttributeSpec("skill", 5, False, "label.skill", "hint.skill"),
    ),
    routing_value_max_length=8,
    routing_value_label_key="label.routing_value",
    capabilities=ContactCenterCapabilities(task_kinds=frozenset({TaskKind.FORM})),
)


def test_a_routing_holds_its_values_read_only() -> None:
    routing = ContactCenterRouting(DESCRIPTOR, "team-1", {"skill": "nl", "queue": "q"})

    assert routing.kind is ContactCenterKind.WEBEX_CC
    assert list(routing.attributes) == ["queue", "skill"]
    assert routing.attribute("queue") == "q"
    assert routing.attribute("other") is None
    assert routing.value_for("slug") == "team-1"
    with pytest.raises(TypeError):
        routing.attributes["queue"] = "x"  # type: ignore[index]


def test_the_slug_is_the_routing_value_when_none_is_set() -> None:
    assert ContactCenterRouting(DESCRIPTOR).value_for("my-group") == "my-group"


def test_complete_needs_every_required_attribute() -> None:
    assert ContactCenterRouting(DESCRIPTOR, attributes={"queue": "q"}).complete
    assert not ContactCenterRouting(DESCRIPTOR, attributes={"skill": "nl"}).complete
    assert not ContactCenterRouting(DESCRIPTOR, "team").complete


@pytest.mark.parametrize(
    ("routing_value", "attributes", "field"),
    [
        ("123456789", {}, "routing_value"),
        ("   ", {}, "routing_value"),
        ("a\nb", {}, "routing_value"),
        (None, {"queue": ""}, "queue"),
        (None, {"queue": "q" * 11}, "queue"),
        (None, {"skill": "s\tk"}, "skill"),
        (None, {"unknown": "x"}, "attributes"),
    ],
)
def test_values_the_descriptor_refuses_name_their_field(
    routing_value: str | None, attributes: dict[str, str], field: str
) -> None:
    with pytest.raises(DomainError) as excinfo:
        ContactCenterRouting(DESCRIPTOR, routing_value, attributes)

    assert excinfo.value.code is ErrorCode.INVALID_CONFIGURATION
    assert excinfo.value.field == routing_field(field)


def test_routings_compare_hash_copy_and_pickle_by_value() -> None:
    one = ContactCenterRouting(DESCRIPTOR, "r", {"queue": "q"})
    two = ContactCenterRouting(DESCRIPTOR, "r", {"queue": "q"})

    assert one == two
    assert hash(one) == hash(two)
    assert one != ContactCenterRouting(DESCRIPTOR, "r", {"queue": "other"})
    assert copy.deepcopy(one) == one
    assert pickle.loads(pickle.dumps(one)) == one  # noqa: S301 - our own object


@pytest.mark.parametrize(
    "attributes",
    [
        (AttributeSpec("a", 1, True, "k"), AttributeSpec("a", 1, False, "k")),
        (AttributeSpec("routing_value", 1, True, "k"),),
    ],
)
def test_a_descriptor_with_clashing_names_is_a_programming_error(
    attributes: tuple[AttributeSpec, ...],
) -> None:
    with pytest.raises(ValueError, match="duplicate"):
        ProviderDescriptor(ContactCenterKind.WEBEX_CC, "k", attributes, 10, "k.value")


def test_malformed_specs_are_programming_errors() -> None:
    with pytest.raises(ValueError, match="attribute spec"):
        AttributeSpec("Not A Key", 10, True, "k")
    with pytest.raises(ValueError, match="attribute spec"):
        AttributeSpec("key", 0, True, "k")
    with pytest.raises(ValueError, match="routing value"):
        ProviderDescriptor(ContactCenterKind.WEBEX_CC, "k", (), 0, "k.value")


def test_a_group_dispatches_only_with_a_complete_routing() -> None:
    complete = ContactCenterRouting(DESCRIPTOR, attributes={"queue": "q"})
    incomplete = ContactCenterRouting(DESCRIPTOR, attributes={"skill": "nl"})

    assert make_group(contact_center=complete).dispatch_enabled
    assert not make_group(contact_center=incomplete).dispatch_enabled
    assert not make_group().dispatch_enabled
    assert make_group(contact_center=complete).routing_value == "balie-2026"


# --- the job type renamed by expand/contract (ADR 0116) -----------------------------------


def test_the_renamed_dispatch_job_is_written_under_its_new_value() -> None:
    # ADR 0116 §5, the second step: write the new name, read both.
    assert JobType.DISPATCH_CONTACT_CENTER_TASK.value == "dispatch_contact_center_task"
    assert JobType("dispatch_contact_center_task") is JobType.DISPATCH_CONTACT_CENTER_TASK
    # A job the previous minor stored, or one written after a rollback, still reads.
    assert JobType("dispatch_wxcc_task") is JobType.DISPATCH_CONTACT_CENTER_TASK
    assert "dispatch_wxcc_task" not in {t.value for t in JobType}
    with pytest.raises(ValueError, match="no_such_job"):
        JobType("no_such_job")


def test_every_previous_value_reads_as_an_existing_member() -> None:
    assert set(PREVIOUS_JOB_TYPES.values()) <= set(JobType)
    assert not set(PREVIOUS_JOB_TYPES) & {t.value for t in JobType}


def test_a_query_by_type_matches_every_value_that_type_is_stored_under() -> None:
    """A pending job the previous minor wrote must be found by the new member's query."""
    assert stored_job_values([JobType.DISPATCH_CONTACT_CENTER_TASK, JobType.PURGE_PII]) == [
        "dispatch_contact_center_task",
        "dispatch_wxcc_task",
        "purge_pii",
    ]
    assert stored_job_values([]) == []


def test_with_attribute_fills_only_an_empty_known_field_with_a_value_the_platform_takes() -> None:
    empty = ContactCenterRouting(DESCRIPTOR, None, {})
    named = ContactCenterRouting(DESCRIPTOR, None, {"skill": "eigen"})

    filled = empty.with_attribute("skill", "nieuw")

    assert filled is not None
    assert filled.attribute("skill") == "nieuw"
    assert named.with_attribute("skill", "nieuw") is None
    assert empty.with_attribute("onbekend", "x") is None
    assert empty.with_attribute("skill", "te-lang") is None
