import asyncio
import hashlib
import hmac
import re
import secrets
import uuid
from datetime import timedelta, timezone

import resend
import runtime as rt
from fastapi import APIRouter, HTTPException, Request, Response
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from schemas import (
    ForgotPasswordRequest,
    OTPRequest,
    OTPVerify,
    ResetPasswordConfirm,
    UserLogin,
    UserRegister,
)

router = APIRouter(tags=["Auth"])


@router.post("/api/auth/send-otp")
async def send_otp(payload: OTPRequest, request: Request):
    """Send OTP to college email for verification"""
    email = payload.email.lower()

    if not rt.is_valid_college_email(email):
        raise HTTPException(
            status_code=400, detail="Please use a valid Indian college email address (.ac.in, .edu.in)"
        )

    if not rt.RESEND_API_KEY:
        raise HTTPException(status_code=503, detail="Email verification is not configured.")

    client_ip = rt.get_request_ip(request)
    await rt.enforce_rate_limit(
        f"otp-ip:{client_ip}",
        limit_name="auth_send_otp_ip",
        override_message="Too many verification emails from this network. Try again later.",
    )

    now = rt.utcnow()
    rate_limit_identifier = f"{client_ip}:{email}"
    recent_requests = await rt.db.otp_rate_limits.count_documents(
        {
            "identifier": rate_limit_identifier,
            "created_at": {"$gte": now - timedelta(minutes=rt.OTP_RATE_LIMIT_WINDOW_MINUTES)},
        }
    )
    if recent_requests >= rt.OTP_RATE_LIMIT_MAX_REQUESTS:
        raise HTTPException(
            status_code=429,
            detail=f"Too many OTP requests. Try again in {rt.OTP_RATE_LIMIT_WINDOW_MINUTES} minutes.",
        )

    # Generate 6-digit OTP
    otp = rt.generate_otp_code()

    # Store OTP with 10 min expiry
    await rt.db.otp_tokens.replace_one(
        {"email": email},
        {"email": email, "otp": otp, "expires_at": now + timedelta(minutes=10), "created_at": now},
        upsert=True,
    )
    await rt.db.otp_rate_limits.insert_one({"identifier": rate_limit_identifier, "created_at": now})

    # Send email via Resend
    html_content = rt.build_auth_code_email_html(
        "Campuslink Verification",
        "Your verification code is:",
        otp,
        "This code expires in 10 minutes.",
    )

    try:
        params = {
            "from": rt.RESEND_FROM,
            "to": [email],
            "subject": "Your Campuslink Verification Code",
            "html": html_content,
        }
        await asyncio.to_thread(resend.Emails.send, params)
        rt.logger.info(f"OTP sent to {email}")
        return {"status": "success", "message": "OTP sent to your email."}
    except Exception as e:
        await rt.db.otp_tokens.delete_one({"email": email, "otp": otp})
        rt.logger.error(f"Failed to send OTP: {e}")
        raise HTTPException(status_code=500, detail="Failed to send OTP. Please try again later.")


@router.post("/api/auth/verify-otp")
async def verify_otp(request: OTPVerify):
    """Verify OTP code"""
    email = request.email.lower()

    otp_doc = await rt.db.otp_tokens.find_one({"email": email})
    if not otp_doc:
        raise HTTPException(status_code=400, detail="Invalid OTP code")

    expires_at = otp_doc["expires_at"]
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    if expires_at < rt.utcnow():
        await rt.db.otp_tokens.delete_one({"_id": otp_doc["_id"], "otp": otp_doc["otp"]})
        raise HTTPException(status_code=400, detail="OTP has expired")

    if not hmac.compare_digest(str(otp_doc.get("otp", "")), request.otp):
        # Count the failure on the code itself; after OTP_MAX_VERIFY_ATTEMPTS
        # wrong guesses the code is destroyed and a new one must be requested.
        updated = await rt.db.otp_tokens.find_one_and_update(
            {"_id": otp_doc["_id"], "otp": otp_doc["otp"]},
            {"$inc": {"failed_attempts": 1}},
            return_document=ReturnDocument.AFTER,
        )
        if updated is None or updated.get("failed_attempts", 0) >= rt.OTP_MAX_VERIFY_ATTEMPTS:
            await rt.db.otp_tokens.delete_one({"_id": otp_doc["_id"], "otp": otp_doc["otp"]})
            raise HTTPException(
                status_code=429,
                detail="Too many incorrect codes. Request a new verification code.",
            )
        raise HTTPException(status_code=400, detail="Invalid OTP code")

    consumed = await rt.db.otp_tokens.delete_one({"_id": otp_doc["_id"], "otp": request.otp})
    if not consumed.deleted_count:
        raise HTTPException(status_code=400, detail="Invalid OTP code")
    token = secrets.token_urlsafe(32)
    await rt.db.email_verifications.update_one(
        {"email": email},
        {
            "$set": {
                "email": email,
                "verified_at": rt.utcnow(),
                "token_hash": hashlib.sha256(token.encode()).hexdigest(),
                "expires_at": rt.utcnow() + timedelta(minutes=rt.OTP_VERIFICATION_TTL_MINUTES),
            }
        },
        upsert=True,
    )

    return {"status": "success", "message": "Email verified", "email": email, "verification_token": token}


