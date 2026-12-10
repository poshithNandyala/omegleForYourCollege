# Rubaru — Viva Defense Guide (Board 5, Group 32)

**Evaluation:** End-semester mini-project, December 2026, IIIT Lucknow.

**Board 5:** Dr. Shubhra Jain (Convener), Dr. Deepshikha Agarwal, Dr. Nitin Kumar.

**Team:**

| Name | Roll number |
|---|---|
| Rahul Bharadwaz Deevi | LCI2023019 |
| Rohit Segu | LCI2023056 |
| Nandyala Sai Ganesh Poshith | LCI2023032 |
| Romith | LCI2023059 |

**Supervisor:** Dr. Sushil Kumar Tiwari.

This guide gives short, defensible answers grounded in the code and in measured results.

**Line numbers** refer to the evaluated commit. Function names are the stable anchor if lines move.

**Golden rule:** say what the code does and what was measured. If something was not measured (for example live call quality), say so and point to the placeholder. The report never estimates such values, and neither should we.

---

## 0. 60-second pitch

> Rubaru is random video chat restricted to verified college students in India. You sign up with a college e-mail, prove you own it with a one-time code, choose a mode (same college, same network, or cross-college) and get matched with a stranger. You can then video-call, chat, share your screen and skip to the next person.
>
> The backend is FastAPI with python-socketio, MongoDB and Redis. The client is React. Media is peer-to-peer WebRTC, and a server-mediated path is used only when it is needed.
>
> We contribute four things:
> 1. a domain policy plus OTP verification;
> 2. a constrained FIFO matcher, with a proof that cross-college mode never pairs two students from one college;
> 3. a bounded connection-recovery ladder, backed by a server-side TURN credential probe that performs a real RFC 5766 handshake;
> 4. a safety layer: rate limits, lockout, moderation, and blocking enforced on every signalling relay.
>
> All 113 backend tests and all 13 frontend tests pass. Over 144 benchmark runs, the matcher formed 64,140 pairs with zero invariant violations.

---

## 1. Numbers cheat sheet (all measured; source in brackets)

| Quantity | Value | Source |
|---|---|---|
| REST endpoints / Socket.IO events | 33 / 13 | `backend/server.py`; route-inventory tests |
| Backend tests | 113 passed in 15.13 s | `cd backend && .venv/bin/python -m pytest` |
| Frontend tests | 13 passed (0.875 s); ESLint exit 0; build "Compiled successfully" | `frontend/` |
| Pairing p50, in-process engine | 41.6–63.7 µs for N = 100…2000; no growth with N | `test_reports/phase1_metrics.json` |
| Pairing p50, engine with loopback Redis | 412.1–678.1 µs | same |
| Pairing p50, full HTTP path with Redis | 1231.0–1747.6 µs | same |
| Benchmark runs / pairs formed | 144 runs / 64,140 pairs | same |
| Invariant violations | 0 duplicate call ids, 0 same-college pairs in CC mode, 0 request errors | same |
| Domain filter | 162/162 correct in development and production (113 whitelisted, 30 suffix-only, 10 public, 5 spoofs, 4 dev-only) | same |
| Moderation, chat context | precision 0.9565, recall 0.5946, F1 0.7333 (96-message synthetic corpus) | same |
| Moderation, bio context | precision 0.7805, recall 0.5614 | same |
| TURN handshake on loopback | p50 0.168 ms (3 exchanges, 300/300 succeeded) | same |
| Block-cache hit | 769.7 ns p50 | same |
| Code size | `server.py` 3,372 lines; `App.js` 4,070 lines | repository |
| Video bitrate cap | 1.5 Mbit/s (`maxBitrate = 1_500_000`) | `frontend/src/App.js:2470` |

**Not measured — say so if asked:**
- cross-network RTT and packet loss (placeholder in Table 5.13);
- the real relay fraction *f*;
- concurrent load;
- MongoDB Atlas latency;
- screenshots.

---

## 2. Problem, motivation and novelty

**Q: What problem are you solving? Omegle already existed.**
Open random chat failed on safety, because anyone could join anonymously. Rubaru changes the identity model: you can join only by proving ownership of a college mailbox. That gives accountability without exposing the e-mail to the other user, since partner profiles never include the e-mail or the password hash.

