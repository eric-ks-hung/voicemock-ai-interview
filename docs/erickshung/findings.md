# Inspection findings

Inspection date: 2026-12-23  
Scope: repository at `voicemock-ai-interview` (Flutter app, FastAPI backend, docs, CI)

## 1. What the project is

VoiceMock is a voice-first mock interview product:

```
Hold to talk → POST /turn → Deepgram STT → Groq LLM → Deepgram TTS
→ GET /tts/{request_id} → playback → next question
```

| Layer | Location | Stack |
|---|---|---|
| Mobile | `apps/mobile` | Flutter 3.35, `flutter_bloc`, `go_router`, Dio, `record`, `just_audio` |
| API | `services/api` | FastAPI, in-memory sessions, Deepgram, Groq |
| Contracts | `contracts/` | Envelope, headers, stages, error codes |
| Docs | `docs/` | PRD, architecture, UX, error taxonomy |

The backend is guest-only. There is no database. Sessions and TTS audio live in process memory, so the architecture correctly assumes a single API instance.

## 2. What works well

- The interview state machine is explicit and guarded: Ready → Recording → Uploading → Transcribing → TranscriptReview → Thinking → Speaking, plus Error and SessionComplete.
- Audio interruption handling exists for recording cancel and TTS pause.
- Error recovery includes Retry / Re-record / Cancel and a request ID.
- Session tokens are signed with `itsdangerous` and stored in `FlutterSecureStorage`.
- JSON responses use a consistent `{ data, error, request_id }` envelope.
- Provider failures are mapped to stage-aware codes (`stt_*`, `llm_*`, `tts_*`).
- Backend unit tests cover tokens, store, cache, providers, orchestrator, and routes.
- Mobile tests cover the interview Cubit, many widgets, audio services, and settings delete.
- `.env` is gitignored. `.dockerignore` excludes secrets.
- Docker binds `0.0.0.0:$PORT`, which is Render-compatible.

## 3. Local setup and configuration

### 3.1 Required secrets

The API needs:

| Variable | Role |
|---|---|
| `SECRET_KEY` | Signs session tokens |
| `GROQ_API_KEY` | LLM |
| `DEEPGRAM_API_KEY` | STT and TTS |

These belong in `services/api/.env`. The Flutter app does not take Groq or Deepgram keys.

`Settings` allows empty provider keys at startup (`services/api/src/settings/config.py`). Missing keys fail later, on the first `/turn`.

`SECRET_KEY` only requires `min_length=1`. The example file asks for 32 characters; the code does not.

### 3.2 README setup drift

`README.md` says to create a root `.env` from `.env.example` and to set `API_BASE_URL=http://10.0.2.2:8000`.

Verified:

- The only example file is `services/api/.env.example`.
- There is no root `.env.example`.
- The Flutter app never reads `.env` or `API_BASE_URL`.
- Development URL is hardcoded in `apps/mobile/lib/core/config/environment.dart`.

### 3.3 Development URL bugs

```5:7:apps/mobile/lib/core/config/environment.dart
  /// Android emulator uses 10.0.2.2 to access host machine's localhost.
  /// Development environment (local backend).
  static const String development = 'http://localhost:8000';
```

- Comment documents `10.0.2.2`; the value is `localhost`.
- Android debug cleartext config allows `localhost`, `127.0.0.1`, and `10.0.2.2`, but the app never uses `10.0.2.2`.
- `InterviewCubit` defaults `apiBaseUrl` to `http://localhost:8080` (`interview_cubit.dart` line 32). Production wiring passes the real client URL, but tests and any missed constructor call hit the wrong port.
- Staging and production URLs are hardcoded Render hosts. There is no `--dart-define` override.

### 3.4 iOS / macOS microphone permission

`apps/mobile/ios/Runner/Info.plist` has no `NSMicrophoneUsageDescription`.  
`apps/mobile/macos/Runner/Info.plist` also has no microphone usage string.

Android declares `RECORD_AUDIO`. iOS will refuse or terminate the mic request without the usage description.

iOS also has no App Transport Security exception for local HTTP, so a physical iPhone talking to a local API over HTTP is likely to fail.

## 4. Backend findings

### 4.1 Request flow

| Endpoint | Auth | Notes |
|---|---|---|
| `GET /healthz` | None | Returns `{ status: "ok" }` only |
| `POST /session/start` | None | Creates in-memory session, returns token + opening prompt |
| `POST /turn` | Bearer | STT (or transcript retry) → safety → LLM → TTS |
| `GET /tts/{request_id}` | Bearer | Returns cached `audio/mpeg` |
| `DELETE /session/{session_id}` | Bearer | Deletes session; TTS cleanup is only expired entries |

