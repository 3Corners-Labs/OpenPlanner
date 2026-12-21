"""The outbound guard for addresses an admin types in the portal (ADR 0083 point 8).

Fixed or environment-given URLs (Webex, the platform identity provider) do not need it. A URL
from the portal does: without a guard the server would fetch whatever an admin names, such as
a cloud metadata service or an internal host (server-side request forgery, OWASP A10:2021).
This follows the OWASP SSRF Prevention Cheat Sheet:

    guarded_request(url) ─► https only, no user:password@ ─► resolve the name
        ─► every address public? ─► connect to that address (Host and TLS SNI keep the name,
           so the certificate is still checked against it; a DNS answer that changes between
           check and connect cannot redirect the request) ─► no redirects ─► size cap

``allow_private`` relaxes the scheme and address checks for development and test, where the
lab identity provider is an internal host; production never passes it.
"""

import asyncio
import socket
from collections.abc import Callable
from typing import Any

import httpx
import structlog

from app.adapters.http_trace import traced_transport
from app.domain.networks import address_of

log = structlog.get_logger()

MAX_RESPONSE_BYTES = 1_000_000
"""Largest response read; a discovery document or key set is a few kilobytes."""

FETCH_TIMEOUT_SECONDS = 10.0
"""Connect and read timeout of one guarded request."""

_DECODED_HEADERS = frozenset({"content-encoding", "content-length", "transfer-encoding"})
"""Headers that describe the encoded body; the returned body is already decoded."""

Resolver = Callable[[str, int], list[str]]
"""Returns the addresses a host name resolves to; called in a worker thread."""


class OutboundRefusedError(Exception):
    """The guard refused a request; ``reason`` says why.

    Args:
        reason: ``not_https``, ``no_host``, ``credentials_in_url``, ``unresolvable``,
            ``not_public``, ``redirect`` or ``too_large``.
    """

    def __init__(self, reason: str) -> None:
        """Store the reason; it is also the message (never the URL)."""
        super().__init__(reason)
        self.reason = reason


def is_public(address: str) -> bool:
    """Return whether ``address`` is reachable on the public internet only.

    Loopback, private, link-local (cloud metadata), carrier-grade NAT, unspecified, reserved
    and multicast addresses are not, nor IPv6 addresses that map onto such an IPv4 address.
    """
    ip = address_of(address)
    if ip is None:
        raise ValueError("not an IP address")
    return ip.is_global and not ip.is_multicast


def system_resolver(host: str, port: int) -> list[str]:
    """Return the addresses of ``host`` from the system resolver."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return []
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


async def checked_address(target: httpx.URL, *, resolve: Resolver, allow_private: bool) -> str:
    """Check ``target`` and return the one address a request to it must connect to.

    The checks of the guard, in one place for ``guarded_request`` and ``GuardedTransport``: https
    only, a host, no ``user:password@``, a name that resolves, every address public.

    Raises:
        OutboundRefusedError: ``not_https``, ``no_host``, ``credentials_in_url``,
            ``unresolvable`` or ``not_public``.
    """
    if target.scheme != "https" and not (allow_private and target.scheme == "http"):
        raise OutboundRefusedError("not_https")
    if not target.host:
        raise OutboundRefusedError("no_host")
    if target.userinfo:
        raise OutboundRefusedError("credentials_in_url")
    port = target.port or (443 if target.scheme == "https" else 80)
    addresses = await asyncio.to_thread(resolve, target.host, port)
    if not addresses:
        raise OutboundRefusedError("unresolvable")
    if not allow_private and not all(is_public(a) for a in addresses):
        raise OutboundRefusedError("not_public")
    return addresses[0]


def pinned(target: httpx.URL, address: str) -> tuple[httpx.URL, dict[str, str], dict[str, Any]]:
    """Return ``target`` aimed at ``address``, with the Host header and the TLS name to keep.

    Host and TLS SNI keep the name, so the certificate is still checked against it, and a DNS
    answer that changes between the check and the connection cannot redirect the request.
    """
    name = f"[{target.host}]" if ":" in target.host else target.host  # an IPv6 literal
    host_header = name if target.port is None else f"{name}:{target.port}"
    extensions = {"sni_hostname": target.host} if target.scheme == "https" else {}
    return target.copy_with(host=address), {"host": host_header}, extensions


async def guarded_request(
    http: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    resolve: Resolver = system_resolver,
    allow_private: bool = False,
    **kwargs: Any,
) -> httpx.Response:
    """Send one request to a portal-given ``url`` through the guard and return the response.

    ``kwargs`` go to httpx (``data``, ``headers``, ``auth``, …). The body is read in full,
    up to ``MAX_RESPONSE_BYTES``.

    Raises:
        OutboundRefusedError: Before anything is sent when the URL or its addresses fail the
            checks; after the response when it is a redirect or too large.
        httpx.HTTPError: The connection or the request failed.
    """
    target = httpx.URL(url)
    address = await checked_address(target, resolve=resolve, allow_private=allow_private)
    pinned_url, host, extensions = pinned(target, address)
    request = http.build_request(
        method,
        pinned_url,
        headers={**kwargs.pop("headers", {}), **host},
        extensions=extensions,
        timeout=FETCH_TIMEOUT_SECONDS,
        **kwargs,
    )
    response = await http.send(request, stream=True, follow_redirects=False)
    try:
        if response.is_redirect:
            raise OutboundRefusedError("redirect")
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body += chunk
            if len(body) > MAX_RESPONSE_BYTES:
                raise OutboundRefusedError("too_large")
    finally:
        await response.aclose()
    kept = [(k, v) for k, v in response.headers.items() if k not in _DECODED_HEADERS]
    return httpx.Response(response.status_code, headers=kept, content=bytes(body), request=request)


class OutboundBlockedError(httpx.ConnectError):
    """The guard refused a request before anything was sent; ``reason`` says why.

    A ``ConnectError``, so a caller that catches transport errors sees a failure to connect that
    sent nothing (the outcome is known), and one that knows the guard can tell it from an outage.

    Args:
        reason: The ``OutboundRefusedError`` reason: ``not_https``, ``no_host``,
            ``credentials_in_url``, ``unresolvable`` or ``not_public``.
        request: The request that was refused.
    """

    def __init__(self, reason: str, request: httpx.Request) -> None:
        """Store the reason; it is also the message (never the URL)."""
        super().__init__(reason, request=request)
        self.reason = reason

    @property
    def retryable(self) -> bool:
        """Whether trying again can help: only a name that did not resolve may resolve later."""
        return self.reason == "unresolvable"

    @property
    def explanation(self) -> str:
        """The reason as a caller shows it with a failure: ours, never the platform's."""
        return f"outbound:{self.reason}"


