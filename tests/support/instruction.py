"""Seeding the instruction of an organisation's test call into a database (ADR 0136 step 2)."""

from app.adapters.db.engine import create_engine
from app.adapters.db.seed_instruction import MP4, demo_instruction_files
from app.adapters.db.uow import SqlUnitOfWork
from app.domain.instruction import InstructionFile, InstructionKind

PARTS = demo_instruction_files("nl")
"""A file of each kind that the domain accepts, in Dutch."""
VTT = PARTS[InstructionKind.CAPTIONS]
TRANSCRIPT = PARTS[InstructionKind.TRANSCRIPT]
__all__ = ["MP4", "PARTS", "TRANSCRIPT", "VTT", "store_instruction"]


async def store_instruction(
    database_url: str,
    locale: str = "nl",
    kinds: tuple[InstructionKind, ...] = tuple(InstructionKind),
    parts: dict[InstructionKind, bytes] | None = None,
) -> None:
    """Store the files of ``kinds`` in ``locale`` for the demo organisation (``parts`` replaces)."""
    engine = create_engine(database_url)
    async with SqlUnitOfWork(engine).locked() as tx:
        demo = await tx.get_organisation("demo")
        assert demo is not None
        for kind in kinds:
            data = (parts or demo_instruction_files(locale))[kind]
            await tx.save_instruction_file(
                demo.id, InstructionFile.from_upload(locale, kind, data, 1_000_000)
            )
    await engine.dispose()
