"""Shared client-key verification for the companion mobile app."""

import hashlib
import hmac


def hash_client_key(value: str) -> bytes:
    """Return a SHA-256 digest so key length is not leaked by comparison."""
    return hashlib.sha256(value.encode("utf-8")).digest()


def client_key_matches(provided: str | None, expected: str) -> bool:
    """Return True when the provided key matches the configured key."""
    if not provided or not expected:
        return False
    return hmac.compare_digest(hash_client_key(provided), hash_client_key(expected))