class GuardedTransport(httpx.AsyncBaseTransport):
    """A transport that applies the outbound guard to every request it carries (ADR 0124 point 12).

    For the platform APIs whose host an organisation's administrator types in the portal: the
    name is resolved and every address must be public each time it is used, not only when it was
    saved, and the connection goes to the address that was checked. The client that uses it
    follows no redirect. Only an address of this kind goes through it: a client for the
    installation's own services keeps the plain transport.

    Args:
        inner: The transport that does the work; the network one by default.
        allow_private: Relax the checks for development and test, where a platform is a stand-in
            on an internal host; production never passes it.
        resolve: Name resolution (tests).
    """

    def __init__(
        self,
        inner: httpx.AsyncBaseTransport | None = None,
        *,
        allow_private: bool = False,
        resolve: Resolver = system_resolver,
    ) -> None:
        """Keep the collaborators."""
        self._inner = inner or httpx.AsyncHTTPTransport()
        self._allow_private = allow_private
        self._resolve = resolve

    async def handle_async_request(self, outgoing: httpx.Request) -> httpx.Response:
        """Check the outgoing request's host, then send it to the address that was checked."""
        try:
            address = await checked_address(
                outgoing.url, resolve=self._resolve, allow_private=self._allow_private
            )
        except OutboundRefusedError as refused:
            log.warning("outbound.refused", reason=refused.reason, host=outgoing.url.host)
            raise OutboundBlockedError(refused.reason, outgoing) from refused
        url, host, extensions = pinned(outgoing.url, address)
        aimed = httpx.Request(
            outgoing.method,
            url,
            headers=[
                *((k, v) for k, v in outgoing.headers.multi_items() if k.lower() != "host"),
                *host.items(),
            ],
            stream=outgoing.stream,
            extensions={**outgoing.extensions, **extensions},
        )
        return await self._inner.handle_async_request(aimed)

    async def aclose(self) -> None:
        """Close the inner transport."""
        await self._inner.aclose()


def provider_client(
    timeout: float,
    *,
    lab: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> httpx.AsyncClient:
    """Return the client for the platform APIs whose host an administrator types in the portal.

    Every request goes through ``GuardedTransport`` and is traced (ADR 0124 point 12, ADR 0085
    point 9). ``lab`` (``Settings.lab``) relaxes the guard where a platform is a stand-in on an
    internal host. An explicit ``transport`` (tests) is used as it is, without the guard.
    """
    inner = transport or GuardedTransport(allow_private=lab)
    return httpx.AsyncClient(timeout=timeout, transport=traced_transport(inner))