@router.post("/api/auth/register")
async def register(data: UserRegister, response: Response):
    """Register new user after OTP verification"""
    email = data.email.lower()

    if not rt.is_valid_college_email(email):
        raise HTTPException(status_code=400, detail="Please use a valid Indian college email address")

    # Check if user exists
    existing = await rt.db.users.find_one({"email": email})
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")

    verification = await rt.db.email_verifications.find_one({"email": email})
    if not verification:
        raise HTTPException(status_code=400, detail="Email verification is required before signup")

    verification_expires_at = verification["expires_at"]
    if verification_expires_at.tzinfo is None:
        verification_expires_at = verification_expires_at.replace(tzinfo=timezone.utc)
    if verification_expires_at < rt.utcnow():
        await rt.db.email_verifications.delete_one({"email": email})
        raise HTTPException(status_code=400, detail="Email verification has expired. Verify again.")

    token_hash = hashlib.sha256(data.verification_token.encode()).hexdigest()
    if not hmac.compare_digest(verification.get("token_hash", ""), token_hash):
        raise HTTPException(status_code=400, detail="Verify your email again before signup.")

    user_id = f"user_{uuid.uuid4().hex[:12]}"
    college = rt.get_college_from_email(email)

    user_doc = {
        "user_id": user_id,
        "email": email,
        "password_hash": await asyncio.to_thread(rt.hash_password, data.password),
        "name": data.name,
        "college": college,
        "email_verified": True,
        "interests": data.interests,
        "looking_for": data.looking_for,
        "bio": "",
        "friends": [],
        "online": False,
        "last_seen": rt.utcnow(),
        "created_at": rt.utcnow(),
    }

    try:
        await rt.db.users.insert_one(user_doc)
    except DuplicateKeyError:
        raise HTTPException(status_code=400, detail="Email already registered")
    await rt.db.email_verifications.delete_one({"email": email, "token_hash": token_hash})

    access_token = await rt.issue_session_tokens(response, user_id, email)

    user_doc.pop("password_hash")
    user_doc.pop("_id", None)

    return {"status": "success", "user": user_doc, "access_token": access_token}


