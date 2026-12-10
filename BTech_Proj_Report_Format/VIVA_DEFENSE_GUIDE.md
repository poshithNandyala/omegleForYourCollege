# Rubaru: Viva Defence Guide (Board 5, Group 32)

**Evaluation:** End-semester mini-project presentation, 12 December 2026, IIIT Lucknow.

**Board 5:** Dr. Shubhra Jain (Convener), Dr. Deepshikha Agarwal, Dr. Nitin Kumar.

**Supervisor:** Dr. Sushil Kumar Tiwari.

| Member | Roll number | Module owned (report Table 4.3) |
|---|---|---|
| Rahul Bharadwaz Deevi | LCI2023019 | Identity and access |
| Rohit Segu | LCI2023056 | Matchmaking and platform |
| Nandyala Sai Ganesh Poshith | LCI2023032 | Real-time calls and connectivity |
| Romith | LCI2023059 | Trust, safety and social |

**How to use this guide**
- Section 1 is the answer to "why is this a real project?". Every member should be able to give it.
- Section 3 lists the numbers. Learn the ones in bold.
- Section 4 has one part per member. Each member answers questions on their own module, and each should be able to give the 30-second summary of the other three.
- Sections 6 and 7 are the honest answers. If an examiner finds a weakness, it is better that we named it first.

**Golden rule:** say what the code does and what was measured. If something was not measured (for example, call quality across real wide-area networks), say so openly and point to §5.7 and §6.3. The report never estimates such values, and neither should we.

**Code anchors:** line numbers refer to the submitted commit of `backend/server.py` (3,883 lines) and `frontend/src/App.js` (4,180 lines). If they drift, search for the function name.

---

## 0. The 60-second pitch

> Rubaru is random video chat for verified college students in India. You sign up with your college e-mail, prove you own it with a one-time code, pick a mode (same college, same network or cross-college) and are matched with another student. You can video-call, chat, share your screen and skip to the next person.
>
> The browsers exchange video directly over WebRTC. Everything around the call is ours:
> - the identity model;
> - a matchmaker that runs on two server instances sharing Redis and never pairs anyone twice;
> - signalling that only relays between the two members of a call;
> - a recovery ladder for networks where a direct path fails;
> - moderation, blocking and reporting.
>
> We back it with 146 backend tests, 19 frontend tests, a two-browser end-to-end call, and 144 benchmark runs that formed 64,140 pairs with zero violations.

---

## 1. Why Rubaru is a non-trivial systems project

**The challenge you will hear:** "Omegle clones are a weekend WebRTC tutorial. What did you actually build?"

**Short answer:** a tutorial shows the 5% that browsers already provide: `getUserMedia`, an offer, an answer, and STUN. The other 95% is what makes random video chat safe and reliable for real users. Report Table 2.2 compares the two line by line.

| Concern | Tutorial | Rubaru | Why it is hard |
|---|---|---|---|
| **Identity** | Anonymous socket | College-domain policy, OTP with a five-guess cap, bcrypt, rotating refresh tokens with reuse detection | Without accountability random chat fails; that is why Omegle shut down in 2023 (report §1.2, §2.1). |
| **Matching** | Pair the first two waiting sockets in one process | Mode-specific Redis queues shared by **two** API instances; atomic claim; cross-college and block constraints; repair of simultaneous arrivals | Distributed race conditions: two servers can grab the same user, or two users can enqueue into an empty queue at the same instant and never meet. |
| **Signalling** | Relays any message to any socket id | Authenticated sockets; every relay checks call membership and blocks; a readiness barrier before the offer | A tutorial relay lets any user send SDP or chat to any user id. |
| **Connectivity** | STUN only; the call hangs behind strict NAT | ICE-candidate buffering, ICE restart, relay-only rebuild, managed fallback, and a server-side TURN probe written from the RFC wire format | Campus and mobile NATs are exactly where students are. |
| **Safety** | None | Moderation, block and report, 19 per-user and per-IP rate limits, a block cache invalidated across instances | Safety must hold on every path, not just the UI. |
| **Evidence** | "It worked when we tried it" | 146 + 19 tests, a concurrent test with 40 users on real Redis, a two-browser WebRTC test, 144 recorded benchmark runs, and a script that checks every Chapter 5 number against the JSON | The board can re-run all of it. |

**Three concrete examples of non-trivial engineering**

1. **A race we found and fixed** (Rohit).
   - Two students press *Connect* at the same moment on an empty queue.
   - Both see nobody, so both enqueue, and neither ever pops the other.
   - A tutorial matcher waits forever.
   - Our *repair step* (Algorithm 2): a waiting user's poll looks only at entries *ahead* of it and claims the first compatible one. Looking only ahead means two waiting users never try to claim each other at once.
   - Tested with 40 concurrent users from 20 colleges on real Redis (`test_redis_concurrent_arrivals_pair_everyone_exactly_once`).
2. **A protocol we implemented from bytes** (Poshith).
   - `/api/turn-check` does not trust the configuration: it performs a real TURN allocation.
   - It encodes the STUN/TURN binary messages itself: Allocate, then a 401 with REALM and NONCE, then the MD5 long-term key, then an authenticated Allocate with HMAC-SHA1 MESSAGE-INTEGRITY, then a Refresh with LIFETIME 0.
   - The encoders are tested against a loopback responder.
