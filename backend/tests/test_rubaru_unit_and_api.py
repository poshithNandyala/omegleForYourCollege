"""Rubaru backend unit + API tests.

Run from backend/:
    python -m pytest tests -v

Everything runs offline: MongoDB is an in-memory mongomock_motor client, Redis
is replaced by server.py's own in-memory fallbacks (REDIS_URL is blank), the
Resend email call is stubbed, and the STUN/TURN probes talk to a tiny loopback
UDP responder (tests/_stun_loopback.py). Section 10 repeats the queue and
rate-limit checks against a throwaway local redis-server when one is on PATH
(skipped otherwise). Section 11 serves the real ASGI app with uvicorn on
127.0.0.1 and drives the WebRTC signaling relay with two python-socketio
WebSocket clients.
"""

import asyncio
import hashlib
import hmac
import struct
import uuid
from datetime import timedelta

import jwt
import pytest

from _stun_loopback import start_loopback_server
from conftest import server

# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

run = asyncio.run


def insert_user(email, *, name="Test Student", college=None, password=None):
    """Insert a verified user straight into the (in-memory) DB and return
    (user_doc, access_token). Skips bcrypt unless a password is given."""
    user_id = f"user_{uuid.uuid4().hex[:12]}"
    doc = {
        "user_id": user_id,
        "email": email,
        "password_hash": server.hash_password(password) if password else "",
        "name": name,
        "college": college if college is not None else server.get_college_from_email(email),
        "email_verified": True,
        "interests": [],
        "looking_for": [],
        "bio": "",
        "online": False,
        "created_at": server.utcnow(),
    }
    run(server.db.users.insert_one(dict(doc)))
    return doc, server.create_access_token(user_id, email)


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def sent_emails(monkeypatch):
    """Stub the Resend SDK and capture every email the backend tries to send."""
    outbox = []
    monkeypatch.setattr(server, "RESEND_API_KEY", "re_test_key")
    monkeypatch.setattr(server.resend.Emails, "send", lambda params: outbox.append(params) or {"id": "test"})
    return outbox


def signup(api, email, password="Sup3rSecret!", name="Asha Verma"):
    """Drive the real OTP -> verify -> register flow over HTTP."""
    assert api.post("/api/auth/send-otp", json={"email": email}).status_code == 200
    otp_doc = run(server.db.otp_tokens.find_one({"email": email}))
    verify = api.post("/api/auth/verify-otp", json={"email": email, "otp": otp_doc["otp"]})
    assert verify.status_code == 200, verify.text
    register = api.post(
        "/api/auth/register",
        json={"email": email, "password": password, "name": name, "interests": ["Coding"]},
    )
    assert register.status_code == 200, register.text
    return register.json()


# --------------------------------------------------------------------------- #
# 1. Rubaru identity + preserved REST / Socket.IO contracts
# --------------------------------------------------------------------------- #

EXPECTED_ROUTES = {
    ("POST", "/api/auth/send-otp"), ("POST", "/api/auth/verify-otp"), ("POST", "/api/auth/register"),
    ("POST", "/api/auth/login"), ("GET", "/api/auth/me"), ("POST", "/api/auth/logout"),
    ("GET", "/api/auth/google"), ("POST", "/api/auth/google/callback"),
    ("GET", "/api/users/profile"), ("PUT", "/api/users/profile"), ("GET", "/api/users/{user_id}"),
    ("POST", "/api/friends/add"), ("DELETE", "/api/friends/{friend_id}"), ("GET", "/api/friends"),
    ("GET", "/api/friends/messages/{friend_id}"), ("POST", "/api/friends/messages"),
    ("GET", "/api/safety/blocks"), ("POST", "/api/safety/block"),
    ("DELETE", "/api/safety/block/{target_user_id}"), ("POST", "/api/safety/report"),
    ("GET", "/api/calls/history"), ("GET", "/api/calls/session/{call_id}"),
    ("POST", "/api/match/find"), ("POST", "/api/match/cancel"),
    ("POST", "/api/ai/suggest-match"), ("POST", "/api/ai/ice-breaker"),
    ("POST", "/api/study/create-session"), ("POST", "/api/study/{session_id}/join"),
    ("POST", "/api/study/{session_id}/solution"),
    ("GET", "/api/turn-check"), ("GET", "/api/rtc-config"), ("GET", "/api/health"), ("GET", "/api/stats"),
}

EXPECTED_SOCKET_EVENTS = {
    "connect", "disconnect", "register_user", "call_ready", "friend_call_invite",
    "friend_call_accept", "friend_call_decline", "offer", "answer", "ice_candidate",
    "screen_share", "end_call", "chat_message",
}


def fastapi_app():
    return server.socket_app.other_asgi_app


def test_api_identity_is_rubaru():
    assert fastapi_app().title == "Rubaru API"
    assert fastapi_app().openapi()["info"]["title"] == "Rubaru API"


def test_all_33_rest_routes_preserved():
    routes = {
        (method, route.path)
        for route in fastapi_app().routes
        if route.path.startswith("/api/")
        for method in getattr(route, "methods", set())
    }
    assert len(EXPECTED_ROUTES) == 33
    assert EXPECTED_ROUTES <= routes


def test_all_13_socketio_events_preserved():
    assert set(server.sio.handlers["/"]) == EXPECTED_SOCKET_EVENTS


def test_daily_room_prefix_is_rubaru():
    assert server.build_daily_room_name("call_ABC123def456") == "rubaru-call_abc123def456"


def test_socketio_handshake_served_by_real_asgi_entrypoint(api):
    response = api.get("/socket.io/", params={"EIO": "4", "transport": "polling"})
    assert response.status_code == 200
    assert response.text.startswith("0{") and '"sid"' in response.text


def test_health_reports_in_memory_fallback(api):
    body = api.get("/api/health").json()
    assert body["status"] == "healthy"
    assert body["database_connected"] is True
    assert body["redis_connected"] is False  # REDIS_URL unset -> in-memory queues
    assert body["environment"] == "development"
    assert body["call_provider"] == "webrtc_only"