@router.post("/api/auth/login")
async def login(data: UserLogin, request: Request, response: Response):
    """Login with email and password"""
    email = data.email.lower()

    # Brute force checks: a lockout per (IP, account), plus caps on failures
    # per IP across accounts and per account across IPs, so neither spraying
    # one password over many accounts nor rotating IPs escapes the limits.
    ip = rt.get_request_ip(request)
    identifier = f"{ip}:{email}"
    too_many = "Too many failed attempts. Try again in 15 minutes."
    ip_fail_key = f"login-fail-ip:{ip}"
    account_fail_key = f"login-fail-account:{email}"
    if await rt.peek_rate_limit(ip_fail_key, "auth_login_fail_ip") or await rt.peek_rate_limit(
        account_fail_key, "auth_login_fail_account"
    ):
        raise HTTPException(status_code=429, detail=too_many)

    attempts_doc = await rt.db.login_attempts.find_one({"identifier": identifier})
    if attempts_doc:
        if attempts_doc.get("locked_until"):
            locked_until = attempts_doc["locked_until"]
            if locked_until.tzinfo is None:
                locked_until = locked_until.replace(tzinfo=timezone.utc)
            if locked_until > rt.utcnow():
                raise HTTPException(status_code=429, detail=too_many)

    user = await rt.db.users.find_one({"email": email})
    if not user or not await asyncio.to_thread(
        rt.verify_password, data.password, user.get("password_hash", "")
    ):
        await rt.count_rate_limit_hit(ip_fail_key, "auth_login_fail_ip")
        await rt.count_rate_limit_hit(account_fail_key, "auth_login_fail_account")
        # Increment failed attempts
        await rt.db.login_attempts.update_one(
            {"identifier": identifier},
            {
                "$inc": {"attempts": 1},
                "$set": {"last_attempt": rt.utcnow()},
                "$setOnInsert": {"created_at": rt.utcnow()},
            },
            upsert=True,
        )

        # Check if should lock
        updated = await rt.db.login_attempts.find_one({"identifier": identifier})
        if updated and updated.get("attempts", 0) >= rt.LOGIN_LOCKOUT_FAILURES:
            await rt.db.login_attempts.update_one(
                {"identifier": identifier},
                {"$set": {"locked_until": rt.utcnow() + timedelta(minutes=rt.LOGIN_LOCKOUT_MINUTES)}},
            )

        raise HTTPException(status_code=401, detail="Invalid email or password")

    # Clear failed attempts on success
    await rt.db.login_attempts.delete_one({"identifier": identifier})

    rt.require_verified(user)
    access_token = await rt.issue_session_tokens(response, user["user_id"], email)

    user.pop("password_hash", None)
    user.pop("_id", None)

    return {"status": "success", "user": user, "access_token": access_token}


@router.get("/api/auth/me")
async def get_me(request: Request):
    """Get current user profile"""
    user = await rt.get_current_user(request)
    return user


@router.post("/api/auth/refresh")
async def refresh_session(request: Request, response: Response):
    """Rotate the refresh-token cookie and return a fresh access token.

    Each refresh token is single-use: presenting it marks it revoked and issues
    a new one. Presenting an already-revoked token means it was copied, so
    every refresh token of that user is revoked (reuse detection).
    """
    await rt.enforce_rate_limit(
        f"refresh:{rt.get_request_ip(request)}",
        limit_name="auth_refresh",
        override_message="Too many session refreshes. Please slow down.",
    )
    token = request.cookies.get("refresh_token")
    if not token:
        raise HTTPException(status_code=401, detail="No session to refresh.")

    payload = rt.decode_refresh_token_value(token)
    user_id, jti = payload["sub"], payload["jti"]
    claimed = await rt.db.refresh_tokens.find_one_and_update(
        {"jti": jti, "user_id": user_id, "revoked": False},
        {"$set": {"revoked": True, "rotated_at": rt.utcnow()}},
    )
    if claimed is None:
        if await rt.db.refresh_tokens.find_one({"jti": jti, "user_id": user_id}, {"_id": 1}):
            await rt.db.refresh_tokens.update_many({"user_id": user_id}, {"$set": {"revoked": True}})
            rt.logger.warning("Refresh token reuse detected; all sessions revoked for %s", user_id)
        rt.clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Session is no longer valid. Please sign in again.")

    user = await rt.db.users.find_one({"user_id": user_id}, {"_id": 0, "password_hash": 0})
    if not user:
        raise HTTPException(status_code=401, detail="User not found")

    rt.require_verified(user)
    access_token = await rt.issue_session_tokens(response, user_id, user.get("email", ""))
    return {"status": "success", "user": user, "access_token": access_token}


@router.post("/api/auth/logout")
async def logout(request: Request, response: Response):
    """Logout user and revoke the presented refresh token."""
    token = request.cookies.get("refresh_token")
    if token:
        try:
            payload = rt.decode_refresh_token_value(token)
            await rt.db.refresh_tokens.update_one(
                {"jti": payload["jti"], "user_id": payload["sub"]},
                {"$set": {"revoked": True}},
            )
        except HTTPException:
            pass
    rt.clear_auth_cookies(response)
    return {"status": "success", "message": "Logged out"}