Platform-level verification also enables matching constraints that open platforms cannot offer:
- same college;
- same network;
- strictly cross-college.

See Chapter 1 and Table 1.1, which maps each clause of the board description to an objective.

**Q: What is novel here versus a tutorial WebRTC app?**
Four things, each backed by tests or measurements:
1. The **cross-college invariant**. FindMatch never pairs two students from one college (Proposition 3.1). Under sequential arrivals, the waiting queue always holds a single college (Proposition 3.3). This was checked in 96 runs.
2. The **recovery ladder**, which is bounded (Proposition 3.4).
3. **`/api/turn-check`**, which performs a real authenticated TURN Allocate instead of trusting the configuration.
4. **Block enforcement on every relay** (offer, answer, ICE, chat, screen-share) through a bounded cache.

---

## 3. Verification and security

**Q: How do you verify a student?** (`is_valid_college_email`, `server.py:278`; `send_otp`, `server.py:1889`)
1. **Domain policy.** The e-mail's domain must exactly match one of the 113 specific whitelisted domains, or end in `.ac.in`, `.edu.in` or `.ernet.in`. Together with those three suffixes, the whitelist has 116 entries. Development-only test domains are rejected when `APP_ENV=production`.
2. **Mailbox ownership.** A six-digit OTP is generated, each digit from `secrets.randbelow(10)`. It is valid for 10 minutes and is single-use; sending a new code deletes the old ones.
3. **Registration window.** A successful verification lets you register within 30 minutes.

**Q: Can I spoof it with `iiitl.ac.in.evil.com`?**
No. The suffix test works on whole domain labels, not substrings. Our corpus includes five look-alikes and all five are rejected: `iiitl.ac.in.evil.com`, `ac.in.example.org`, `iitb-ac.in`, `iiitl.ac.inn`, `iitb.ac.in.co` (Table 5.9).

**Q: Is a six-digit OTP brute-forceable?** — *honest answer*
- **Sending** is limited to 3 per 10 minutes per IP and e-mail.
- **Verifying** (`verify-otp`) has **no attempt cap** in this release. Each guess succeeds with probability 10⁻⁶, so the risk grows with request rate over the 10-minute validity (Eq. 3.4).
- **Fix:** count failures per code and invalidate after a few, as NIST SP 800-63B recommends (Chapter 6, Section 6.4.1).

We found this ourselves and documented it.

**Q: How are passwords stored?**
With bcrypt (`hash_password`, `server.py:1687`). It is salted and adaptive, with default cost 12 (`$2b$12$`). Plain text or a fast hash is never stored.

**Q: How do sessions work? Any JWT pitfalls?** (`decode_access_token_value`, `server.py:893`)
- Tokens are HS256 JWTs. The algorithm is pinned (`algorithms=[JWT_ALGORITHM]`), so `alg=none` and algorithm-switch attacks fail.
- There is an explicit `type` claim, so a refresh token cannot be used as an access token (RFC 8725 advice).
- Access tokens last 7 days and refresh tokens 30 days, both in HttpOnly cookies.
- **Honest gaps:**
  - No endpoint consumes the refresh token.
  - The client also keeps the access token in `localStorage`, which a cross-site scripting (XSS) bug could read.
  - The fix is a short-lived access token renewed through a refresh endpoint, with the client relying on cookies (Chapter 6).

**Q: Brute-force login?**
- After five failures per IP and e-mail, the identifier is locked for 15 minutes (HTTP 429). The lock is checked *before* the password.
- An unknown e-mail and a wrong password give the same message, so attackers cannot enumerate accounts.
- Four tests cover this, including "unknown e-mail counts toward lockout".

**Q: Why not Google sign-in?**
The legacy code used a third-party OAuth broker that only works on that vendor's hosts. We kept the backend callback, which applies the same domain check, but hid the button unless `REACT_APP_ENABLE_GOOGLE_OAUTH=true`. Eight Jest tests guard this gate.

---

## 4. Matchmaking algorithm