3. **Security that holds under theft** (Rahul and Romith).
   - Refresh tokens are single-use: a stolen token that is used twice revokes the whole session family.
   - A block published on one server instance reaches the other instance's cache over Redis pub/sub at once, instead of after a 30 s TTL.

**If they say "it is just CRUD plus a library":** WebRTC gives us a peer connection. It does not give us:
- who may join;
- who may be paired with whom, across two servers;
- who may send signalling to whom;
- what to do when ICE fails;
- how to stop abuse.

Those are our 34 REST routes, 13 Socket.IO events and 13 MongoDB collections. The line counts do not make the case; the failure modes we handle do.

---

## 2. Team ownership and the interfaces between modules

Report §4.3 and Table 4.3 give the split. Each member owns one vertical slice, from database to UI to tests, and wrote the report sections for it. Chapters 1, 2 and 6 were written jointly. Any change to an interface that two modules share was reviewed by both owners.

| Member | Server | Client | Tests and evidence |
|---|---|---|---|
| **Rahul** (identity and access) | Domain policy and college mapping; OTP; registration, login and bcrypt; access tokens and rotating refresh tokens with reuse detection; lockout and auth rate limits | Refresh interceptor; sign-up and login screens | OTP, token, lockout and domain tests; domain-filter accuracy (Table 5.4) |
| **Rohit** (matchmaking and platform) | Redis queue design; scan, claim and repair (Algorithms 1–2); pending matches and `match_found`; same-network bucketing; MongoDB schema and indexes; rate limiter; Render deployment | Connect tab | Matchmaking and concurrency tests; `benchmark_metrics.py` (Figure 5.2, Table 5.3) |
| **Poshith** (calls and connectivity) | Socket.IO signalling and the `call_ready` barrier; TURN probe; Daily fallback | VideoCall lifecycle, ICE buffering, recovery ladder (Algorithms 3–4), screen sharing, quality badge, network test | Signalling and STUN/TURN tests; two-browser WebRTC test (Figure 5.1, Table 5.6) |
| **Romith** (trust, safety and social) | Moderation; block and report; block cache and its cross-instance invalidation; relay membership checks; friends, direct messages, friend calls; study endpoints | History and Profile tabs | Safety, cache and social tests; moderation accuracy (Table 5.5) |

**Where the modules meet.** Know these hand-offs; examiners like "what happens between your part and theirs?"

1. **Rahul → everyone:** every REST call and every socket registration depends on Rahul's access token. The client refreshes it on a 401 and before registering its socket.
2. **Rohit → Poshith:** `create_match` writes the `call_history` document with both participants. The requester becomes the initiator; the partner gets a pending match and a `match_found` push. Poshith's call page then loads `/api/calls/session/{id}`.
3. **Romith → Rohit and Poshith:** `are_users_blocked_cached` is used inside the matcher's compatibility check (Rohit) and inside `relay_allowed` for every signalling relay (Poshith). `relay_allowed` also reads the participants that Rohit's `create_match` stored.
4. **Poshith → Rohit:** the per-call socket closes at the end of every call. Rohit's disconnect handler therefore clears the queue only when a user's *last* socket closes (see §6).

---

## 3. Numbers cheat sheet

All values are measured; the source is given for each. **Bold** = learn it.

| Quantity | Value | Source |
|---|---|---|
| REST routes / Socket.IO events | **34 / 13** | `server.py`; contract test; Appendix A |
| MongoDB collections / indexes | 13 / 25 (5 of them TTL) | `server.py` startup; report §4.2 |
| Backend tests | **146 passed** in 21.9 s (6 use real Redis, 3 a live uvicorn server) | `cd backend && .venv/bin/python -m pytest` |
| Tests by area | contract 8, identity 70, matchmaking 23, real Redis 3, calls 13, safety and social 29 | Table 5.2 |
| Frontend | **19 Jest tests** pass; ESLint 0 errors; production build compiles | `frontend/` |
| Benchmark | **144 runs**, **64,140 pairs**, 128,280 users matched; **0** duplicate calls, **0** errors, **0** same-college pairs in cross-college runs | `test_reports/phase1_metrics.json` (commit `5ee250c`, clean tree) |
| Pairing p50, engine in process | **79.3–102.6 µs**, flat for N = 100…2000 | Figure 5.2a |
| Pairing p50, engine on Redis | **0.56–0.88 ms** | Figure 5.2b |
| Pairing p50, HTTP endpoint on Redis | 1.27–1.74 ms (an empty endpoint costs 0.14–0.18 ms through the same harness) | Figure 5.2d |
| Throughput, sequential, one process | engine 8,185–10,895 pairs/s; engine on Redis 415–767; HTTP 625–898; HTTP on Redis 188–321 | §5.4 |
| Cost of correctness | before the claim and block check (commit `f082379`): 41.6–63.7 µs and 0.41–0.68 ms | §5.4 |
| Two-browser call | **both videos playing 1,011 ms** after the first click; chat delivered; end-call re-queues the peer | `test_reports/e2e_browser_call.json` |
| Match discovery, waiting user | **push 47 ms median** (38–54) vs **poll only 352 ms** (89–666); click to remote video 371 vs 698 ms | Figure 5.1 |
| Domain filter | **170/170** correct in dev and prod; check 1.53–1.54 µs | Table 5.4 |
| Moderation, chat | precision **0.9565**, recall **0.5946**, F1 0.7333 (96-message synthetic corpus) | Table 5.5 |
| Moderation, bio | precision 0.7805, recall 0.5614 | Table 5.5 |
| STUN/TURN (p50) | Binding encode 259.5 ns; Allocate with integrity 2,765.3 ns; 401 decode 1,749.3 ns; loopback STUN 0.095 ms; TURN handshake 0.183 ms | Table 5.6 |
| Block-cache hit | 945.8 ns p50 | Table 5.6 |
| Report | **54 pages** (9 front-matter pages, Chapters 1–6, Appendix A, 41 references) | `main.pdf` |

