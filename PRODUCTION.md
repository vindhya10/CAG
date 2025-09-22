# Production Notes

- Environment
  - Add your settings in `.env` (kept out of git). See `.env.example`.
  - Ensure `SMALLEST_API_KEY` is set for TTS.

- Build and run (prod)
  - `docker compose -f docker-compose.prod.yml up --build -d`
  - App: http://localhost:8000, Client: http://localhost:8080

- What’s included
  - Single-worker Uvicorn without reloader.
  - Redis for session storage and ticket hashes.
  - Nginx serving the static client and proxying WebSocket + TTS endpoints.

- Operational checks
  - Health: `GET /health` (app), `docker logs` for Redis.
  - TTS: `GET /tts/info` then `GET /tts?text=Hello&speed=1.25`.
  - Voices list: `GET /tts/voices` (reads from env vars).

- Git hygiene
  - `.gitignore` and `.dockerignore` exclude virtualenvs, data, IDE files, and secrets.
  - Do not commit `.env` or `docker-data/`.

- Tickets
  - When the agent resolves with action `create_ticket`, a hash is written at `ticket:<session_id>` in Redis.
  - You can inspect via `redis-cli HGETALL ticket:<session_id>`.

- ASR
  - WebSocket at `/ws/asr` converts mic audio (webm/opus) to 16k PCM and transcribes with faster-whisper.
  - The server avoids double-closing sockets to keep logs clean.

- Notes
  - The server runs the multi‑agent path only; legacy/stateful flows have been removed.
  - Client prevents duplicate sends and ensures final summaries are spoken.
