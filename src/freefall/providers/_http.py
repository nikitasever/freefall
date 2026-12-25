"""Small shared HTTP helpers for adapters (httpx only, no vendor SDKs)."""
from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

import httpx

from ..config import _is_loopback
from ..redact import redact
from .base import ProviderError, StreamTiming

DEFAULT_TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=10.0)
USER_AGENT = "freefall/0.1"

# base URL -> (event loop, pooled client). An httpx.AsyncClient belongs to
# the loop that first used it (its pool holds loop-owned sockets and locks),
# so a client from a finished loop must never be handed to the next one: the
# CLI runs several asyncio.run() blocks in one process.
_clients: dict[str, tuple[asyncio.AbstractEventLoop, httpx.AsyncClient]] = {}


def _origin(url: str) -> str:
    """Keep local and remote pools separate without caching paths or query strings."""
    target = httpx.URL(url)
    return f"{target.scheme}://{target.netloc.decode('ascii')}"


def _repair_proxy_env() -> bool:
    """Drop the NO_PROXY entries that make httpx reject its own mount table.

    httpx turns every NO_PROXY entry into a mount pattern in its `AsyncClient`
    constructor, and a bracketed IPv6 literal (`[::1]`, which several proxy tools
    emit next to `::1`) becomes `all://*[::1]` there, which httpx's own URL parser
    then rejects with `InvalidURL: Invalid port: ':1]'`. One such entry took down
    `freefall doctor` and every remote provider call.

    urllib reads NO_PROXY from `os.environ`, so repairing it here repairs the
    whole process. The failing keys are found by asking httpx itself, then mapped
    back to the entry they came from, so a healthy `::1` is kept."""
    import os

    try:
        from httpx._utils import URLPattern, get_environment_proxies

        keys = get_environment_proxies()
    except Exception:
        return False
    bad = set()
    for key in keys:
        try:
            URLPattern(key)
        except Exception:
            bad.add(key)
    if not bad:
        return False

    drop = set()
    for entry in {e.strip() for name in ("no_proxy", "NO_PROXY") for e in (os.environ.get(name) or "").split(",")}:
        if not entry:
            continue
        for key in (f"all://{entry}", f"all://[{entry}]", f"all://*{entry}", entry):
            if key in bad:
                drop.add(entry)
                break
    if not drop:
        return False

    changed = False
    for name in ("no_proxy", "NO_PROXY"):
        raw = os.environ.get(name)
        if not raw:
            continue
        kept = [e.strip() for e in raw.split(",") if e.strip() and e.strip() not in drop]
        if len(kept) != len([e for e in raw.split(",") if e.strip()]):
            os.environ[name] = ",".join(kept)
            changed = True
    return changed


def async_client(**kwargs) -> httpx.AsyncClient:
    """`httpx.AsyncClient` that cannot be killed by the proxy environment.

    Keeps `trust_env` exactly as the caller asked whenever the environment can be
    repaired; only a second failure falls back to an environment-free client."""
    try:
        return httpx.AsyncClient(**kwargs)
    except httpx.InvalidURL:
        pass
    if _repair_proxy_env():
        try:
            return httpx.AsyncClient(**kwargs)
        except httpx.InvalidURL:
            pass
    kwargs = dict(kwargs)
    kwargs["trust_env"] = False
    return httpx.AsyncClient(**kwargs)


def client(base_url: str = "") -> httpx.AsyncClient:
    """One pooled client per base URL and event loop so TLS sessions are reused."""
    loop = asyncio.get_running_loop()
    entry = _clients.get(base_url)
    if entry is None or entry[0] is not loop or entry[1].is_closed:
        # Match doctor: a local model should not require NO_PROXY to be reachable.
        c = async_client(
            timeout=DEFAULT_TIMEOUT,
            limits=httpx.Limits(max_connections=40,max_keepalive_connections=8,keepalive_expiry=45),
            headers={"user-agent": USER_AGENT},
            trust_env=not _is_loopback(httpx.URL(base_url).host),
        )
        _clients[base_url] = (loop, c)
    else:
        c = entry[1]
    return c


