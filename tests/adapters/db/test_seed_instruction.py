"""The made-up instruction of the demo organisation (ADR 0136 step 2): both languages."""

from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.seed import seed_demo
from app.adapters.db.seed_instruction import seed_instruction
from app.adapters.db.uow import SqlUnitOfWork
from app.domain.instruction import INSTRUCTION_LOCALES, InstructionKind


async def _files(engine: AsyncEngine) -> dict[tuple[str, InstructionKind], str]:
    async with SqlUnitOfWork(engine).read() as tx:
        refs = await tx.instruction_refs("demo")
    return {(ref.locale, ref.kind): ref.digest for ref in refs}


async def test_the_demo_organisation_gets_a_complete_instruction_in_every_language(
    engine: AsyncEngine,
) -> None:
    await seed_demo(engine)

    await seed_instruction(engine)

    assert set(await _files(engine)) == {
        (locale, kind) for locale in INSTRUCTION_LOCALES for kind in InstructionKind
    }


async def test_seeding_twice_changes_nothing(engine: AsyncEngine) -> None:
    await seed_demo(engine)
    await seed_instruction(engine)
    first = await _files(engine)

    await seed_instruction(engine)

    assert await _files(engine) == first
