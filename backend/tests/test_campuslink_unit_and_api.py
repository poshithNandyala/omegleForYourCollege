"""Campuslink backend unit + API tests.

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
import re
import struct
import uuid
from datetime import timedelta

import jwt
import pytest

from _stun_loopback import start_loopback_server
from conftest import server
from routes import suggestions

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
        json={"email": email, "password": password, "name": name, "interests": ["Coding"],
              "verification_token": verify.json()["verification_token"]},
    )
    assert register.status_code == 200, register.text
    return register.json()


# --------------------------------------------------------------------------- #
# 1. Campuslink identity + preserved REST / Socket.IO contracts
# --------------------------------------------------------------------------- #

EXPECTED_ROUTES = {
    ("POST", "/api/auth/send-otp"), ("POST", "/api/auth/verify-otp"), ("POST", "/api/auth/register"),
    ("POST", "/api/auth/login"), ("POST", "/api/auth/refresh"), ("GET", "/api/auth/me"),
    ("POST", "/api/auth/logout"), ("POST", "/api/auth/forgot-password"), ("POST", "/api/auth/reset-password"),
    ("GET", "/api/auth/google"), ("POST", "/api/auth/google/callback"),
    ("POST", "/api/users/profile/photo"),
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


def test_api_identity_is_campuslink():
    assert fastapi_app().title == "Campuslink API"
    assert fastapi_app().openapi()["info"]["title"] == "Campuslink API"


def test_all_37_rest_routes_present():
    routes = {
        (method, route.path)
        for route in fastapi_app().routes
        if route.path.startswith("/api/")
        for method in getattr(route, "methods", set())
    }
    assert len(EXPECTED_ROUTES) == 37
    assert EXPECTED_ROUTES == routes


def test_all_13_socketio_events_preserved():
    assert set(server.sio.handlers["/"]) == EXPECTED_SOCKET_EVENTS


def test_daily_room_prefix_is_campuslink():
    assert server.build_daily_room_name("call_ABC123def456") == "campuslink-call_abc123def456"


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


def test_admin_seeded_with_campuslink_default_email(api):
    admin = run(server.db.users.find_one({"role": "admin"}))
    assert admin["email"] == "admin@campuslink.ac.in" == server.DEFAULT_ADMIN_EMAIL
    assert admin["college"] == "Campuslink HQ"
    assert admin["bio"] == "Campuslink Administrator"


def test_admin_email_env_override_still_honoured(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "dean@iiitl.ac.in")
    monkeypatch.setenv("ADMIN_PASSWORD", "Override@12345")
    run(server.seed_admin())
    admin = run(server.db.users.find_one({"role": "admin"}))
    assert admin["email"] == "dean@iiitl.ac.in"
    assert server.verify_password("Override@12345", admin["password_hash"])
    assert run(server.db.users.find_one({"email": "admin@campuslink.ac.in"})) is None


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


def test_send_otp_stores_6_digit_code_with_10_minute_expiry_and_campuslink_email(api, sent_emails):
    response = api.post("/api/auth/send-otp", json={"email": "Asha@IIITL.ac.in"})
    assert response.status_code == 200
    otp_doc = run(server.db.otp_tokens.find_one({"email": "asha@iiitl.ac.in"}))
    assert len(otp_doc["otp"]) == 6 and otp_doc["otp"].isdigit()
    assert otp_doc["expires_at"] - otp_doc["created_at"] == timedelta(minutes=10)

    assert len(sent_emails) == 1
    email = sent_emails[0]
    assert email["subject"] == "Your Campuslink Verification Code"
    assert email["to"] == ["asha@iiitl.ac.in"]
    assert "Campuslink Verification" in email["html"] and otp_doc["otp"] in email["html"]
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
    assert len(refresh["jti"]) == 32
    now = server.utcnow().timestamp()
    assert server.ACCESS_TOKEN_TTL_MINUTES == 720
    assert abs(access["exp"] - (now + 12 * 3600)) < 60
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
    assert queue == "campuslink:queue:general:college:iiit-lucknow"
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
    key = hashlib.md5(b"alice:campuslink.test:s3cret").digest()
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
        server._stun_attr(server.STUN_ATTR_REALM, b"campuslink.test")
        + server._stun_attr(server.STUN_ATTR_NONCE, b"abc")
        + server._stun_attr(server.STUN_ATTR_ERROR_CODE, struct.pack("!HBB", 0, 4, 1) + b"Unauthorized")
    )
    attrs = server._parse_stun_attributes(body)
    assert attrs[server.STUN_ATTR_REALM] == b"campuslink.test" and attrs[server.STUN_ATTR_NONCE] == b"abc"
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
        queue = "campuslink:queue:general:college:iiit-lucknow"
        assert await redis.lrange(queue, 0, -1) == [b"u1"]
        assert 0 < await redis.ttl(queue) <= server.MATCH_QUEUE_TTL_SECONDS
        assert 0 < await redis.ttl("campuslink:match:queue-state:u1") <= server.MATCH_QUEUE_TTL_SECONDS

        match = await server.find_match("u2", "same_college", "IIIT Lucknow", "")
        assert match["matched_user_id"] == "u1" and match["is_initiator"] is True
        assert 0 < await redis.ttl("campuslink:match:pending:u1") <= server.MATCH_PENDING_TTL_SECONDS
        pending = await server.get_pending_match("u1")
        assert pending["matched_user_id"] == "u2" and pending["call_id"] == match["call_id"]
        assert await server.get_pending_match("u1") is None  # consumed exactly once
        assert await redis.exists(queue) == 0

    run_with_redis(redis_url, scenario)


def test_redis_cross_college_exclusion(redis_url):
    async def scenario(redis):
        assert await server.find_match("a1", "cross_college", "IIIT Lucknow", "") is None
        assert await server.find_match("a2", "cross_college", "IIIT Lucknow", "") is None
        queue = server.queue_key_for("cross_college")
        assert await redis.lrange(queue, 0, -1) == [b"a1", b"a2"]
        match = await server.find_match("b1", "cross_college", "IIT Bombay", "")
        assert match["matched_user_id"] == "a1"
        assert await redis.lrange(queue, 0, -1) == [b"a2"]

    run_with_redis(redis_url, scenario)


def test_redis_rate_limiter_and_presence(redis_url):
    async def scenario(redis):
        limit, _window = server.RATE_LIMITS["match_cancel"]
        for _ in range(limit):
            await server.enforce_rate_limit("bench-key", limit_name="match_cancel")
        with pytest.raises(server.HTTPException) as excinfo:
            await server.enforce_rate_limit("bench-key", limit_name="match_cancel")
        assert excinfo.value.status_code == 429
        assert 0 < await redis.ttl("campuslink:rate:bench-key") <= 60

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
            await peer_a.sio.emit("chat_message", {"target_id": b_id, "message": "hi from Campuslink!", "call_id": call_id})
            assert (await peer_b.next("chat_message")) == {"message": "hi from Campuslink!", "from_id": a_id}
            await peer_a.sio.emit("chat_message", {"target_id": b_id, "message": "what the fuck", "call_id": call_id})
            assert (await peer_a.next("error"))["detail"] == "Message contains language that is not allowed."
            assert await peer_b.nothing("chat_message")

            # end_call notifies the peer and closes the call record; the
            # client-supplied duration is ignored (the server measures it).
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
    assert call["status"] == "ended" and 0 <= call["duration"] <= 5
    message = run(server.db.messages.find_one({"sender_id": a_id}))
    assert message["content"] == "hi from Campuslink!" and message["receiver_id"] == b_id
    incident = run(server.db.moderation_incidents.find_one({"user_id": a_id}))
    assert incident["field_name"] == "chat_message"


# --------------------------------------------------------------------------- #
# 12. Hardening: auth sessions, OTP guessing, login spraying, sub-domains
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("email", ["s@student.nitt.edu", "s@mail.thapar.edu", "s@cs.lpu.in", "s@smail.iitm.ac.in"])
def test_subdomains_of_whitelisted_domains_accepted(email):
    assert server.is_valid_college_email(email)


@pytest.mark.parametrize("email", ["s@evilnitt.edu", "s@nitt.edu.example.com", "s@thapar.edu.in.co", "s@xlpu.in"])
def test_subdomain_rule_rejects_lookalikes(email):
    assert not server.is_valid_college_email(email)


def test_verify_otp_destroys_code_after_five_wrong_guesses(api, sent_emails):
    api.post("/api/auth/send-otp", json={"email": "a@iiitl.ac.in"})
    real = run(server.db.otp_tokens.find_one({"email": "a@iiitl.ac.in"}))["otp"]
    wrong = "000000" if real != "000000" else "111111"
    statuses = [
        api.post("/api/auth/verify-otp", json={"email": "a@iiitl.ac.in", "otp": wrong}).status_code
        for _ in range(server.OTP_MAX_VERIFY_ATTEMPTS)
    ]
    assert statuses == [400] * (server.OTP_MAX_VERIFY_ATTEMPTS - 1) + [429]
    # The code is gone: even the right code no longer verifies.
    assert run(server.db.otp_tokens.find_one({"email": "a@iiitl.ac.in"})) is None
    assert api.post("/api/auth/verify-otp", json={"email": "a@iiitl.ac.in", "otp": real}).status_code == 400


def test_send_otp_is_capped_per_ip_across_addresses(api, sent_emails, monkeypatch):
    monkeypatch.setitem(server.RATE_LIMITS, "auth_send_otp_ip", (2, 3600))
    assert api.post("/api/auth/send-otp", json={"email": "a@iiitl.ac.in"}).status_code == 200
    assert api.post("/api/auth/send-otp", json={"email": "b@iiitl.ac.in"}).status_code == 200
    assert api.post("/api/auth/send-otp", json={"email": "c@iiitl.ac.in"}).status_code == 429
    assert len(sent_emails) == 2


def test_failed_logins_capped_per_account_even_when_ip_rotates(api, monkeypatch):
    monkeypatch.setattr(server, "TRUST_PROXY_HEADERS", True)
    monkeypatch.setitem(server.RATE_LIMITS, "auth_login_fail_account", (6, 900))
    insert_user("a@iiitl.ac.in", password="Sup3rSecret!")
    for i in range(6):
        response = api.post("/api/auth/login", json={"email": "a@iiitl.ac.in", "password": "guess"},
                            headers={"X-Forwarded-For": f"203.0.113.{i}"})
        assert response.status_code == 401
    blocked = api.post("/api/auth/login", json={"email": "a@iiitl.ac.in", "password": "Sup3rSecret!"},
                       headers={"X-Forwarded-For": "198.51.100.7"})
    assert blocked.status_code == 429


def test_failed_logins_capped_per_ip_across_accounts(api, monkeypatch):
    monkeypatch.setitem(server.RATE_LIMITS, "auth_login_fail_ip", (3, 900))
    for name in ("a", "b", "c"):
        assert api.post("/api/auth/login", json={"email": f"{name}@iiitl.ac.in", "password": "x"}).status_code == 401
    assert api.post("/api/auth/login", json={"email": "d@iiitl.ac.in", "password": "x"}).status_code == 429


def cookie_value(response, name):
    header = next(c for c in response.headers.get_list("set-cookie") if c.startswith(f"{name}="))
    return header.split(";", 1)[0].split("=", 1)[1]


def test_refresh_rotates_tokens_and_detects_reuse(api):
    user, _ = insert_user("a@iiitl.ac.in", password="Sup3rSecret!")
    login = api.post("/api/auth/login", json={"email": "a@iiitl.ac.in", "password": "Sup3rSecret!"})
    first_refresh = cookie_value(login, "refresh_token")
    access_cookie = next(c for c in login.headers.get_list("set-cookie") if c.startswith("access_token="))
    assert f"Max-Age={server.ACCESS_TOKEN_TTL_MINUTES * 60}" in access_cookie

    refreshed = api.post("/api/auth/refresh")
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["user"]["user_id"] == user["user_id"]
    second_refresh = cookie_value(refreshed, "refresh_token")
    assert second_refresh != first_refresh
    assert api.get("/api/auth/me", headers=bearer(refreshed.json()["access_token"])).status_code == 200

    # Replaying the first (already rotated) refresh token revokes every session.
    api.cookies.clear()
    api.cookies.set("refresh_token", first_refresh)
    assert api.post("/api/auth/refresh").status_code == 401
    api.cookies.clear()
    api.cookies.set("refresh_token", second_refresh)
    assert api.post("/api/auth/refresh").status_code == 401
    assert run(server.db.refresh_tokens.count_documents({"user_id": user["user_id"], "revoked": False})) == 0


def test_refresh_requires_cookie_and_rejects_access_tokens(api):
    user, token = insert_user("a@iiitl.ac.in")
    assert api.post("/api/auth/refresh").status_code == 401
    api.cookies.set("refresh_token", token)  # an access token is not a refresh token
    assert api.post("/api/auth/refresh").status_code == 401
    api.cookies.clear()
    api.cookies.set("refresh_token", server.create_refresh_token(user["user_id"]))  # never issued
    assert api.post("/api/auth/refresh").status_code == 401


def test_logout_revokes_refresh_token(api):
    insert_user("a@iiitl.ac.in", password="Sup3rSecret!")
    login = api.post("/api/auth/login", json={"email": "a@iiitl.ac.in", "password": "Sup3rSecret!"})
    refresh = cookie_value(login, "refresh_token")
    assert api.post("/api/auth/logout").status_code == 200
    api.cookies.set("refresh_token", refresh)
    assert api.post("/api/auth/refresh").status_code == 401


def test_refresh_token_collection_has_ttl_index(api):
    info = run(server.db.refresh_tokens.index_information())
    assert info["expires_at_1"]["expireAfterSeconds"] == 0 and info["jti_1"]["unique"] is True


def test_rtc_config_requires_sign_in(api):
    assert api.get("/api/rtc-config").status_code == 401
    _, token = insert_user("a@iiitl.ac.in")
    body = api.get("/api/rtc-config", headers=bearer(token)).json()
    assert body["ice_servers"] and "turn_enabled" in body


# --------------------------------------------------------------------------- #
# 13. Hardening: matchmaking scan, exclusive claim, waiting-user repair
# --------------------------------------------------------------------------- #

def put_waiting(user_id, queue, mode="cross_college", college="X"):
    """Place a user in a queue the way find_match would (state + list entry)."""
    run(server.set_match_queue_state(user_id, queue=queue, mode=mode, college=college, wifi=""))
    run(server.enqueue_user(user_id, queue))


def test_stale_head_entries_do_not_strand_the_next_arrival():
    queue = server.queue_key_for("cross_college")
    server.matching_queues[queue] = ["ghost1", "ghost2"]  # left without cancelling: no state
    put_waiting("a1", queue, college="IIIT Lucknow")
    match = find("b1", "cross_college", "IIT Bombay")
    assert match is not None and match["matched_user_id"] == "a1"
    assert queue not in server.matching_queues  # ghosts were discarded


def test_blocked_candidate_is_skipped_and_kept_for_others():
    queue = server.queue_key_for("cross_college")
    put_waiting("a1", queue, college="IIIT Lucknow")
    run(server.db.blocks.insert_one({"user_id": "a1", "blocked_user_id": "b1"}))
    assert find("b1", "cross_college", "IIT Bombay") is None
    assert server.matching_queues[queue] == ["a1", "b1"]  # a1 kept at the head
    match = find("c1", "cross_college", "NIT Warangal")
    assert match["matched_user_id"] == "a1"
    assert server.matching_queues[queue] == ["b1"]


def test_scan_is_bounded_by_match_scan_limit(monkeypatch):
    monkeypatch.setattr(server, "MATCH_SCAN_LIMIT", 3)
    queue = server.queue_key_for("cross_college")
    for index in range(5):
        put_waiting(f"same{index}", queue, college="IIT Bombay")
    put_waiting("other", queue, college="IIIT Lucknow")
    # Only three same-college entries are inspected; the requester waits and
    # the skipped entries keep their order at the head of the queue.
    assert find("b1", "cross_college", "IIT Bombay") is None
    assert server.matching_queues[queue][:3] == ["same0", "same1", "same2"]


def test_two_users_who_enqueued_together_are_paired_on_the_next_poll():
    queue = server.queue_key_for("same_college", college="IIIT Lucknow")
    # Simulates the race in which both users saw an empty queue and enqueued.
    put_waiting("u1", queue, mode="same_college", college="IIIT Lucknow")
    put_waiting("u2", queue, mode="same_college", college="IIIT Lucknow")
    assert find("u1", "same_college", "IIIT Lucknow") is None  # nobody ahead of u1
    match = find("u2", "same_college", "IIIT Lucknow")       # u2 claims u1 ahead of it
    assert match["matched_user_id"] == "u1" and match["is_initiator"] is True
    assert run(server.get_pending_match("u1"))["call_id"] == match["call_id"]
    assert queue not in server.matching_queues
    assert run(server.get_match_queue_state("u1")) is None and run(server.get_match_queue_state("u2")) is None


def test_waiting_repair_respects_cross_college_and_blocks():
    queue = server.queue_key_for("cross_college")
    put_waiting("a1", queue, college="IIIT Lucknow")
    put_waiting("a2", queue, college="IIIT Lucknow")
    assert find("a2", "cross_college", "IIIT Lucknow") is None  # same college: never paired
    put_waiting("b1", queue, college="IIT Bombay")
    run(server.db.blocks.insert_one({"user_id": "b1", "blocked_user_id": "a1"}))
    match = find("b1", "cross_college", "IIT Bombay")
    assert match["matched_user_id"] == "a2"  # a1 is blocked, a2 is next ahead


def test_user_being_claimed_waits_for_pending_match():
    queue = server.queue_key_for("cross_college")
    put_waiting("a1", queue, college="IIIT Lucknow")
    assert run(server.claim_match_queue_state("a1"))["queue"] == queue
    assert run(server.claim_match_queue_state("a1")) is None  # exclusive
    # a1's own poll during pairing neither starts a new search nor re-enqueues.
    assert find("a1", "cross_college", "IIIT Lucknow") is None
    assert run(server.get_match_queue_state("a1")) == {"claimed": "1"}


def test_waiting_user_whose_entry_vanished_is_requeued():
    queue = server.queue_key_for("cross_college")
    put_waiting("a1", queue, college="IIIT Lucknow")
    server.matching_queues.pop(queue)  # entry lost, state still live
    assert find("a1", "cross_college", "IIIT Lucknow") is None
    assert server.matching_queues[queue] == ["a1"]


def test_match_found_is_pushed_to_the_waiting_partner(api, monkeypatch):
    emitted = []

    async def fake_emit(event, data=None, **kwargs):
        emitted.append((event, data, kwargs.get("room")))

    monkeypatch.setattr(server.sio, "emit", fake_emit)
    a, a_token = insert_user("a@iiitl.ac.in")
    _, b_token = insert_user("b@iitb.ac.in")
    api.post("/api/match/find", json={"mode": "cross_college"}, headers=bearer(a_token))
    matched = api.post("/api/match/find", json={"mode": "cross_college"}, headers=bearer(b_token)).json()
    assert emitted == [("match_found", {"call_id": matched["call_id"]}, server.user_room(a["user_id"]))]


def test_redis_concurrent_arrivals_pair_everyone_exactly_once(redis_url):
    """40 users arrive at once in cross-college mode (two per college). All
    requests interleave on a real Redis. Afterwards nobody is in two calls, no
    call pairs two students of the same college, and polling leaves no
    compatible pair waiting (only students of one college can be left over,
    since cross-college mode may never pair them with each other)."""
    users = [(f"user{index:02d}", f"College {index // 2}") for index in range(40)]

    async def scenario(redis):
        results = await asyncio.gather(
            *(server.find_match(user_id, "cross_college", college, "") for user_id, college in users)
        )
        calls, seen_by = {}, {}

        def record(user_id, result):
            calls.setdefault(result["call_id"], set()).update({user_id, result["matched_user_id"]})
            seen_by.setdefault(user_id, set()).add(result["call_id"])

        for (user_id, _), result in zip(users, results):
            if result:
                record(user_id, result)
        for _ in range(5):  # polling rounds: like the client, a user stops once it has a match
            for user_id, college in users:
                if user_id in seen_by:
                    continue
                result = await server.get_pending_match(user_id)
                result = result or await server.find_match(user_id, "cross_college", college, "")
                if result:
                    record(user_id, result)
        # Every user learned of exactly the call it is in.
        assert all(len(call_ids) == 1 for call_ids in seen_by.values())
        return calls

    calls = run_with_redis(redis_url, scenario)
    college_of = dict(users)
    seen = [user for pair in calls.values() for user in pair]
    assert all(len(pair) == 2 for pair in calls.values())
    assert len(seen) == len(set(seen))  # nobody paired twice
    assert all(len({college_of[user] for user in pair}) == 2 for pair in calls.values())
    left_over = set(college_of) - set(seen)
    assert len({college_of[user] for user in left_over}) <= 1  # no compatible pair left waiting
    assert len(seen) >= 38


def test_redis_waiting_repair_and_claim(redis_url):
    async def scenario(redis):
        queue = "campuslink:queue:general:college:iiit-lucknow"
        for user_id in ("u1", "u2"):
            await server.set_match_queue_state(user_id, queue=queue, mode="same_college",
                                               college="IIIT Lucknow", wifi="")
            await server.enqueue_user(user_id, queue)
        assert await server.find_match("u1", "same_college", "IIIT Lucknow", "") is None
        match = await server.find_match("u2", "same_college", "IIIT Lucknow", "")
        assert match["matched_user_id"] == "u1"
        assert await redis.lrange(queue, 0, -1) == []
        assert (await server.get_pending_match("u1"))["call_id"] == match["call_id"]

    run_with_redis(redis_url, scenario)


# --------------------------------------------------------------------------- #
# 14. Hardening: blocks, reports, study sessions
# --------------------------------------------------------------------------- #

def test_report_with_auto_block_purges_queues_and_pending(api):
    a, a_token = insert_user("a@iiitl.ac.in")
    b, _ = insert_user("b@iitb.ac.in")
    find(b["user_id"], "cross_college", b["college"])
    assert server.matching_queues
    response = api.post(
        "/api/safety/report",
        json={"reported_user_id": b["user_id"], "reason": "harassment", "auto_block": True},
        headers=bearer(a_token),
    )
    assert response.status_code == 200
    assert server.matching_queues == {}
    assert server.block_pair_cache[server.block_pair_cache_key(a["user_id"], b["user_id"])][1] is True


def test_block_cache_changes_arrive_from_other_instances(redis_url):
    """Another instance publishes a block; this instance's listener applies it."""
    async def scenario(redis):
        listener = asyncio.create_task(server.listen_for_block_changes())
        try:
            await asyncio.sleep(0.2)  # let the listener subscribe
            server.set_block_pair_cache("u1", "u2", False)
            await redis.publish(server.block_events_channel(),
                                server.json_dumps({"pair": "u1|u2", "blocked": True}))
            for _ in range(50):
                if server.block_pair_cache["u1|u2"][1] is True:
                    break
                await asyncio.sleep(0.02)
            assert server.block_pair_cache["u1|u2"][1] is True
            await redis.publish(server.block_events_channel(),
                                server.json_dumps({"pair": "u1|u2", "blocked": None}))
            for _ in range(50):
                if "u1|u2" not in server.block_pair_cache:
                    break
                await asyncio.sleep(0.02)
            assert "u1|u2" not in server.block_pair_cache  # unblock: re-read MongoDB next time
        finally:
            listener.cancel()
            try:
                await listener
            except asyncio.CancelledError:
                pass

    run_with_redis(redis_url, scenario)


