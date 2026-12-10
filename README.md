# Rubaru

**Rubaru** — random video chat for verified college students. Match instantly with students from campuses across India. Chat, video call, skip anytime. College email only — no bots, no fakes, no creeps.

Built with React, FastAPI, MongoDB, Redis, Socket.IO, and WebRTC. (The prototype was developed under the code name *CampusLink*; user-facing and API identity is now Rubaru. REST paths and Socket.IO event names are unchanged.)

## Call Features

- Random matching by college, network, or cross-college, with an Omegle-style **Next** button that skips straight into the next match (the skipped peer is auto-requeued too).
- **Screen sharing** on desktop browsers (WebRTC `replaceTrack`, no renegotiation; Daily screen tracks on the fallback provider).
- STUN-first connectivity with an automatic recovery ladder: ICE restart → TURN-only relay rebuild → Daily managed fallback, so strict campus NATs/firewalls still connect.
- Live connection-quality badge (RTT + packet loss via `getStats`) and relay indicator.
- In-call chat with unread counters, AI ice breakers, friend calls, block/report safety tools.

## Local Run

Backend:

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn server:app --host 0.0.0.0 --port 8001 --reload
```

Frontend:

```powershell
cd frontend
npm install
npm start
```

The "Continue with Google" button uses Emergent's hosted OAuth and is hidden unless `REACT_APP_ENABLE_GOOGLE_OAUTH=true` is set in `frontend/.env` (the backend `/api/auth/google/callback` route is unchanged). The placeholder signup domains `test.edu.in` and `college.ac.in` are only accepted when `APP_ENV=development`.

## Repository Layout

- `backend/server.py` — FastAPI + python-socketio ASGI app (34 REST routes, 13 Socket.IO events, MongoDB via Motor, Redis queues and pub/sub).
- `backend/tests/` — pytest suite (`test_rubaru_unit_and_api.py`), test fixtures, loopback STUN/TURN responder and `benchmark_metrics.py`.
- `frontend/src/App.js` — React 18 single-page client (WebRTC call lifecycle, recovery ladder, network test, dashboard); `App.test.js` holds the Jest tests.
- `e2e/` — two-browser WebRTC test with headless Chromium (see `e2e/README.md`).
- `test_reports/` — recorded results: `phase1_metrics.json` (benchmarks) and `e2e_browser_call.json` (browser run).
- `BTech_Proj_Report_Format/` — IIIT Lucknow B.Tech mini-project LaTeX report sources and verification script.
- `render.yaml` — Render Blueprint (API, static site, Key Value).

## Tests and Benchmarks

Backend unit + API tests, 146 tests (offline: in-memory MongoDB via `mongomock-motor`, server.py's in-memory Redis fallbacks, stubbed Resend, loopback STUN/TURN responder, and end-to-end Socket.IO signaling tests against the app served by uvicorn on `127.0.0.1`; the real-Redis tests, including a 40-user concurrent matchmaking test, run only if `redis-server` is on `PATH`):

```powershell
cd backend
pip install -r requirements-dev.txt
python -m pytest tests -v
```

Phase 1 benchmarks (writes measured metrics to `test_reports/phase1_metrics.json`):

```powershell
cd backend
python tests/benchmark_metrics.py
```

Frontend tests (19), lint, and production build:

```powershell
cd frontend
npm test -- --watchAll=false
npx eslint src --ext .js,.jsx
npm run build
```

Two-browser end-to-end call (Linux/macOS shell; builds the frontend, starts the backend with an in-memory database, and writes `test_reports/e2e_browser_call.json`):

```bash
e2e/run.sh 15
```

## Same-Network Testing

1. Start the backend on `0.0.0.0:8001`.
2. Start the frontend with `HOST=0.0.0.0`.
3. Open the app from another device using `http://<your-laptop-ip>:3000`.
4. The frontend now defaults to `http://<current-browser-host>:8001`, so LAN clients no longer point back to their own `localhost`.
5. Same-network matching is derived from the request IP and, when the browser exposes it, a hashed local subnet fingerprint.

Important:

- For real camera/microphone access on mobile browsers, use HTTPS in anything beyond simple localhost desktop testing.
- STUN-only WebRTC is fine on the same LAN, but production internet calling should use a TURN relay.
- Browsers do not expose the actual WiFi SSID. No pure web app can truthfully read SSID without a native wrapper or managed device agent.

## Production Notes

- Set a strong `JWT_SECRET`.
- Set `COOKIE_SECURE=true` and `COOKIE_SAMESITE=none` behind HTTPS.
- Configure `TURN_URL`, `TURN_USERNAME`, and `TURN_CREDENTIAL`. In `APP_ENV=production`, matching is blocked until TURN is configured.
- Configure `REDIS_URL`. In `APP_ENV=production`, the backend fails startup if Redis is required but unavailable.
- If you deploy behind a reverse proxy, set `TRUST_PROXY_HEADERS=true` so same-WiFi bucketing and per-IP rate limits use the forwarded client IP. The server takes the first `X-Forwarded-For` hop, so this is only safe when the proxy overwrites that header rather than appending to a client-supplied one; verify this for your platform. Per-account login caps do not depend on the client IP.
- Sessions use a 12-hour access token and a 30-day refresh token that rotates on every use (`POST /api/auth/refresh`); presenting an already-used refresh token revokes all of that user's sessions.
- Realtime signaling, matchmaking queues, pending matches, online presence, rate limits, reports, and moderation counters can all be shared through Redis.

## Deployment

Recommended setup:

- Frontend static site on Render
- Backend web service on Render
- MongoDB Atlas for the database

Why this fits this repo:

- React builds to static files cleanly.
- FastAPI + Socket.IO runs well as a long-lived web service.
- Render supports Blueprint-based multi-service deploys from a monorepo.

Important production constraint:

- Provision Redis and TURN before launch.
- After Redis is enabled, matchmaking and Socket.IO signaling can run across multiple backend instances.
- The included `render.yaml` provisions a Render Key Value instance and wires its connection string into `REDIS_URL`.

### Render Deploy

This repo includes [render.yaml](render.yaml) for a Render Blueprint deployment (`rubaru-api` web service, `rubaru-web` static site, `rubaru-cache` Key Value instance).

1. Push the repo to GitHub.
2. In Render, create a new Blueprint from the repo.
3. During setup, provide secret values for:
   - `MONGO_URL`
   - `ADMIN_EMAIL`
   - `ADMIN_PASSWORD`
   - `RESEND_API_KEY`
   - `RESEND_FROM`
   - `EMERGENT_LLM_KEY`
   - `TURN_URL`
   - `TURN_USERNAME`
   - `TURN_CREDENTIAL`
   - `CORS_ORIGINS`
4. Create the backend service first or note its public URL.
5. Set frontend `REACT_APP_BACKEND_URL` to your backend URL, for example `https://rubaru-api.onrender.com`.
6. Add your Render-to-Atlas access in MongoDB Atlas Network Access.
7. Redeploy both services after env vars are set.

### Atlas Checklist

- Confirm the cluster is active, not paused.
- Add the source IP/range allowed to connect, or temporarily allow `0.0.0.0/0` only for initial testing.
- Verify the DB user credentials match the `MONGO_URL`.

### Before Real Traffic

- Verify `/api/health` reports `database_connected: true`, `redis_connected: true`, and `turn_enabled: true`.
- Keep moderation collections (`reports`, `blocks`, `moderation_incidents`) monitored from your admin tooling.
- Test calls from different networks, not just the same LAN, before opening access broadly.
