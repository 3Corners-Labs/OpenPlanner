"""The instruction of the test call: a short video with captions and a transcript (ADR 0136).

An organisation may show its participants a short instruction video before the device check of
the test call. The video is the organisation's own file, never a link to another host, and it
is shown only when it is accessible: a video without its captions (WebVTT) and a text
transcript, in the same language, is not shown (WCAG 2.2 AA, 1.2.2 and 1.2.3). Everything is
recognised from its bytes, never from a file name or a client-supplied type.

The files are stored per organisation, language and kind. A language whose three files are not
all there shows the same instruction as text, which is the page's own text.
"""

import re
from dataclasses import dataclass
from enum import StrEnum

from app.domain.errors import DomainError, ErrorCode
from app.domain.images import ALT_LOCALES, content_digest

INSTRUCTION_LOCALES = ALT_LOCALES
"""The languages an organisation can give an instruction in: the locales of the catalogues."""

MAX_CAPTIONS_BYTES = 200_000
MAX_TRANSCRIPT_BYTES = 50_000

_MP4_BRANDS = frozenset(
    {b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"M4V ", b"dash"}
)
"""Major brands of the MP4 files browsers play."""
_WEBM_SIGNATURE = b"\x1a\x45\xdf\xa3"
_WEBM_DOCTYPE_WINDOW = 64
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
"""Control characters other than tab and the line breaks."""


class InstructionKind(StrEnum):
    """What one file of the instruction is."""

    VIDEO = "video"
    CAPTIONS = "captions"
    TRANSCRIPT = "transcript"


@dataclass(frozen=True)
class InstructionRef:
    """What a page needs to show a stored file: its type, a content digest for caching, its size."""

    locale: str
    kind: InstructionKind
    media_type: str
    digest: str
    size: int = 0


@dataclass(frozen=True)
class InstructionFile:
    """A validated file of the instruction. Build with ``from_upload``."""

    locale: str
    kind: InstructionKind
    media_type: str
    data: bytes

    @classmethod
    def from_upload(
        cls, locale: str, kind: InstructionKind, data: bytes, max_video_bytes: int
    ) -> "InstructionFile":
        """Validate uploaded bytes for ``kind`` and recognise their type.

        Args:
            locale: The language of the file; one of ``INSTRUCTION_LOCALES``.
            kind: What the file is.
            data: The uploaded file.
            max_video_bytes: The largest video (``max_instruction_video_bytes``).

        Raises:
            DomainError: ``invalid_configuration`` with ``locale`` for an unknown language,
                or with ``instruction_<kind>`` for an empty or too large file, a video that
                is neither MP4 nor WebM, captions that are not WebVTT in UTF-8, or a
                transcript that is not text.
        """
        if locale not in INSTRUCTION_LOCALES:
            raise _invalid("locale")
        field = f"instruction_{kind}"
        if not data:
            raise _invalid(field)
        if kind is InstructionKind.VIDEO:
            media_type = recognise_video(data)
            if media_type is None or len(data) > max_video_bytes:
                raise _invalid(field)
            return cls(locale, kind, media_type, data)
        text = _utf8(data, max_bytes(kind, max_video_bytes))
        if text is None or not text.strip():
            raise _invalid(field)
        if kind is InstructionKind.CAPTIONS:
            if not _is_webvtt(text):
                raise _invalid(field)
            return cls(locale, kind, "text/vtt; charset=utf-8", data)
        return cls(locale, kind, "text/plain; charset=utf-8", data)

    @property
    def digest(self) -> str:
        """First 16 hex digits of the SHA-256 of the content."""
        return content_digest(self.data)

    @property
    def ref(self) -> InstructionRef:
        """The reference a page uses to name this file."""
        return InstructionRef(self.locale, self.kind, self.media_type, self.digest, len(self.data))

    @property
    def text(self) -> str:
        """The content as text (captions and transcript); a video has none."""
        return self.data.decode("utf-8-sig") if self.kind is not InstructionKind.VIDEO else ""


@dataclass(frozen=True)
class Instruction:
    """The stored files of one language: which kinds are there, as references.

    Attributes:
        locale: The language.
        files: The references of the files that are stored, one per kind at most.
    """

    locale: str
    files: tuple[InstructionRef, ...] = ()

    def ref(self, kind: InstructionKind) -> InstructionRef | None:
        """Return the stored file of ``kind``, if any."""
        return next((f for f in self.files if f.kind is kind), None)

    @property
    def complete(self) -> bool:
        """Whether all three files are there: only then is the video shown."""
        return all(self.ref(kind) is not None for kind in InstructionKind)

    @property
    def missing(self) -> tuple[InstructionKind, ...]:
        """The kinds that are not stored yet, in the order of ``InstructionKind``."""
        return tuple(kind for kind in InstructionKind if self.ref(kind) is None)


def max_bytes(kind: InstructionKind, max_video_bytes: int) -> int:
    """Return the largest file of ``kind``; a video is held to ``max_video_bytes``."""
    if kind is InstructionKind.VIDEO:
        return max_video_bytes
    return MAX_CAPTIONS_BYTES if kind is InstructionKind.CAPTIONS else MAX_TRANSCRIPT_BYTES


def recognise_video(data: bytes) -> str | None:
    """Return ``video/mp4`` or ``video/webm`` by the file's structure, or ``None``.

    An MP4 file starts with a box of type ``ftyp`` and a major brand browsers play; a WebM file
    starts with the EBML signature and names the document type ``webm`` early on.
    """
    if data[4:8] == b"ftyp" and data[8:12] in _MP4_BRANDS:
        return "video/mp4"
    if data.startswith(_WEBM_SIGNATURE) and b"webm" in data[:_WEBM_DOCTYPE_WINDOW]:
        return "video/webm"
    return None


def _utf8(data: bytes, limit: int) -> str | None:
    """Return ``data`` as text, or ``None`` when too large, not UTF-8 or holding control codes."""
    if len(data) > limit:
        return None
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    return None if _CONTROL_CHARS.search(text) else text


def _is_webvtt(text: str) -> bool:
    """Whether ``text`` starts with the WebVTT signature followed by a break or white space."""
    return text.startswith("WEBVTT") and (len(text) == 6 or text[6] in " \t\r\n")


def _invalid(field: str) -> DomainError:
    """Return the error for an invalid instruction ``field``."""
    return DomainError(ErrorCode.INVALID_CONFIGURATION, field)