**Q: Walk us through FindMatch.** (`find_match`, `server.py:1090`; Algorithm 1)
1. On each poll (every 650 ms), the server first **consumes a pending match** if one exists. This is a GET then DEL on `pending:<user>`.
2. Otherwise it computes the **queue key** for the mode:
   - per-college list for Same College;
   - per-network bucket for Same Network;
   - one global list for Cross College.
3. If the user is already waiting, it only refreshes the TTLs.
4. Otherwise it **LPOPs the head** of the queue.
   - **Empty queue or stale head:** the user is enqueued.
   - **Cross-College, head from the same college:** the head is pushed back and the user is appended.
   - **Otherwise:** `create_match` writes a `call_history` document. The requester gets `is_initiator=true`, and the partner gets a pending match, which it picks up on its next poll.

**Q: Why is it O(1)? Prove the cross-college property.**
- Each call does a constant number of queue operations: one LPOP, at most two pushes, and some GET/SET.
- **Single-college invariant (Proposition 3.3), by induction:** if every waiting user is from college X and a user from X arrives, both end up in the queue (still all X). If a user from another college arrives, they pair with the head. So the queue never holds two colleges. Therefore inspecting only the head never misses a match (Corollary).
- **Measured:** p50 stays flat from N = 100 to 2000 (41.6–44.2 µs at N = 2000). The leftover queue held a single college in 96 of 96 runs.

**Q: What about concurrency? Two servers popping the same user?**
Redis `LPOP` is atomic, so a queue entry goes to exactly one caller (Proposition 3.2), even across the two Render instances.

**Q: Any known failure modes?** — *honest answer*
- **Stale or ghost entries** (Remark 3.1). When the 60 s client wait expires, the client stops polling *without* calling cancel. Its entry can still be matched for up to 90 s, and once it expires, a stale head can strand compatible users until a third user arrives. We reproduced both by calling FindMatch directly.
  - **Fix:** cancel on timeout, and pop again after discarding a stale entry.
- **FindMatch does not check blocks.** A blocked pair already waiting in the same queue can be paired, but `call_ready` refuses them and `/api/calls/session` returns 403, so no media is ever exchanged.
  - **Fix:** filter blocked candidates inside FindMatch.
- The benchmark uses sequential arrivals, so it does not exercise these races. We say this explicitly.

**Q: Why polling instead of push?**
Polling made the matcher stateless and simple to scale behind a load balancer. The cost is that the waiting partner learns of the match at its next poll, up to 650 ms later. That delay dominates server time, which is microseconds. Pushing the match over the existing Socket.IO room is listed as future work.

---

## 5. Same-network mode

**Q: How do you know two users are on the same Wi-Fi?** (`derive_same_network_buckets`, `server.py:1306`)
- The server buckets users by egress IP address (Table 3.2):
  - public IPv4: the full address;
  - private IPv4: the /24 prefix;
  - IPv6: /64, /56 and /48 prefixes.
- Students behind one campus NAT share an egress address.
- The client also computes a fingerprint from WebRTC host candidates (`deriveSameNetworkFingerprint`, `App.js:250`).

**Q: Does the fingerprint actually work?** — *honest answer*
- Not as a queue key. `derive_wifi_bucket` uses `buckets[0]`, the IP bucket, so the fingerprint is computed and sent but ignored.
- Modern browsers hide local IP addresses behind mDNS `.local` names without camera permission (RFC 8828), so the fingerprint is often empty anyway.
- Consequences:
  - carrier-grade NAT can merge unrelated mobile users;
  - a campus with several egress IP addresses splits into several buckets.

---

## 6. WebRTC, NAT traversal and the recovery ladder

**Q: Explain the call setup.**
1. Both clients fetch `/api/calls/session/{id}`, which checks participants and blocks and returns the ICE servers.
2. Each client emits `call_ready`. The server releases both only when both are ready, through a Redis set `call:ready:<id>`. This prevents an offer from arriving before the peer has attached its handlers.
3. The initiator sends the offer, the answerer replies, and ICE candidates are relayed.
4. Early ICE candidates are **buffered** until the remote description is set (Algorithm 4), so none are lost (proposition in Chapter 3).