@router.post("/api/auth/forgot-password")
async def forgot_password(payload: ForgotPasswordRequest, request: Request):
    """Send a password reset code to a registered college email without leaking account existence."""
    email = payload.email.lower()

    if not rt.is_valid_college_email(email):
        raise HTTPException(
            status_code=400,
            detail="Please use a valid Indian college email address (.ac.in, .edu.in)",
        )

    if not rt.RESEND_API_KEY:
        raise HTTPException(status_code=503, detail="Email delivery is not configured.")

    client_ip = rt.get_request_ip(request)
    await rt.enforce_rate_limit(
        f"pwreset-ip:{client_ip}",
        limit_name="auth_forgot_password_ip",
        override_message="Too many password reset requests from this network. Try again later.",
    )
    await rt.enforce_rate_limit(
        f"pwreset-email:{email}",
        limit_name="auth_forgot_password_email",
        override_message=f"Too many password reset requests. Try again in {rt.OTP_RATE_LIMIT_WINDOW_MINUTES} minutes.",
    )

    generic_response = {
        "status": "success",
        "message": "If an account exists for this college email, a 6-digit reset code has been sent.",
    }

    user = await rt.db.users.find_one({"email": email}, {"user_id": 1})
    if not user:
        return generic_response

    now = rt.utcnow()
    code = rt.generate_otp_code()
    otp_hash = rt.hash_password_reset_otp(email, code)

    await rt.db.password_reset_tokens.replace_one(
        {"email": email},
        {
            "email": email,
            "user_id": user["user_id"],
            "otp_hash": otp_hash,
            "failed_attempts": 0,
            "expires_at": now + timedelta(minutes=10),
            "created_at": now,
        },
        upsert=True,
    )

    html_content = rt.build_auth_code_email_html(
        "Reset Your Campuslink Password",
        "Use this 6-digit verification code to reset your password:",
        code,
        "This code expires in 10 minutes. If you did not request a password reset, you can ignore this email.",
    )

    try:
        params = {
            "from": rt.RESEND_FROM,
            "to": [email],
            "subject": "Your Campuslink Password Reset Code",
            "html": html_content,
        }
        await asyncio.to_thread(resend.Emails.send, params)
        rt.logger.info("Password reset code sent to %s", email)
        return generic_response
    except Exception as exc:
        await rt.db.password_reset_tokens.delete_one({"email": email, "otp_hash": otp_hash})
        rt.logger.error("Failed to send password reset code: %s", exc)
        raise HTTPException(
            status_code=500,
            detail="Failed to send password reset code. Please try again later.",
        )