Opening prompt is text-only. The first spoken interviewer audio happens after the first user turn.

### 4.2 `/turn` returns HTTP 200 for errors

Auth failures, missing sessions, invalid audio, and pipeline errors on `/turn` return `ApiEnvelope` with HTTP 200. Tests lock this in (`test_turn_route.py`).

`/tts` and `DELETE /session` use real 401/404 statuses. The error taxonomy and `/turn` docstring claim 401/403/404/413/429.

The Flutter client currently keys off the envelope, so the app still works. Other clients, proxies, and monitoring that key off status codes will not.

### 4.3 Auth and CORS drift

Implementation uses `Authorization: Bearer <token>`.

`contracts/api/headers.md` still documents `X-Session-Token`, old request fields (`job_type`, `focus_area`, `token`), and CORS allow-headers that omit `Authorization`.

`services/api/src/main.py`:

- `allow_origins=["*"]` with `allow_credentials=True`
- `allow_headers=["Content-Type", "X-Session-Token"]` — `Authorization` is not listed
- TODO already notes that production origins should be restricted

Browser clients sending `Authorization` can fail CORS preflight even though the native Flutter app does not.

### 4.4 TTS access is not session-scoped

`GET /tts/{request_id}` verifies that the token is valid. It does not check that the cached audio belongs to that token’s session (`tts.py` lines 139–159).

Any active session can fetch another session’s interviewer audio if it knows or guesses the `request_id`. Request IDs are UUIDs, so this is not trivial, but it is still an authorization gap.

### 4.5 Session TTL is not enforced at runtime

`SessionStore.cleanup_expired_sessions()` exists and is unit-tested. Nothing in `main.py` lifespan or the routes calls it.

`get_session()` also does not reject idle sessions. Practical expiry today is token `max_age` (`session_ttl_minutes * 60`). After the token expires, the in-memory session record can still sit in the process until restart.

### 4.6 Delete does not purge session audio

`DELETE /session/{id}` schedules `tts_cache.cleanup()`, which only drops expired cache entries (`tts_cache.py`). Unexpired TTS for that session remains fetchable until the 5-minute TTL.

Completed sessions are marked `status="completed"` but `/turn` does not reject further turns.

### 4.7 Documented abuse controls are missing

README, architecture, and contracts describe:

- `slowapi` rate limiting on `/turn` and `/tts`
- payload / file-size limits (`file_too_large`, HTTP 413)

Verified:

- `slowapi` is not in `requirements.txt`
- `/turn` reads the entire upload into memory with no size or duration cap (`turn.py` line 167)
- `file_too_large` appears in comments and model examples only

This is the main cost and denial-of-service gap.

### 4.8 Observability is mostly a stub

`services/api/src/observability/` contains only `__init__.py`. Request IDs are implemented in `main.py`. There is no structured logging setup, redaction module, metrics, or OpenTelemetry wiring.

README claims:

- transcript logging disabled by default
- logs scanned against a PII allowlist
- health check includes diagnostic metadata
- rate limiting via slowapi

Those claims are not implemented.

Success-path turn logs currently include timings and `session_id`, not raw audio. Validation errors can still echo submitted field details back to the client (`main.py` line 110).

### 4.9 Other backend gaps

- `domain/stages.py` uses a different stage vocabulary than API errors (`upload|stt|llm|tts|unknown`).
- Architecture lists `turn_state.py`, `rate_limit.py`, and observability modules that are not present.
- Architecture start command is `uvicorn main:app`; Docker correctly uses `src.main:app`.
- `python-multipart` is pinned to `0.0.20`; architecture says `0.0.22`.
- Deepgram calls use `httpx`, which is listed under testing in `requirements.txt`. It works because the test extras are installed in the same file, but the grouping is misleading.
- Integration tests cover health, session start, and some global errors. There is no integration test for `/turn` → `/tts`.
- `test_422_returns_envelope` in `tests/integration/test_global_exceptions.py` is a stub (`pass`).
- API CI runs pytest only: no lint, typecheck, or Docker build.
- Safety filter is a small regex list (profanity, explicit threats, PII solicitation). It is useful as a first pass and easy to bypass.

## 5. Mobile findings

### 5.1 Architecture

Flavors: development, staging, production.  
Routing: `/`, `/permission`, `/interview`, `/diagnostics`, `/settings`.

`SetupPage` creates a second `SessionRepositoryImpl` that shadows the app-level repository. Settings uses the app-level instance. Both talk to the same storage APIs, but the duplication is easy to break.

`SetupPage.routeName` is `/setup`; the router home path is `/`. `InterviewPage.route()` still builds a `MaterialPageRoute` even though navigation uses `go_router`.