def test_study_endpoints_check_existence_membership_and_content(api):
    _, a_token = insert_user("a@iiitl.ac.in")
    _, b_token = insert_user("b@iitb.ac.in")
    created = api.post("/api/study/create-session", json={"topic": "Graphs", "problem": "Find a bridge"},
                       headers=bearer(a_token)).json()["session"]
    session_id = created["session_id"]

    assert api.post("/api/study/study_missing/solution", json={"content": "x"},
                    headers=bearer(a_token)).status_code == 404
    outsider = api.post(f"/api/study/{session_id}/solution", json={"content": "Tarjan"}, headers=bearer(b_token))
    assert outsider.status_code == 403
    assert api.post(f"/api/study/{session_id}/join", headers=bearer(b_token)).status_code == 200
    assert api.post(f"/api/study/{session_id}/solution", json={"content": "Tarjan's algorithm"},
                    headers=bearer(b_token)).status_code == 200
    abusive = api.post(f"/api/study/{session_id}/solution", json={"content": "shit answer"}, headers=bearer(b_token))
    assert abusive.status_code == 400
    assert api.post(f"/api/study/{session_id}/solution", json={"content": ""},
                    headers=bearer(b_token)).status_code == 422
    stored = run(server.db.study_sessions.find_one({"session_id": session_id}))
    assert [solution["content"] for solution in stored["solutions"]] == ["Tarjan's algorithm"]


