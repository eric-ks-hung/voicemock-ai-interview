# VoiceMock inspection notes

Inspection date: 2026-12-23

These notes record what the current codebase actually does, where it diverges from the README / architecture / contracts, and what to fix first.

| Document | Purpose |
|---|---|
| [findings.md](./findings.md) | Verified observations, with file references |
| [suggestions.md](./suggestions.md) | Prioritized recommendations |

## Snapshot

VoiceMock is a Flutter + FastAPI interview coach. The mobile app records a spoken answer, the API runs Deepgram STT → Groq LLM → Deepgram TTS, and the app plays the interviewer reply.

The product loop is implemented and well covered by unit/widget tests. The largest gaps are local-dev setup, iOS microphone permission, missing abuse controls, incomplete session/TTS privacy, and documentation that overstates what is shipped.

## Highest-priority issues

1. Development base URL is `http://localhost:8000`, so the Android emulator cannot reach the host API.
2. iOS `Info.plist` has no `NSMicrophoneUsageDescription`, so microphone access will fail on iOS.
3. README setup steps mention a root `.env.example` that does not exist, and they tell the Flutter app to use `API_BASE_URL`, which the app never reads.
4. `/turn` has no upload size cap and no request rate limit, despite both being documented.
5. Any valid session token can fetch any cached TTS clip; session delete does not remove that session’s audio.
6. Session TTL cleanup exists in code but is never scheduled.
7. `AppBlocObserver` logs full Bloc state, including `Session.sessionToken`.

Secrets from `services/api/.env` were not copied into these notes.