### 5.2 Interview pipeline UX vs reality

The backend already finishes STT, LLM, and TTS before `/turn` returns. The Cubit then emits Transcribing after the response arrives (`interview_cubit.dart` lines 1184–1197). The stepper therefore shows stages that already completed.

After transcript accept, if `assistantText` is null and the session is not complete, the Cubit emits Thinking and stops (`interview_cubit.dart` lines 343–350). That is a stuck-state risk.

`InterviewCubit.close()` does not stop the recorder or player. `InterviewPage.dispose()` does. Fast pops can race.

Backgrounding cancels recording. It does not pause TTS.

### 5.3 Recording format is undocumented in code

`RecordingService` comments claim AAC 44.1 kHz / 128 kbps. The implementation uses `const RecordConfig()` and relies on package defaults.

### 5.4 Settings and session persistence

Sessions are saved locally after start and used by Settings delete. There is no resume-interview flow.

Delete success handling:

```97:106:apps/mobile/lib/features/settings/presentation/view/settings_page.dart
      (deleted) {
        setState(() {
          _isDeleting = false;
          if (deleted) {
            _storedSession = null;
          }
        });
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Session data deleted.')),
        );
```

The snackbar always says the session was deleted, even when `deleted` is false.

Profile, interview preferences, and history tiles show “coming soon”.

Settings diagnostics looks up `InterviewCubit` in context. Settings is opened from Setup, so that cubit is usually absent. In-interview diagnostics still works from the interview screen.

### 5.5 Timeouts

Default Dio timeouts are 10 seconds. Multipart `/turn` raises receive timeout to 60 seconds. Backend stage timeouts default to 30 seconds each for STT, LLM, and TTS, plus a possible summary LLM call on the last turn. A slow provider path can exceed 60 seconds and surface as a client timeout even if the server is still working.

### 5.6 Privacy and logging

Strengths:

- Token in secure storage
- Mic rationale UI
- Debug-only Android cleartext
- HTTP interceptor logs method and URI, not bodies

Problems:

- `Session` includes `sessionToken` in Equatable `props`
- `AppBlocObserver` logs every Bloc change (`bootstrap.dart`)
- A `SessionSuccess` transition can write the token to device logs
- Logging is not flavor-gated
- `core/logging/logging.dart` is an empty stub
- `_LoggingInterceptor` comment says it redacts sensitive data; it does not need to, because it never logs headers, but the comment is inaccurate
- Temp `.m4a` files can remain if the process dies mid-upload

### 5.7 Docs and leftover template content

- `apps/mobile/README.md` still documents Very Good Counter l10n examples.
- README says the app works on iOS, Android, Web, and Windows. The voice path is mobile-first; iOS is currently blocked by the missing mic usage string.
- `HoldToTalkButton` is tested but production UI uses `RecordingZone`.

## 6. Documentation vs implementation

| Claim | Reality |
|---|---|
| Rate limiting with slowapi | Not implemented |
| Payload size limits | Not implemented |
| Health check + diagnostic metadata | `{ status: "ok" }` only |
| Observability package | Empty stub |
| Root `.env.example` and Flutter `API_BASE_URL` | Not present / unused |
| Android emulator `10.0.2.2` | Comment only; code uses localhost |
| Contract auth header `X-Session-Token` | Code uses Bearer |
| Error `request_id` inside `error` (README sample) | `request_id` is on the envelope |
| HTTPS everywhere | Local development is HTTP |
| Raw audio never stored | True on the happy path; temp files and TTS cache still exist briefly |

## 7. Test and CI gaps

Present and useful:

- Backend unit tests for the pipeline and routes
- Mobile Cubit, widget, repository, and audio tests

Missing or weak:

- End-to-end session → turn → TTS
- CORS / Authorization preflight
- Upload size and rate-limit behavior
- TTS cross-session access
- Completed-session rejection
- Settings delete snackbar when `deleted == false`
- Flavor / base URL selection
- Real microphone permission mapping
- `RecordingZone` widget coverage
- API lint / typecheck / Docker build in CI

## 8. Security summary

| Item | Status |
|---|---|
| Vendor keys stay on the server | Yes |
| Session token signing | Yes |
| Token in secure storage | Yes |
| Token in Bloc logs | Risk |
| CORS locked down | No |
| Rate limit / upload cap | No |
| TTS bound to owning session | No |
| Session delete removes audio | No |
| iOS mic permission string | Missing |
| `.env` committed | No, gitignored |

This is a coherent MVP with a real voice loop. It is not yet production-hardened, and several README security claims are ahead of the code.
