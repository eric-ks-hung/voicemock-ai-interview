"""Client-key and rate-limit dependencies for protected routes."""

from fastapi import Header, HTTPException, Request

from src.security.client_key import client_key_matches
from src.security.rate_limit import get_rate_limiter
from src.settings.config import get_settings


def get_client_ip(request: Request) -> str:
    """Return the client IP restored by local nginx, else the direct peer.

    X-Real-IP is trusted only when the TCP peer is loopback, because uvicorn
    binds to 127.0.0.1 and nginx overwrites that header.
    """
    peer = request.client.host if request.client and request.client.host else ""
    if peer in {"127.0.0.1", "::1"}:
        real_ip = request.headers.get("X-Real-IP")
        if real_ip:
            return real_ip.strip()
    if peer:
        return peer
    return "0.0.0.0"


def _raise_rate_limited(retry_after: int) -> None:
    raise HTTPException(
        status_code=429,
        detail="Too many requests",
        headers={"Retry-After": str(retry_after)},
    )


async def require_client_key(
    request: Request,
    x_client_key: str | None = Header(None, alias="X-Client-Key"),
) -> None:
    """Reject requests that do not present the configured client key."""
    settings = get_settings()
    client_ip = get_client_ip(request)
    limiter = get_rate_limiter()

    if client_key_matches(x_client_key, settings.client_api_key):
        return

    allowed, retry_after = limiter.hit(
        f"failed-key:{client_ip}",
        settings.rate_limit_failed_key_per_minute,
    )
    if not allowed:
        _raise_rate_limited(retry_after)

    raise HTTPException(status_code=401, detail="Invalid client key")


async def rate_limit_session_start(request: Request) -> None:
    """Limit session creation per client IP."""
    settings = get_settings()
    allowed, retry_after = get_rate_limiter().hit(
        f"session-start:{get_client_ip(request)}",
        settings.rate_limit_session_start_per_minute,
    )
    if not allowed:
        _raise_rate_limited(retry_after)


async def rate_limit_turn_ip(request: Request) -> None:
    """Limit turn submissions per client IP."""
    settings = get_settings()
    allowed, retry_after = get_rate_limiter().hit(
        f"turn-ip:{get_client_ip(request)}",
        settings.rate_limit_turn_per_minute_ip,
    )
    if not allowed:
        _raise_rate_limited(retry_after)


def rate_limit_turn_session(session_id: str) -> None:
    """Limit turn submissions per session."""
    settings = get_settings()
    allowed, retry_after = get_rate_limiter().hit(
        f"turn-session:{session_id}",
        settings.rate_limit_turn_per_minute_session,
    )
    if not allowed:
        _raise_rate_limited(retry_after)