**Not measured: say so if asked.**
- Round-trip time, loss and relay use across real campus/cellular networks (§5.7, §6.3 — requires deployed TURN credentials).
- Behaviour under load from many concurrent clients. The 40-user test checks correctness, not capacity.
- MongoDB Atlas latency.
- Video quality (no MOS score).

---

## 4. Per-member questions and answers

### 4.1 Rahul: identity and access

**30-second summary:** a student proves ownership of a college mailbox with a one-time code, creates a bcrypt password, and gets a 12-hour access token plus a 30-day refresh token. The refresh token is single-use and rotated; reusing one revokes every session of that user. Login and OTP are rate-limited per IP, per account and per pair.

**Q: How do you decide that an e-mail belongs to a college?** (`is_valid_college_email`, `server.py:298`; Eq. 3.1)
- The domain must be one of 113 whitelisted institutional domains, a sub-domain of one *on a label boundary*, or end in `.ac.in`, `.edu.in` or `.ernet.in`.
- Development-only test domains are refused when `APP_ENV=production`.
- Evaluated on 170 addresses: 113 whitelisted, 30 suffix-only, 5 sub-domains, 10 public providers, 8 look-alike spoofs and 4 development-only domains. All 170 were correct in both configurations (Table 5.4).

**Q: Can I spoof it with `nitt.edu.example.com` or `evilnitt.edu`?**
No. The comparison works on whole labels, not substrings:
- `student.nitt.edu` is accepted, because it ends in the label sequence `nitt.edu`;
- `evilnitt.edu` is rejected, because `evilnitt` is not `nitt`;
- `nitt.edu.example.com` is rejected, because it ends in `example.com`.

All 8 spoofs in the corpus are rejected.

**Q: A six-digit OTP has only a million values. Is it brute-forceable?** (`verify_otp`, `server.py:2313`; Eq. 3.2)
- The code comes from `secrets.randbelow`. It expires after 10 minutes, is single-use, and is compared in constant time (`hmac.compare_digest`).
- Each wrong guess increments `failed_attempts` on the code. After **5** wrong guesses the code is destroyed (HTTP 429).
- So one code falls with probability at most 5/10⁶, and n codes with at most 5n/10⁶.
- n is itself bounded: 3 codes per address per 10 minutes, and 60 OTP e-mails per IP per hour.

**Q: How are passwords stored?**
With bcrypt (`hash_password`, `server.py:1982`; `bcrypt.gensalt()` default cost 12). It is salted and deliberately slow (Provos and Mazières, cited in the report).

**Q: JWT pitfalls?** (`decode_access_token_value`, `server.py:1012`; Eq. 3.3)
- The algorithm is pinned to HS256, so `alg=none` and algorithm-switch attacks fail.
- A `type` claim stops a refresh token being used as an access token (RFC 8725 advice).
- The subject must still exist as a user.

**Q: Why rotating refresh tokens with reuse detection?** (`refresh_session`, `server.py:2495`)
- Each refresh token has a `jti` stored in `refresh_tokens`. Using it marks it revoked (an atomic `find_one_and_update` on `revoked: false`) and issues a new pair.
- If a revoked token is presented again, someone holds a copy. The server then revokes *every* refresh token of that user.
- So a thief and the real user cannot both keep a session: the second use of the same token ends it for both, and the user signs in again.
- Logout revokes the presented token.

**Q: Why is the access token in `localStorage`? Isn't that an XSS risk?** *(honest answer)*
- Yes. The socket handshake authenticates with the token, so the client keeps it in `localStorage`; a cross-site scripting bug could read it.
- The refresh token stays in an `HttpOnly` cookie, and the access token lives only 12 hours.
- The fix is cookie-only authentication for sockets as well (Chapter 6, §6.3 and §6.4).

**Q: What happens with two tabs open?** *(honest answer; Ch. 6 §6.3)*
- The client's single-flight refresh (`refreshInFlight`, `App.js:357`) works within one tab.
- Two tabs that refresh at the same instant present the same token. The slower request looks like reuse, every token is revoked, and that tab is signed out.
- It fails *safe* (a sign-out, not a breach). A fix would be a short grace window for the previous token, or a lock shared between tabs.

