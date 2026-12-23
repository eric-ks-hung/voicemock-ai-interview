"""Turn submission route - POST /turn endpoint."""

import logging
import time
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile, Header

from src.api.dependencies import RequestContext, get_request_context
from src.api.dependencies.abuse import (
    rate_limit_turn_ip,
    rate_limit_turn_session,
    require_client_key,
)
from src.api.dependencies.shared_services import (
    get_session_store,
    get_token_service,
    get_tts_cache,
    get_safety_filter,
)
from src.api.models import (
    TurnResponseData,
    TurnResponse,
    ApiEnvelope,
    ApiError,
)
from src.domain.session_state import TurnRecord
from src.services import process_turn, TurnProcessingError, TTSCache, SafetyFilter
from src.security import SessionTokenService
from src.services import SessionStore
from src.settings.config import get_settings


router = APIRouter(tags=["Turn Management"])


@router.post(
    "",
    response_model=TurnResponse,
    status_code=200,
    summary="Submit a turn (audio answer)",
    description="Upload audio answer to be transcribed and processed through the interview pipeline.",
)
async def submit_turn(
    request: Request,
    audio: UploadFile | None = File(
        None, description="Recorded audio file (optional if transcript provided)"
    ),
    transcript: str | None = Form(
        None, description="Existing transcript (optional, for LLM retry)"
    ),
    session_id: str = Form(..., description="Active session ID"),
    authorization: str = Header(..., alias="Authorization"),
    ctx: RequestContext = Depends(get_request_context),
    session_store: SessionStore = Depends(get_session_store),
    token_service: SessionTokenService = Depends(get_token_service),
    tts_cache: TTSCache = Depends(get_tts_cache),
    safety_filter: SafetyFilter = Depends(get_safety_filter),
    _: None = Depends(require_client_key),
    __: None = Depends(rate_limit_turn_ip),
) -> TurnResponse:
    """
    Submit a turn (audio answer) for processing.

    **Multipart Form Data:**
    - `audio`: Recorded audio file (optional if transcript provided)
    - `transcript`: Existing transcript (optional, for LLM retry)
    - `session_id`: Active session ID (required)

    **Headers:**
    - `Authorization`: Bearer token for session authentication (required)

    **Response:**
    - `transcript`: Speech-to-text transcription of the answer
    - `assistant_text`: LLM-generated follow-up question or closing acknowledgment
    - `tts_audio_url`: URL for TTS audio (null in this story)
    - `timings`: Stage-wise processing timings
    - `is_complete`: Whether this was the final turn (session complete)
    - `question_number`: Current question number (1-indexed)
    - `total_questions`: Total configured questions for the session

    **Errors:**
    - 401: Invalid or expired session token
    - 403: Session ID mismatch with token
    - 404: Session not found
    - 422: Missing audio file, empty audio, or invalid audio format
    - 500: STT processing error (with stage and retryable flag)
    """
    upload_start = time.perf_counter()

    # Extract Bearer token
    if not authorization.startswith("Bearer "):
        return ApiEnvelope(
            data=None,
            error=ApiError(
                stage="upload",
                code="invalid_token",
                message_safe="Invalid authorization header format",
                retryable=False,
            ),
            request_id=ctx.request_id,
        )

    token = authorization[7:]  # Remove "Bearer " prefix

    # Verify token
    token_session_id = token_service.verify_token(token)
    if token_session_id is None:
        return ApiEnvelope(
            data=None,
            error=ApiError(
                stage="upload",
                code="invalid_token",
                message_safe="Session token is invalid or expired",
                retryable=False,
            ),
            request_id=ctx.request_id,
        )

    # Validate session_id matches token
    if token_session_id != session_id:
        return ApiEnvelope(
            data=None,
            error=ApiError(
                stage="upload",
                code="session_id_mismatch",
                message_safe="Session ID does not match token",
                retryable=False,
            ),
            request_id=ctx.request_id,
        )

    # Validate session exists and is active
    session = session_store.get_session(session_id)
    if session is None:
        return ApiEnvelope(
            data=None,
            error=ApiError(
                stage="upload",
                code="session_not_found",
                message_safe="Session not found or expired",
                retryable=False,
            ),
            request_id=ctx.request_id,
        )

    if session.status == "completed" or session.turn_count >= session.question_count:
        return ApiEnvelope(
            data=None,
            error=ApiError(
                stage="upload",
                code="session_complete",
                message_safe="This interview session is already complete",
                retryable=False,
            ),
            request_id=ctx.request_id,
        )

    rate_limit_turn_session(session_id)
    settings = get_settings()

    # Validate input: either audio or transcript is required
    if not audio and not transcript:
        return ApiEnvelope(
            data=None,
            error=ApiError(
                stage="upload",
                code="missing_input",
                message_safe="Either audio file or transcript is required",
                retryable=False,
            ),
            request_id=ctx.request_id,
        )

    if transcript is not None and len(transcript) > settings.max_transcript_chars:
        return ApiEnvelope(
            data=None,
            error=ApiError(
                stage="upload",
                code="transcript_too_long",
                message_safe="Transcript exceeds the maximum allowed length",
                retryable=False,
                details={"max_chars": settings.max_transcript_chars},
            ),
            request_id=ctx.request_id,
        )

    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            # Multipart framing adds overhead, so allow 1 MiB above the audio cap.
            # nginx already rejects VoiceMock bodies larger than 12 MiB.
            if int(content_length) > settings.max_audio_bytes + (1024 * 1024):
                return ApiEnvelope(
                    data=None,
                    error=ApiError(
                        stage="upload",
                        code="file_too_large",
                        message_safe="The uploaded file exceeds the size limit",
                        retryable=False,
                        details={"max_size_mb": 10},
                    ),
                    request_id=ctx.request_id,
                )
        except ValueError:
            pass

    # Validate audio file if provided
    audio_bytes = None
    content_type = None

    if audio:
        if not audio.content_type or not audio.content_type.startswith("audio/"):
            return ApiEnvelope(
                data=None,
                error=ApiError(
                    stage="upload",
                    code="invalid_audio",
                    message_safe="Audio file must have audio/* MIME type",
                    retryable=False,
                ),
                request_id=ctx.request_id,
            )

        # Read audio bytes
        audio_bytes = await audio.read()
        if len(audio_bytes) == 0:
            return ApiEnvelope(
                data=None,
                error=ApiError(
                    stage="upload",
                    code="invalid_audio",
                    message_safe="Audio file is empty",
                    retryable=False,
                ),
                request_id=ctx.request_id,
            )
        if len(audio_bytes) > settings.max_audio_bytes:
            return ApiEnvelope(
                data=None,
                error=ApiError(
                    stage="upload",
                    code="file_too_large",
                    message_safe="The uploaded file exceeds the size limit",
                    retryable=False,
                    details={"max_size_mb": 10},
                ),
                request_id=ctx.request_id,
            )
        content_type = audio.content_type

    upload_end = time.perf_counter()
    upload_ms = (upload_end - upload_start) * 1000

    # Process turn through orchestrator
    try:
        result = await process_turn(
            audio_bytes,
            content_type,
            session,
            role=session.role,
            interview_type=session.interview_type,
            difficulty=session.difficulty,
            asked_questions=session.asked_questions,
            turn_history=[
                {
                    "turn_number": turn.turn_number,
                    "transcript": turn.transcript,
                    "assistant_text": turn.assistant_text,
                    "coaching_feedback": turn.coaching_feedback,
                }
                for turn in session.turn_history
            ],
            question_count=session.question_count,
            tts_cache=tts_cache,
            safety_filter=safety_filter,
            transcript=transcript,
            request_id=ctx.request_id,
        )

        # Update asked_questions list
        new_asked_questions = list(session.asked_questions)
        if result.assistant_text:
            new_asked_questions.append(result.assistant_text)

        new_turn_history = list(session.turn_history)
        new_turn_history.append(
            TurnRecord(
                turn_number=session.turn_count,
                transcript=result.transcript,
                assistant_text=result.assistant_text or "",
                coaching_feedback=(
                    result.coaching_feedback.model_dump()
                    if result.coaching_feedback is not None
                    else None
                ),
            )
        )

        # Detect session completion using the mutated session copy
        is_complete = session.turn_count >= session.question_count
        new_status = "completed" if is_complete else session.status

        # Save session state changes, including the incremented turn_count
        session_store.update_session(
            session_id,
            turn_count=session.turn_count,
            last_activity_at=session.last_activity_at,
            asked_questions=new_asked_questions,
            turn_history=new_turn_history,
            status=new_status,
        )

        # Add upload timing to result timings
        result.timings["upload_ms"] = upload_ms

        # Log structured timing data
        logging.info(
            "Turn processed successfully",
            extra={
                "request_id": ctx.request_id,
                "session_id": session_id,
                "turn_number": session.turn_count,
                "timings": result.timings,
            },
        )

        # Build response data
        turn_data = TurnResponseData(
            transcript=result.transcript,
            assistant_text=result.assistant_text,
            tts_audio_url=result.tts_audio_url,
            coaching_feedback=result.coaching_feedback,
            session_summary=result.session_summary,
            timings=result.timings,
            is_complete=is_complete,
            question_number=session.turn_count,
            total_questions=session.question_count,
        )

        return ApiEnvelope(
            data=turn_data,
            error=None,
            request_id=ctx.request_id,
        )

    except TurnProcessingError as e:
        # Return stage-aware error response
        return ApiEnvelope(
            data=None,
            error=ApiError(
                stage=e.stage,
                code=e.code,
                message_safe=e.message_safe,
                retryable=e.retryable,
            ),
            request_id=ctx.request_id,
        )
