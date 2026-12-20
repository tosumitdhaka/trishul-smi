from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
import warnings
from typing import Any
from urllib.parse import quote, urljoin, urlparse

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from trishul_smi.config import validate_mib_name
from trishul_smi.errors import MibNotFoundError, MibSizeLimitError, NetworkError
from trishul_smi.reader.base import AbstractReader

_logger = logging.getLogger("trishul_smi.reader")

_PLACEHOLDER = "@mib@"

# Sentinel default for the deprecated ``cache_ttl_days`` parameter: lets
# __init__ distinguish "caller passed it" from "caller left the default",
# so the DeprecationWarning fires only when the value is actually supplied.
_UNSET: object = object()

# Status codes that unambiguously mean "this MIB does not exist at this
# source" (as opposed to a server-side failure). Every other non-2xx status
# is treated as a transport/server failure and classified as NetworkError.
_NOT_FOUND_STATUSES = frozenset({404, 410})
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_NAT64_WELL_KNOWN_PREFIX = ipaddress.IPv6Network("64:ff9b::/96")


def _is_public_ipv4(ip: ipaddress.IPv4Address) -> bool:
    """Return True only if *ip* is a globally routable unicast IPv4 address."""
    return bool(ip.is_global and not ip.is_multicast)


def _is_public_ip(ip_str: str) -> bool:
    """Return True only if *ip_str* is a globally routable unicast IP.

    Unwraps IPv4-mapped (::ffff:0:0/96), 6to4 (2002::/16), Teredo (2001:0::/32),
    and RFC 6052 Well-Known NAT64 (64:ff9b::/96) addresses and rejects if any
    embedded IPv4 address is non-public.
    """
    ip = ipaddress.ip_address(ip_str)
    if isinstance(ip, ipaddress.IPv4Address):
        return _is_public_ipv4(ip)
    if ip.ipv4_mapped is not None:
        return _is_public_ipv4(ip.ipv4_mapped)
    if ip.sixtofour is not None and not _is_public_ipv4(ip.sixtofour):
        return False
    if ip.teredo is not None:
        server, client = ip.teredo
        if not (_is_public_ipv4(server) and _is_public_ipv4(client)):
            return False
    if ip in _NAT64_WELL_KNOWN_PREFIX:
        embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if not _is_public_ipv4(embedded):
            return False
    return bool(ip.is_global and not ip.is_multicast)


def _is_real_network_transport(client: httpx.AsyncClient) -> bool:
    """Return True when *client* uses an unpatched real httpx network transport."""
    transport = client._transport
    if not isinstance(transport, httpx.AsyncHTTPTransport):
        return False
    handler = getattr(type(transport), "handle_async_request", None)
    return getattr(handler, "__module__", "") == httpx.AsyncHTTPTransport.__module__