# --------------------------------------------------------------------------- #
# 15. Hardening: call membership for relays, end_call, friend calls
# --------------------------------------------------------------------------- #

def test_relays_end_call_and_friend_calls_are_limited_to_participants(live_server):
    a, a_token = insert_user("a@iiitl.ac.in", name="Asha")
    b, b_token = insert_user("b@iitb.ac.in", name="Bilal")
    c, c_token = insert_user("c@nitw.ac.in", name="Chitra")
    a_id, b_id, c_id = a["user_id"], b["user_id"], c["user_id"]
    call_id = "call_members_01"
    run(server.db.call_history.insert_one(
        {"call_id": call_id, "participants": [a_id, b_id], "mode": "cross_college", "status": "matched"}))
    run(server.db.friends.insert_many([{"user_id": c_id, "friend_id": b_id}, {"user_id": b_id, "friend_id": c_id}]))

    async def scenario():
        peers = {name: SignalingPeer() for name in ("a", "b", "c")}
        for peer in peers.values():
            await peer.connect(live_server)
        try:
            for name, (user_id, token) in {"a": (a_id, a_token), "b": (b_id, b_token), "c": (c_id, c_token)}.items():
                await peers[name].sio.emit("register_user", {"user_id": user_id, "access_token": token})
                await peers[name].next("registered")

            # A registered user outside the call cannot inject signalling or chat.
            await peers["c"].sio.emit("offer", {"offer": SDP_OFFER, "target_id": b_id, "call_id": call_id})
            assert (await peers["c"].next("error"))["detail"] == "You cannot call this user."
            await peers["c"].sio.emit("chat_message", {"target_id": b_id, "message": "hey", "call_id": call_id})
            assert (await peers["c"].next("error"))["detail"] == "This chat is unavailable."
            await peers["a"].sio.emit("chat_message", {"target_id": b_id, "message": "no call id"})
            assert (await peers["a"].next("error"))["detail"] == "This chat is unavailable."
            assert await peers["b"].nothing("offer") and await peers["b"].nothing("chat_message")

            # A friend call cannot reuse (and overwrite) someone else's call id.
            await peers["c"].sio.emit("friend_call_invite", {"target_id": b_id, "call_id": call_id})
            assert (await peers["c"].next("error"))["detail"] == "Invalid call id."

            # Only participants can end a call; the duration comes from the server.
            await peers["c"].sio.emit("end_call", {"target_id": b_id, "call_id": call_id, "duration": 999})
            assert (await peers["c"].next("error"))["detail"] == "Call session is no longer valid."
            await peers["a"].sio.emit("call_ready", {"target_id": b_id, "call_id": call_id})
            await peers["b"].sio.emit("call_ready", {"target_id": a_id, "call_id": call_id})
            await peers["a"].next("call_ready")
            await peers["a"].sio.emit("end_call", {"target_id": c_id, "call_id": call_id, "duration": 999})
            # call_ended goes to the real peer, not to the target the client named.
            assert (await peers["b"].next("call_ended")) == {"from_id": a_id, "call_id": call_id}
            assert await peers["c"].nothing("call_ended")
            await peers["b"].sio.emit("end_call", {"target_id": a_id, "call_id": call_id})
            await peers["a"].next("call_ended")
        finally:
            for peer in peers.values():
                if peer.sio.connected:
                    await peer.sio.disconnect()

    run(scenario())
    call = run(server.db.call_history.find_one({"call_id": call_id}))
    assert call["status"] == "ended" and call["ended_by"] == a_id  # second end_call changed nothing
    assert call["started_at"] is not None and 0 <= call["duration"] <= 5
    assert run(server.db.messages.count_documents({})) == 0


