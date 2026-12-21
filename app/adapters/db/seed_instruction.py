"""A made-up instruction for the demo organisation's test call (ADR 0136 step 2).

The one home of the made-up files: the end-to-end run and a developer's demo seed them
(``seed-closures`` refuses to run in production), and the tests store the same files. A video, its
captions and its transcript in both languages, so the test call's page shows the instruction block
the way an organisation that uploaded one would. The video is the smallest file the domain accepts
as MP4; a browser cannot play it, which the page checks do not need.
"""

from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.seed import DEMO_SLUG
from app.adapters.db.uow import SqlUnitOfWork
from app.domain.instruction import INSTRUCTION_LOCALES, InstructionFile, InstructionKind

_ANY_LIMIT = 1_000_000
"""A size limit far above the made-up files; the real one is ``max_instruction_video_bytes``."""

MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + b"\x07" * 4000
_CAPTIONS = {
    "nl": b"WEBVTT\n\n00:00.000 --> 00:02.000\nZet eerst uw camera aan.\n",
    "en": b"WEBVTT\n\n00:00.000 --> 00:02.000\nTurn on your camera first.\n",
}
_TRANSCRIPT = {
    "nl": b"Zet eerst uw camera aan.\n\nZeg daarna iets tegen de microfoon.",
    "en": b"Turn on your camera first.\n\nThen say something into the microphone.",
}


def demo_instruction_files(locale: str) -> dict[InstructionKind, bytes]:
    """Return the made-up video, captions and transcript in ``locale`` (``nl`` or ``en``)."""
    return {
        InstructionKind.VIDEO: MP4,
        InstructionKind.CAPTIONS: _CAPTIONS[locale],
        InstructionKind.TRANSCRIPT: _TRANSCRIPT[locale],
    }


def demo_instruction_file(locale: str, kind: InstructionKind) -> InstructionFile:
    """Return one made-up file, checked as an upload of it would be."""
    return InstructionFile.from_upload(
        locale, kind, demo_instruction_files(locale)[kind], _ANY_LIMIT
    )


async def seed_instruction(engine: AsyncEngine) -> None:
    """Store the demo instruction in every language the instruction supports.

    Needs ``seed_demo`` first. Idempotent: a file is replaced by the same bytes.

    Args:
        engine: The database.
    """
    async with SqlUnitOfWork(engine).locked() as tx:
        demo = await tx.get_organisation(DEMO_SLUG)
        if demo is None:
            raise LookupError("seed_demo comes first")
        for locale in INSTRUCTION_LOCALES:
            for kind in InstructionKind:
                await tx.save_instruction_file(demo.id, demo_instruction_file(locale, kind))
