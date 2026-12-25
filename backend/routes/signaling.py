import uuid
from datetime import timezone

import runtime as rt
from fastapi import HTTPException
from runtime import sio
from schemas import PUBLIC_PROFILE


@sio.event
async def connect(sid, environ):
    rt.logger.info(f"Client connected: {sid}")


@sio.event
async def disconnect(sid):
    rt.logger.info(f"Client disconnected: {sid}")
    user_id = rt.sid_user_map.pop(sid, None)
    if not user_id:
        user_id = await rt.get_socket_user_id(sid)

    if user_id:
        cancelled_call_id = None
        await rt.mark_user_offline(user_id)

        still_online = False
        if rt.redis_client is not None:
            still_online = bool(await rt.redis_client.sismember(rt.online_users_key(), user_id))
        else:
            still_online = user_id in rt.active_users

        await rt.db.users.update_one(
            {"user_id": user_id}, {"$set": {"online": still_online, "last_seen": rt.utcnow()}}
        )

        if still_online:
            # Another socket of this user is still open (the dashboard stays
            # connected while a per-call socket closes after a call), so the
            # user is still searching: keep their queue entry and any match
            # that was just made for them.
            return

        await rt.remove_user_from_queues(user_id)
        pending = await rt.discard_pending_match(user_id)
        if pending:
            cancelled_call_id = pending.get("call_id")

        if cancelled_call_id:
            await rt.db.call_history.update_one(
                {"call_id": cancelled_call_id},
                {"$set": {"status": "cancelled_before_connect", "ended_at": rt.utcnow()}},
            )


@sio.event
async def register_user(sid, data):
    """Register user socket connection"""
    access_token = data.get("access_token")
    claimed_user_id = data.get("user_id")

    if await rt.socket_rate_limited(
        sid, f"socket-register:{sid}", "socket_register", "Too many socket registrations."
    ):
        return

    if not access_token:
        await sio.emit("error", {"detail": "Socket authentication token is required."}, to=sid)
        await sio.disconnect(sid)
        return

    try:
        user = await rt.decode_access_token_value(access_token)
    except HTTPException as exc:
        await sio.emit("error", {"detail": exc.detail}, to=sid)
        await sio.disconnect(sid)
        return

    user_id = user["user_id"]
    if claimed_user_id and claimed_user_id != user_id:
        await sio.emit("error", {"detail": "Socket user mismatch."}, to=sid)
        await sio.disconnect(sid)
        return

    if rt.sid_user_map.get(sid) not in (None, user_id):
        await sio.disconnect(sid)
        return
    already_registered = rt.sid_user_map.get(sid) == user_id
    rt.sid_user_map[sid] = user_id
    await sio.save_session(sid, {"user_id": user_id})
    await sio.enter_room(sid, rt.user_room(user_id))
    if not already_registered:
        # Presence counts open sockets per user; a repeated register_user on
        # the same socket must not count it twice.
        await rt.mark_user_online(user_id)
    await rt.db.users.update_one({"user_id": user_id}, {"$set": {"online": True, "last_seen": rt.utcnow()}})
    await sio.emit("registered", {"status": "ok", "user_id": user_id}, to=sid)


@sio.event
async def call_ready(sid, data):
    """Signal that a peer is registered and ready to receive call signaling."""
    user_id = await rt.get_socket_user_id(sid)
    if not user_id:
        await sio.emit("error", {"detail": "Socket is not registered."}, to=sid)
        return

    target_id = data.get("target_id")
    call_id = data.get("call_id")
    if not target_id or not call_id:
        return
    if await rt.are_users_blocked_cached(user_id, target_id):
        await sio.emit("error", {"detail": "You cannot connect to this user."}, to=sid)
        return

    call = await rt.db.call_history.find_one(
        {"call_id": call_id},
        {"participants": 1, "_id": 0},
    )
    participants = call.get("participants", []) if call else []
    if user_id not in participants or target_id not in participants:
        await sio.emit("error", {"detail": "Call session is no longer valid."}, to=sid)
        return

    ready_peers = await rt.mark_call_ready(call_id, user_id)
    if target_id not in ready_peers:
        return

    # Both peers are released now: this is when the call starts, and end_call
    # derives the duration from it on the server.
    await rt.db.call_history.update_one(
        {"call_id": call_id, "started_at": {"$exists": False}},
        {"$set": {"started_at": rt.utcnow()}},
    )
    await sio.emit(
        "call_ready",
        {
            "from_id": target_id,
            "call_id": call_id,
        },
        room=rt.user_room(user_id),
    )
    await sio.emit(
        "call_ready",
        {
            "from_id": user_id,
            "call_id": call_id,
        },
        room=rt.user_room(target_id),
    )