# --------------------------------------------------------------------------- #
# 16. Optional LLM integration: quiet, fixed fallbacks when not configured
# --------------------------------------------------------------------------- #

def test_ai_endpoints_fall_back_without_llm_configuration(api, monkeypatch, caplog):
    monkeypatch.setattr(server, "EMERGENT_LLM_KEY", None)
    a, a_token = insert_user("a@iiitl.ac.in", name="Asha")
    b, _ = insert_user("b@iitb.ac.in", name="Bilal")
    run(server.db.users.update_one({"user_id": b["user_id"]}, {"$set": {"looking_for": ["study_buddy"]}}))

    with caplog.at_level("WARNING", logger="server"):
        ice = api.post("/api/ai/ice-breaker", json={"other_user_id": b["user_id"]}, headers=bearer(a_token))
        suggest = api.post("/api/ai/suggest-match", json={"purpose": "study_buddy"}, headers=bearer(a_token))

    assert ice.status_code == 200 and len(ice.json()["ice_breakers"]) == 3
    assert suggest.status_code == 200
    assert [u["user_id"] for u in suggest.json()["suggestions"]] == [b["user_id"]]
    assert suggest.json()["ai_analysis"] is None
    assert not [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]


# --------------------------------------------------------------------------- #
# 17. Presence counts sockets; closing a call socket keeps the user searching
# --------------------------------------------------------------------------- #

