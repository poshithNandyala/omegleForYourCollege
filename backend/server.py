"""Campuslink ASGI entry point. Run uvicorn server:app from backend/."""

import runtime as rt
from routes import (
    auth,
    calls,
    friends,
    health,
    matching,
    safety,
    signaling,  # noqa: F401 - registers the Socket.IO events
    study,
    suggestions,
)
from routes.profiles import profile_router

rt.app.include_router(
    profile_router(
        rt.get_db, rt.get_current_user, rt.enforce_rate_limit, rt.enforce_text_policy, rt.enforce_not_blocked
    )
)
for module in (auth, friends, safety, calls, matching, suggestions, study, health):
    rt.app.include_router(module.router)

app = rt.socket_app
