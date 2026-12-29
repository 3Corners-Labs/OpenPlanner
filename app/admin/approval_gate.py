"""Where a heavy change stops until it is approved, and how it goes on (ADR 0162 step 4).

Every route of a heavy change asks here, after its form is read and before its service runs::

    POST …/delete ─► wait_for_approval ─► not chosen, or this is the approved change ─► the service
                                       └► kept as sent ─► ChangeHeld ─► /admin/approvals

``replay`` sends the kept request to its own route again, inside the request of the person who
carries it out. So the permission, the login, maintenance and every rule of the route decide
again at that moment, and there is no second way to make the change.
"""

from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import parse_qsl, urlencode

from fastapi import Request
from starlette.responses import Response
from starlette.types import Message

from app.admin.authz import AdminContext
from app.admin.forms import note_refusal
from app.domain.errors import DomainError, ErrorCode
from app.domain.held_change_service import HeldChangeService
from app.domain.held_changes import ApprovalMode, HeldChange, HeldKind, HeldRequest, Line

PASSPHRASE = "passphrase"  # noqa: S105  # nosec B105 - a form field's name
PASSPHRASE_REPEAT = "passphrase_repeat"  # noqa: S105  # nosec B105 - a form field's name
_PASSPHRASES = (PASSPHRASE, PASSPHRASE_REPEAT)
"""Typed again when the change is carried out: a passphrase is never stored (ADR 0099)."""
_STATE = "approved_change"
"""Where ``replay`` puts the approved change; only code of this process can write it."""


EMPTY_MEANS = {
    "networks": "admin.approvals.any_address",
    "groups": "admin.approvals.every_team",
}
"""What an API client may do where nothing is filled in: who approves has to see that."""


type Words = Mapping[str, Mapping[Any, str]]
"""The catalogue key of each value, for every field with a fixed choice."""


class ChangeHeld(Exception):  # noqa: N818 - control flow, not an error: the change waits
    """A heavy change was kept and waits for its approval."""


def held_changes(request: Request) -> HeldChangeService:
    """Return the application's service of the changes that wait."""
    service: HeldChangeService = request.app.state.held_change_service
    return service


def approved_change(request: Request, kind: HeldKind) -> HeldChange | None:
    """Return the approved change this request carries out, if it is one of ``kind``."""
    change: HeldChange | None = getattr(request.state, _STATE, None)
    return change if change is not None and change.kind is kind else None


async def approval_on(request: Request) -> bool:
    """Whether a heavy change waits now, also when another process saved the choice."""
    await request.app.state.live_settings.refresh()
    return held_changes(request).policy.mode is not ApprovalMode.NONE


async def wait_for_approval(
    request: Request,
    context: AdminContext,
    kind: HeldKind,
    lines: Iterable[Line] = (),
    organisation: str | None = None,
    *,
    document: bytes | None = None,
) -> None:
    """Let the change go on when nobody has to approve it, or when it is approved.

    Args:
        request: The request that makes the change.
        context: Who makes it.
        kind: Which heavy change it is.
        lines: What the approver sees of it.
        organisation: The slug of the organisation it is about.
        document: The configuration document it applies.

    Raises:
        ChangeHeld: When it waits from now on; nothing was changed.
        DomainError: ``setting_no_key`` when it cannot be kept, ``held_change_limit``, or
            ``held_change_stale`` when an approved change is not what the approver saw any more.
    """
    shown = tuple(lines)
    approved: HeldChange | None = getattr(request.state, _STATE, None)
    if approved is not None:
        if approved.kind is kind and approved.request and approved.request.lines == shown:
            return
        stale = DomainError(ErrorCode.HELD_CHANGE_STALE)
        note_refusal(stale)
        raise stale
    if not await approval_on(request):
        return
    sent = parse_qsl((await request.body()).decode("utf-8", "replace"), keep_blank_values=True)
    held = HeldRequest(
        path=request.url.path,
        body=urlencode([(k, v) for k, v in sent if k not in _PASSPHRASES]),
        lines=shown,
        document=document,
        passphrase=any(k in _PASSPHRASES and v for k, v in sent),
    )
    await held_changes(request).propose(context.principal, kind, organisation, held)
    raise ChangeHeld


async def replay(request: Request, change: HeldChange, typed: Mapping[str, str]) -> Response:
    """Send the request of ``change`` to its route and return the answer.

    The session, the headers and the middleware are those of ``request``; the path and the body
    are the kept ones. ``typed`` is the form of this request: the passphrase comes from there.
    """
    held = change.request
    if held is None:
        raise ValueError("nothing to carry out")
    again = [(n, typed[n]) for n in _PASSPHRASES if n in typed] if held.passphrase else []
    body = "&".join(filter(None, (held.body, urlencode(again)))).encode()
    own = (b"content-type", b"content-length")
    scope = {
        **request.scope,
        "path": held.path,
        "raw_path": held.path.encode(),
        "query_string": b"",
        "path_params": {},
        "headers": [
            *((k, v) for k, v in request.scope["headers"] if k not in own),
            (b"content-type", b"application/x-www-form-urlencoded"),
            (b"content-length", str(len(body)).encode()),
        ],
        "state": {**request.scope.get("state", {}), _STATE: change},
    }
    sent: list[Message] = []
    waiting: list[Message] = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive() -> Message:
        return waiting.pop() if waiting else {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    await request.app.router(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    content = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    response = Response(content, start["status"])
    response.raw_headers = list(start["headers"])
    return response


def draft_lines(
    prefix: str,
    names: Iterable[str],
    after: object,
    before: object | None = None,
    words: Words | None = None,
) -> list[Line]:
    """Return what saving a draft changes: every filled field of a new object, else what differs.

    It reads the draft that is saved and not the form, so a field the form left out is shown as
    what happens to it.

    Args:
        prefix: The catalogue prefix of the labels, with its dot.
        names: The fields, by the name they have in the draft and in what is stored.
        after: The draft.
        before: What is stored; ``None`` for a new object.
        words: The catalogue key of each value, for a field with a fixed choice.
    """
    lines = []
    for name in names:
        new, old = getattr(after, name), getattr(before, name) if before is not None else ""
        if str(new).split() == str(old).split():  # a browser sends CRLF
            continue
        known = (words or {}).get(name)
        if known is None:
            lines.append(Line(prefix + name, str(new), str(old)))
        else:
            lines.append(Line(prefix + name, known[new], known.get(old, ""), keys=True))
    return lines