**Q: What if the connection fails?** (Algorithm 3; `App.js` around line 2530; Proposition 3.4)
1. **Tier 1:** STUN-first P2P with `iceTransportPolicy=all`.
2. **Tier 2:** an ICE restart, driven by the initiator.
3. **Tier 3:** a TURN-only rebuild (`forceRelay` → `iceTransportPolicy=relay`), if TURN is configured.
4. **Tier 4:** the managed Daily fallback, only if Daily is configured and the mode is Same College or Same Network.

A 12 s watchdog triggers the ladder. The flags are one-way per call, so the ladder ends after at most four escalations and cannot loop.

**Q: Why not just use an SFU for everything? It's simpler.**
For one-to-one calls, an SFU forwards the same bytes a TURN relay would.

| Quantity | Value |
|---|---|
| Server traffic per relayed call-hour | 2 × 1.5 Mbit/s × 3600 s = **1.35 GB** |
| All-SFU egress for C concurrent calls | 1.35·C GB/h |
| Hybrid (Rubaru) egress | f·1.35·C GB/h, where f is the fraction of calls that need a relay |

So the cost ratio is exactly *f*, whatever the price per GB (Figure 5.3).

This is a **model, not a measurement.** *f* is not measured for our users. *f* = 0.36 is only an illustration, taken from Halkes & Pouwelse's 64% punchable peers, from a different population.

**Q: What does `/api/turn-check` prove?** (`check_turn_url`, `server.py:1607`)
It performs a real TURN exchange from the server:
1. Allocate, which is answered with 401 and a REALM and NONCE;
2. derive the MD5 long-term key;
3. an authenticated Allocate with MESSAGE-INTEGRITY (HMAC-SHA1);
4. Refresh with LIFETIME 0, which frees the allocation.

A pass is cryptographic proof that the relay accepts our credentials. Encoders and decoders were checked against RFC 5389 and tested against a loopback responder (0.168 ms p50).

**Caveat:** `rtt_ms` is measured from the *server* to the relay, not from the student, and is rounded to whole milliseconds.

**Q: Is the call encrypted? Can your server see the video?**
- **P2P and TURN:** WebRTC media is always encrypted with DTLS-SRTP. A TURN relay forwards packets without holding the keys, so on these paths the server cannot see the media.
- **SFU fallback:** an SFU terminates encryption per hop.
- **Chat:** in-call chat goes through our server, which moderates and stores it, so chat is not end-to-end encrypted. That is a deliberate privacy-versus-safety trade-off.
- **Future work:** SFrame (RFC 9605) with WebRTC Encoded Transform for the SFU path (Chapter 6, Section 6.4.5).

**Q: Screen sharing — do you renegotiate?**
No. `replaceTrack` swaps the outgoing video track on the existing sender (`App.js:2943`), so there is no new offer/answer round. A `screen_share` event tells the peer to letterbox (`object-contain`) instead of cropping.

**Q: How do you show call quality?**
Every 3 s the client polls `getStats()` (`App.js:2629`) and shows a badge:
- **poor:** RTT > 0.4 s or loss > 8%;
- **fair:** RTT > 0.2 s or loss > 3%.

The badge also shows when the selected candidate is a relay.

---

## 7. Trust and safety

**Q: How does blocking work end to end?**
1. `POST /api/safety/block` writes a directed record and updates the block cache. It removes **both** users from every queue and discards pending matches.
2. Enforcement happens at several points:
   - from MongoDB: the call-session endpoint, friend add, direct messages and ice-breakers;
   - through the cache: `call_ready` and every relay (offer, answer, ICE, chat, screen-share).
3. A cache hit costs 769.7 ns.
4. The end-to-end test confirms that "a block stops signalling".

**Gaps:**
- The cache is per process, so another instance may be stale for up to 30 s.
- The report path with `auto_block` does not purge queues.

**Q: How good is your moderation?** — *honest answer*
- It is **precise but low-recall**: chat precision 0.9565, recall 0.5946.
- It uses word-boundary regular expressions, so it misses:
  - **every** obfuscation (`f*ck`, `sh1t`, spaced letters);
  - inflections (`fucking`);
  - 2 of 10 severe-harm phrases (`k y s`, `go k!ll yourself`).
