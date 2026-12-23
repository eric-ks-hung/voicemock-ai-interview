# Suggestions

Inspection date: 2026-12-23

Work in this order if the goal is a reliable local demo first, then a safer deployable MVP.

## P0 — Make the app runnable

1. **Fix the development API URL**
   - Android emulator: `http://10.0.2.2:8000`
   - iOS simulator / desktop: `http://localhost:8000`
   - Physical device: host LAN IP, via `--dart-define=API_BASE_URL=...`
   - Change `InterviewCubit` default from port `8080` to `8000`

2. **Add microphone usage strings**
   - iOS `Info.plist`: `NSMicrophoneUsageDescription`
   - macOS `Info.plist`: the same, if macOS recording is supported
   - Add an iOS ATS exception only for local HTTP development

3. **Repair setup docs**
   - Point README at `services/api/.env.example`
   - Remove the unused root `.env` / `API_BASE_URL` instructions, or actually wire dart-define
   - Document `SECRET_KEY`, `GROQ_API_KEY`, and `DEEPGRAM_API_KEY`

4. **Fail fast on missing API config**
   - Require non-empty `SECRET_KEY` (32+ chars), `GROQ_API_KEY`, and `DEEPGRAM_API_KEY` at process start
   - Keep tests injecting dummy values

## P1 — Close security and privacy holes

5. **Bind TTS to the owning session**
   - Store `{session_id, audio, timestamp}` in `TTSCache`
   - Reject fetch if the Bearer token’s session does not own that `request_id`

6. **Make session delete actually delete**
   - Drop that session’s TTS entries immediately
   - Reject `/turn` after `status == "completed"`

7. **Enforce session TTL**
   - Call `cleanup_expired_sessions()` on an interval from app lifespan
   - Also reject idle sessions in `get_session()`

8. **Add abuse controls**
   - Cap upload size and duration on `/turn`
   - Rate-limit `/turn` and `/tts` (`slowapi` or equivalent)
   - Return 413 / 429 as documented

9. **Stop logging session tokens**
   - Remove `sessionToken` from `Session.props`, or redact it in `AppBlocObserver`
   - Gate verbose Bloc/HTTP logs to debug flavors

10. **Tighten CORS**
    - Allow `Authorization`
    - Do not combine `allow_credentials=True` with `allow_origins=["*"]`
    - Restrict origins in staging/production

## P2 — Align API behavior with contracts

11. **Return real HTTP statuses from `/turn`**
    - 401 invalid token, 404 missing session, 413 too large, 429 rate limited, 5xx provider errors
    - Keep the envelope body
    - Update tests that currently assert HTTP 200 for errors
    - Confirm the Flutter client still handles both status and envelope

12. **Update stale contracts and README**
    - `contracts/api/headers.md`: Bearer, current session-start fields
    - Error samples: `request_id` lives on the envelope
    - Health endpoint description
    - Remove unimplemented security claims, or implement them
    - Replace Counter leftover text in `apps/mobile/README.md`

13. **Startup and deploy hygiene**
    - Add a Docker `HEALTHCHECK` against `/healthz`
    - Keep a single Uvicorn worker while state is in memory
    - Document that restart drops sessions
    - Add API lint and a Docker build to CI

## P3 — Product and code quality

14. **Fix the delete snackbar** so failure / `deleted == false` is not shown as success.

15. **Handle null `assistantText` after accept** so the interview cannot stick in Thinking.

16. **Make pipeline UI honest**
    - Either stream stage progress from the server
    - Or show one “Processing” state until `/turn` returns

17. **Set explicit `RecordConfig`** (AAC, sample rate, bit rate) so the comment, tests, and runtime match.

18. **Raise `/turn` client timeout** above the sum of backend stage timeouts, or add a dedicated turn timeout.

19. **Clean up DI and dead paths**
    - One `SessionRepository` provider
    - Remove unused `/setup` route name and `InterviewPage.route()`
    - Either resume a stored session or stop implying that persistence is for resume
    - Hide or implement Settings “coming soon” tiles
    - Make Settings diagnostics reachable without an `InterviewCubit`

20. **Fill observability only as far as needed**
    - Structured logs with `request_id`
    - No transcript/audio in default logs
    - Optional provider health on a separate diagnostics endpoint, not on liveness `/healthz`

21. **Tests worth adding next**
    - `/turn` then `/tts` integration
    - TTS ownership
    - Upload too large
    - CORS preflight with `Authorization`
    - Flavor base URL
    - Delete snackbar when delete returns false

## Suggested first patch set

If only a small batch is done:

1. Development URL + iOS mic string + README env instructions  
2. TTS session binding + delete cleanup + TTL sweep  
3. Upload cap + rate limit  
4. Stop logging `sessionToken`

That sequence unblocks local use, then closes the most important privacy and cost gaps.