def test_admin_seeded_with_rubaru_default_email(api):
    admin = run(server.db.users.find_one({"role": "admin"}))
    assert admin["email"] == "admin@rubaru.ac.in" == server.DEFAULT_ADMIN_EMAIL
    assert admin["college"] == "Rubaru HQ"
    assert admin["bio"] == "Rubaru Administrator"


def test_admin_email_env_override_still_honoured(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "dean@iiitl.ac.in")
    monkeypatch.setenv("ADMIN_PASSWORD", "Override@12345")
    run(server.seed_admin())
    admin = run(server.db.users.find_one({"role": "admin"}))
    assert admin["email"] == "dean@iiitl.ac.in"
    assert server.verify_password("Override@12345", admin["password_hash"])
    assert run(server.db.users.find_one({"email": "admin@rubaru.ac.in"})) is None


# --------------------------------------------------------------------------- #
# 2. College-domain filtering and college-name lookup
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    "email",
    [
        "student@iiitl.ac.in",
        "LCI2023032@IIITL.AC.IN",
        "someone@iitb.ac.in",
        "x@nitt.edu",
        "y@thapar.edu",
        "z@pes.edu",
        "a@new-college.ac.in",
        "b@some-univ.edu.in",
        "c@lab.ernet.in",
    ],
)
def test_college_emails_accepted(email):
    assert server.is_valid_college_email(email)


@pytest.mark.parametrize(
    "email",
    [
        "someone@gmail.com",
        "someone@yahoo.co.in",
        "someone@outlook.com",
        "someone@company.in",
        "founder@poshithcompany.in",
        "spoof@iiitl.ac.in.evil.com",
        "spoof@ac.in.example.org",
    ],
)
def test_non_college_emails_rejected(email):
    assert not server.is_valid_college_email(email)


def test_poshithcompany_domain_removed_from_whitelist():
    assert "poshithcompany.in" not in server.INDIAN_COLLEGE_DOMAINS


@pytest.mark.parametrize("email", ["demo@test.edu.in", "demo@college.ac.in", "demo@cse.test.edu.in"])
def test_test_domains_allowed_only_in_development(monkeypatch, email):
    monkeypatch.setattr(server, "APP_ENV", "development")
    assert server.is_valid_college_email(email)
    for env in ("production", "staging"):
        monkeypatch.setattr(server, "APP_ENV", env)
        assert not server.is_valid_college_email(email), env


def test_send_otp_rejects_test_domain_in_production(api, monkeypatch, sent_emails):
    monkeypatch.setattr(server, "APP_ENV", "production")
    response = api.post("/api/auth/send-otp", json={"email": "demo@test.edu.in"})
    assert response.status_code == 400
    assert sent_emails == []


@pytest.mark.parametrize(
    "email,expected",
    [
        ("student@iiitl.ac.in", "IIIT Lucknow"),
        ("x@iitb.ac.in", "IIT Bombay"),
        ("x@smail.iitm.ac.in", "IIT Madras"),
        ("x@nitt.edu", "NIT Tiruchirappalli"),
        ("x@iiita.ac.in", "IIIT Allahabad"),
        ("x@goa.bits-pilani.ac.in", "BITS Pilani, Goa Campus"),
        ("x@vitstudent.ac.in", "VIT Vellore"),
        ("x@learner.manipal.edu", "Manipal Academy of Higher Education"),
        ("X@IIITL.AC.IN", "IIIT Lucknow"),
        # Unknown domains keep the original formatted-domain fallback.
        ("x@abc-engineering.ac.in", "Abc-Engineering"),
        ("x@cse.myuni.edu.in", "Cse Myuni"),
    ],
)
def test_get_college_from_email(email, expected):
    assert server.get_college_from_email(email) == expected


# --------------------------------------------------------------------------- #
# 3. OTP issuance, expiry, rate limiting, registration
# --------------------------------------------------------------------------- #

def test_send_otp_rejects_public_email(api, sent_emails):
    response = api.post("/api/auth/send-otp", json={"email": "someone@gmail.com"})
    assert response.status_code == 400
    assert sent_emails == []


def test_send_otp_without_resend_key_is_503(api, monkeypatch):
    monkeypatch.setattr(server, "RESEND_API_KEY", "")
    assert api.post("/api/auth/send-otp", json={"email": "a@iiitl.ac.in"}).status_code == 503


def test_send_otp_stores_6_digit_code_with_10_minute_expiry_and_rubaru_email(api, sent_emails):
    response = api.post("/api/auth/send-otp", json={"email": "Asha@IIITL.ac.in"})
    assert response.status_code == 200
    otp_doc = run(server.db.otp_tokens.find_one({"email": "asha@iiitl.ac.in"}))
    assert len(otp_doc["otp"]) == 6 and otp_doc["otp"].isdigit()
    assert otp_doc["expires_at"] - otp_doc["created_at"] == timedelta(minutes=10)

    assert len(sent_emails) == 1
    email = sent_emails[0]
    assert email["subject"] == "Your Rubaru Verification Code"
    assert email["to"] == ["asha@iiitl.ac.in"]
    assert "Rubaru Verification" in email["html"] and otp_doc["otp"] in email["html"]
    assert "CampusLink" not in email["html"]


def test_resending_otp_replaces_previous_code(api, sent_emails):
    api.post("/api/auth/send-otp", json={"email": "a@iiitl.ac.in"})
    api.post("/api/auth/send-otp", json={"email": "a@iiitl.ac.in"})
    assert run(server.db.otp_tokens.count_documents({"email": "a@iiitl.ac.in"})) == 1


def test_otp_rate_limit_three_per_window(api, sent_emails):
    statuses = [api.post("/api/auth/send-otp", json={"email": "a@iiitl.ac.in"}).status_code for _ in range(4)]
    assert statuses == [200, 200, 200, 429]
    assert len(sent_emails) == 3
    # The limit is per (ip, email): another student is unaffected.
    assert api.post("/api/auth/send-otp", json={"email": "b@iiitl.ac.in"}).status_code == 200