**Q: How do you stop password guessing?** (`login`, `server.py:2422`; `RATE_LIMITS`, `server.py:198`)
- **Per (IP, account):** 5 failures lock that pair for 15 minutes. The lock is checked *before* the password.
- **Per IP, across accounts:** 50 failures per 15 minutes.
- **Per account, across IPs:** 20 failures per 15 minutes. This stops a botnet that rotates IP addresses.
- An unknown e-mail and a wrong password return the same message, so accounts cannot be enumerated.

**Q: Why no Google sign-in?**
The legacy integration used a third-party OAuth broker that only works on that vendor's hosts. The button is hidden unless `REACT_APP_ENABLE_GOOGLE_OAUTH=true`, and Jest tests guard this gate. The backend callback applies the same domain policy.

### 4.2 Rohit: matchmaking and platform

**30-second summary:** each mode has a Redis list as its queue. A request pops at most L = 8 entries, skips stale ones, puts incompatible ones (same college in cross-college mode, or blocked) back at the head in order, and *claims* the first compatible user atomically. A user who is already waiting runs a repair step that claims a compatible user ahead of it. The waiting partner is told by a `match_found` push, with polling as the fallback. Latency is flat in N because a request touches at most 8 entries.

**Q: Walk us through FindMatch.** (`find_match`, `server.py:1397`; Algorithm 1)
1. If the requester's queue state is `claimed`, another request is pairing them right now: return and wait for the pending match.
2. If they are already waiting in this queue: refresh the TTLs and run **Repair** (`claim_waiting_partner`, `server.py:1346`; Algorithm 2).
3. Otherwise **scan** (`scan_queue_for_partner`, `server.py:1308`). Up to 8 times, pop the head:
   - **stale, claimed or own entry:** drop it;
   - **incompatible:** set it aside;
   - **compatible:** try to claim it.
4. Put the set-aside entries back at the head *in their original order*, so the queue stays FIFO.
5. **Claimed someone:** `create_match` writes the call, the requester is the initiator, and the partner gets a pending match and a `match_found` push.
6. **Claimed nobody:** enqueue the requester.

**Q: Redis LPOP is already atomic. Why do you need a claim?** (`claim_match_queue_state`, `server.py:1233`)
- LPOP makes one *list entry* go to one caller. But a user can have more than one entry (re-queues, a scan putting entries back), and their own poll can run at the same time.
- The claim is one Redis transaction: `GET` the user's state, then `SET state = claimed XX EX 10`.
- Only the request that read the *live* state may pair that user. Any other claimer sees `claimed` and backs off.
- `XX` means a user whose state has expired cannot be claimed.
- Result: nobody is paired twice, even across two instances. We measured 0 duplicate calls in 144 runs, and the concurrent test asserts that every user learns of exactly one call.

**Q: Why does the repair step look only *ahead* of the waiting user?**
If two waiting users each tried to claim the other, they could both claim themselves first and then both fail. When everyone looks only ahead, the user nearer the tail claims the one nearer the head, never the reverse.

**Q: Prove cross-college mode never pairs two students from one college.**
- The compatibility check runs *before* the claim, in both the scan and the repair step, and rejects a candidate from the requester's college.
- Measured: 0 same-college pairs in 96 cross-college runs, and in the 40-user concurrent test.
- Leftover users in every cross-college run came from a single college (96/96). In the skewed scenario all 752 leftovers were from the dominant college, which had no admissible partner left.

**Q: Why L = 8? What if more than 8 incompatible users are at the head?**
- The bound fixes the cost of one request at O(L) queue operations, whatever the queue length. That is why Figure 5.2 is flat.
- If more than 8 incompatible users sit at the head, this request does not see a compatible user further back. It enqueues, and a later arrival or a repair poll pairs it.
- The cost shows up in the skewed scenario's lower throughput on Redis (415–487 pairs/s for the engine). The bound is configurable (`MATCH_SCAN_LIMIT`).

**Q: Why both push and polling?**
- Push (`match_found` on the dashboard socket) is fast: the waiting user learned of a match in a median 47 ms, against 352 ms with polling alone (Figure 5.1).
- Polling every 650 ms remains as the fallback if the socket is reconnecting; the pending match waits for up to 30 s.
- After 60 s without a match, the client cancels its queue entry on the server.

**Q: What are the TTLs, and why?**
- Queue state: 20 s, refreshed on each poll, so a closed tab disappears quickly.
- Pending match: 30 s.
- Claim marker: 10 s, so a crashed claimer cannot block a user for long.

**Q: How does same-network mode know two students share a Wi-Fi?** (`derive_same_network_buckets`, `server.py:1601`; Eq. 3.7)
- The key is the egress address: a public IPv4 address as is, a private IPv4 /24, or an IPv6 /64.
- The browser also derives a privacy-preserving fingerprint from its own ICE host candidates. It is appended to the bucket list but does **not** change the key in this version; browsers often hide host addresses behind mDNS names anyway.
- **Honest limits:** carrier-grade NAT can merge unrelated mobile users, and a campus with several egress addresses splits into several buckets.

