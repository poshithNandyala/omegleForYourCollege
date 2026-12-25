import uuid

import runtime as rt
from fastapi import APIRouter, HTTPException, Request
from schemas import PUBLIC_PROFILE, FriendRequest, MessageSend

router = APIRouter(tags=["Friends"])


@router.post("/api/friends/add")
async def add_friend(data: FriendRequest, request: Request):
    """Add a user as friend"""
    user = await rt.get_current_user(request)
    await rt.enforce_rate_limit(
        f"friend-add:{user['user_id']}",
        limit_name="friend_add",
        override_message="Too many friend requests. Please slow down.",
    )

    if user["user_id"] == data.friend_user_id:
        raise HTTPException(status_code=400, detail="Cannot add yourself as friend")

    await rt.enforce_not_blocked(user["user_id"], data.friend_user_id)

    friend = await rt.db.users.find_one({"user_id": data.friend_user_id})
    if not friend:
        raise HTTPException(status_code=404, detail="User not found")

    # Check if already friends
    existing = await rt.db.friends.find_one({"user_id": user["user_id"], "friend_id": data.friend_user_id})
    if existing:
        raise HTTPException(status_code=400, detail="Already friends")

    # Add friendship (bidirectional)
    await rt.db.friends.insert_one(
        {"user_id": user["user_id"], "friend_id": data.friend_user_id, "created_at": rt.utcnow()}
    )
    await rt.db.friends.insert_one(
        {"user_id": data.friend_user_id, "friend_id": user["user_id"], "created_at": rt.utcnow()}
    )

    return {"status": "success", "message": "Friend added"}


@router.delete("/api/friends/{friend_id}")
async def remove_friend(friend_id: str, request: Request):
    """Remove a friend"""
    user = await rt.get_current_user(request)

    await rt.db.friends.delete_many(
        {
            "$or": [
                {"user_id": user["user_id"], "friend_id": friend_id},
                {"user_id": friend_id, "friend_id": user["user_id"]},
            ]
        }
    )

    return {"status": "success", "message": "Friend removed"}


@router.get("/api/friends")
async def get_friends(request: Request):
    """Get all friends"""
    user = await rt.get_current_user(request)

    friendships = await rt.db.friends.find({"user_id": user["user_id"]}, {"_id": 0}).to_list(100)

    friend_ids = [f["friend_id"] for f in friendships]

    friends = await rt.db.users.find({"user_id": {"$in": friend_ids}}, PUBLIC_PROFILE).to_list(100)

    return {"friends": friends}


@router.get("/api/friends/messages/{friend_id}")
async def get_friend_messages(friend_id: str, request: Request):
    user = await rt.get_current_user(request)
    await rt.enforce_not_blocked(user["user_id"], friend_id)
    if not await rt.are_friends(user["user_id"], friend_id):
        raise HTTPException(status_code=403, detail="You can only view chats with friends.")

    messages = (
        await rt.db.messages.find(
            {
                "$or": [
                    {"sender_id": user["user_id"], "receiver_id": friend_id},
                    {"sender_id": friend_id, "receiver_id": user["user_id"]},
                ]
            },
            {"_id": 0},
        )
        .sort("created_at", 1)
        .to_list(200)
    )

    return {"messages": messages}


@router.post("/api/friends/messages")
async def send_friend_message(data: MessageSend, request: Request):
    user = await rt.get_current_user(request)
    await rt.enforce_rate_limit(
        f"friend-message:{user['user_id']}",
        limit_name="friend_message",
        override_message="Too many messages. Please slow down.",
    )

    if user["user_id"] == data.receiver_id:
        raise HTTPException(status_code=400, detail="Cannot message yourself.")

    await rt.enforce_not_blocked(user["user_id"], data.receiver_id)
    if not await rt.are_friends(user["user_id"], data.receiver_id):
        raise HTTPException(status_code=403, detail="You can only message friends.")

    message = (data.content or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    moderation_issue = rt.content_is_disallowed(message, field_name="Message")
    if moderation_issue:
        await rt.record_moderation_incident(user["user_id"], message, moderation_issue, "friend_message")
        raise HTTPException(status_code=400, detail=moderation_issue)

    message_doc = {
        "message_id": f"msg_{uuid.uuid4().hex[:12]}",
        "sender_id": user["user_id"],
        "receiver_id": data.receiver_id,
        "content": message,
        "created_at": rt.utcnow(),
    }
    await rt.db.messages.insert_one(message_doc)

    await rt.sio.emit(
        "friend_message",
        {
            "message_id": message_doc["message_id"],
            "sender_id": user["user_id"],
            "receiver_id": data.receiver_id,
            "content": message,
            "created_at": message_doc["created_at"].isoformat(),
        },
        room=rt.user_room(data.receiver_id),
    )

    return {"status": "success", "message": message_doc}