@sio.event
async def friend_call_invite(sid, data):
    user_id = await rt.get_socket_user_id(sid)
    if not user_id:
        await sio.emit("error", {"detail": "Socket is not registered."}, to=sid)
        return
    if await rt.socket_rate_limited(
        sid,
        f"socket-friend-call:{user_id}",
        "socket_friend_call",
        "Too many friend call attempts.",
    ):
        return

    target_id = data.get("target_id")
    if not target_id:
        return
    if user_id == target_id:
        await sio.emit("error", {"detail": "You cannot call yourself."}, to=sid)
        return
    if not await rt.are_friends(user_id, target_id):
        await sio.emit("error", {"detail": "You can only call friends."}, to=sid)
        return
    if await rt.are_users_blocked_cached(user_id, target_id):
        await sio.emit("error", {"detail": "This call is unavailable due to a block."}, to=sid)
        return

    caller = await rt.db.users.find_one(
        {"user_id": user_id},
        PUBLIC_PROFILE,
    )
    if caller is None:
        await sio.emit("error", {"detail": "Caller not found."}, to=sid)
        return

    call_id = data.get("call_id") or f"call_{uuid.uuid4().hex[:12]}"
    if not isinstance(call_id, str) or len(call_id) > 64:
        await sio.emit("error", {"detail": "Invalid call id."}, to=sid)
        return
    existing_call = await rt.db.call_history.find_one({"call_id": call_id}, {"_id": 0, "participants": 1})
    if existing_call and set(existing_call.get("participants", [])) != {user_id, target_id}:
        await sio.emit("error", {"detail": "Invalid call id."}, to=sid)
        return
    await rt.db.call_history.update_one(
        {"call_id": call_id},
        {
            "$setOnInsert": {
                "call_id": call_id,
                "participants": [user_id, target_id],
                "mode": "friend",
                "created_at": rt.utcnow(),
            },
            "$set": {
                "status": "ringing",
                "updated_at": rt.utcnow(),
            },
        },
        upsert=True,
    )

    await sio.emit(
        "friend_call_invite",
        {
            "from_id": user_id,
            "call_id": call_id,
            "caller": caller,
        },
        room=rt.user_room(target_id),
    )
    await sio.emit(
        "friend_call_invite_sent",
        {"target_id": target_id, "call_id": call_id},
        to=sid,
    )


@sio.event
async def friend_call_accept(sid, data):
    user_id = await rt.get_socket_user_id(sid)
    if not user_id:
        await sio.emit("error", {"detail": "Socket is not registered."}, to=sid)
        return

    target_id = data.get("target_id")
    call_id = data.get("call_id")
    if not target_id or not call_id:
        return
    if not await rt.are_friends(user_id, target_id):
        await sio.emit("error", {"detail": "You can only call friends."}, to=sid)
        return
    if await rt.are_users_blocked_cached(user_id, target_id):
        await sio.emit("error", {"detail": "This call is unavailable due to a block."}, to=sid)
        return

    callee = await rt.db.users.find_one(
        {"user_id": user_id},
        PUBLIC_PROFILE,
    )
    if callee is None:
        await sio.emit("error", {"detail": "User not found."}, to=sid)
        return

    participants = await rt.get_call_participants(call_id)
    if user_id not in participants or target_id not in participants:
        await sio.emit("error", {"detail": "Call session is no longer valid."}, to=sid)
        return

    await rt.db.call_history.update_one(
        {"call_id": call_id},
        {"$set": {"status": "matched", "updated_at": rt.utcnow()}},
    )

    await sio.emit(
        "friend_call_accepted",
        {
            "from_id": user_id,
            "call_id": call_id,
            "callee": callee,
        },
        room=rt.user_room(target_id),
    )


@sio.event
async def friend_call_decline(sid, data):
    user_id = await rt.get_socket_user_id(sid)
    if not user_id:
        await sio.emit("error", {"detail": "Socket is not registered."}, to=sid)
        return

    target_id = data.get("target_id")
    call_id = data.get("call_id")
    if not target_id or not call_id:
        return
    participants = await rt.get_call_participants(call_id)
    if user_id not in participants or target_id not in participants:
        return

    await rt.db.call_history.update_one(
        {"call_id": call_id, "ended_at": {"$exists": False}},
        {"$set": {"status": "declined", "ended_at": rt.utcnow()}},
    )
    await rt.clear_call_ready_state(call_id)
    await sio.emit(
        "friend_call_declined",
        {"from_id": user_id, "call_id": call_id},
        room=rt.user_room(target_id),
    )


@sio.event
async def offer(sid, data):
    """WebRTC offer signal"""
    user_id = await rt.get_socket_user_id(sid)
    if not user_id:
        await sio.emit("error", {"detail": "Socket is not registered."}, to=sid)
        return
    if await rt.socket_rate_limited(sid, f"socket-offer:{user_id}", "socket_offer", "Too many call offers."):
        return

    target_id = data.get("target_id")
    if not target_id:
        return
    if not await rt.relay_allowed(user_id, target_id, data.get("call_id")):
        await sio.emit("error", {"detail": "You cannot call this user."}, to=sid)
        return

    await sio.emit(
        "offer",
        {"offer": data.get("offer"), "from_id": user_id, "call_id": data.get("call_id")},
        room=rt.user_room(target_id),
    )