**Q: What if Redis goes down?**
- In development the server falls back to in-process structures.
- In production it refuses to start without Redis (`REQUIRE_REDIS_IN_PRODUCTION`), because two instances with private queues would never pair users across them.

**Q: How does the rate limiter work?** (`increment_rate_limit`, `server.py:1029`)
- On Redis it is a fixed-window counter: `INCR`, with `EXPIRE` on the first hit. In memory it is a sliding log.
- There are 19 named limits, from `match_find` (240/min) to `turn_check` (6 per 5 min).
- **Honest note:** a fixed window can admit up to twice the limit across a window boundary. We accept that for these limits.

**Q: How is it deployed?** (`render.yaml`)
- An API web service with **2 instances**.
- A Render key-value store (Redis).
- A static site with security headers.
- MongoDB Atlas.

Socket.IO uses Redis as its message manager, so an event reaches a socket on either instance.

### 4.3 Poshith: real-time calls and connectivity

**30-second summary:** both peers load the call session, then signal `call_ready`, and the server releases them together. The initiator sends the offer; ICE candidates that arrive early are buffered. If no video arrives in 12 s, or the connection fails, a four-tier ladder escalates: STUN-first P2P, ICE restart, TURN-only rebuild, managed Daily fallback. The server can prove its TURN credentials work by performing a real allocation.

**Q: Explain call set-up.** (Figure 3.2)
1. Both clients fetch `GET /api/calls/session/{id}` (`server.py:2971`). It checks membership and blocks and returns the provider and ICE servers.
2. Each emits `call_ready` (`server.py:3400`). The server adds the user to a Redis set `call:ready:<id>` and releases both peers only when both are in it.
3. The initiator creates the offer, the answerer replies, and candidates trickle through `ice_candidate`.

**Q: Why the readiness barrier?**
Without it, the initiator's offer can arrive before the other browser has attached its handlers. The offer is lost and the call hangs on "Negotiating". The barrier removes that race.

**Q: Why buffer ICE candidates?** (Algorithm 3; `App.js:2522`, `App.js:2834`)
- `addIceCandidate` fails if the remote description is not yet set, and candidates often arrive before the SDP has been applied.
- We queue them in `pendingIceCandidatesRef` and flush in order once `setRemoteDescription` completes, so none are lost.

**Q: What happens when the direct path fails?** (Algorithm 4; `escalateConnectionRecovery`, `App.js:2643`; watchdog at `App.js:2589`)
- **Trigger:** a 12 s watchdog (no remote video), or the connection state becoming failed.
- **Tier 1:** STUN-first, `iceTransportPolicy: all`, so a direct path is preferred.
- **Tier 2:** the initiator sends an ICE restart offer. The answerer waits 5 s for the initiator before escalating itself.
- **Tier 3:** if TURN is configured, rebuild with `forceRelay`, that is `iceTransportPolicy: relay`.
- **Tier 4:** fall back to Daily if it is configured. Otherwise show "Could not build a stable route… Skip to the next match".
- Each step is guarded by a one-way flag per call, so the ladder cannot loop and ends after at most three escalations.
- When Daily is available, the watchdog goes straight to it.

**Q: When is Daily used?** (§3.4, "Call-provider selection")
If Daily is fully configured, cross-college and friend calls use it as the primary provider, and same-college and same-network calls use it as the last fallback. Native WebRTC is the default.

**Q: What does `/api/turn-check` prove?** (`check_turn_url`, `server.py:1902`)
1. Allocate, answered with 401 plus REALM and NONCE.
2. Long-term key = MD5(username:realm:password).
3. Allocate again with MESSAGE-INTEGRITY (HMAC-SHA1).
4. Refresh with LIFETIME 0 to free the allocation at once.

- A pass proves the relay accepts our credentials.
- It does **not** require sign-in (safe because it returns only booleans, latencies and errors, never credentials), and is rate-limited per IP to 6 checks per 5 minutes (whereas `/api/rtc-config` requires sign-in because it returns TURN credentials).
- **Caveat:** `rtt_ms` is measured from the *server* to the relay, rounded to whole milliseconds; it is not the student's latency.

**Q: Is the video encrypted? Can your server see it?**
- **P2P and TURN:** WebRTC media is always DTLS-SRTP. A TURN relay forwards packets it cannot decrypt.
- **Daily path:** an SFU terminates encryption per hop.
- **Chat:** it goes through our server, which moderates it, so it is not end-to-end encrypted. That is deliberate.
- **Future:** SFrame (RFC 9605) with WebRTC Encoded Transform (Chapter 6).

**Q: Screen sharing: do you renegotiate?**
- No. `replaceTrack` swaps the outgoing video track on the existing sender (`App.js:3052`, and back at `App.js:3008`), so there is no new offer and answer.
- A `screen_share` event tells the peer to letterbox the video instead of cropping it.

**Q: How do you show call quality?** (`getStats()`, `App.js:2738`, every 3 s)
- **Poor:** RTT above 0.4 s, or loss above 8%.
- **Fair:** RTT above 0.2 s, or loss above 3%.
- The badge also shows when the selected candidate is a relay.
- The video sender is capped at 1.5 Mbit/s (`App.js:2579`).