@router.post("/api/auth/reset-password")
async def reset_password(data: ResetPasswordConfirm, request: Request, response: Response):
    """Verify a password reset OTP, set the new password, and revoke active sessions."""
    email = data.email.lower()

    if not rt.is_valid_college_email(email):
        raise HTTPException(
            status_code=400,
            detail="Please use a valid Indian college email address (.ac.in, .edu.in)",
        )

    await rt.enforce_rate_limit(
        f"pwreset-confirm-ip:{rt.get_request_ip(request)}",
        limit_name="auth_reset_password_ip",
        override_message="Too many password reset attempts. Try again later.",
    )

    reset_doc = await rt.db.password_reset_tokens.find_one({"email": email})
    if not reset_doc:
        raise HTTPException(status_code=400, detail="Invalid or expired reset code")

    expires_at = reset_doc["expires_at"]
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    now = rt.utcnow()
    if expires_at < now:
        await rt.db.password_reset_tokens.delete_one(
            {"_id": reset_doc["_id"], "otp_hash": reset_doc["otp_hash"]}
        )
        raise HTTPException(status_code=400, detail="Reset code has expired. Request a new code.")

    expected_hash = rt.hash_password_reset_otp(email, data.otp)
    if not hmac.compare_digest(str(reset_doc.get("otp_hash", "")), expected_hash):
        updated = await rt.db.password_reset_tokens.find_one_and_update(
            {"_id": reset_doc["_id"], "otp_hash": reset_doc["otp_hash"]},
            {"$inc": {"failed_attempts": 1}},
            return_document=ReturnDocument.AFTER,
        )
        if updated is None or updated.get("failed_attempts", 0) >= rt.OTP_MAX_VERIFY_ATTEMPTS:
            await rt.db.password_reset_tokens.delete_one(
                {"_id": reset_doc["_id"], "otp_hash": reset_doc["otp_hash"]}
            )
            raise HTTPException(
                status_code=429,
                detail="Too many incorrect codes. Request a new password reset code.",
            )
        raise HTTPException(status_code=400, detail="Invalid or expired reset code")

    consumed = await rt.db.password_reset_tokens.find_one_and_delete(
        {"_id": reset_doc["_id"], "otp_hash": expected_hash}
    )
    if not consumed:
        raise HTTPException(status_code=400, detail="Invalid or expired reset code")

    user = await rt.db.users.find_one({"email": email}, {"user_id": 1})
    if not user:
        raise HTTPException(status_code=400, detail="Invalid or expired reset code")

    await rt.db.users.update_one(
        {"user_id": user["user_id"]},
        {
            "$set": {
                "password_hash": await asyncio.to_thread(rt.hash_password, data.new_password),
                "password_updated_at": now,
            },
            "$inc": {"token_version": 1},
        },
    )

    # Invalidate every active session and clear prior failed-login lockouts so the
    # account cannot stay compromised or stranded behind old login failures.
    await rt.db.refresh_tokens.update_many(
        {"user_id": user["user_id"], "revoked": False},
        {"$set": {"revoked": True, "revoked_at": now}},
    )
    await rt.db.login_attempts.delete_many({"identifier": {"$regex": f":{re.escape(email)}$"}})
    await rt.clear_rate_limit(f"login-fail-account:{email}")
    rt.clear_auth_cookies(response)

    return {
        "status": "success",
        "message": "Password reset successfully. Sign in with your new password.",
    }


@router.get("/api/auth/google")
async def google_auth_redirect():
    """Get Google OAuth URL"""
    # This will be handled by frontend using Emergent OAuth
    return {"message": "Use frontend for Google OAuth"}


@router.post("/api/auth/google/callback")
async def google_callback(request: Request, response: Response):
    """Handle Google OAuth callback from Emergent Auth"""
    if not rt.parse_bool_env("ENABLE_GOOGLE_OAUTH"):
        raise HTTPException(404, "Google sign-in is disabled.")
    body = await request.json()
    session_id = body.get("session_id") if isinstance(body, dict) else None

    if not isinstance(session_id, str) or not session_id.strip():
        raise HTTPException(status_code=400, detail="Missing session_id")

    try:
        import httpx

        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client_http:
            resp = await client_http.get(
                "https://demobackend.emergentagent.com/auth/v1/env/oauth/session-data",
                headers={"X-Session-ID": session_id},
            )

            if resp.status_code != 200:
                raise HTTPException(status_code=401, detail="Invalid session")

            google_data = resp.json()
    except HTTPException:
        raise
    except Exception as e:
        rt.logger.error(f"Google auth error: {e}")
        raise HTTPException(status_code=500, detail="Failed to verify Google session")

    email = google_data.get("email", "").lower()

    if not rt.is_valid_college_email(email):
        raise HTTPException(status_code=400, detail="Please use a valid Indian college email for signup")

    # Check if user exists
    user = await rt.db.users.find_one({"email": email})

    if not user:
        # Create new user
        user_id = f"user_{uuid.uuid4().hex[:12]}"
        college = rt.get_college_from_email(email)

        user_doc = {
            "user_id": user_id,
            "email": email,
            "name": google_data.get("name", ""),
            "picture": google_data.get("picture", ""),
            "college": college,
            "email_verified": True,
            "interests": [],
            "looking_for": [],
            "bio": "",
            "friends": [],
            "online": False,
            "last_seen": rt.utcnow(),
            "created_at": rt.utcnow(),
            "auth_provider": "google",
        }

        await rt.db.users.insert_one(user_doc)
        user = user_doc
    else:
        user_id = user["user_id"]

    rt.require_verified(user)
    access_token = await rt.issue_session_tokens(response, user["user_id"], email)

    user.pop("password_hash", None)
    user.pop("_id", None)

    return {"status": "success", "user": user, "access_token": access_token}
