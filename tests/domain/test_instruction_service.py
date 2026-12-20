"""InstructionService: who may change the instruction of the test call, and what is audited."""

import pytest

from app.domain.admin import AdminService
from app.domain.audit import Outcome
from app.domain.authorization import Role
from app.domain.errors import DomainError, ErrorCode
from app.domain.instruction import InstructionKind
from app.domain.instruction_service import InstructionService
from app.domain.scheduling import Organisation
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.support.domain import NOW, make_group
from tests.support.instruction import MP4, VTT
from tests.support.principals import principal

SUPER = principal("s-1", "S", frozenset({Role.SUPERUSER}), frozenset(), frozenset())
OTHER_ADMIN = principal(
    "o-2", "O", frozenset({Role.ORG_ADMIN}), frozenset({"elsewhere"}), frozenset()
)
TEXT = b"First the camera, then the microphone."


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    state = State()
    state.organisation_slugs = {1: "demo"}
    state.organisations = {1: Organisation(1, "Demo-acme", "demo")}
    state.groups[1] = make_group(id=1, organisation_id=1, slug="demo", name="Demo")
    return InMemoryUnitOfWork(state)


@pytest.fixture
def service(uow: InMemoryUnitOfWork) -> InstructionService:
    clock = FixedClock(NOW)
    return InstructionService(uow, clock, AdminService(uow, clock), lambda: 1_000_000)


async def test_without_files_no_language_is_complete(service: InstructionService) -> None:
    languages = await service.languages("demo")
    assert [language.locale for language in languages] == ["nl", "en"]
    assert not any(language.complete for language in languages)
    assert await service.file("demo", "nl", InstructionKind.VIDEO) is None


async def test_the_three_files_of_a_language_make_it_complete(
    service: InstructionService, uow: InMemoryUnitOfWork
) -> None:
    await service.set_file(SUPER, "demo", "nl", InstructionKind.VIDEO, MP4)
    await service.set_file(SUPER, "demo", "nl", InstructionKind.CAPTIONS, VTT)
    assert not (await service.languages("demo"))[0].complete
    await service.set_file(SUPER, "demo", "nl", InstructionKind.TRANSCRIPT, TEXT)

    nl, en = await service.languages("demo")
    assert nl.complete
    assert not en.complete
    assert en.files == ()
    stored = await service.file("demo", "nl", InstructionKind.CAPTIONS)
    assert stored is not None
    assert stored.data == VTT


async def test_a_new_file_replaces_the_one_of_its_language_and_kind(
    service: InstructionService,
) -> None:
    await service.set_file(SUPER, "demo", "en", InstructionKind.TRANSCRIPT, TEXT)
    await service.set_file(SUPER, "demo", "en", InstructionKind.TRANSCRIPT, b"Another text.")
    stored = await service.file("demo", "en", InstructionKind.TRANSCRIPT)
    assert stored is not None
    assert stored.data == b"Another text."
    assert len((await service.languages("demo"))[1].files) == 1


async def test_a_refused_file_is_not_stored_and_not_audited_as_a_change(
    service: InstructionService, uow: InMemoryUnitOfWork
) -> None:
    with pytest.raises(DomainError) as error:
        await service.set_file(SUPER, "demo", "nl", InstructionKind.VIDEO, b"not a video")
    assert error.value.code is ErrorCode.INVALID_CONFIGURATION
    assert error.value.field == "instruction_video"
    assert await service.file("demo", "nl", InstructionKind.VIDEO) is None
    assert not [event for event in uow.state.audit if event.detail.startswith("instruction.")]


async def test_removing_a_file_makes_the_language_incomplete_again(
    service: InstructionService,
) -> None:
    for kind, data in (
        (InstructionKind.VIDEO, MP4),
        (InstructionKind.CAPTIONS, VTT),
        (InstructionKind.TRANSCRIPT, TEXT),
    ):
        await service.set_file(SUPER, "demo", "nl", kind, data)
    await service.remove_file(SUPER, "demo", "nl", InstructionKind.CAPTIONS)
    assert not (await service.languages("demo"))[0].complete
    await service.remove_file(SUPER, "demo", "nl", InstructionKind.CAPTIONS)  # none is no error


async def test_removing_a_file_that_was_never_uploaded_changes_nothing_and_is_not_audited(
    service: InstructionService, uow: InMemoryUnitOfWork
) -> None:
    before = len(uow.state.audit)
    await service.remove_file(SUPER, "demo", "en", InstructionKind.VIDEO)
    assert len(uow.state.audit) == before


async def test_a_change_is_audited_with_language_and_kind_never_the_content(
    service: InstructionService, uow: InMemoryUnitOfWork
) -> None:
    await service.set_file(SUPER, "demo", "en", InstructionKind.TRANSCRIPT, TEXT)
    await service.remove_file(SUPER, "demo", "en", InstructionKind.TRANSCRIPT)
    set_event, remove_event = uow.state.audit[-2:]
    assert (set_event.action, set_event.outcome, set_event.organisation) == (
        "branding.manage",
        Outcome.SUCCESS,
        "demo",
    )
    assert set_event.detail == "instruction.en.transcript"
    assert remove_event.detail == "instruction.en.transcript.remove"
    assert "camera" not in " ".join(event.detail for event in uow.state.audit)


async def test_an_admin_of_another_organisation_may_not_change_it(
    service: InstructionService, uow: InMemoryUnitOfWork
) -> None:
    with pytest.raises(DomainError) as error:
        await service.set_file(OTHER_ADMIN, "demo", "nl", InstructionKind.TRANSCRIPT, TEXT)
    assert error.value.code is ErrorCode.NOT_PERMITTED
    with pytest.raises(DomainError) as removal:
        await service.remove_file(OTHER_ADMIN, "demo", "nl", InstructionKind.TRANSCRIPT)
    assert removal.value.code is ErrorCode.NOT_PERMITTED
    assert await service.file("demo", "nl", InstructionKind.TRANSCRIPT) is None


async def test_an_unknown_language_is_refused_on_removal(service: InstructionService) -> None:
    with pytest.raises(DomainError) as error:
        await service.remove_file(SUPER, "demo", "de", InstructionKind.VIDEO)
    assert error.value.field == "locale"