- In bios, platform names cause false positives: 7 of 8 harmless mentions were blocked, and an ISBN was flagged as a phone number.
- The corpus is synthetic and hand-labelled (96 messages). It is **not** user data and not a public benchmark.
- **Why ship it:** it is cheap (about 2 µs per message) and it blocks blatant abuse. The roadmap is normalisation, a trained classifier for Hindi, English and Hinglish, and a review console.

**Q: Can strangers exchange phone numbers in chat?**
Yes, by design of the current policy: chat runs with `forbid_contact=False`, and only bios block contact details. We measured it: 11 of 11 contact messages pass in chat. Whether to block them is a product decision; we report it rather than hide it.

**Q: What happens to reports?**
They are stored with the reason (one of seven), details and call id. There is **no admin console** in this release: the seeded admin has `role: admin`, but no endpoint checks roles. The console is the top future-work item for safety.

---

## 8. Architecture, scalability and deployment

**Q: Draw your architecture.**
See Figure 3.1.
- React SPA → FastAPI REST plus a python-socketio signalling server, wrapped as a single ASGI app.
- **MongoDB:** 12 collections and 22 indexes, 4 of them TTL.
- **Redis:** queues, pending matches, presence, rate limits and Socket.IO fan-out, through `AsyncRedisManager`.
- **External services:** Resend for e-mail, Metered or static TURN, and optionally Daily.
- **Deployment** is on Render (`render.yaml`):
  - an API service with 2 instances;
  - a static site;
  - a key-value store.

**Q: What if Redis is down?**
- **Development:** in-process dictionaries are used instead.
- **Production:** the server **refuses to start** without a reachable Redis (`REQUIRE_REDIS_IN_PRODUCTION`).

The dictionary fallback is single-process only. With two workers, users polling different processes would never meet, and Socket.IO events would not cross processes.

**Q: Why a monolith?**
It was fast to build and deploy as one service. The cost is shared global state, tests that patch module globals, and a call lifecycle in `App.js` that cannot be unit-tested in isolation.

The plan is domain-driven modularisation (Evans, 2003) into six modules:
- identity;
- matchmaking;
- calls and signalling;
- trust and safety;
- social;
- network diagnostics.

The modules would sit behind repository interfaces, with a call-lifecycle hook that takes an injected `RTCPeerConnection`.

**Q: How many users can it handle?**
We measured **serial per-request cost**, not capacity:
- the HTTP endpoint with Redis forms about 226–300 pairs/s in one process with sequential requests;
- the bare engine forms about 600–1,100 pairs/s with Redis.

We have no load-test numbers and will not extrapolate. Load testing against managed MongoDB and Redis is listed as future work.

**Q: Why Redis Streams in future work if pub/sub works?**
Pub/sub keeps no history, so a signalling event published while an instance restarts is lost. A stream per call with consumer groups gives replay, ordering and acknowledgement (Section 6.4.3).

---

## 9. Testing and evaluation methodology

**Q: How did you test without real MongoDB or cameras?**
- `mongomock_motor` stands in for MongoDB.
- A real local `redis-server` 7.0.15 serves Redis.
- A loopback STUN/TURN responder lives in `backend/tests/_stun_loopback.py`.
- Real uvicorn and Socket.IO clients drive the end-to-end signalling test.

Table 5.2 lists exactly what each substitute covers and what it does not.

**Q: How do we know your numbers are real?**
- `test_reports/phase1_metrics.json` records the commit (`f082379`, clean tree), the CPU, library versions, methodology and caveats.
- `BTech_Proj_Report_Format/tools/check_report.py` re-checks all 65 Chapter 5 plot and table values against that JSON. It also checks citations and cross-references.

**Q: Why so much variance between runs?**
The VM is shared. The run-to-run p50 spread, (max − min)/min, has a median of 14% and a maximum of 70%. We report p50 and p95 over three runs and keep every run in `runs[]`.

**Q: Your domain filter scored 100%. Isn't that suspicious?**
It shows the implementation matches its *specification* on a corpus built from that specification, including the spoofs. It does **not** measure coverage of real colleges:
- a college outside the whitelist and the three suffixes is rejected;
- a sub-domain of a whitelisted domain, such as `student.nitt.edu`, is rejected.

**Q: What's `backend_test.py`?**
A legacy smoke script that sends HTTP requests to a live server on port 8001. We did not run it, because it needs a real MongoDB. Everything it checks is covered by the pytest suite. Note that it requests real OTPs for college-looking addresses, so it should run only against a development server.