def test_verify_otp_wrong_code(api, sent_emails):
    api.post("/api/auth/send-otp", json={"email": "a@iiitl.ac.in"})
    real = run(server.db.otp_tokens.find_one({"email": "a@iiitl.ac.in"}))["otp"]
    wrong = "000000" if real != "000000" else "111111"
    response = api.post("/api/auth/verify-otp", json={"email": "a@iiitl.ac.in", "otp": wrong})
    assert response.status_code == 400 and response.json()["detail"] == "Invalid OTP code"


def test_verify_otp_rejects_malformed_code(api):
    for bad in ("12345", "1234567", "12ab56"):
        assert api.post("/api/auth/verify-otp", json={"email": "a@iiitl.ac.in", "otp": bad}).status_code == 422


def drop_ttl_index(collection):
    """Real MongoDB's TTL monitor only sweeps every ~60 s, so an expired doc can
    still be read for up to a minute and the endpoint's own expiry check is
    what actually enforces the deadline. mongomock applies TTL instantly, so
    drop the index to observe that application-level check."""
    run(collection.drop_index("expires_at_1"))


def test_ttl_indexes_created_for_otp_and_verification_docs(api):
    for collection in (server.db.otp_tokens, server.db.email_verifications):
        info = run(collection.index_information())
        assert info["expires_at_1"]["expireAfterSeconds"] == 0
    rate_info = run(server.db.otp_rate_limits.index_information())
    assert rate_info["created_at_1"]["expireAfterSeconds"] == server.OTP_RATE_LIMIT_WINDOW_MINUTES * 60


def test_expired_otp_rejected(api, sent_emails):
    drop_ttl_index(server.db.otp_tokens)
    api.post("/api/auth/send-otp", json={"email": "a@iiitl.ac.in"})
    otp = run(server.db.otp_tokens.find_one({"email": "a@iiitl.ac.in"}))["otp"]
    run(server.db.otp_tokens.update_one(
        {"email": "a@iiitl.ac.in"}, {"$set": {"expires_at": server.utcnow() - timedelta(seconds=1)}}
    ))
    response = api.post("/api/auth/verify-otp", json={"email": "a@iiitl.ac.in", "otp": otp})
    assert response.status_code == 400 and response.json()["detail"] == "OTP has expired"


def test_otp_is_single_use(api, sent_emails):
    api.post("/api/auth/send-otp", json={"email": "a@iiitl.ac.in"})
    otp = run(server.db.otp_tokens.find_one({"email": "a@iiitl.ac.in"}))["otp"]
    assert api.post("/api/auth/verify-otp", json={"email": "a@iiitl.ac.in", "otp": otp}).status_code == 200
    assert api.post("/api/auth/verify-otp", json={"email": "a@iiitl.ac.in", "otp": otp}).status_code == 400


