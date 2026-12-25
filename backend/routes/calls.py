from typing import Optional

import runtime as rt
from fastapi import APIRouter, HTTPException, Request
from schemas import PUBLIC_PROFILE

router = APIRouter(tags=["Calls"])


@router.get("/api/calls/history")
async def get_call_history(request: Request):
    """Get user's call history"""
    user = await rt.get_current_user(request)

    calls = (
        await rt.db.call_history.find({"participants": user["user_id"]}, {"_id": 0})
        .sort("created_at", -1)
        .to_list(50)
    )

    # Enrich with user data
    for call in calls:
        other_id = [p for p in call["participants"] if p != user["user_id"]][0]
        other_user = await rt.db.users.find_one({"user_id": other_id}, PUBLIC_PROFILE)
        call["other_user"] = other_user

    return {"calls": calls}


@router.get("/api/calls/session/{call_id}")
async def get_call_session(call_id: str, request: Request, provider: Optional[str] = None):
    user = await rt.get_current_user(request)
    call = await rt.db.call_history.find_one({"call_id": call_id}, {"_id": 0})
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")

    participants = call.get("participants", [])
    if user["user_id"] not in participants:
        raise HTTPException(status_code=403, detail="You are not part of this call")

    other_user_id = next(
        (participant for participant in participants if participant != user["user_id"]), None
    )
    if other_user_id:
        await rt.enforce_not_blocked(user["user_id"], other_user_id)

    resolved_provider = rt.resolve_call_provider(call.get("mode"), provider)
    if resolved_provider == "daily":
        session = await rt.ensure_daily_call_session(call, user)
        return {
            "provider": "daily",
            "mode": call.get("mode"),
            "daily_enabled": rt.DAILY_READY,
            "room_name": session["room_name"],
            "room_url": session["room_url"],
            "token": session["token"],
            "domain": session["domain"],
        }

    ice_configuration = await rt.resolve_ice_configuration()
    return {
        "provider": "webrtc",
        "mode": call.get("mode"),
        "daily_enabled": rt.DAILY_READY,
        "ice_servers": ice_configuration["ice_servers"],
        "turn_enabled": ice_configuration["turn_enabled"],
        "turn_required": rt.turn_required(),
    }
