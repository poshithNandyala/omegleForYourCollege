# Browser end-to-end test

`run.sh` checks the whole product the way a student uses it: the React
production build in headless Chromium, talking to the real `backend/server.py`
over HTTP and Socket.IO, with a real WebRTC call between two browsers.

- `serve_demo_backend.py` serves the real ASGI app on `127.0.0.1:8001` with an
  in-memory MongoDB (`mongomock_motor`) and two seeded students
  (`asha@iiitl.ac.in`, `bilal@iitb.ac.in`, password `DemoPass123!`).
- `serve_spa.py` serves `frontend/build` on `127.0.0.1:3000` with the same
  single-page-app fallback as the Render rewrite rule.
- `two_browser_call.js` logs both students in, pairs them in cross-college
  mode, waits for each side to play the other's video (Chromium's synthetic
  camera), sends an in-call chat message and ends the call. It then measures
  how fast a waiting user learns of a match with the server's `match_found`
  push and with polling only.

```bash
e2e/run.sh 15 /tmp/campuslink-shots
```

Requirements: the backend virtualenv (`backend/.venv` with
`requirements-dev.txt`) and Playwright for Node with Chromium. Results are
written to `test_reports/e2e_browser_call.json`. Everything runs on one
machine, so the timings contain no real network latency, NAT or TURN relay.