def test_register_requires_verified_email(api):
    response = api.post(
        "/api/auth/register",
        json={"email": "a@iiitl.ac.in", "password": "Sup3rSecret!", "name": "Asha"},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Email verification is required before signup"


def test_register_rejects_expired_verification(api):
    drop_ttl_index(server.db.email_verifications)
    run(server.db.email_verifications.insert_one(
        {"email": "a@iiitl.ac.in", "verified_at": server.utcnow(),
         "expires_at": server.utcnow() - timedelta(seconds=1)}
    ))
    response = api.post(
        "/api/auth/register",
        json={"email": "a@iiitl.ac.in", "password": "Sup3rSecret!", "name": "Asha"},
    )
    assert response.status_code == 400 and "expired" in response.json()["detail"]


def test_full_signup_flow_sets_college_and_hashes_password(api, sent_emails):
    body = signup(api, "lci2023032@iiitl.ac.in")
    assert body["user"]["college"] == "IIIT Lucknow"
    assert "password_hash" not in body["user"]
    stored = run(server.db.users.find_one({"email": "lci2023032@iiitl.ac.in"}))
    assert stored["password_hash"].startswith("$2b$")
    assert stored["password_hash"] != "Sup3rSecret!"
    # Duplicate registration is refused.
    run(server.db.email_verifications.insert_one(
        {"email": "lci2023032@iiitl.ac.in", "verified_at": server.utcnow(),
         "expires_at": server.utcnow() + timedelta(minutes=5)}
    ))
    dup = api.post("/api/auth/register",
                   json={"email": "lci2023032@iiitl.ac.in", "password": "x" * 8, "name": "Dup"})
    assert dup.status_code == 400 and dup.json()["detail"] == "Email already registered"


# --------------------------------------------------------------------------- #
# 4. bcrypt + JWT authentication
# --------------------------------------------------------------------------- #

def test_bcrypt_hash_and_verify():
    first = server.hash_password("Sup3rSecret!")
    second = server.hash_password("Sup3rSecret!")
    assert first.startswith("$2b$") and first != second  # random per-hash salt
    assert server.verify_password("Sup3rSecret!", first)
    assert not server.verify_password("wrong-password", first)
    assert not server.verify_password("Sup3rSecret!", "")
    assert not server.verify_password("Sup3rSecret!", "not-a-bcrypt-hash")


def test_access_and_refresh_token_claims():
    access = jwt.decode(server.create_access_token("user_1", "a@iiitl.ac.in"),
                        server.JWT_SECRET, algorithms=["HS256"])
    refresh = jwt.decode(server.create_refresh_token("user_1"), server.JWT_SECRET, algorithms=["HS256"])
    assert access["sub"] == "user_1" and access["type"] == "access" and access["email"] == "a@iiitl.ac.in"
    assert refresh["sub"] == "user_1" and refresh["type"] == "refresh" and "email" not in refresh
    now = server.utcnow().timestamp()
    assert abs(access["exp"] - (now + 7 * 86400)) < 60
    assert abs(refresh["exp"] - (now + 30 * 86400)) < 60


def test_me_endpoint_token_validation(api):
    user, token = insert_user("a@iiitl.ac.in")
    me = api.get("/api/auth/me", headers=bearer(token))
    assert me.status_code == 200
    assert me.json()["user_id"] == user["user_id"] and "password_hash" not in me.json()

    assert api.get("/api/auth/me").json()["detail"] == "Not authenticated"

    refresh = server.create_refresh_token(user["user_id"])
    assert api.get("/api/auth/me", headers=bearer(refresh)).json()["detail"] == "Invalid token type"

    expired = jwt.encode(
        {"sub": user["user_id"], "email": user["email"], "type": "access",
         "exp": server.utcnow() - timedelta(seconds=5)},
        server.JWT_SECRET, algorithm="HS256",
    )
    assert api.get("/api/auth/me", headers=bearer(expired)).json()["detail"] == "Token expired"

    forged = jwt.encode(
        {"sub": user["user_id"], "type": "access", "exp": server.utcnow() + timedelta(days=1)},
        "attacker-secret-attacker-secret-attacker", algorithm="HS256",
    )
    assert api.get("/api/auth/me", headers=bearer(forged)).json()["detail"] == "Invalid token"


def test_login_sets_httponly_cookies_and_cookie_auth_works(api):
    insert_user("a@iiitl.ac.in", password="Sup3rSecret!")
    response = api.post("/api/auth/login", json={"email": "a@iiitl.ac.in", "password": "Sup3rSecret!"})
    assert response.status_code == 200 and response.json()["access_token"]
    cookies = response.headers.get_list("set-cookie")
    access_cookie = next(c for c in cookies if c.startswith("access_token="))
    assert "HttpOnly" in access_cookie and "samesite=lax" in access_cookie.lower()
    assert any(c.startswith("refresh_token=") for c in cookies)
    # TestClient keeps the cookie jar: /me works with no Authorization header.
    assert api.get("/api/auth/me").status_code == 200


# --------------------------------------------------------------------------- #
# 5. Five-attempt brute-force lockout
# --------------------------------------------------------------------------- #

def test_five_failed_logins_lock_account_for_15_minutes(api):
    insert_user("a@iiitl.ac.in", password="Sup3rSecret!")
    creds_bad = {"email": "a@iiitl.ac.in", "password": "wrong-password"}
    assert [api.post("/api/auth/login", json=creds_bad).status_code for _ in range(5)] == [401] * 5

    attempts = run(server.db.login_attempts.find_one({"identifier": "testclient:a@iiitl.ac.in"}))
    assert attempts["attempts"] == 5
    lock_seconds = (attempts["locked_until"] - attempts["last_attempt"]).total_seconds()
    assert 899 <= lock_seconds <= 901

    # Even the correct password is refused while locked.
    good = api.post("/api/auth/login", json={"email": "a@iiitl.ac.in", "password": "Sup3rSecret!"})
    assert good.status_code == 429 and "15 minutes" in good.json()["detail"]


def test_lock_expires_after_window(api):
    insert_user("a@iiitl.ac.in", password="Sup3rSecret!")
    for _ in range(5):
        api.post("/api/auth/login", json={"email": "a@iiitl.ac.in", "password": "nope"})
    run(server.db.login_attempts.update_one(
        {"identifier": "testclient:a@iiitl.ac.in"},
        {"$set": {"locked_until": server.utcnow() - timedelta(seconds=1)}},
    ))
    ok = api.post("/api/auth/login", json={"email": "a@iiitl.ac.in", "password": "Sup3rSecret!"})
    assert ok.status_code == 200
    assert run(server.db.login_attempts.find_one({"identifier": "testclient:a@iiitl.ac.in"})) is None


def test_four_failures_then_success_resets_counter(api):
    insert_user("a@iiitl.ac.in", password="Sup3rSecret!")
    for _ in range(4):
        assert api.post("/api/auth/login", json={"email": "a@iiitl.ac.in", "password": "nope"}).status_code == 401
    assert api.post("/api/auth/login",
                    json={"email": "a@iiitl.ac.in", "password": "Sup3rSecret!"}).status_code == 200
    assert run(server.db.login_attempts.find_one({"identifier": "testclient:a@iiitl.ac.in"})) is None


def test_unknown_email_counts_toward_lockout(api):
    creds = {"email": "ghost@iiitl.ac.in", "password": "x"}
    statuses = [api.post("/api/auth/login", json=creds).status_code for _ in range(6)]
    assert statuses == [401, 401, 401, 401, 401, 429]


# --------------------------------------------------------------------------- #
# 6. Matchmaking queues and cross-college exclusion (in-memory fallback)
# --------------------------------------------------------------------------- #

def find(user_id, mode, college, wifi=""):
    return run(server.find_match(user_id, mode, college, wifi))


def test_first_user_waits_second_user_pairs_same_college():
    assert find("u1", "same_college", "IIIT Lucknow") is None
    queue = server.queue_key_for("same_college", college="IIIT Lucknow")
    assert queue == "rubaru:queue:college:iiit-lucknow"
    assert server.matching_queues[queue] == ["u1"]

    match = find("u2", "same_college", "IIIT Lucknow")
    assert match["matched_user_id"] == "u1" and match["is_initiator"] is True
    pending = run(server.get_pending_match("u1"))
    assert pending["matched_user_id"] == "u2" and pending["is_initiator"] is False
    assert pending["call_id"] == match["call_id"]
    call = run(server.db.call_history.find_one({"call_id": match["call_id"]}))
    assert call["participants"] == ["u2", "u1"] and call["status"] == "matched"
    assert queue not in server.matching_queues


def test_repolling_does_not_duplicate_queue_entry():
    for _ in range(5):
        assert find("u1", "cross_college", "IIIT Lucknow") is None
    assert server.matching_queues[server.queue_key_for("cross_college")] == ["u1"]


def test_same_college_queues_are_partitioned_by_college():
    assert find("u1", "same_college", "IIIT Lucknow") is None
    assert find("u2", "same_college", "IIT Bombay") is None
    assert len(server.matching_queues) == 2


def test_cross_college_never_pairs_students_from_same_college():
    assert find("a1", "cross_college", "IIIT Lucknow") is None
    assert find("a2", "cross_college", "IIIT Lucknow") is None
    global_queue = server.queue_key_for("cross_college")
    assert sorted(server.matching_queues[global_queue]) == ["a1", "a2"]

    match = find("b1", "cross_college", "IIT Bombay")
    assert match is not None and match["matched_user_id"] in {"a1", "a2"}
    leftover = server.matching_queues[global_queue]
    assert leftover == list({"a1", "a2"} - {match["matched_user_id"]})


def test_cross_college_skipped_candidate_is_preserved():
    find("a1", "cross_college", "IIIT Lucknow")
    find("a2", "cross_college", "IIIT Lucknow")  # pops a1, re-enqueues both
    assert run(server.get_match_queue_state("a1"))["queue"] == server.queue_key_for("cross_college")
    assert run(server.get_match_queue_state("a2"))["queue"] == server.queue_key_for("cross_college")


def test_same_wifi_bucket_pairs_only_same_network():
    assert find("w1", "same_wifi", "IIIT Lucknow", wifi="ipv4:10.0.5.0/24") is None
    assert find("w2", "same_wifi", "IIT Bombay", wifi="ipv4:10.9.9.0/24") is None
    match = find("w3", "same_wifi", "NIT Warangal", wifi="ipv4:10.0.5.0/24")
    assert match["matched_user_id"] == "w1"
    call = run(server.db.call_history.find_one({"call_id": match["call_id"]}))
    assert call["same_wifi_bucket"] == "ipv4:10.0.5.0/24"


def test_switching_mode_moves_user_between_queues():
    find("u1", "same_college", "IIIT Lucknow")
    find("u1", "cross_college", "IIIT Lucknow")
    assert server.queue_key_for("same_college", college="IIIT Lucknow") not in server.matching_queues
    assert server.matching_queues[server.queue_key_for("cross_college")] == ["u1"]


def test_cancel_removes_user_from_queue_and_discards_pending_pair():
    find("u1", "same_college", "IIIT Lucknow")
    run(server.remove_user_from_queues("u1"))
    assert server.matching_queues == {} and run(server.get_match_queue_state("u1")) is None

    find("u1", "same_college", "IIIT Lucknow")
    find("u2", "same_college", "IIIT Lucknow")
    run(server.discard_pending_match("u1"))
    assert server.pending_matches == {}


def test_match_api_end_to_end_cross_college(api):
    a, a_token = insert_user("a@iiitl.ac.in", name="Asha")
    b, b_token = insert_user("b@iitb.ac.in", name="Bilal")
    first = api.post("/api/match/find", json={"mode": "cross_college"}, headers=bearer(a_token)).json()
    assert first["status"] == "waiting"

    second = api.post("/api/match/find", json={"mode": "cross_college"}, headers=bearer(b_token)).json()
    assert second["status"] == "matched" and second["is_initiator"] is True
    assert second["matched_user"]["user_id"] == a["user_id"]
    assert "email" not in second["matched_user"] and "password_hash" not in second["matched_user"]

    poll = api.post("/api/match/find", json={"mode": "cross_college"}, headers=bearer(a_token)).json()
    assert poll["status"] == "matched" and poll["is_initiator"] is False
    assert poll["call_id"] == second["call_id"] and poll["matched_user"]["user_id"] == b["user_id"]


def test_match_api_same_college_users_wait_in_cross_college(api):
    _, a_token = insert_user("a@iiitl.ac.in")
    _, b_token = insert_user("b@iiitl.ac.in")
    assert api.post("/api/match/find", json={"mode": "cross_college"}, headers=bearer(a_token)).json()["status"] == "waiting"
    assert api.post("/api/match/find", json={"mode": "cross_college"}, headers=bearer(b_token)).json()["status"] == "waiting"


def test_match_api_rejects_unknown_mode(api):
    _, token = insert_user("a@iiitl.ac.in")
    assert api.post("/api/match/find", json={"mode": "everyone"}, headers=bearer(token)).status_code == 422


def test_match_cancel_api(api):
    a, a_token = insert_user("a@iiitl.ac.in")
    api.post("/api/match/find", json={"mode": "same_college"}, headers=bearer(a_token))
    assert api.post("/api/match/cancel", headers=bearer(a_token)).json()["status"] == "success"
    assert run(server.get_match_queue_state(a["user_id"])) is None


# --------------------------------------------------------------------------- #
# 7. Text / PII moderation
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    "text",
    ["what the fuck", "you are a bitch", "kys loser", "send nude pics", "this is a BOMB THREAT"],
)
def test_moderation_blocks_abusive_language(text):
    assert server.content_is_disallowed(text, field_name="Message") == "Message contains language that is not allowed."