class HttpReader(AbstractReader):
    """Fetches MIBs from HTTP(S) sources.

    Features:
    - httpx.AsyncClient with explicit timeout (from constructor) and total
      per-attempt request deadline
    - SSRF & redirect protection: only ``http``/``https`` schemes are allowed,
      ``https -> http`` downgrades are refused, redirects are capped at
      ``max_redirects`` (default 5), and non-public IP addresses are blocked
      unless ``allow_private_hosts=True``
    - Exponential backoff: ``retries`` controls retry count (``retries=0``
      means 1 attempt, ``retries=3`` means 1 initial + 3 retries)
    - Streaming GET: the body is consumed in chunks and the request is aborted
      as soon as the accumulated size exceeds ``max_size`` — no HEAD pre-check,
      no Content-Length parsing, so a lying or absent Content-Length cannot
      force a full download into memory

    Fallback behaviour
    ------------------
    When multiple ``url_templates`` are provided, fetch() tries each in order.
    MibNotFoundError (404/410) continues to the next template.
    MibSizeLimitError propagates immediately — it is a configuration error,
    not a per-source failure.
    RuntimeError (context-manager guard) propagates immediately — it is a
    programming error that must never be silently swallowed.
    ValueError (invalid MIB name) propagates immediately.

    Error mapping (GET is authoritative)
    ------------------------------------
    - 404 Not Found / 410 Gone → MibNotFoundError (MIB absent; try next source)
    - Any other non-2xx status → NetworkError (server-side failure)
    - Transport errors (connection reset, DNS failure, timeout) are retried,
      then classified as NetworkError — a transport failure is NOT a missing MIB
    """

    def __init__(
        self,
        *url_templates: str,
        timeout: float = 30.0,
        retries: int = 3,
        max_size: int | None = 10 * 1024 * 1024,
        allow_private_hosts: bool = False,
        max_redirects: int = 5,
        transport: httpx.AsyncBaseTransport | None = None,
        cache_ttl_days: object = _UNSET,
    ) -> None:
        self._templates = list(url_templates)
        self._timeout = timeout
        self._retries = retries
        # None means unlimited: streaming still applies, just without the byte cap.
        self._max_size = max_size
        self._allow_private_hosts = allow_private_hosts
        self._max_redirects = max_redirects
        self._transport = transport
        if cache_ttl_days is not _UNSET:
            warnings.warn(
                "HttpReader.cache_ttl_days is deprecated and unused: HttpReader no "
                "longer maintains a raw-body cache. Set CompilerConfig.cache_ttl_days "
                "to control the compiled-module MibCache instead.",
                DeprecationWarning,
                stacklevel=2,
            )
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> HttpReader:
        # Redirects are handled manually in _fetch_url_once so every redirect
        # hop is validated for scheme downgrades, hop count, and SSRF targets
        # before any connection is opened.
        client_kwargs: dict[str, Any] = {
            "timeout": self._timeout,
            "follow_redirects": False,
        }
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        self._client = httpx.AsyncClient(**client_kwargs)
        return self

    async def __aexit__(self, *_: Any) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    def _client_or_raise(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError(
                "HttpReader must be used as an async context manager: "
                "`async with HttpReader(...) as reader:`"
            )
        return self._client

    async def _check_host_dns(self, host: str, port: int) -> str:
        """Resolve *host*, reject any non-public IP, and return the pinned IP."""
        loop = asyncio.get_running_loop()
        try:
            infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise httpx.ConnectError(f"DNS resolution failed for {host!r}: {exc}") from exc
        if not infos:
            raise httpx.ConnectError(f"DNS resolution returned no addresses for {host!r}")
        for info in infos:
            addr = str(info[4][0])
            if not _is_public_ip(addr):
                raise NetworkError(
                    f"Refusing to connect to {host!r}: resolved to non-public IP {addr}"
                )
        return str(infos[0][4][0])

    async def _validate_url(
        self,
        url: str,
        *,
        prev_scheme: str | None = None,
        check_dns: bool = False,
    ) -> str | None:
        """Validate URL scheme, redirect downgrade, and SSRF host rules.

        Returns the validated IP string to pin on the outbound connection when
        DNS resolution was performed, or ``None`` otherwise.
        """
        parsed = urlparse(url)
        if parsed.scheme not in _ALLOWED_SCHEMES:
            raise NetworkError(f"Disallowed URL scheme {parsed.scheme!r} in {url}")
        if prev_scheme == "https" and parsed.scheme == "http":
            raise NetworkError(f"Refusing insecure redirect from https to http: {url}")
        host = parsed.hostname
        if not host:
            raise NetworkError(f"URL missing host: {url}")
        if self._allow_private_hosts:
            return None
        try:
            ipaddress.ip_address(host)
        except ValueError:
            is_ip_literal = False
        else:
            is_ip_literal = True
        if is_ip_literal:
            if not _is_public_ip(host):
                raise NetworkError(f"Refusing to connect to non-public IP address: {host}")
            return None
        host_norm = host.rstrip(".").lower()
        if host_norm == "localhost" or host_norm.endswith(".localhost"):
            raise NetworkError(f"Refusing to connect to local host: {host}")
        if check_dns:
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            return await self._check_host_dns(host, port)
        return None

    async def fetch(self, mib_name: str) -> str:
        """Try each URL template in order; return the first success.

        Exception policy:
        - ``ValueError``: re-raise immediately (invalid MIB name).
        - ``RuntimeError``: re-raise immediately (programming error — no CM).
        - ``MibSizeLimitError``: re-raise immediately (config error).
        - ``MibNotFoundError``: continue to next template (per-source 404/410).
        - All other exceptions: continue to next template and classify as
          ``NetworkError`` if no source ultimately succeeds.
        """
        validate_mib_name(mib_name)
        encoded_name = quote(mib_name, safe="")
        last_not_found: MibNotFoundError = MibNotFoundError(mib_name)
        last_network: Exception | None = None
        for template in self._templates:
            url = template.replace(_PLACEHOLDER, encoded_name)
            try:
                return await self._fetch_url_with_retry(url)
            except (RuntimeError, MibSizeLimitError):
                raise  # programming / config errors — never swallow
            except MibNotFoundError as exc:
                last_not_found = exc
                continue
            except Exception as exc:  # noqa: BLE001
                last_network = exc
                continue
        if last_network is not None:
            raise NetworkError(
                f"HTTP fetch failed for MIB '{mib_name}' from all configured sources. "
                f"Last error: {last_network}"
            ) from last_network
        raise MibNotFoundError(
            f"MIB '{mib_name}' not found at any HTTP source. Last error: {last_not_found}"
        )

    async def _fetch_url_with_retry(self, url: str) -> str:
        """Retry _fetch_url using self._retries (NOT a hardcoded constant).

        ``self._retries`` is the number of retries after the initial attempt,
        so ``retries=0`` makes 1 attempt and ``retries=3`` makes up to 4.

        The retryable call wraps the full consume-or-abort in ``_fetch_url``:
        a transport error raised mid-body exits the ``client.stream`` context
        manager (which closes the half-read stream), so a retried request
        never leaks the previous attempt's stream.
        """
        async for attempt in AsyncRetrying(
            retry=retry_if_exception_type(httpx.TransportError),
            stop=stop_after_attempt(self._retries + 1),
            wait=wait_exponential(multiplier=1, min=1, max=10),
            reraise=True,
        ):
            with attempt:
                return await self._fetch_url(url)
        raise MibNotFoundError(url)  # unreachable; satisfies type checker

    async def _fetch_url(self, url: str) -> str:
        """Streaming GET with a total per-attempt request deadline."""
        deadline = max(self._timeout * 2, 10.0)
        try:
            return await asyncio.wait_for(self._fetch_url_once(url), timeout=deadline)
        except asyncio.TimeoutError as exc:
            raise httpx.TimeoutException(
                f"Request deadline ({deadline:.1f}s) exceeded for {url}"
            ) from exc

    async def _fetch_url_once(self, url: str) -> str:
        """Streaming GET with validated manual redirect following.

        The whole exchange runs inside ``async with client.stream(...)``, so
        raising here (not-found, non-2xx, size-limit, or mid-body transport
        error) exits the context manager and closes the response stream.
        """
        client = self._client_or_raise()
        check_dns = _is_real_network_transport(client)
        current_url = url
        prev_scheme: str | None = None

        for redirect_count in range(self._max_redirects + 1):
            pinned_ip = await self._validate_url(
                current_url, prev_scheme=prev_scheme, check_dns=check_dns
            )
            request_url = current_url
            stream_kwargs: dict[str, Any] = {}
            if pinned_ip is not None:
                parsed = urlparse(current_url)
                host = parsed.hostname or ""
                ip_obj = ipaddress.ip_address(pinned_ip)
                ip_host = f"[{pinned_ip}]" if ip_obj.version == 6 else pinned_ip
                default_port = 443 if parsed.scheme == "https" else 80
                if parsed.port is not None and parsed.port != default_port:
                    netloc = f"{ip_host}:{parsed.port}"
                    host_header = f"{host}:{parsed.port}"
                else:
                    netloc = ip_host
                    host_header = host
                request_url = parsed._replace(netloc=netloc).geturl()
                stream_kwargs["headers"] = {"Host": host_header}
                if parsed.scheme == "https":
                    stream_kwargs["extensions"] = {"sni_hostname": host}
            async with client.stream("GET", request_url, **stream_kwargs) as response:
                if response.status_code in _REDIRECT_STATUSES:
                    location = response.headers.get("location")
                    if not location:
                        raise NetworkError(
                            f"HTTP {response.status_code} redirect missing Location header: "
                            f"{current_url}"
                        )
                    if redirect_count >= self._max_redirects:
                        raise NetworkError(f"Too many redirects (>{self._max_redirects}) for {url}")
                    prev_scheme = urlparse(current_url).scheme
                    current_url = urljoin(current_url, location)
                    continue
                if response.status_code in _NOT_FOUND_STATUSES:
                    raise MibNotFoundError(f"HTTP {response.status_code}: {current_url}")
                response.raise_for_status()
                return await self._consume_body(response, current_url)

        raise NetworkError(f"Too many redirects (>{self._max_redirects}) for {url}")

    async def _consume_body(self, response: httpx.Response, url: str) -> str:
        """Read *response*'s body in chunks, aborting at the size cap.

        ``max_size`` is applied to the *accumulated* byte count; the chunk
        that would breach the limit is never buffered. Raising propagates out
        of the caller's ``client.stream`` context manager, which closes the
        connection — the oversized download is stopped, not completed.

        Content-Length is deliberately ignored: with streaming the count is
        authoritative, and a malformed header cannot cause a misreport.
        """
        chunks: list[bytes] = []
        total = 0
        async for chunk in response.aiter_bytes():
            if self._max_size is not None and total + len(chunk) > self._max_size:
                raise MibSizeLimitError(f"{url} response body exceeds limit {self._max_size} bytes")
            chunks.append(chunk)
            total += len(chunk)
        raw = b"".join(chunks)
        encoding = response.encoding or "utf-8"
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            _logger.warning(
                "%s response body could not be decoded as %s; falling back to latin-1",
                url,
                encoding,
            )
            return raw.decode("latin-1")