**Q: How did you test WebRTC without cameras?** (`e2e/`)
- Two headless Chromium users (from IIIT Lucknow and IIT Bombay) use synthetic camera devices against the production build and the real backend.
- Both played the other's video 1,011 ms after the first click; chat was delivered; ending the call re-queued the peer.
- **Caveat:** loopback only, with no NAT or TURN, and in-memory MongoDB and queues. Cross-network WAN trials remain future work (§5.7).
- The backend test `test_webrtc_signaling_relay_end_to_end` drives real Socket.IO clients through a live uvicorn server.

### 4.4 Romith: trust, safety and social

**30-second summary:**
- Text is moderated by context: names, chat and messages may contain contact details, but bios may not.
- Blocking takes effect everywhere: queues are purged, the matcher skips blocked pairs, and every relay checks the block.
- A per-process block cache keeps relays fast, and Redis pub/sub keeps both instances' caches in step.
- Every relay must name a call that both users belong to.

**Q: How does a block take effect end to end?** (`block_user`, `server.py:2861`)
1. A directed block record is written.
2. `publish_block_change` (`server.py:924`) updates this instance's cache and publishes the change on `events:block-cache`.
3. Both users are removed from every queue, and pending matches between them are discarded.
4. Enforcement points:
   - the matcher's compatibility check;
   - the call-session endpoint and `call_ready`;
   - every `offer`, `answer`, `ice_candidate`, `screen_share` and `chat_message` relay;
   - friend add, direct messages and ice-breakers.

Report-and-block (`report_user` with `auto_block`) runs the same purge. We fixed that this semester.

**Q: Why a cache? Why pub/sub?** (`are_users_blocked_cached`, `server.py:898`; `listen_for_block_changes`, `server.py:938`)
- Relays are frequent: up to 600 ICE messages per minute per user are allowed. A MongoDB query per relay would dominate, while a cache hit costs 945.8 ns.
- The cache is per process, with a 30 s TTL and at most 50,000 entries.
- Without invalidation, the *other* instance could keep relaying for up to 30 s after a block. Pub/sub makes the change take effect on both instances at once.
- An unblock publishes "forget this pair" rather than "not blocked", because the reverse direction may still be blocked.

**Q: What if a pub/sub message is lost?**
- Pub/sub keeps no history. If the listener's connection drops, it resubscribes after 1 s, and a message published in that gap is missed.
- The 30 s TTL then bounds how stale the cache can be.
- Redis Streams would give replay; that is in Future Scope.

**Q: What stops user A sending an offer or chat to user B, who is not in their call?** (`relay_allowed`, `server.py:987`)
- Every relay names a `call_id`. Both the sender and the target must be among that call's participants (looked up once and cached for 10 minutes), the sender cannot target themselves, and the pair must not be blocked.
- Before this semester's fix, relays checked blocks but not call membership.
- `end_call` is participant-only and idempotent, and the duration is measured on the server from `call_ready`.

**Q: How good is the moderation?** *(honest answer; Table 5.5; `content_is_disallowed`, `server.py:811`)*
- **Chat:** precise but low recall. Precision is 0.9565 and recall 0.5946: it misses 15 of 37 violations.
- **What it misses:** all 8 obfuscated profanities (`f*ck`, `sh1t`, `f u c k you`), inflections (`fucking`), 2 of 10 severe-harm phrases (`k y s`, `go k!ll yourself`), and 2 of 7 spam messages.
- **Bios:** it misses all 9 reformatted contact details, and wrongly blocks 7 of 8 harmless mentions of platforms such as Instagram.
- **The corpus:** 96 synthetic, hand-labelled messages; not user data and not a public benchmark.
- **Why ship it:** it costs about 2.7 µs per message and blocks blatant abuse. Blocking and reporting are the main defence. The roadmap is text normalisation and a trained classifier for Hindi, English and Hinglish.

**Q: Can strangers swap phone numbers in chat?**
- Yes. Chat is checked with `forbid_contact=False`, and all 11 contact-detail messages pass in chat.
- Our reasoning: a bio is shown to every partner, so contact details are blocked there; chat is a private exchange between two users who chose to share.
- It is a policy setting, and we report it openly.

**Q: What happens to a report?**
- It is stored with one of seven reasons (harassment, hate, spam, sexual content, violence, impersonation, other), details and the call id. It can also block at once.
- There is **no admin review console** in this release. A seeded account has `role: admin`, but no endpoint checks roles yet. The console is Future Scope (§6.4).

**Q: Social features?**
- Friends:
  - adding a friend is rate-limited and refused for a blocked pair;
  - direct messages are moderated;
  - friend calls use `friend_call_invite`, `friend_call_accept` and `friend_call_decline`, with validated call ids.
- History tab: shows past calls with server-measured durations. The "0" display bug for short calls is fixed.
- Profile tab: bios are moderated with contact details forbidden.
- Study endpoints (`/api/study/*`): they check existence and membership and moderate content, but **have no UI**. Call them backend-ready.

---

## 5. Design-decision questions (any member)

