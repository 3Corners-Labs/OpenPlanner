"""The instruction of the test call (ADR 0136 step 2): what a file must be to be kept."""

import pytest

from app.domain.errors import DomainError, ErrorCode
from app.domain.instruction import (
    INSTRUCTION_LOCALES,
    MAX_CAPTIONS_BYTES,
    MAX_TRANSCRIPT_BYTES,
    Instruction,
    InstructionFile,
    InstructionKind,
    InstructionRef,
    recognise_video,
)

MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + b"\x00" * 64
WEBM = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\x82\x84webm" + b"\x00" * 64
VTT = b"WEBVTT\n\n00:00.000 --> 00:02.000\nHello\n"
MAX_VIDEO = 1_000_000


def _field(error: pytest.ExceptionInfo[DomainError]) -> str | None:
    assert error.value.code is ErrorCode.INVALID_CONFIGURATION
    return error.value.field


def _make(kind: InstructionKind, data: bytes, locale: str = "nl") -> InstructionFile:
    return InstructionFile.from_upload(locale, kind, data, MAX_VIDEO)


def test_a_video_is_recognised_by_its_bytes_not_by_a_name() -> None:
    assert recognise_video(MP4) == "video/mp4"
    assert recognise_video(WEBM) == "video/webm"
    assert recognise_video(b"MZ\x90\x00" + b"\x00" * 64) is None
    assert recognise_video(b"") is None


def test_an_mp4_or_webm_video_is_kept_with_its_type() -> None:
    assert _make(InstructionKind.VIDEO, MP4).media_type == "video/mp4"
    assert _make(InstructionKind.VIDEO, WEBM).media_type == "video/webm"


@pytest.mark.parametrize("data", [b"", b"not a video", MP4 + b"\x00" * MAX_VIDEO])
def test_a_video_that_is_empty_unknown_or_too_large_is_refused(data: bytes) -> None:
    with pytest.raises(DomainError) as error:
        _make(InstructionKind.VIDEO, data)
    assert _field(error) == "instruction_video"


def test_captions_must_be_webvtt_in_utf8() -> None:
    assert _make(InstructionKind.CAPTIONS, VTT).media_type == "text/vtt; charset=utf-8"
    assert _make(InstructionKind.CAPTIONS, b"\xef\xbb\xbf" + VTT).text.startswith("WEBVTT")
    for data in (b"1\n00:00:00,000 --> 00:00:02,000\nHello\n", b"WEBVTTX\n", b"\xff\xfeWEBVTT\n"):
        with pytest.raises(DomainError) as error:
            _make(InstructionKind.CAPTIONS, data)
        assert _field(error) == "instruction_captions"


def test_captions_and_transcript_have_a_size_limit() -> None:
    with pytest.raises(DomainError) as captions:
        _make(InstructionKind.CAPTIONS, VTT + b"x" * MAX_CAPTIONS_BYTES)
    assert _field(captions) == "instruction_captions"
    with pytest.raises(DomainError) as transcript:
        _make(InstructionKind.TRANSCRIPT, b"x" * (MAX_TRANSCRIPT_BYTES + 1))
    assert _field(transcript) == "instruction_transcript"


def test_a_transcript_is_plain_text_without_control_codes() -> None:
    kept = _make(InstructionKind.TRANSCRIPT, b"Eerst de camera.\nDan de microfoon.\t")
    assert kept.media_type == "text/plain; charset=utf-8"
    assert kept.text.startswith("Eerst")
    for data in (b"   \n", b"a\x00b", b"a\x1bb", b"\xff\xfe"):
        with pytest.raises(DomainError) as error:
            _make(InstructionKind.TRANSCRIPT, data)
        assert _field(error) == "instruction_transcript"


def test_an_unknown_language_is_refused() -> None:
    with pytest.raises(DomainError) as error:
        _make(InstructionKind.TRANSCRIPT, b"text", locale="de")
    assert _field(error) == "locale"
    assert INSTRUCTION_LOCALES == ("nl", "en")


def test_a_file_names_itself_by_a_digest_of_its_content() -> None:
    first, second = (
        _make(InstructionKind.CAPTIONS, VTT),
        _make(InstructionKind.CAPTIONS, VTT + b"\n"),
    )
    assert first.digest != second.digest
    assert len(first.digest) == 16
    assert first.ref == InstructionRef(
        "nl", InstructionKind.CAPTIONS, first.media_type, first.digest, len(VTT)
    )


def test_the_video_is_shown_only_when_all_three_files_are_there() -> None:
    video, captions, transcript = (
        _make(InstructionKind.VIDEO, MP4).ref,
        _make(InstructionKind.CAPTIONS, VTT).ref,
        _make(InstructionKind.TRANSCRIPT, b"text").ref,
    )
    assert not Instruction("nl").complete
    assert Instruction("nl").missing == tuple(InstructionKind)
    partly = Instruction("nl", (video, captions))
    assert not partly.complete
    assert partly.missing == (InstructionKind.TRANSCRIPT,)
    whole = Instruction("nl", (video, captions, transcript))
    assert whole.complete
    assert whole.missing == ()
    assert whole.ref(InstructionKind.CAPTIONS) == captions
