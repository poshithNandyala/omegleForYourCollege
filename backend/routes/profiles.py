from fastapi import APIRouter, HTTPException, Request, UploadFile
from schemas import PUBLIC_PROFILE, UserUpdate
from services.photos import MAX_BYTES, store_photo
from starlette.concurrency import run_in_threadpool


def profile_router(get_db, get_current_user, enforce_rate_limit, enforce_text_policy, enforce_not_blocked):
    router = APIRouter(prefix="/api/users", tags=["Profiles"])

    @router.get("/profile")
    async def get_profile(request: Request):
        """Get current user's full profile"""
        user = await get_current_user(request)
        return user

    @router.put("/profile")
    async def update_profile(data: UserUpdate, request: Request):
        """Update user profile"""
        user = await get_current_user(request)
        await enforce_rate_limit(
            f"profile-update:{user['user_id']}",
            limit_name="profile_update",
            override_message="Too many profile updates. Try again later.",
        )

        db = await get_db()
        update_data = {}
        if data.name:
            await enforce_text_policy(user["user_id"], data.name, field_name="Name")
            update_data["name"] = data.name
        if data.interests is not None:
            update_data["interests"] = data.interests
        if data.looking_for is not None:
            update_data["looking_for"] = data.looking_for
        if data.bio is not None:
            await enforce_text_policy(
                user["user_id"],
                data.bio,
                field_name="Bio",
                forbid_contact=True,
            )
            update_data["bio"] = data.bio

        if update_data:
            await db.users.update_one({"user_id": user["user_id"]}, {"$set": update_data})

        updated = await db.users.find_one({"user_id": user["user_id"]}, {"_id": 0, "password_hash": 0})
        return updated

    @router.get("/{user_id}")
    async def get_user(user_id: str, request: Request):
        """Get another user's public profile"""
        current_user = await get_current_user(request)
        await enforce_not_blocked(current_user["user_id"], user_id)

        db = await get_db()
        user = await db.users.find_one({"user_id": user_id}, PUBLIC_PROFILE)
        if not user:
            raise HTTPException(status_code=404, detail="User not found")

        return user

    @router.post("/profile/photo")
    async def upload_photo(request: Request, photo: UploadFile):
        user = await get_current_user(request)
        user_id = user["user_id"]
        await enforce_rate_limit(
            f"profile-photo:{user_id}",
            limit_name="profile_update",
            override_message="Too many uploads. Try again later.",
        )
        raw = await photo.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise HTTPException(413, "Choose a photo up to 5 MB.")
        picture = await run_in_threadpool(store_photo, raw, user_id)
        db = await get_db()
        await db.users.update_one({"user_id": user_id}, {"$set": {"picture": picture}})
        return {"picture": picture}

    return router