---

## 10. Future scope (if asked "what next?")

**Short term:**
- cancel on timeout and re-pop after a stale entry;
- a block check inside FindMatch;
- a cap on `verify-otp` attempts;
- refresh tokens plus cookie-only tokens;
- sub-domain matching;
- a queue purge on report-and-block;
- cross-instance block-cache invalidation;
- an `end_call` participant check with a server-side duration;
- membership and moderation checks on the study endpoints;
- authenticated `/api/rtc-config` with short-lived TURN credentials;
- push-based match notification.

**Medium term:**
- DDD modularisation;
- Redis Streams signalling;
- the admin moderation console;
- the Study Buddy whiteboard UI on the existing `/api/study/*` APIs (these are backend-ready, with **no UI yet**).

**Long term:**
- SFrame end-to-end encryption for the SFU path;
- an ML moderator for Hindi, English and Hinglish;
- on-device video moderation;
- group calls through an SFU;
- native mobile apps;
- a live measurement campaign to fill Table 5.13 and estimate *f*.

---

## 11. Do not overclaim

| Do not say | Say instead |
|---|---|
| "Calls work on all networks." | "The ladder and TURN probe are implemented and tested on loopback; cross-network results are pending (Table 5.13)." |
| "It scales to N thousand users." | "Per-request cost is flat in N; concurrent load is untested." |
| "We have a Study Buddy feature." | "The study APIs are backend-ready; the UI is future work." |
| "Admins review reports." | "Reports are stored; the review console is future work." |
| "Moderation blocks abuse." | "It blocks blatant abuse with high precision but low recall; evasions pass." |
| "Same-network uses Wi-Fi fingerprinting." | "Same-network buckets by egress IP; the fingerprint is computed but not used as the key." |
| "The cost saving is X%." | "Relay traffic scales with f, which we have not measured; the curve is a model." |
| "The video is end-to-end encrypted everywhere." | "P2P and TURN media are DTLS-SRTP between browsers; the SFU fallback and chat are not end-to-end encrypted." |

---

## 12. Demo-day fallback plan

**Before the board session:**
1. Set the `.env` secrets: `MONGO_URL`, `JWT_SECRET`, `RESEND_API_KEY`, `REDIS_URL`, and TURN or Metered.
2. Confirm `/api/health` reports `healthy` and that the dashboard network-test card passes all three rows: "Direct path (STUN)", "Relay path (TURN) from this device" and "TURN credentials (checked by server)".

**If the live demo fails** (venue Wi-Fi, camera permissions):
1. Run `cd backend && .venv/bin/python -m pytest` live. It finishes in about 15 s with 113 passed.
2. Show the end-to-end signalling test: `test_webrtc_signaling_relay_end_to_end`, `backend/tests/test_rubaru_unit_and_api.py:934`.
3. Open `test_reports/phase1_metrics.json` and Figures 5.1 and 5.2.
4. Show `/api/turn-check` output if the deployment is reachable.

**After a successful live run:**
- capture the five screenshots into `BTech_Proj_Report_Format/Images/`, named in Chapter 4 (they replace the placeholders automatically);
- fill Table 5.13.

---

## 13. Where to find things quickly

| Topic | Report | Code |
|---|---|---|
| Objectives ↔ board description | Table 1.1 | — |
| Verification model, OTP bound | Section 3.2, Eq. 3.4 | `server.py:278`, `server.py:1889` |
| FindMatch and proofs | Section 3.3, Algorithm 1, Propositions 3.1–3.3 | `server.py:1090` |
| Same-network buckets | Section 3.4, Table 3.2 | `server.py:1306`, `App.js:250` |
| Recovery ladder | Figure 3.3, Algorithm 3, Proposition 3.4 | `App.js` around line 2530 |
| TURN probe | Section 4.6 | `server.py:1607` |
| Moderation | Section 4.7, Tables 5.10–5.11 | `server.py:780` |
| Results | Chapter 5 | `test_reports/phase1_metrics.json` |
| REST, Socket.IO and environment reference | Appendices A, B and C | `server.py`, `.env.example` |