@pytest.mark.parametrize(
    "text",
    ["call me on 9876543210", "mail me at asha.v@gmail.com", "instagram: asha_codes",
     "my snapchat @asha", "add me on discord asha#1234", "whatsapp 98765"],
)
def test_moderation_blocks_contact_details_when_forbidden(text):
    assert server.content_is_disallowed(text, field_name="Bio", forbid_contact=True) == \
        "Bio cannot contain contact details or social handles."
    # Chat messages (forbid_contact=False) only apply the language filter.
    assert server.content_is_disallowed(text, field_name="Message") is None


def test_moderation_flags_low_entropy_spam():
    assert server.content_is_disallowed("a" * 40, field_name="Message") == "Message looks like spam."
    assert server.content_is_disallowed("ha" * 20, field_name="Message") == "Message looks like spam."


@pytest.mark.parametrize(
    "text",
    ["Hey! Which branch are you in?", "I love competitive programming and chess",
     "Shitake mushrooms are underrated", "Assessment week is brutal", "", None],
)
def test_moderation_allows_clean_text(text):
    assert server.content_is_disallowed(text, field_name="Message", forbid_contact=True) is None


def test_profile_update_blocks_pii_and_records_incident(api):
    user, token = insert_user("a@iiitl.ac.in")
    response = api.put("/api/users/profile", json={"bio": "ping me at 9876543210"}, headers=bearer(token))
    assert response.status_code == 400
    incident = run(server.db.moderation_incidents.find_one({"user_id": user["user_id"]}))
    assert incident["field_name"] == "Bio" and incident["content"] == "ping me at 9876543210"

    ok = api.put("/api/users/profile", json={"bio": "ML + WebRTC nerd"}, headers=bearer(token))
    assert ok.status_code == 200 and ok.json()["bio"] == "ML + WebRTC nerd"