def test_closing_one_socket_keeps_queue_until_last_socket_closes(live_server):
    a, a_token = insert_user("a@iiitl.ac.in", name="Asha")
    a_id = a["user_id"]

    async def wait_for(predicate, timeout=3.0):
        deadline = asyncio.get_running_loop().time() + timeout
        while not predicate():
            if asyncio.get_running_loop().time() > deadline:
                return False
            await asyncio.sleep(0.02)
        return True

    async def scenario():
        dashboard, call_socket = SignalingPeer(), SignalingPeer()
        for peer in (dashboard, call_socket):
            await peer.connect(live_server)
            await peer.sio.emit("register_user", {"user_id": a_id, "access_token": a_token})
            await peer.next("registered")
        # Registering the same socket again must not count it twice.
        await dashboard.sio.emit("register_user", {"user_id": a_id, "access_token": a_token})
        await dashboard.next("registered")
        assert server.active_users[a_id] == 2

        assert await server.find_match(a_id, "cross_college", "IIIT Lucknow", "") is None
        queue = server.queue_key_for("cross_college", college="IIIT Lucknow", wifi="")

        # The per-call socket closes after a call: the dashboard is still open,
        # so the user stays queued.
        await call_socket.sio.disconnect()
        assert await wait_for(lambda: server.active_users.get(a_id) == 1)
        await asyncio.sleep(0.1)
        assert a_id in server.matching_queues.get(queue, [])
        assert server.match_queue_states.get(a_id)

        # Closing the last socket (the tab) removes the user from matching.
        await dashboard.sio.disconnect()
        assert await wait_for(lambda: a_id not in server.matching_queues.get(queue, []))
        assert a_id not in server.active_users and not server.match_queue_states.get(a_id)

    run(scenario())


# --------------------------------------------------------------------------- #
# 18. Forgot password & reset password flow
# --------------------------------------------------------------------------- #

def extract_6_digit_code_from_email(email_payload: dict) -> str:
    match = re.search(r">\s*(\d{6})\s*<", email_payload["html"])
    assert match, f"Expected 6-digit code in email html: {email_payload['html']}"
    return match.group(1)


