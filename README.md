# Campuslink - Real-Time Student Networking Platform

**Verified cross-campus video networking for college students.**  
Match face-to-face in seconds with students from your own campus or across India—gated by college-email OTP verification, backed by server-enforced safety, and engineered for multi-instance scale.

---

## How Campuslink works

React calls the FastAPI REST API for signup, profiles and matching. A student enters an email code sent through Resend. The verification response includes a short-lived `verification_token` that the client must include in registration. The code confirms access to a supported college mailbox. It does not establish enrollment status. JWTs authenticate subsequent requests.

The server queues students by mode and purpose and selects the next eligible peer. Socket.IO carries match notifications, chat and WebRTC signaling. WebRTC carries audio and video directly when possible or through TURN. Redis shares queue and connection state between instances. MongoDB stores accounts, friendships and history.

### Profile photos

Set CLOUDINARY_URL in backend/.env or the API service's private environment, then restart the backend. Leave it blank to disable uploads. The authenticated POST /api/users/profile/photo endpoint accepts a multipart photo field (JPEG, PNG or WebP, up to 5 MB and 16 megapixels). The server resizes to 512 pixels on the longest edge, stores a JPEG in Cloudinary and saves its public HTTPS URL in MongoDB. Uploading again replaces the previous photo.

### Existing deployments

Keep the existing DB_NAME and REDIS_NAMESPACE to retain access to existing state. Review service names before applying render.yaml. Deploy frontend and backend together for the signup token change. The benchmark results document an earlier build. Current screenshots use synthetic camera feeds. Back up the database before migrating. Ensure the otp_tokens collection has at most one record per email before startup creates its unique index. Existing accounts must have email_verified set to true to sign in. Review legacy accounts and verify their addresses before enabling them.

## Why Campuslink?

Anonymous random video chat is spontaneous, but zero accountability leads to bots and abuse. Professional networks and meeting links are accountable, but never spontaneous. **Campuslink** combines queue-based matching (`Next` skips straight to a new peer) with campus-level identity and server-side safety:

- **College-Email Gate:** Only Indian academic domains (`.ac.in`, `.edu.in`, `.ernet.in`, and 116+ whitelisted institute domains) can register, verified with a 6-digit one-time code.
- **Identity Privacy:** Matched peers see your name, college, bio, and interests—never your email address.
- **Peer-to-Peer Media:** Video and audio stream directly between browsers over WebRTC (`DTLS-SRTP`), never recorded or stored on our servers.

---

## Core Features

| Area | What Is Implemented |
| :--- | :--- |
| **Authentication & Recovery** | College-domain label validation, 6-digit Resend OTP signup, `bcrypt` password hashing, brute-force lockouts, 12h JWT access tokens (`tv` session versioning), 30d single-use rotating refresh tokens with reuse detection, and OTP-verified **Forgot Password** (`/forgot-password`) with full session revocation. Optional Google OAuth requires both frontend and backend configuration. |
| **Matchmaking** | Three modes: **Same College**, **Same Network** (egress `/24` + hashed local subnet fingerprint), and **Cross-College**. Instant `Next` skip automatically re-queues the skipped peer. |
| **Video, Audio & Screen Share** | Up to 720p30 capture, `RTCRtpSender.replaceTrack` desktop screen sharing without renegotiation, live RTT & packet-loss badge via `getStats()`, and a 10-second pre-call **Connection Test** (`/api/turn-check`). |
| **Connectivity Recovery** | Automatic forward-only recovery ladder on strict campus NATs: **STUN (P2P)** → **ICE Restart** → **Forced TURN Relay** → optional **Daily SFU** fallback. |
| **Safety & Moderation** | One-click **Block** and **Report** (auto-blocks, purges matching queues, invalidates cross-server block caches over Redis pub/sub, enforced across 8 server checkpoints), context-aware text moderation (blocking contact info in bios), and **22 named rate limits**. |
| **Social & Study** | In-call text chat with conversation starters, direct friend adding, friend DMs and direct calls, and call history. (Backend study-session and AI-ranked suggestion APIs are also exposed.) |