# --------------------------------------------------------------------------- #
# 8. Bidirectional block cache (block_pair_cache)
# --------------------------------------------------------------------------- #

def test_block_pair_cache_key_is_order_independent():
    assert server.block_pair_cache_key("u2", "u1") == server.block_pair_cache_key("u1", "u2") == "u1|u2"


def test_block_cache_hit_skips_database(monkeypatch):
    calls = []

    async def fake_db_lookup(a, b):
        calls.append((a, b))
        return True

    monkeypatch.setattr(server, "are_users_blocked", fake_db_lookup)
    assert run(server.are_users_blocked_cached("u1", "u2")) is True
    assert run(server.are_users_blocked_cached("u2", "u1")) is True  # reversed pair hits cache
    assert calls == [("u1", "u2")]


def test_block_cache_entry_expires_after_ttl(monkeypatch):
    server.set_block_pair_cache("u1", "u2", False)
    expires_at, blocked = server.block_pair_cache["u1|u2"]
    assert blocked is False
    assert abs(expires_at - (server.utcnow().timestamp() + server.BLOCK_CACHE_TTL_SECONDS)) < 2

    run(server.db.blocks.insert_one({"user_id": "u1", "blocked_user_id": "u2"}))
    assert run(server.are_users_blocked_cached("u1", "u2")) is False  # stale cache still valid
    server.block_pair_cache["u1|u2"] = (server.utcnow().timestamp() - 1, False)
    assert run(server.are_users_blocked_cached("u1", "u2")) is True  # expired -> re-read DB


def test_block_cache_is_bounded(monkeypatch):
    monkeypatch.setattr(server, "BLOCK_CACHE_MAX_ENTRIES", 3)
    for i in range(3):
        server.set_block_pair_cache("u0", f"x{i}", False)
    assert len(server.block_pair_cache) == 3
    server.set_block_pair_cache("u0", "x3", True)
    assert list(server.block_pair_cache) == ["u0|x3"]


def test_are_users_blocked_is_bidirectional():
    run(server.db.blocks.insert_one({"user_id": "u1", "blocked_user_id": "u2"}))
    assert run(server.are_users_blocked("u1", "u2"))
    assert run(server.are_users_blocked("u2", "u1"))
    assert not run(server.are_users_blocked("u1", "u3"))


def test_block_and_unblock_api_updates_cache_and_evicts_queues(api):
    a, a_token = insert_user("a@iiitl.ac.in")
    b, _ = insert_user("b@iitb.ac.in")
    run(server.find_match(b["user_id"], "cross_college", b["college"], ""))
    assert server.matching_queues

    blocked = api.post("/api/safety/block", json={"target_user_id": b["user_id"]}, headers=bearer(a_token))
    assert blocked.json()["message"] == "User blocked"
    key = server.block_pair_cache_key(a["user_id"], b["user_id"])
    assert server.block_pair_cache[key][1] is True
    assert server.matching_queues == {}  # blocked user evicted from queues

    again = api.post("/api/safety/block", json={"target_user_id": b["user_id"]}, headers=bearer(a_token))
    assert again.json()["message"] == "User already blocked"  # unique index honoured
    assert api.post("/api/safety/block", json={"target_user_id": a["user_id"]},
                    headers=bearer(a_token)).status_code == 400  # cannot block self

    api.delete(f"/api/safety/block/{b['user_id']}", headers=bearer(a_token))
    assert key not in server.block_pair_cache
    assert not run(server.are_users_blocked(a["user_id"], b["user_id"]))


# --------------------------------------------------------------------------- #
# 9. RFC 5389 / RFC 5766 binary STUN/TURN packet builders and probes
# --------------------------------------------------------------------------- #

def test_stun_attr_is_tlv_padded_to_32_bits():
    attr = server._stun_attr(server.STUN_ATTR_USERNAME, b"abcde")
    assert attr[:4] == struct.pack("!HH", 0x0006, 5)
    assert attr[4:9] == b"abcde" and attr[9:] == b"\x00\x00\x00"
    assert len(attr) % 4 == 0
    assert server._stun_attr(0x0019, struct.pack("!B3x", 17)) == b"\x00\x19\x00\x04\x11\x00\x00\x00"


def test_stun_binding_request_header():
    txid = bytes(range(12))
    message = server._stun_message(server.STUN_BINDING_REQUEST, txid, b"")
    assert len(message) == 20
    assert struct.unpack("!HHI", message[:8]) == (0x0001, 0, 0x2112A442)
    assert message[8:] == txid
    assert message[0] & 0xC0 == 0  # first two bits of every STUN message are zero


def test_stun_message_integrity_matches_rfc5389_definition():
    key = hashlib.md5(b"alice:rubaru.test:s3cret").digest()
    txid = b"\x01" * 12
    attrs = server._stun_attr(server.STUN_ATTR_USERNAME, b"alice")
    message = server._stun_message(server.TURN_ALLOCATE_REQUEST, txid, attrs, integrity_key=key)

    assert struct.unpack_from("!H", message, 2)[0] == len(message) - 20
    mi_header = message[-24:-20]
    assert struct.unpack("!HH", mi_header) == (server.STUN_ATTR_MESSAGE_INTEGRITY, 20)
    # RFC 5389 §15.4: HMAC-SHA1 over everything before MESSAGE-INTEGRITY, with
    # the header length already counting the 24-byte MI attribute.
    expected = hmac.new(key, message[:-24], hashlib.sha1).digest()
    assert message[-20:] == expected


def test_parse_stun_attributes_roundtrip_and_error_code():
    body = (
        server._stun_attr(server.STUN_ATTR_REALM, b"rubaru.test")
        + server._stun_attr(server.STUN_ATTR_NONCE, b"abc")
        + server._stun_attr(server.STUN_ATTR_ERROR_CODE, struct.pack("!HBB", 0, 4, 1) + b"Unauthorized")
    )
    attrs = server._parse_stun_attributes(body)
    assert attrs[server.STUN_ATTR_REALM] == b"rubaru.test" and attrs[server.STUN_ATTR_NONCE] == b"abc"
    assert server._stun_error_detail(attrs) == "401 Unauthorized"
    assert server._stun_error_detail({}) == "unknown error"
    assert server._turn_error_hint("401 Unauthorized").startswith("credentials rejected")