def test_forgot_password_validation_enum_and_config(api, monkeypatch, sent_emails):
    insert_user("a@iiitl.ac.in", password="OldPassword1!")

    # Non-college email is refused just like signup OTP.
    bad = api.post("/api/auth/forgot-password", json={"email": "student@gmail.com"})
    assert bad.status_code == 400

    # Unregistered valid college email returns the exact same generic 200 without sending email.
    unknown = api.post("/api/auth/forgot-password", json={"email": "nobody@iiitl.ac.in"})
    assert unknown.status_code == 200
    assert sent_emails == []
    assert run(server.db.password_reset_tokens.find_one({"email": "nobody@iiitl.ac.in"})) is None

    # Registered college email sends a hashed 6-digit code with a TTL index.
    known = api.post("/api/auth/forgot-password", json={"email": "A@IIITL.ac.in"})
    assert known.status_code == 200 and known.json()["message"] == unknown.json()["message"]
    assert len(sent_emails) == 1 and sent_emails[0]["to"] == ["a@iiitl.ac.in"]
    doc = run(server.db.password_reset_tokens.find_one({"email": "a@iiitl.ac.in"}))
    assert doc and "otp" not in doc and doc.get("otp_hash")
    idx_info = run(server.db.password_reset_tokens.index_information())
    assert idx_info["expires_at_1"]["expireAfterSeconds"] == 0

    monkeypatch.setattr(server, "RESEND_API_KEY", "")
    unconfigured = api.post("/api/auth/forgot-password", json={"email": "a@iiitl.ac.in"})
    assert unconfigured.status_code == 503


def test_forgot_password_rate_limits_and_attempt_cap(api, monkeypatch, sent_emails):
    insert_user("a@iiitl.ac.in", password="OldPassword1!")

    # Email cap blocks after OTP_RATE_LIMIT_MAX_REQUESTS requests.
    statuses = [api.post("/api/auth/forgot-password", json={"email": "a@iiitl.ac.in"}).status_code for _ in range(4)]
    assert statuses == [200, 200, 200, 429]

    # IP cap blocks across different college emails.
    server.in_memory_rate_limits.clear()
    monkeypatch.setitem(server.RATE_LIMITS, "auth_forgot_password_ip", (2, 3600))
    assert api.post("/api/auth/forgot-password", json={"email": "x1@iiitl.ac.in"}).status_code == 200
    assert api.post("/api/auth/forgot-password", json={"email": "x2@iiitl.ac.in"}).status_code == 200
    assert api.post("/api/auth/forgot-password", json={"email": "x3@iiitl.ac.in"}).status_code == 429

    # Wrong OTP guesses destroy the token on the 5th attempt.
    real_code = extract_6_digit_code_from_email(
        [m for m in sent_emails if m["to"] == ["a@iiitl.ac.in"]][-1]
    )
    wrong_code = "000000" if real_code != "000000" else "111111"
    reset_statuses = [
        api.post(
            "/api/auth/reset-password",
            json={"email": "a@iiitl.ac.in", "otp": wrong_code, "new_password": "NewPassword2!"},
        ).status_code
        for _ in range(server.OTP_MAX_VERIFY_ATTEMPTS)
    ]
    assert reset_statuses == [400] * (server.OTP_MAX_VERIFY_ATTEMPTS - 1) + [429]
    assert run(server.db.password_reset_tokens.find_one({"email": "a@iiitl.ac.in"})) is None
    assert (
        api.post(
            "/api/auth/reset-password",
            json={"email": "a@iiitl.ac.in", "otp": real_code, "new_password": "NewPassword2!"},
        ).status_code
        == 400
    )


def test_reset_password_updates_credentials_revokes_sessions_and_clears_lockout(api, sent_emails):
    user, old_token = insert_user("a@iiitl.ac.in", password="OldPassword1!")

    # Issue a real login session (refresh + access token) before reset, then lock out the account.
    pre_login = api.post("/api/auth/login", json={"email": "a@iiitl.ac.in", "password": "OldPassword1!"})
    assert pre_login.status_code == 200
    old_refresh = cookie_value(pre_login, "refresh_token")

    for _ in range(server.LOGIN_LOCKOUT_FAILURES):
        assert api.post("/api/auth/login", json={"email": "a@iiitl.ac.in", "password": "wrong"}).status_code == 401
    assert api.post("/api/auth/login", json={"email": "a@iiitl.ac.in", "password": "OldPassword1!"}).status_code == 429

    # Request reset OTP and verify signup OTP does not work for password reset.
    assert api.post("/api/auth/send-otp", json={"email": "a@iiitl.ac.in"}).status_code == 200
    signup_code = extract_6_digit_code_from_email(sent_emails[-1])

    assert api.post("/api/auth/forgot-password", json={"email": "a@iiitl.ac.in"}).status_code == 200
    reset_code = extract_6_digit_code_from_email(sent_emails[-1])
    if signup_code != reset_code:
        assert (
            api.post(
                "/api/auth/reset-password",
                json={"email": "a@iiitl.ac.in", "otp": signup_code, "new_password": "NewPassword2!"},
            ).status_code
            == 400
        )

    # Expired reset code is rejected cleanly.
    run(
        server.db.password_reset_tokens.update_one(
            {"email": "a@iiitl.ac.in"},
            {"$set": {"expires_at": server.utcnow() - timedelta(seconds=5)}},
        )
    )
    assert (
        api.post(
            "/api/auth/reset-password",
            json={"email": "a@iiitl.ac.in", "otp": reset_code, "new_password": "NewPassword2!"},
        ).status_code
        == 400
    )

    # Request a fresh code and reset the password cleanly.
    assert api.post("/api/auth/forgot-password", json={"email": "a@iiitl.ac.in"}).status_code == 200
    fresh_code = extract_6_digit_code_from_email(sent_emails[-1])
    reset = api.post(
        "/api/auth/reset-password",
        json={"email": "a@iiitl.ac.in", "otp": fresh_code, "new_password": "NewPassword2!"},
    )
    assert reset.status_code == 200 and reset.json()["status"] == "success"

    # Single-use reset code cannot be replayed.
    replay = api.post(
        "/api/auth/reset-password",
        json={"email": "a@iiitl.ac.in", "otp": fresh_code, "new_password": "AnotherPassword3!"},
    )
    assert replay.status_code == 400

    # Prior access token and refresh token are invalidated immediately.
    api.cookies.clear()
    assert api.get("/api/auth/me", headers=bearer(old_token)).status_code == 401
    api.cookies.set("refresh_token", old_refresh)
    assert api.post("/api/auth/refresh").status_code == 401
    api.cookies.clear()

    # Old password fails, lockout is cleared, and new password logs in cleanly.
    assert api.post("/api/auth/login", json={"email": "a@iiitl.ac.in", "password": "OldPassword1!"}).status_code == 401
    new_login = api.post("/api/auth/login", json={"email": "a@iiitl.ac.in", "password": "NewPassword2!"})
    assert new_login.status_code == 200
    assert api.get("/api/auth/me", headers=bearer(new_login.json()["access_token"])).status_code == 200


