"""Seeding the instruction of an organisation's test call into a database (ADR 0136 step 2)."""

from app.adapters.db.engine import create_engine
from app.adapters.db.uow import SqlUnitOfWork
from app.domain.instruction import InstructionFile, InstructionKind

MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + b"\x07" * 4000
VTT = b"WEBVTT\n\n00:00.000 --> 00:02.000\nHallo\n"
TRANSCRIPT = b"Zet eerst uw camera aan.\n\nZeg daarna iets tegen de microfoon."
PARTS = {
    InstructionKind.VIDEO: MP4,
    InstructionKind.CAPTIONS: VTT,
    InstructionKind.TRANSCRIPT: TRANSCRIPT,
}
"""A file of each kind that the domain accepts."""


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
            file = InstructionFile.from_upload(locale, kind, (parts or PARTS)[kind], 1_000_000)
            await tx.save_instruction_file(demo.id, file)
    await engine.dispose()
