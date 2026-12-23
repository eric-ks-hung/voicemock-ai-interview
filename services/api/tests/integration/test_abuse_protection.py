"""Integration tests for client-key, rate-limit, and docs protections."""

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from src.main import app, create_app
from src.security.rate_limit import get_rate_limiter
from src.services.tts_cache import TTSCache
from src.settings.config import get_settings
from tests.conftest import CLIENT_KEY_HEADERS, TEST_CLIENT_KEY


SESSION_PAYLOAD = {
    "role": "Software Engineer",
    "interview_type": "technical",
    "difficulty": "medium",
    "question_count": 5,
}


@pytest.mark.asyncio
async def test_session_start_requires_client_key():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post("/session/start", json=SESSION_PAYLOAD)

    assert response.status_code == 401
    body = response.json()
    assert body["error"]["code"] == "invalid_client_key"


@pytest.mark.asyncio
async def test_session_start_rejects_wrong_client_key():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/session/start",
            headers={"X-Client-Key": "wrong-key"},
            json=SESSION_PAYLOAD,
        )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_client_key"


@pytest.mark.asyncio
async def test_healthz_does_not_require_client_key():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/healthz")

    assert response.status_code == 200


@pytest.mark.asyncio
async def test_session_start_rate_limit(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_SESSION_START_PER_MINUTE", "2")
    get_settings.cache_clear()
    get_rate_limiter().reset()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        first = await client.post(
            "/session/start", headers=CLIENT_KEY_HEADERS, json=SESSION_PAYLOAD
        )
        second = await client.post(
            "/session/start", headers=CLIENT_KEY_HEADERS, json=SESSION_PAYLOAD
        )
        third = await client.post(
            "/session/start", headers=CLIENT_KEY_HEADERS, json=SESSION_PAYLOAD
        )

    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429
    assert third.json()["error"]["code"] == "rate_limited"
    assert third.headers.get("Retry-After")


def test_docs_disabled_when_debug_false(monkeypatch):
    monkeypatch.setenv("DEBUG", "false")
    monkeypatch.setenv("CLIENT_API_KEY", TEST_CLIENT_KEY)
    get_settings.cache_clear()

    production_app = create_app()
    with TestClient(production_app) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/redoc").status_code == 404
        assert client.get("/openapi.json").status_code == 404
        assert client.get("/healthz").status_code == 200


def test_startup_fails_closed_without_client_key(monkeypatch):
    monkeypatch.setenv("DEBUG", "false")
    monkeypatch.setenv("CLIENT_API_KEY", "")
    get_settings.cache_clear()

    production_app = create_app()
    with pytest.raises(RuntimeError, match="CLIENT_API_KEY"):
        with TestClient(production_app):
            pass


def test_client_ip_trusts_x_real_ip_only_from_loopback():
    from starlette.requests import Request

    from src.api.dependencies.abuse import get_client_ip

    loopback = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [(b"x-real-ip", b"203.0.113.10")],
            "client": ("127.0.0.1", 12345),
        }
    )
    remote = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [(b"x-real-ip", b"203.0.113.10")],
            "client": ("198.51.100.20", 12345),
        }
    )

    assert get_client_ip(loopback) == "203.0.113.10"
    assert get_client_ip(remote) == "198.51.100.20"


def test_tts_cache_hides_audio_from_other_sessions():
    cache = TTSCache(ttl_seconds=300)
    cache.store("req-1", b"audio-bytes", "session-a")

    assert cache.get("req-1", session_id="session-a") == b"audio-bytes"
    assert cache.get("req-1", session_id="session-b") is None


@pytest.mark.asyncio
async def test_turn_rejects_oversized_transcript():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        start = await client.post(
            "/session/start", headers=CLIENT_KEY_HEADERS, json=SESSION_PAYLOAD
        )
        session = start.json()["data"]
        response = await client.post(
            "/turn",
            headers={
                **CLIENT_KEY_HEADERS,
                "Authorization": f"Bearer {session['session_token']}",
            },
            data={
                "session_id": session["session_id"],
                "transcript": "x" * 8001,
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["error"]["code"] == "transcript_too_long"


@pytest.mark.asyncio
async def test_turn_rejects_oversized_audio():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        start = await client.post(
            "/session/start", headers=CLIENT_KEY_HEADERS, json=SESSION_PAYLOAD
        )
        session = start.json()["data"]
        response = await client.post(
            "/turn",
            headers={
                **CLIENT_KEY_HEADERS,
                "Authorization": f"Bearer {session['session_token']}",
            },
            data={"session_id": session["session_id"]},
            files={"audio": ("big.webm", b"a" * (10 * 1024 * 1024 + 1), "audio/webm")},
        )

    body = response.json()
    assert body["error"]["code"] == "file_too_large"


@pytest.mark.asyncio
async def test_turn_persists_incremented_turn_count_and_blocks_completed_session():
    from unittest.mock import patch

    from src.api.dependencies.shared_services import get_session_store
    from src.services.orchestrator import TurnResult

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        start = await client.post(
            "/session/start",
            headers=CLIENT_KEY_HEADERS,
            json={**SESSION_PAYLOAD, "question_count": 1},
        )
        session = start.json()["data"]
        store = get_session_store()

        async def fake_process_turn(audio_bytes, mime_type, session_obj, **kwargs):
            session_obj.turn_count += 1
            return TurnResult(
                transcript="hello",
                timings={"total_ms": 1.0},
                assistant_text="next",
                tts_audio_url=None,
            )

        with patch("src.api.routes.turn.process_turn", new=fake_process_turn):
            first = await client.post(
                "/turn",
                headers={
                    **CLIENT_KEY_HEADERS,
                    "Authorization": f"Bearer {session['session_token']}",
                },
                data={
                    "session_id": session["session_id"],
                    "transcript": "hello",
                },
            )
            stored = store.get_session(session["session_id"])
            second = await client.post(
                "/turn",
                headers={
                    **CLIENT_KEY_HEADERS,
                    "Authorization": f"Bearer {session['session_token']}",
                },
                data={
                    "session_id": session["session_id"],
                    "transcript": "again",
                },
            )

    assert first.status_code == 200
    assert first.json()["error"] is None
    assert stored is not None
    assert stored.turn_count == 1
    assert stored.status == "completed"
    assert second.json()["error"]["code"] == "session_complete"