# --------------------------------------------------------------------------- #
# 19. Match purposes: students are only paired with the same purpose
# --------------------------------------------------------------------------- #

def find_for(user_id, mode, college, purpose, wifi=""):
    return run(server.find_match(user_id, mode, college, wifi, purpose=purpose))


def test_purpose_list_default_and_unknown_values():
    assert server.MATCH_PURPOSES == ("general", "study", "career", "projects")
    assert server.DEFAULT_MATCH_PURPOSE == "general"
    assert server.normalize_match_purpose("study") == "study"
    for unknown in (None, "", "dating", "STUDY", 7):
        assert server.normalize_match_purpose(unknown) == "general"
    assert server.queue_key_for("cross_college") == "campuslink:queue:general:global"
    assert server.queue_key_for("cross_college", purpose="study") == "campuslink:queue:study:global"
    assert server.queue_key_for("same_college", college="IIIT Lucknow", purpose="career") == (
        "campuslink:queue:career:college:iiit-lucknow"
    )
    assert server.queue_key_for("same_wifi", wifi="ipv4:10.0.5.0/24", purpose="projects") == (
        "campuslink:queue:projects:wifi:ipv4-10.0.5.0-24"
    )
    # An unknown purpose reaching the engine lands in the general queue.
    assert find_for("u1", "cross_college", "IIIT Lucknow", "dating") is None
    assert server.matching_queues[server.queue_key_for("cross_college")] == ["u1"]


def test_different_purposes_never_pair_same_purpose_does():
    assert find_for("a1", "cross_college", "IIIT Lucknow", "study") is None
    assert find_for("b1", "cross_college", "IIT Bombay", "career") is None
    assert len(server.matching_queues) == 2  # one queue per purpose

    match = find_for("c1", "cross_college", "NIT Trichy", "study")
    assert match["matched_user_id"] == "a1" and match["purpose"] == "study"
    pending = run(server.get_pending_match("a1"))
    assert pending["matched_user_id"] == "c1" and pending["purpose"] == "study"
    call = run(server.db.call_history.find_one({"call_id": match["call_id"]}))
    assert call["purpose"] == "study" and call["mode"] == "cross_college"
    # The career student is still waiting, untouched, in its own queue.
    assert server.matching_queues[server.queue_key_for("cross_college", purpose="career")] == ["b1"]


def test_purpose_applies_to_every_connection_mode():
    assert find_for("u1", "same_college", "IIIT Lucknow", "projects") is None
    assert find_for("u2", "same_college", "IIIT Lucknow", "general") is None
    assert find_for("w1", "same_wifi", "IIIT Lucknow", "study", wifi="ipv4:10.0.5.0/24") is None
    assert find_for("w2", "same_wifi", "IIT Bombay", "career", wifi="ipv4:10.0.5.0/24") is None
    assert len(server.matching_queues) == 4

    match = find_for("u3", "same_college", "IIIT Lucknow", "projects")
    assert match["matched_user_id"] == "u1" and match["purpose"] == "projects"
    match = find_for("w3", "same_wifi", "NIT Warangal", "career", wifi="ipv4:10.0.5.0/24")
    assert match["matched_user_id"] == "w2" and match["purpose"] == "career"


def test_switching_purpose_moves_user_between_queues():
    find_for("u1", "cross_college", "IIIT Lucknow", "study")
    find_for("u1", "cross_college", "IIIT Lucknow", "career")
    assert server.queue_key_for("cross_college", purpose="study") not in server.matching_queues
    assert server.matching_queues[server.queue_key_for("cross_college", purpose="career")] == ["u1"]
    assert run(server.get_match_queue_state("u1"))["purpose"] == "career"


def test_match_api_pairs_by_purpose_and_reports_it(api):
    a, a_token = insert_user("a@iiitl.ac.in", name="Asha")
    _, b_token = insert_user("b@iitb.ac.in", name="Bilal")
    _, c_token = insert_user("c@nitt.edu", name="Chitra")

    def find_api(token, purpose=None):
        body = {"mode": "cross_college"}
        if purpose:
            body["purpose"] = purpose
        return api.post("/api/match/find", json=body, headers=bearer(token)).json()

    assert find_api(a_token, "study")["status"] == "waiting"
    assert find_api(b_token, "career")["status"] == "waiting"

    matched = find_api(c_token, "study")
    assert matched["status"] == "matched" and matched["purpose"] == "study"
    assert matched["matched_user"]["user_id"] == a["user_id"]

    poll = find_api(a_token, "study")
    assert poll["status"] == "matched" and poll["purpose"] == "study"
    assert poll["call_id"] == matched["call_id"]
    assert find_api(b_token, "career")["status"] == "waiting"  # never paired across purposes

    history = api.get("/api/calls/history", headers=bearer(a_token)).json()["calls"]
    assert [call["purpose"] for call in history] == ["study"]

    # A client that sends no purpose is treated as "general".
    _, d_token = insert_user("d@iiitl.ac.in")
    _, e_token = insert_user("e@iitb.ac.in")
    assert find_api(d_token)["status"] == "waiting"
    assert find_api(e_token)["purpose"] == "general"


def test_match_api_rejects_unknown_purpose(api):
    _, token = insert_user("a@iiitl.ac.in")
    for purpose in ("dating", "", None, 3):
        response = api.post(
            "/api/match/find", json={"mode": "cross_college", "purpose": purpose}, headers=bearer(token)
        )
        assert response.status_code == 422


def test_ice_breakers_follow_the_match_purpose(api, monkeypatch):
    monkeypatch.setattr(server, "EMERGENT_LLM_KEY", None)
    _, a_token = insert_user("a@iiitl.ac.in")
    b, _ = insert_user("b@iitb.ac.in")

    def ice(purpose=None):
        body = {"other_user_id": b["user_id"]}
        if purpose is not None:
            body["purpose"] = purpose
        response = api.post("/api/ai/ice-breaker", json=body, headers=bearer(a_token))
        assert response.status_code == 200
        return response.json()["ice_breakers"]

    assert set(suggestions.FALLBACK_ICE_BREAKERS) == set(server.MATCH_PURPOSES)
    assert set(suggestions.MATCH_PURPOSE_TOPICS) == set(server.MATCH_PURPOSES)
    for purpose in server.MATCH_PURPOSES:
        assert ice(purpose) == suggestions.FALLBACK_ICE_BREAKERS[purpose]
        assert len(ice(purpose)) == 3
    assert ice() == suggestions.FALLBACK_ICE_BREAKERS["general"]
    assert ice("dating") == suggestions.FALLBACK_ICE_BREAKERS["general"]


