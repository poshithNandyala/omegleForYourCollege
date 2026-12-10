# CLAUDE.md — Project & Report Generation Context

This repository implements our 7th-semester B.Tech CSAI mini-project at **Indian Institute of Information Technology, Lucknow (IIIT Lucknow)**.

## 1. Official Academic & Evaluation Metadata
- **Product Name:** **Rubaru** *(legacy prototype codebase uses `CampusLink` — Phase 1 rebrands user-facing & API strings to `Rubaru`)*
- **Suggested Report Title:** `Rubaru: A Verified Cross-Campus Student Video Networking Platform`
- **Board Submission Description (Board 5, Group 32):**
  > **Rubaru** — random video chat for verified college students. Match instantly with students from campuses across India. Chat, video call, skip anytime. College email only — no bots, no fakes, no creeps.
- **Institute:** Indian Institute of Information Technology, Lucknow (`Lucknow - 226002, Uttar Pradesh, India`)
- **Degree / Branch:** `B.Tech. in Computer Science and Artificial Intelligence` *(Roll prefix: `LCI2023...`)*
- **Evaluation:** End-Semester Mini-Project Report & Presentation (`December 2026`)
- **Evaluation Board 5:** Dr. Shubhra Jain (Convener), Dr. Deepshikha Agarwal, Dr. Nitin Kumar (`11:10 AM`)
- **Group No.:** `32` (4 Members)
  1. `Rahul Bharadwaz Deevi` — `LCI2023019`
  2. `Rohit Segu` — `LCI2023056`
  3. `Nandyala Sai Ganesh Poshith` — `LCI2023032`
  4. `Romith` — `LCI2023059`
- **Supervisor:** `Dr. Sushil Kumar Tiwari` *(Use `[PLACEHOLDER: Designation & Department]` where exact faculty title is unverified)*
- **Registration Date (Certificate):** `Jul 2023`

## 2. Key Repository Paths
- `backend/server.py` — FastAPI + `python-socketio` ASGI monolith (34 REST routes, 13 Socket.IO events, 13 MongoDB collections with 25 indexes, Redis queues and pub/sub, RFC 5389/5766 binary STUN/TURN probes, content moderation, Daily.co fallback).
- `frontend/src/App.js` — React 18 SPA monolith (`RTCPeerConnection` lifecycle, async ICE candidate buffering, 4-stage recovery ladder, `replaceTrack` screen share, `getStats()` badge, WebRTC host-candidate subnet fingerprinting, `match_found` push with polling fallback, Omegle-style `skipToNext`, refresh-token interceptor).
- `backend/tests/` — pytest suite (145 tests), loopback STUN/TURN responder, `benchmark_metrics.py` (writes `test_reports/phase1_metrics.json`).
- `e2e/` — two-browser headless Chromium WebRTC test (writes `test_reports/e2e_browser_call.json`).
- `BTech_Proj_Report_Format/` — Official IIIT Lucknow LaTeX book template (`main.tex`, `frontstuff.tex`, `certi.tex`, `acknowledge.tex`, `abstract.tex`, `Ref.bib`, `Images/Logo_IIITL.png`, `Chapters/Chapter1.tex`–`Chapter6.tex`, `Appendices/AppendixTemplate.tex`).

## 3. Strict Engineering & Reporting Rules
1. **Zero Fabrication:** Every implemented feature, endpoint, constant, diagram, and experimental metric in the codebase or report MUST come directly from verified source code or measured test/benchmark runs (e.g., `test_reports/` JSON outputs). Never invent performance numbers, MOS scores, or fake citations.
2. **Explicit Placeholders:** Where live webcam screenshots, cross-network TURN RTT logs (requiring user `.env` secrets), or exact supervisor designation are unavailable in a sandboxed VM, insert clean, self-documenting `[PLACEHOLDER: ...]` blocks or a safe `\screenshotplaceholder` macro that falls back cleanly if the image file is absent so `pdflatex` never crashes.
3. **Preserve WebRTC & Signaling Integrity:** When rebranding `CampusLink` -> `Rubaru` or fixing edge cases, keep all Socket.IO event names, REST paths, and WebRTC SDP/ICE handling rock-solid and verified via automated tests + React build.
4. **Honest Scope:** Document unbuilt UI pieces (e.g., `/api/study/*` backend-only endpoints, `reports` admin console) accurately as backend-ready / Future Scope in Chapter 6 rather than claiming they have UI screens.