**Q: Why P2P with a fallback instead of an SFU for every call?**
- For one-to-one calls an SFU forwards the same bytes a relay would, and also terminates encryption.
- P2P costs us no media bandwidth and keeps DTLS-SRTP end to end between the browsers. Relays and Daily are used only when needed.
- We did **not** measure what fraction of calls need a relay (§5.7), so we make no cost-saving claim.

**Q: Why a monolith (two large files)?**
- It was fast to build, deploy and test as one service, and a team of four could own vertical slices inside it.
- The cost: shared global state, tests that patch module globals, and a call lifecycle in `App.js` that cannot be unit-tested in isolation.
- The plan is domain-driven modules: identity, matchmaking, calls, safety, social and diagnostics (Evans 2003; §6.4).

**Q: Why Redis and MongoDB, not one database?**
- Queues, claims, pending matches, presence, rate limits and Socket.IO fan-out are short-lived, high-rate and need atomic operations with TTLs. That is Redis.
- Users, calls, friends, blocks, reports and tokens are durable documents. That is MongoDB, with TTL indexes for OTPs, verifications and tokens.

**Q: How many users can it handle?**
- We measured *per-request cost*, not capacity. The matcher's cost is flat in N, and one process forms 188–321 pairs/s through HTTP on Redis with sequential requests.
- We did not load-test with many concurrent clients, and we will not extrapolate.

**Q: How do we know your numbers are real?**
- `test_reports/phase1_metrics.json` records the commit (`5ee250c`, clean tree), CPU, library versions, methodology and caveats, with every run kept.
- `tools/check_report.py` re-checks 58 values in Chapter 5 against the two JSON files, and checks citations and cross-references. Anyone can re-run `benchmark_metrics.py`.

**Q: The domain filter scored 100%. Isn't that suspicious?**
- It shows the implementation matches its *specification* on a corpus built from that specification, including spoofs.
- It does not measure coverage of real colleges: a college outside the whitelist and the three suffixes is still rejected.

**Q: Why is the matcher slower than last time (79 µs vs 42–64 µs)?**
- The earlier run had no claim, no block check and no bounded scan, so it could pair a blocked pair or, under races, the same user twice.
- About 40 µs in process is the block-cache lookup and the claim. On Redis it is one extra transaction.
- That is the cost of correctness, and we report it (§5.4).

---

## 6. What we fixed this semester

This list shows we test our own work. Each item has a regression test.

| Area | Problem | Fix |
|---|---|---|
| Matchmaking | Two simultaneous arrivals could both wait forever; a stale head could strand users | Bounded scan, atomic claim, and the repair step; a 40-user concurrent test on real Redis |
| Matchmaking | A blocked pair waiting in one queue could be matched | Block check inside the matcher |
| Matchmaking | The waiting partner learned of a match only at its next poll | `match_found` push; median discovery 352 ms → 47 ms |
| Matchmaking | A client that timed out stayed queued | Cancel on the server at 60 s; queue TTL 20 s |
| Presence | Closing the per-call socket purged the user's queue entry, so a quick *Next* could lose a fresh match | Purge only when the user's *last* socket closes; presence counts sockets |
| Identity | Unlimited OTP guesses | Code destroyed after 5 wrong guesses |
| Identity | No working refresh; 7-day access tokens | 12 h access token; rotating refresh with reuse detection; client interceptor |
| Identity | Lockout per (IP, account) only | Added per-IP and per-account caps; sub-domains accepted on label boundaries |
| Safety | Report-and-block did not purge queues; a block reached the other instance only after 30 s | Same purge as block; pub/sub invalidation |
| Signalling | Relays checked blocks but not call membership; `end_call` was not participant-checked; the client sent the call duration | Membership check on every relay; participant-only, idempotent `end_call` with server-measured duration |
| Platform | `/api/rtc-config` exposed TURN credentials without sign-in | Requires a session |
| Study | No membership or moderation checks | Existence, membership and moderation checks |
| UI | "Find AI Match" only ran a normal search; a stale online count; "0" shown for short calls | Card removed; count refreshed on registration; durations formatted |
| AI | An ERROR was logged on every ice-breaker request when no model was configured | Fixed fallback answers returned quietly |

---

## 7. Known limitations (report §5.7 and §6.3)

1. **Proxy-address assumption.**
   - With `TRUST_PROXY_HEADERS` set, the server uses the first `X-Forwarded-For` entry for per-IP limits and same-network buckets.
   - If the platform appends to a client-supplied header instead of overwriting it, a client could choose that address. We could not confirm Render's behaviour.
   - The per-account login cap backs up the per-IP limits.
2. **Shared TURN credentials.** `/api/rtc-config` needs sign-in, but every user receives the same credential, which could be extracted. The fix is short-lived per-user credentials.
3. **Same-network mode** keys on the egress address, so carrier-grade NAT and campuses with several egress addresses cause errors in both directions.
4. **Token handling:** the access token is in `localStorage`, and the refresh race between tabs signs one tab out (§4.1).
5. **Moderation recall** is low on obfuscated text.
6. **Evaluation scope:**
   - all measurements are on one VM on loopback;
   - there are no cross-network numbers;
   - there was no load test with many concurrent clients.
7. **Monolith files:** `server.py` and `App.js` are each about 4,000 lines.