---

## System Architecture

The Render blueprint defines two API instances behind a reverse proxy. Redis coordinates matchmaking and presence. MongoDB stores application records. Cloudinary stores uploaded photos when configured.

```mermaid
flowchart LR
    A["Student A Browser (React 18)"] <-->|"Encrypted Video/Audio (WebRTC P2P)"| B["Student B Browser (React 18)"]
    A <-->|"HTTPS + Socket.IO"| API["FastAPI + python-socketio (x2 Instances)"]
    B <-->|"HTTPS + Socket.IO"| API
    API <-->|"Queues, Claims, Presence, Rate Limits, Pub/Sub"| R[("Redis")]
    API <-->|"Users, Calls, Blocks, Reports, Tokens"| M[("MongoDB Atlas")]
    API -->|"OTP & Reset Emails"| RS["Resend"]
    API -->|"Profile photos"| CDN["Cloudinary"]
    A -.->|"Strict NAT Fallback"| TURN["STUN / TURN (optional Daily SFU)"]
    B -.->|"Strict NAT Fallback"| TURN
```

### Tech Stack

| Layer | Technology | Role in Campuslink |
| :--- | :--- | :--- |
| **Frontend** | React 18, Vite, Tailwind CSS, Framer Motion, Axios, `socket.io-client` | Single-page client, WebRTC call lifecycle, automatic 401 refresh deduplication, connection test |
| **Backend** | FastAPI, `python-socketio` (ASGI), Uvicorn | 37 REST endpoints and 13 Socket.IO events in one async process |
| **Shared Live State** | Redis (`redis.asyncio`, `AsyncRedisManager`) | Atomic matchmaking claims, readiness barriers, cross-server Socket.IO routing, block-cache invalidation, rate limits |
| **Database** | MongoDB Atlas (`motor`) | Users, call history, friends, DMs, blocks, reports, moderation incidents, and TTL-indexed OTP/reset/refresh tokens |
| **Media & Email** | Browser WebRTC, STUN/TURN, Daily (optional), Cloudinary, Resend | Encrypted P2P media, RFC 5389/5766 TURN allocation verification, transactional OTP & password-reset emails |

---

## Key Engineering Highlights

1. **Double-Booking-Free Distributed Matching:** Each `POST /api/match/find` scans at most `MATCH_SCAN_LIMIT = 8` queue entries and reserves a partner in a single atomic Redis transaction (`claim_match_queue_state`). Simultaneous arrivals are resolved by a waiting-user repair step, and partners are notified immediately via `match_found` push (with `650 ms` polling fallback).
2. **Race-Free Call Setup & NAT Traversal:** A Redis `call_ready` barrier ensures WebRTC offers only fire after both peers open media and attach listeners, while early ICE candidates are queued and flushed in order. On strict campus Wi-Fi, a forward-only watchdog ladder escalates through ICE restart and TURN relay, backed by `/api/turn-check` verifying real TURN allocations.
3. **Token & Reset Security:** Refresh tokens are single-use `HttpOnly` cookies; replaying an already-rotated token revokes every session for that user. Password resets store HMAC-SHA256-hashed OTPs (`db.password_reset_tokens`), prevent email enumeration, cap wrong guesses at `5`, clear prior login lockouts, and bump `token_version` (`tv`) to invalidate all existing access and refresh tokens immediately.

---

## Repository Layout

```text
backend/
  server.py               ASGI entry point and router registration
  runtime.py              Shared configuration, lifecycle, auth and queue logic
  schemas.py              Request validation and shared profile fields
  routes/                 Auth, profiles, friends, matching, signaling, calls,
                          safety, suggestions, study sessions and health
  services/               Database indexes, RTC diagnostics and Cloudinary
  tests/                  API, signaling, Redis tests and benchmarks
frontend/
  index.html              Vite entry document
  src/App.jsx             React routing
  src/auth/               Authentication state and session renewal
  src/pages/              Landing, login, signup, OAuth and dashboard
  src/components/         Calls, matching, network test, friends and profiles
  src/lib/                API configuration and WebRTC helpers
  src/App.test.jsx        Browser component tests
e2e/                      Two-browser WebRTC test with simulated media
test_reports/             Historical test and benchmark results
render.yaml               API, web and Redis deployment template
```

