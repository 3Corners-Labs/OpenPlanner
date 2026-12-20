"""What the test call's page shows of the organisation's instruction (ADR 0136 step 2).

One home for the decision: the page shows the video only for a language whose video, captions
and transcript are all stored, in the participant's language, and otherwise nothing of it (the
page's own text instruction is always there). The addresses carry the content digest, so a
replaced file is fetched again and an unchanged one stays in the browser's cache.
"""

import re
from dataclasses import dataclass

from starlette.requests import Request

from app.domain.instruction import InstructionKind
from app.domain.instruction_service import InstructionService
from app.domain.scheduling import Organisation


@dataclass(frozen=True)
class InstructionView:
    """The instruction of one language, ready for the page.

    Attributes:
        lang: The language of the video, its captions and its transcript.
        video: The address of the video.
        captions: The address of the captions (WebVTT).
        paragraphs: The transcript, one entry per paragraph, as plain text.
    """

    lang: str
    video: str
    captions: str
    paragraphs: tuple[str, ...]


def split_paragraphs(text: str) -> tuple[str, ...]:
    """Return the paragraphs of a transcript: split on a blank line, any line ending."""
    unified = text.replace("\r\n", "\n").replace("\r", "\n")
    return tuple(part.strip() for part in re.split(r"\n[ \t]*\n", unified) if part.strip())


async def instruction_view(
    request: Request, organisation: Organisation, locale: str
) -> InstructionView | None:
    """Return the instruction to show in ``locale``, or ``None`` when it is not complete."""
    service: InstructionService = request.app.state.instruction_service
    languages = await service.languages(organisation.slug)
    chosen = next((language for language in languages if language.locale == locale), None)
    if chosen is None or not chosen.complete:
        return None
    transcript = await service.file(organisation.slug, locale, InstructionKind.TRANSCRIPT)
    if transcript is None:
        return None  # removed between the two reads
    base = f"/o/{organisation.slug}/instruction/{locale}"

    def address(kind: InstructionKind) -> str:
        ref = chosen.ref(kind)
        return f"{base}/{kind}?v={ref.digest}" if ref else ""

    return InstructionView(
        lang=locale,
        video=address(InstructionKind.VIDEO),
        captions=address(InstructionKind.CAPTIONS),
        paragraphs=split_paragraphs(transcript.text),
    )
