"""Shared bootstrap for the Campuslink backend tests and benchmarks.

`runtime.py` reads its configuration from the environment at import time (and
calls `load_dotenv()`, which never overrides variables that already exist).
Forcing a known, offline configuration here keeps the tests hermetic even on
a developer machine whose `backend/.env` points at real MongoDB / Redis /
Resend / TURN services:

* MongoDB is replaced by `mongomock_motor` (an in-memory Motor implementation).
* `REDIS_URL` is blank, so runtime.py uses its built-in in-memory fallbacks for
  queues, pending matches, presence and rate limits.
* Every third-party key (Resend, Metered, Daily, Emergent) is blank.
"""

import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent

TEST_ENVIRONMENT = {
    "APP_ENV": "development",
    "ADMIN_EMAIL": "admin@campuslink.ac.in",
    "ADMIN_PASSWORD": "offline-test-only",
    "CLOUDINARY_URL": "",
    "ENABLE_GOOGLE_OAUTH": "false",
    "JWT_SECRET": "campuslink-test-only-jwt-secret-0123456789abcdef",
    # Never contacted: tests swap the Motor client for mongomock before use.
    "MONGO_URL": "mongodb://127.0.0.1:1/campuslink-tests-unused",
    "DB_NAME": "campuslink_test",
    "REDIS_URL": "",
    "RESEND_API_KEY": "",
    "EMERGENT_LLM_KEY": "",
    "METERED_APP_NAME": "",
    "METERED_API_KEY": "",
    "DAILY_ENABLED": "false",
    "DAILY_API_KEY": "",
    "TURN_URL": "",
    "TURN_USERNAME": "",
    "TURN_CREDENTIAL": "",
    "TRUST_PROXY_HEADERS": "false",
}


def load_server():
    """Import backend/server.py under the hermetic test configuration."""
    for name, value in TEST_ENVIRONMENT.items():
        os.environ[name] = value
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    import server  # noqa: WPS433 (import inside function is intentional)

    return server.rt


def reset_in_memory_state(server) -> None:
    """Clear every module-level in-memory store server.py falls back to."""
    server.redis_client = None
    for store in (
        server.matching_queues,
        server.match_queue_states,
        server.pending_matches,
        server.call_ready_states,
        server.in_memory_rate_limits,
        server.block_pair_cache,
        server.active_users,
        server.sid_user_map,
        server.active_calls,
        server.call_participants_cache,
    ):
        store.clear()


def start_local_redis():
    """Start a throwaway, non-persistent redis-server on a free loopback port.

    Returns (process, url), or (None, reason) when no redis-server binary is
    available, so callers can skip the Redis-backed variants cleanly.
    """
    import shutil
    import socket
    import subprocess
    import time

    binary = shutil.which("redis-server")
    if not binary:
        return None, "redis-server binary not found on PATH"

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    process = subprocess.Popen(
        [binary, "--port", str(port), "--bind", "127.0.0.1", "--save", "", "--appendonly", "no"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2) as conn:
                conn.sendall(b"PING\r\n")
                if conn.recv(16).startswith(b"+PONG"):
                    return process, f"redis://127.0.0.1:{port}/0"
        except OSError:
            time.sleep(0.05)
    process.terminate()
    return None, "redis-server did not become ready within 10 s"