---

## Local Development Setup

### Prerequisites
- **Python 3.11 or 3.13** and **Node.js 24**
- **MongoDB** connection string (or Atlas cluster) and **Resend** API key for live email OTPs
- Optional: **Redis** (`REDIS_URL` — if unset in `APP_ENV=development`, `server.py` uses built-in in-memory fallbacks)

### 1. Start the Backend

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env   # Fill in MONGO_URL, JWT_SECRET, RESEND_API_KEY, RESEND_FROM
uvicorn server:app --host 0.0.0.0 --port 8001 --reload
```

> **Development note:** Placeholder domains `test.edu.in` and `college.ac.in` are accepted only when `APP_ENV=development`. Only enable the hosted Google sign-in integration on a provisioned deployment. Set ENABLE_GOOGLE_OAUTH=true on the API and REACT_APP_ENABLE_GOOGLE_OAUTH=true in frontend/.env. Admin seeding requires an explicit ADMIN_PASSWORD.

### 2. Start the Frontend

```powershell
cd frontend
npm ci
npm start
```

The frontend runs on `http://localhost:3000` and defaults its API/Socket URL to `http://<current-browser-host>:8001` (override via `REACT_APP_BACKEND_URL`), with HOST=0.0.0.0 in frontend/.env for LAN testing. Use HTTPS for camera and microphone access on mobile devices.

---

## Testing & Benchmarks

**Backend (pytest)**
Runs offline using `mongomock-motor`, in-memory Redis fallbacks, stubbed Resend, a loopback STUN/TURN responder, and a live `uvicorn` ASGI server for WebSocket signaling tests. (7 Redis-specific tests require `redis-server` on `PATH` and skip cleanly otherwise.)

```powershell
cd backend
pip install -r requirements-dev.txt
python -m pytest -v
```

**Frontend (Vitest, React Testing Library and Vite)**

```powershell
cd frontend
npm test
npm run build
```

**Two-Browser WebRTC E2E (Linux/macOS):**

```bash
e2e/run.sh 15
```

**Performance Benchmarks:**

```powershell
cd backend
python tests/benchmark_metrics.py
```

---

## Deployment (Render Blueprint)

[render.yaml](render.yaml) deploys `campuslink-api` (2 Python instances), `campuslink-web` (React static site), and `campuslink-cache` (Redis Key Value) with `autoDeployTrigger: commit`.

1. Create a **Render Blueprint** from this repository.
2. Set DB_NAME and REDIS_NAMESPACE to campuslink for a fresh deployment or preserve their current values on an existing service. Configure CLOUDINARY_URL for uploads. Supply the other secrets in Render including `MONGO_URL`, `RESEND_API_KEY`, `RESEND_FROM`, `CORS_ORIGINS`, `TURN_URL`, `TURN_USERNAME`, `TURN_CREDENTIAL` (or `METERED_APP_NAME` + `METERED_API_KEY`), and optional `ADMIN_EMAIL` / `ADMIN_PASSWORD` / `EMERGENT_LLM_KEY`.
3. Set `REACT_APP_BACKEND_URL` on `campuslink-web` to the `campuslink-api` URL, and allow Render egress IPs in **MongoDB Atlas Network Access**.
4. Verify `/api/health` returns `database_connected: true`, `redis_connected: true`, and `turn_enabled: true`.

> **Production defaults:** `REQUIRE_REDIS_IN_PRODUCTION=true`, `REQUIRE_TURN_IN_PRODUCTION=true`, `COOKIE_SECURE=true`, `COOKIE_SAMESITE=none`, and `TRUST_PROXY_HEADERS=true`.
