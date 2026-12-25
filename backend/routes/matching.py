import runtime as rt
from fastapi import APIRouter, HTTPException, Request
from schemas import PUBLIC_PROFILE, ConnectRequest

router = APIRouter(tags=["Matching"])


@router.post("/api/match/find")
async def find_match_endpoint(data: ConnectRequest, request: Request):
    """Find a match based on connection mode"""
    user = await rt.get_current_user(request)
    await rt.enforce_rate_limit(
        f"match-find:{user['user_id']}",
        limit_name="match_find",
        override_message="Too many match attempts. Please wait a moment.",
    )

    user_id = user["user_id"]
    college = user.get("college", "")
    wifi = ""
    if data.mode == "same_wifi":
        wifi = rt.derive_wifi_bucket(
            request,
            data.wifi_identifier,
            data.network_fingerprint,
        )

    current_match = await rt.get_pending_match(user_id)
    if not current_match:
        current_match = await rt.find_match(user_id, data.mode, college, wifi, purpose=data.purpose)
        if current_match:
            # Wake the waiting partner at once instead of at its next poll.
            # Polling stays as the fallback if this event is lost.
            try:
                await rt.sio.emit(
                    "match_found",
                    {"call_id": current_match["call_id"]},
                    room=rt.user_room(current_match["matched_user_id"]),
                )
            except Exception as exc:
                rt.logger.warning("match_found push failed: %s", exc)

    if not current_match:
        return {"status": "waiting", "message": "Looking for a match..."}

    matched_user = await rt.db.users.find_one(
        {"user_id": current_match["matched_user_id"]},
        PUBLIC_PROFILE,
    )
    if not matched_user:
        await rt.discard_pending_match(current_match["matched_user_id"])
        raise HTTPException(status_code=404, detail="Matched user is no longer available")

    return {
        "status": "matched",
        "call_id": current_match["call_id"],
        "matched_user": matched_user,
        "is_initiator": current_match["is_initiator"],
        "purpose": rt.normalize_match_purpose(current_match.get("purpose")),
    }


@router.post("/api/match/cancel")
async def cancel_match(request: Request):
    """Cancel matching and remove from queues"""
    user = await rt.get_current_user(request)
    await rt.enforce_rate_limit(
        f"match-cancel:{user['user_id']}",
        limit_name="match_cancel",
        override_message="Too many cancel requests. Please wait a moment.",
    )
    user_id = user["user_id"]
    cancelled_call_id = None

    await rt.remove_user_from_queues(user_id)
    pending = await rt.discard_pending_match(user_id)
    if pending:
        cancelled_call_id = pending.get("call_id")

    if cancelled_call_id:
        await rt.db.call_history.update_one(
            {"call_id": cancelled_call_id},
            {"$set": {"status": "cancelled_before_connect", "ended_at": rt.utcnow()}},
        )

    return {"status": "success", "message": "Matching cancelled"}
