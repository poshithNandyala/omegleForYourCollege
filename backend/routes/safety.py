import uuid

import runtime as rt
from fastapi import APIRouter, HTTPException, Request
from pymongo.errors import DuplicateKeyError
from schemas import PUBLIC_PROFILE, BlockUserRequest, ReportUserRequest

router = APIRouter(tags=["Safety"])


@router.get("/api/safety/blocks")
async def get_blocked_users(request: Request):
    user = await rt.get_current_user(request)

    blocks = await rt.db.blocks.find({"user_id": user["user_id"]}, {"_id": 0}).to_list(200)
    blocked_ids = [block["blocked_user_id"] for block in blocks]
    blocked_users = await rt.db.users.find(
        {"user_id": {"$in": blocked_ids}},
        PUBLIC_PROFILE,
    ).to_list(200)

    return {"blocked_users": blocked_users}


async def apply_block_side_effects(user_id: str, target_user_id: str) -> None:
    """Make a new block effective at once: refresh every instance's block
    cache, take both users out of the matching queues and drop any pending
    match between them."""
    await rt.publish_block_change(user_id, target_user_id, True)
    await rt.remove_user_from_queues(user_id)
    await rt.remove_user_from_queues(target_user_id)
    await rt.discard_pending_match(user_id)
    await rt.discard_pending_match(target_user_id)


@router.post("/api/safety/block")
async def block_user(data: BlockUserRequest, request: Request):
    user = await rt.get_current_user(request)
    await rt.enforce_rate_limit(
        f"block:{user['user_id']}",
        limit_name="block_create",
        override_message="Too many block actions. Try again later.",
    )

    if user["user_id"] == data.target_user_id:
        raise HTTPException(status_code=400, detail="You cannot block yourself.")

    target_user = await rt.db.users.find_one({"user_id": data.target_user_id}, {"_id": 0, "user_id": 1})
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")

    try:
        await rt.db.blocks.insert_one(
            {
                "block_id": f"block_{uuid.uuid4().hex[:12]}",
                "user_id": user["user_id"],
                "blocked_user_id": data.target_user_id,
                "reason": data.reason or "",
                "created_at": rt.utcnow(),
            }
        )
    except DuplicateKeyError:
        return {"status": "success", "message": "User already blocked"}

    await apply_block_side_effects(user["user_id"], data.target_user_id)
    return {"status": "success", "message": "User blocked"}


@router.delete("/api/safety/block/{target_user_id}")
async def unblock_user(target_user_id: str, request: Request):
    user = await rt.get_current_user(request)
    await rt.db.blocks.delete_one({"user_id": user["user_id"], "blocked_user_id": target_user_id})
    await rt.publish_block_change(user["user_id"], target_user_id, None)
    return {"status": "success", "message": "User unblocked"}


@router.post("/api/safety/report")
async def report_user(data: ReportUserRequest, request: Request):
    user = await rt.get_current_user(request)
    await rt.enforce_rate_limit(
        f"report:{user['user_id']}",
        limit_name="report_create",
        override_message="Too many reports. Please try again later.",
    )

    if user["user_id"] == data.reported_user_id:
        raise HTTPException(status_code=400, detail="You cannot report yourself.")

    reported_user = await rt.db.users.find_one({"user_id": data.reported_user_id}, {"_id": 0, "user_id": 1})
    if not reported_user:
        raise HTTPException(status_code=404, detail="User not found")

    await rt.db.reports.insert_one(
        {
            "report_id": f"report_{uuid.uuid4().hex[:12]}",
            "reporter_user_id": user["user_id"],
            "reported_user_id": data.reported_user_id,
            "reason": data.reason,
            "details": data.details or "",
            "call_id": data.call_id,
            "created_at": rt.utcnow(),
        }
    )

    if data.auto_block:
        try:
            await rt.db.blocks.insert_one(
                {
                    "block_id": f"block_{uuid.uuid4().hex[:12]}",
                    "user_id": user["user_id"],
                    "blocked_user_id": data.reported_user_id,
                    "reason": f"Auto-block after report: {data.reason}",
                    "created_at": rt.utcnow(),
                }
            )
        except DuplicateKeyError:
            pass
        await apply_block_side_effects(user["user_id"], data.reported_user_id)

    return {"status": "success", "message": "Report submitted"}