async def aclose_all() -> None:
    """Close this loop's pooled clients. Clients from another loop cannot be
    closed safely from here; they are dropped and reclaimed by the GC."""
    loop = asyncio.get_running_loop()
    for key in [k for k, (owner, _) in _clients.items() if owner is loop]:
        await _clients.pop(key)[1].aclose()


def _safe_error_text(body: bytes, limit: int = 400) -> str:
    """Error message only, with credentials scrubbed. Drops account ids and
    other echoed fields; keeps the error code when the body has one."""
    text = body.decode("utf-8", "replace")
    try:
        data = json.loads(text)
        err = data.get("error", data) if isinstance(data, dict) else data
        if isinstance(err, list) and err and isinstance(err[0], dict):
            err = err[0].get("error", err[0])
        if isinstance(err, dict):
            text = str(err.get("message") or err.get("type") or err.get("status") or err)
            code = err.get("code") or err.get("status")
            if isinstance(code, (str, int)) and str(code) not in text:
                text = f"{code}: {text}"
        else:
            text = str(err)
    except (ValueError, AttributeError):
        pass
    # Scrub before cutting, so a key is never left half-visible at the limit.
    return redact(text)[:limit]


async def _sse_data(resp: httpx.Response) -> AsyncIterator[str | None]:
    """Mark event boundaries with None, including a missing final blank line."""
    async for line in resp.aiter_lines():
        if not line:
            yield None
        elif line.startswith("data:"):
            data = line[5:].strip()
            if data == "[DONE]":
                break
            if data:
                yield data
    yield None


async def sse_json(
    url: str,
    *,
    headers: dict[str, str],
    payload: dict[str, Any],
    timing: StreamTiming | None = None,
    base_url: str = "",
) -> AsyncIterator[dict[str, Any]]:
    """POST `payload` and yield each SSE `data:` JSON object as it arrives."""
    c = client(base_url or _origin(url))
    for attempt in range(2):
        try:
            from ..limits66 import reserve
            await reserve(url,payload)
            async with c.stream("POST", url, headers=headers, json=payload) as resp:
                if timing:
                    timing.mark_headers()
                if resp.status_code >= 400:
                    body = await resp.aread()
                    raise ProviderError(f"HTTP {resp.status_code} from {httpx.URL(url).host}: {_safe_error_text(body)}")
                pending: list[str] = []
                async for data in _sse_data(resp):
                    if data is None:
                        if not pending:
                            continue
                        raw = "\n".join(pending)
                        pending.clear()
                    elif pending:
                        pending.append(data)
                        continue
                    else:
                        # Some compatible servers omit separators between complete objects.
                        raw = data
                    try:
                        event = json.loads(raw)
                    except json.JSONDecodeError as exc:
                        # Only an incomplete first line can continue after a newline.
                        if data is not None and exc.pos == len(raw):
                            pending.append(data)
                        continue
                    if isinstance(event, dict):
                        yield event
                return
        except httpx.ConnectTimeout:
            if attempt == 1:
                raise
            await asyncio.sleep(0.25)


async def post_json(
    url: str, *, headers: dict[str, str], payload: dict[str, Any], base_url: str = "", timeout: float | None = None
) -> dict[str, Any]:
    c = client(base_url or _origin(url))
    for attempt in range(2):
        try:
            from ..limits66 import reserve
            await reserve(url,payload)
            resp = await c.post(url, headers=headers, json=payload, timeout=timeout or DEFAULT_TIMEOUT)
            break
        except httpx.ConnectTimeout:
            if attempt == 1:
                raise
            await asyncio.sleep(0.25)
    if resp.status_code >= 400:
        raise ProviderError(f"HTTP {resp.status_code} from {httpx.URL(url).host}: {_safe_error_text(resp.content)}")
    return resp.json()
