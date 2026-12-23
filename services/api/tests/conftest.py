"""Pytest configuration for API tests."""

import os
import pytest

# Set test environment variables before importing any application code
os.environ.setdefault("SECRET_KEY", "test-secret-key-do-not-use-in-production-32chars")
os.environ.setdefault("SESSION_TTL_MINUTES", "60")
os.environ["CLIENT_API_KEY"] = "test-client-key-do-not-use-in-production"
os.environ.setdefault("DEBUG", "true")

TEST_CLIENT_KEY = os.environ["CLIENT_API_KEY"]
CLIENT_KEY_HEADERS = {"X-Client-Key": TEST_CLIENT_KEY}


@pytest.fixture
def secret_key() -> str:
    """Provide test secret key."""
    return "test-secret-key-do-not-use-in-production-32chars"


@pytest.fixture
def session_ttl_minutes() -> int:
    """Provide test session TTL."""
    return 60


@pytest.fixture
def client_key_headers() -> dict[str, str]:
    """Headers carrying the dummy client key."""
    return dict(CLIENT_KEY_HEADERS)


@pytest.fixture(autouse=True)
def reset_abuse_controls():
    """Keep rate-limit state and cached settings isolated between tests."""
    from src.security.rate_limit import get_rate_limiter
    from src.settings.config import get_settings

    get_settings.cache_clear()
    get_rate_limiter().reset()
    yield
    get_rate_limiter().reset()
    get_settings.cache_clear()