@pytest.mark.parametrize(
    "url,expected",
    [
        ("stun:stun.l.google.com:19302", {"scheme": "stun", "host": "stun.l.google.com", "port": 19302, "transport": "udp"}),
        ("turn:relay.example.org", {"scheme": "turn", "host": "relay.example.org", "port": 3478, "transport": "udp"}),
        ("turn:relay.example.org:443?transport=tcp", {"scheme": "turn", "host": "relay.example.org", "port": 443, "transport": "tcp"}),
        ("turns:relay.example.org", {"scheme": "turns", "host": "relay.example.org", "port": 5349, "transport": "tls"}),
    ],
)
def test_parse_ice_server_url(url, expected):
    assert server._parse_ice_server_url(url) == expected


async def with_loopback_server(coro_factory, **kwargs):
    transport, protocol, port = await start_loopback_server(**kwargs)
    try:
        return await coro_factory(port), protocol
    finally:
        transport.close()


def test_check_stun_url_against_loopback_responder():
    result, protocol = run(with_loopback_server(lambda port: server.check_stun_url(f"stun:127.0.0.1:{port}")))
    assert result["ok"] is True and result["kind"] == "stun"
    assert result["detail"] == "binding response received" and result["rtt_ms"] is not None
    assert protocol.seen == [server.STUN_BINDING_REQUEST]


def test_check_turn_url_full_challenge_allocate_refresh_handshake():
    result, protocol = run(with_loopback_server(
        lambda port: server.check_turn_url(f"turn:127.0.0.1:{port}", "alice", "s3cret")))
    assert result == {**result, "ok": True, "kind": "turn", "detail": "relay allocation granted (credentials valid)"}
    # 401 challenge -> authenticated Allocate -> Refresh(lifetime=0) release
    assert protocol.seen == [server.TURN_ALLOCATE_REQUEST, server.TURN_ALLOCATE_REQUEST, server.TURN_REFRESH_REQUEST]


def test_check_turn_url_wrong_credential_is_reported_with_hint():
    result, protocol = run(with_loopback_server(
        lambda port: server.check_turn_url(f"turn:127.0.0.1:{port}", "alice", "WRONG")))
    assert result["ok"] is False
    assert result["detail"] == "allocation rejected: 401 Unauthorized"
    assert result["hint"].startswith("credentials rejected")
    assert protocol.seen == [server.TURN_ALLOCATE_REQUEST, server.TURN_ALLOCATE_REQUEST]


# --------------------------------------------------------------------------- #
# 10. Production Redis code path (skipped when redis-server is unavailable)
# --------------------------------------------------------------------------- #

def run_with_redis(redis_url, scenario):
    """Run `scenario()` with server.redis_client pointing at a real, empty
    local Redis. The client is created inside the same event loop it is used
    from, as redis.asyncio connection pools are loop-bound."""
    from redis.asyncio import Redis

    async def wrapper():
        client = Redis.from_url(redis_url, decode_responses=False)
        await client.flushdb()
        server.redis_client = client
        try:
            return await scenario(client)
        finally:
            server.redis_client = None
            await client.aclose()

    return run(wrapper())


def test_redis_queue_pairing_pending_handoff_and_namespacing(redis_url):
    async def scenario(redis):
        assert await server.find_match("u1", "same_college", "IIIT Lucknow", "") is None
        queue = "rubaru:queue:college:iiit-lucknow"
        assert await redis.lrange(queue, 0, -1) == [b"u1"]
        assert 0 < await redis.ttl(queue) <= server.MATCH_QUEUE_TTL_SECONDS
        assert 0 < await redis.ttl("rubaru:match:queue-state:u1") <= server.MATCH_QUEUE_TTL_SECONDS

        match = await server.find_match("u2", "same_college", "IIIT Lucknow", "")
        assert match["matched_user_id"] == "u1" and match["is_initiator"] is True
        assert 0 < await redis.ttl("rubaru:match:pending:u1") <= server.MATCH_PENDING_TTL_SECONDS
        pending = await server.get_pending_match("u1")
        assert pending["matched_user_id"] == "u2" and pending["call_id"] == match["call_id"]
        assert await server.get_pending_match("u1") is None  # consumed exactly once
        assert await redis.exists(queue) == 0

    run_with_redis(redis_url, scenario)


def test_redis_cross_college_exclusion(redis_url):
    async def scenario(redis):
        assert await server.find_match("a1", "cross_college", "IIIT Lucknow", "") is None
        assert await server.find_match("a2", "cross_college", "IIIT Lucknow", "") is None
        assert await redis.lrange("rubaru:queue:global", 0, -1) == [b"a1", b"a2"]
        match = await server.find_match("b1", "cross_college", "IIT Bombay", "")
        assert match["matched_user_id"] == "a1"
        assert await redis.lrange("rubaru:queue:global", 0, -1) == [b"a2"]

    run_with_redis(redis_url, scenario)


def test_redis_rate_limiter_and_presence(redis_url):
    async def scenario(redis):
        limit, _window = server.RATE_LIMITS["match_cancel"]
        for _ in range(limit):
            await server.enforce_rate_limit("bench-key", limit_name="match_cancel")
        with pytest.raises(server.HTTPException) as excinfo:
            await server.enforce_rate_limit("bench-key", limit_name="match_cancel")
        assert excinfo.value.status_code == 429
        assert 0 < await redis.ttl("rubaru:rate:bench-key") <= 60

        await server.mark_user_online("u1")
        await server.mark_user_online("u1")  # second tab
        await server.mark_user_offline("u1")
        assert await server.get_online_user_count() == 1
        await server.mark_user_offline("u1")
        assert await server.get_online_user_count() == 0

    run_with_redis(redis_url, scenario)


# --------------------------------------------------------------------------- #
# 11. End-to-end WebRTC signaling over a real Socket.IO WebSocket connection
# --------------------------------------------------------------------------- #