def test_redis_concurrent_arrivals_never_mix_purposes(redis_url):
    """40 users from 20 colleges arrive at once on a real Redis; the two
    students of each college chose different purposes. Every call pairs two
    students of different colleges who chose the same purpose, nobody is in
    two calls, and polling leaves no compatible pair waiting in either pool."""
    purposes = ("study", "career")
    users = [(f"user{index:02d}", f"College {index // 2}", purposes[index % 2]) for index in range(40)]

    async def scenario(redis):
        results = await asyncio.gather(
            *(server.find_match(user_id, "cross_college", college, "", purpose=purpose)
              for user_id, college, purpose in users)
        )
        calls, seen_by, purpose_of_call = {}, {}, {}

        def record(user_id, result):
            calls.setdefault(result["call_id"], set()).update({user_id, result["matched_user_id"]})
            seen_by.setdefault(user_id, set()).add(result["call_id"])
            purpose_of_call.setdefault(result["call_id"], set()).add(result["purpose"])

        for (user_id, _, _), result in zip(users, results):
            if result:
                record(user_id, result)
        for _ in range(5):
            for user_id, college, purpose in users:
                if user_id in seen_by:
                    continue
                result = await server.get_pending_match(user_id)
                result = result or await server.find_match(user_id, "cross_college", college, "", purpose=purpose)
                if result:
                    record(user_id, result)
        assert all(len(call_ids) == 1 for call_ids in seen_by.values())
        for call_id in calls:
            call = await server.db.call_history.find_one({"call_id": call_id})
            purpose_of_call[call_id].add(call["purpose"])
        return calls, purpose_of_call

    calls, purpose_of_call = run_with_redis(redis_url, scenario)
    college_of = {user_id: college for user_id, college, _ in users}
    chosen = {user_id: purpose for user_id, _, purpose in users}
    seen = [user for pair in calls.values() for user in pair]
    assert all(len(pair) == 2 for pair in calls.values())
    assert len(seen) == len(set(seen))  # nobody paired twice
    for call_id, pair in calls.items():
        assert len({college_of[user] for user in pair}) == 2  # cross-college
        assert len({chosen[user] for user in pair}) == 1  # same purpose
        assert purpose_of_call[call_id] == {chosen[next(iter(pair))]}  # recorded correctly
    for purpose in purposes:
        left_over = [user for user in chosen if chosen[user] == purpose and user not in seen]
        assert len(left_over) <= 1  # every college is distinct within a pool


def test_signup_requires_verification_proof(api, sent_emails):
    email = "student@iiitl.ac.in"
    api.post("/api/auth/send-otp", json={"email": email})
    otp = run(server.db.otp_tokens.find_one({"email": email}))["otp"]
    proof = api.post("/api/auth/verify-otp", json={"email": email, "otp": otp}).json()
    body = {"email": email, "name": "Asha", "password": "Test-password"}
    assert api.post("/api/auth/register", json=body).status_code == 400
    body["verification_token"] = "invalid"
    assert api.post("/api/auth/register", json=body).status_code == 400
    body["verification_token"] = proof["verification_token"]
    assert api.post("/api/auth/register", json=body).status_code == 200


def test_public_profile_fields(api):
    user, _ = insert_user("first@iiitl.ac.in")
    _, token = insert_user("second@iiitl.ac.in")
    response = api.get("/api/users/" + user["user_id"], headers=bearer(token))
    assert response.status_code == 200
    assert set(response.json()) == {"user_id", "name", "college", "interests", "looking_for", "bio"}


def test_cloudinary_profile_photo(api, monkeypatch):
    from io import BytesIO
    from PIL import Image
    from services import photos

    user, token = insert_user("photo@iiitl.ac.in")
    path = "/api/users/profile/photo"
    bad = {"photo": ("test.jpg", b"bad", "image/jpeg")}
    assert api.post(path, files=bad).status_code == 401
    monkeypatch.delenv("CLOUDINARY_URL", raising=False)
    assert api.post(path, headers=bearer(token), files=bad).status_code == 503
    monkeypatch.setenv("CLOUDINARY_URL", "configured")
    assert api.post(path, headers=bearer(token), files=bad).status_code == 400
    calls = []

    def upload(stream, **kwargs):
        calls.append((Image.open(stream).size, kwargs["public_id"]))
        return {"secure_url": "https://example.org/photo.jpg"}

    monkeypatch.setattr(photos.cloudinary.uploader, "upload", upload)
    image = BytesIO()
    Image.new("RGB", (1024, 512)).save(image, "PNG")
    result = api.post(path, headers=bearer(token), files={"photo": ("me.png", image.getvalue(), "image/png")})
    assert result.status_code == 200, result.text
    assert calls == [((512, 256), "campuslink/profiles/" + user["user_id"])]
    assert api.get("/api/users/profile", headers=bearer(token)).json()["picture"] == result.json()["picture"]


def test_disabled_verification_denies_existing_token(api):
    user, token = insert_user("off@iiitl.ac.in")
    run(server.db.users.update_one({"user_id": user["user_id"]}, {"$set": {"email_verified": False}}))
    assert api.get("/api/auth/me", headers=bearer(token)).status_code == 403


def test_admin_seeding_requires_password_and_preserves_student(monkeypatch):
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    run(server.seed_admin())
    assert run(server.db.users.count_documents({})) == 0
    student, _ = insert_user("student@iiitl.ac.in")
    monkeypatch.setenv("ADMIN_EMAIL", student["email"])
    monkeypatch.setenv("ADMIN_PASSWORD", "only-for-this-test")
    run(server.seed_admin())
    assert run(server.db.users.find_one({"email": student["email"]}))["password_hash"] == ""


def test_google_callback_disabled_by_default(api):
    assert api.post("/api/auth/google/callback", json={"session_id": "test"}).status_code == 404


def test_password_byte_limit(api):
    body = {"email": "student@iiitl.ac.in", "password": "x" * 73, "name": "Student"}
    assert api.post("/api/auth/register", json=body).status_code == 422