@sio.event
async def answer(sid, data):
    """WebRTC answer signal"""
    user_id = await rt.get_socket_user_id(sid)
    if not user_id:
        await sio.emit("error", {"detail": "Socket is not registered."}, to=sid)
        return
    if await rt.socket_rate_limited(
        sid, f"socket-answer:{user_id}", "socket_answer", "Too many call answers."
    ):
        return

    target_id = data.get("target_id")
    if not target_id:
        return
    if not await rt.relay_allowed(user_id, target_id, data.get("call_id")):
        await sio.emit("error", {"detail": "You cannot answer this user."}, to=sid)
        return

    await sio.emit(
        "answer",
        {"answer": data.get("answer"), "from_id": user_id, "call_id": data.get("call_id")},
        room=rt.user_room(target_id),
    )


@sio.event
async def ice_candidate(sid, data):
    """WebRTC ICE candidate"""
    user_id = await rt.get_socket_user_id(sid)
    if not user_id:
        await sio.emit("error", {"detail": "Socket is not registered."}, to=sid)
        return
    if await rt.socket_rate_limited(sid, f"socket-ice:{user_id}", "socket_ice", "Too many ICE candidates."):
        return

    target_id = data.get("target_id")
    if not target_id:
        return
    if not await rt.relay_allowed(user_id, target_id, data.get("call_id")):
        return

    await sio.emit(
        "ice_candidate",
        {
            "candidate": data.get("candidate"),
            "from_id": user_id,
            "call_id": data.get("call_id"),
        },
        room=rt.user_room(target_id),
    )


@sio.event
async def screen_share(sid, data):
    """Relay screen-share start/stop status to the call peer."""
    user_id = await rt.get_socket_user_id(sid)
    if not user_id:
        await sio.emit("error", {"detail": "Socket is not registered."}, to=sid)
        return
    if await rt.socket_rate_limited(
        sid, f"socket-screen:{user_id}", "socket_screen_share", "Too many screen share toggles."
    ):
        return

    target_id = data.get("target_id")
    if not target_id:
        return
    if not await rt.relay_allowed(user_id, target_id, data.get("call_id")):
        return

    await sio.emit(
        "screen_share",
        {
            "from_id": user_id,
            "call_id": data.get("call_id"),
            "active": bool(data.get("active")),
        },
        room=rt.user_room(target_id),
    )


@sio.event
async def end_call(sid, data):
    """End a call: only a participant may end it, the duration is computed on
    the server from `started_at`, and repeated end_call events are harmless."""
    user_id = await rt.get_socket_user_id(sid)
    if not user_id:
        await sio.emit("error", {"detail": "Socket is not registered."}, to=sid)
        return

    call_id = data.get("call_id")
    call = (
        await rt.db.call_history.find_one({"call_id": call_id}, {"_id": 0})
        if isinstance(call_id, str)
        else None
    )
    participants = call.get("participants", []) if call else []
    if user_id not in participants:
        await sio.emit("error", {"detail": "Call session is no longer valid."}, to=sid)
        return

    if not call.get("ended_at"):
        now = rt.utcnow()
        duration = 0
        started_at = call.get("started_at")
        if started_at is not None:
            if started_at.tzinfo is None:
                started_at = started_at.replace(tzinfo=timezone.utc)
            duration = max(0, int((now - started_at).total_seconds()))
        await rt.db.call_history.update_one(
            {"call_id": call_id, "ended_at": {"$exists": False}},
            {"$set": {"status": "ended", "ended_at": now, "duration": duration, "ended_by": user_id}},
        )
    await rt.clear_call_ready_state(call_id)

    peer_id = next((participant for participant in participants if participant != user_id), None)
    if peer_id:
        await sio.emit("call_ended", {"from_id": user_id, "call_id": call_id}, room=rt.user_room(peer_id))


@sio.event
async def chat_message(sid, data):
    """In-call chat message"""
    user_id = await rt.get_socket_user_id(sid)
    if not user_id:
        await sio.emit("error", {"detail": "Socket is not registered."}, to=sid)
        return
    if await rt.socket_rate_limited(sid, f"socket-chat:{user_id}", "socket_chat", "Too many chat messages."):
        return

    target_id = data.get("target_id")
    message = (data.get("message") or "").strip()
    if not target_id or not message:
        return
    if len(message) > 2000:
        await sio.emit("error", {"detail": "Message is too long."}, to=sid)
        return
    if not await rt.relay_allowed(user_id, target_id, data.get("call_id")):
        await sio.emit("error", {"detail": "This chat is unavailable."}, to=sid)
        return

    moderation_issue = rt.content_is_disallowed(message, field_name="Message")
    if moderation_issue:
        await rt.record_moderation_incident(user_id, message, moderation_issue, "chat_message")
        await sio.emit("error", {"detail": moderation_issue}, to=sid)
        return

    await rt.db.messages.insert_one(
        {
            "message_id": f"msg_{uuid.uuid4().hex[:12]}",
            "sender_id": user_id,
            "receiver_id": target_id,
            "call_id": data.get("call_id"),
            "content": message,
            "created_at": rt.utcnow(),
        }
    )

    await sio.emit("chat_message", {"message": message, "from_id": user_id}, room=rt.user_room(target_id))