SDP_OFFER = {"type": "offer", "sdp": "v=0\r\no=- 4611731400430051336 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\n"}
SDP_ANSWER = {"type": "answer", "sdp": "v=0\r\no=- 1 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\n"}
ICE = {"candidate": "candidate:842163049 1 udp 1677729535 10.0.0.2 52000 typ srflx raddr 0.0.0.0 rport 0",
       "sdpMid": "0", "sdpMLineIndex": 0}
SIGNAL_EVENTS = ("registered", "call_ready", "offer", "answer", "ice_candidate",
                 "screen_share", "chat_message", "call_ended", "error")


class SignalingPeer:
    """python-socketio client using the same transport as the React app."""

    def __init__(self):
        import socketio as socketio_client

        self.sio = socketio_client.AsyncClient(reconnection=False)
        self.inbox = {event: asyncio.Queue() for event in SIGNAL_EVENTS}
        for event in SIGNAL_EVENTS:
            self.sio.on(event, self._collector(event))

    def _collector(self, event):
        async def handler(data):
            await self.inbox[event].put(data)
        return handler

    async def connect(self, url):
        await self.sio.connect(url, transports=["websocket"], wait_timeout=10)

    async def next(self, event, timeout=5):
        return await asyncio.wait_for(self.inbox[event].get(), timeout)

    async def nothing(self, event, wait=0.3):
        await asyncio.sleep(wait)
        return self.inbox[event].empty()


def test_webrtc_signaling_relay_end_to_end(live_server):
    a, a_token = insert_user("a@iiitl.ac.in", name="Asha")
    b, b_token = insert_user("b@iitb.ac.in", name="Bilal")
    a_id, b_id, call_id = a["user_id"], b["user_id"], "call_e2e_0001"
    run(server.db.call_history.insert_one(
        {"call_id": call_id, "participants": [a_id, b_id], "mode": "cross_college", "status": "matched"}))

    async def scenario():
        peer_a, peer_b, stranger = SignalingPeer(), SignalingPeer(), SignalingPeer()
        for peer in (peer_a, peer_b, stranger):
            await peer.connect(live_server)
        try:
            # Socket authentication via register_user + JWT.
            await peer_a.sio.emit("register_user", {"user_id": a_id, "access_token": a_token})
            await peer_b.sio.emit("register_user", {"user_id": b_id, "access_token": b_token})
            assert (await peer_a.next("registered")) == {"status": "ok", "user_id": a_id}
            assert (await peer_b.next("registered")) == {"status": "ok", "user_id": b_id}

            # Unregistered sockets cannot signal; spoofed identities are rejected.
            await stranger.sio.emit("offer", {"offer": SDP_OFFER, "target_id": b_id, "call_id": call_id})
            assert (await stranger.next("error"))["detail"] == "Socket is not registered."
            await stranger.sio.emit("register_user", {"user_id": b_id, "access_token": a_token})
            assert (await stranger.next("error"))["detail"] == "Socket user mismatch."
            assert await peer_b.nothing("offer")

            # call_ready handshake: both sides must be ready before the offer.
            await peer_a.sio.emit("call_ready", {"target_id": b_id, "call_id": call_id})
            assert await peer_a.nothing("call_ready", wait=0.2)
            await peer_b.sio.emit("call_ready", {"target_id": a_id, "call_id": call_id})
            assert (await peer_a.next("call_ready")) == {"from_id": b_id, "call_id": call_id}
            assert (await peer_b.next("call_ready")) == {"from_id": a_id, "call_id": call_id}

            # SDP offer/answer and trickle ICE are relayed byte-for-byte.
            await peer_a.sio.emit("offer", {"offer": SDP_OFFER, "target_id": b_id, "call_id": call_id})
            assert (await peer_b.next("offer")) == {"offer": SDP_OFFER, "from_id": a_id, "call_id": call_id}
            await peer_b.sio.emit("answer", {"answer": SDP_ANSWER, "target_id": a_id, "call_id": call_id})
            assert (await peer_a.next("answer")) == {"answer": SDP_ANSWER, "from_id": b_id, "call_id": call_id}
            await peer_a.sio.emit("ice_candidate", {"candidate": ICE, "target_id": b_id, "call_id": call_id})
            assert (await peer_b.next("ice_candidate")) == {"candidate": ICE, "from_id": a_id, "call_id": call_id}

            await peer_a.sio.emit("screen_share", {"target_id": b_id, "call_id": call_id, "active": True})
            assert (await peer_b.next("screen_share")) == {"from_id": a_id, "call_id": call_id, "active": True}

            # In-call chat is moderated before relay.
            await peer_a.sio.emit("chat_message", {"target_id": b_id, "message": "hi from Rubaru!"})
            assert (await peer_b.next("chat_message")) == {"message": "hi from Rubaru!", "from_id": a_id}
            await peer_a.sio.emit("chat_message", {"target_id": b_id, "message": "what the fuck"})
            assert (await peer_a.next("error"))["detail"] == "Message contains language that is not allowed."
            assert await peer_b.nothing("chat_message")

            # end_call notifies the peer and closes the call record.
            await peer_a.sio.emit("end_call", {"target_id": b_id, "call_id": call_id, "duration": 42})
            assert (await peer_b.next("call_ended")) == {"from_id": a_id, "call_id": call_id}

            # A block (as POST /api/safety/block sets it) stops further signaling.
            server.set_block_pair_cache(a_id, b_id, True)
            await peer_a.sio.emit("offer", {"offer": SDP_OFFER, "target_id": b_id, "call_id": call_id})
            assert (await peer_a.next("error"))["detail"] == "You cannot call this user."
            assert await peer_b.nothing("offer")
        finally:
            for peer in (peer_a, peer_b, stranger):
                if peer.sio.connected:
                    await peer.sio.disconnect()

    run(scenario())
    call = run(server.db.call_history.find_one({"call_id": call_id}))
    assert call["status"] == "ended" and call["duration"] == 42
    message = run(server.db.messages.find_one({"sender_id": a_id}))
    assert message["content"] == "hi from Rubaru!" and message["receiver_id"] == b_id
    incident = run(server.db.moderation_incidents.find_one({"user_id": a_id}))
    assert incident["field_name"] == "chat_message"