---

## 8. Do not overclaim

| Do not say | Say instead |
|---|---|
| "Calls work on every network." | "The ladder and the TURN probe are implemented and tested on loopback; cross-network WAN measurements require deployed TURN credentials (§5.7)." |
| "It scales to thousands of users." | "Per-request cost is flat in N and correctness holds under 40 concurrent users; capacity was not load-tested." |
| "We have AI matching." | "`/api/ai/suggest-match` is backend-ready, but the client has no AI matching. Ice-breakers in a call come from a model if one is configured, otherwise from a fixed list." |
| "We have Study Buddy." | "The study APIs are backend-ready; the UI is future work." |
| "Admins review reports." | "Reports are stored; the review console is future work." |
| "Moderation blocks abuse." | "It blocks blatant abuse with high precision but low recall; obfuscated text passes." |
| "Same-network uses Wi-Fi fingerprinting." | "Same-network keys on the egress address; the fingerprint is computed but does not change the key." |
| "Video is end-to-end encrypted everywhere." | "P2P and TURN media are DTLS-SRTP between browsers; the Daily path and chat are not end-to-end encrypted." |
| "Relaying saves X% of cost." | "We did not measure how often a relay is needed, so we make no cost claim." |

---

## 9. Demo script and fallback plan

### Before the session (the evening of 11 December)
1. Set the deployment secrets: `MONGO_URL`, `JWT_SECRET`, `REDIS_URL`, `RESEND_API_KEY`, and TURN or Metered.
2. Check that `/api/health` reports MongoDB and Redis reachable.
3. On the dashboard, run the network test. All three rows should pass: "Direct path (STUN)", "Relay path (TURN) from this device" and "TURN credentials (checked by server)".
4. Prepare two laptops and two verified accounts from **different colleges**, since cross-college mode refuses a same-college pair. Use a phone hotspot as backup Wi-Fi.

### Live demo (about 4 minutes; each owner drives their part)
1. **Rahul:** sign-up with a college e-mail and OTP. Show that a Gmail address is rejected. Log in.
2. **Rohit:** both laptops press *Connect* in cross-college mode. The match appears almost at once (the push). Mention the 47 ms vs 352 ms result.
3. **Poshith:** the video call. Show the quality badge, share the screen, and send a chat message. If asked, show the network test.
4. **Romith:** type a profane chat message to show it is refused. Press *Next* to show both users return to matching. In the next call, block the partner; when both press *Connect* again, they wait instead of being paired with each other. Open History and Profile.

### If the live demo fails (venue Wi-Fi, camera permission)
1. Run `cd backend && .venv/bin/python -m pytest`: about 22 s, 146 passed.
2. Open Figure 4.2. It shows real screenshots from the two-browser test, with two students from different colleges in a call.
3. Show `test_reports/e2e_browser_call.json` and Figures 5.1 and 5.2.
4. Run `python BTech_Proj_Report_Format/tools/check_report.py` to show that the report's numbers match the JSON.

### Before printing / submitting
- Fill in signature lines on the Declaration page and collect supervisor sign-off from Dr. Sushil Kumar Tiwari (Assistant Professor, Department of Information Technology).

---

## 10. Where to find things

| Topic | Report (54 pages) | Code or file |
|---|---|---|
| Objectives and board description | §1.4, Table 1.1 | — |
| Why not a tutorial | §2.5, Table 2.2 | — |
| Domain policy, OTP bound, JWT | §3.1, Eqs. 3.1–3.3 | `server.py:298`, `:2313`, `:1012` |
| Matchmaking | §3.2, Algorithms 1–2 | `server.py:1308` (scan), `:1233` (claim), `:1346` (repair), `:1397` (find) |
| Same-network | §3.3, Eq. 3.7 | `server.py:1601`, `App.js:262` |
| Architecture | §3.4, Figure 3.1 | `render.yaml` |
| Signalling, ICE buffer, ladder | §3.5, Figure 3.2, Algorithms 3–4 | `server.py:3400`; `App.js:2522`, `:2589`, `:2643` |
| Data model, Redis keys | §4.2, Figure 4.1, Table 4.2 | `server.py` startup indexes |
| Team ownership | §4.3, Table 4.3 | this guide, §2 |
| Modules | §4.4.1–4.4.4 | — |
| UI screenshots | §4.5, Figure 4.2 | `BTech_Proj_Report_Format/Images/` |
| Tests | §5.2, Table 5.2 | `backend/tests/`, `frontend/src/App.test.js` |
| Two-browser call | §5.3, Figure 5.1 | `e2e/`, `test_reports/e2e_browser_call.json` |
| Matching results | §5.4, Figure 5.2, Table 5.3 | `test_reports/phase1_metrics.json` |
| Domain filter and moderation | §5.5, Tables 5.4–5.5 | `backend/tests/data/` |
| STUN/TURN and cache | §5.6, Table 5.6 | `backend/tests/_stun_loopback.py` |
| Limitations and WAN scope | §5.7; §6.3 | — |
| Future scope | §6.4 | — |
| REST and Socket.IO reference | Appendix A, Tables A.1–A.2 | `server.py` |
