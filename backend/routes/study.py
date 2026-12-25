import uuid
from typing import Any, Dict

import runtime as rt
from fastapi import APIRouter, HTTPException, Request
from schemas import StudySessionCreate, StudySolutionCreate

router = APIRouter(tags=["Study"])


async def get_study_session_or_404(session_id: str) -> Dict[str, Any]:
    session = await rt.db.study_sessions.find_one({"session_id": session_id}, {"_id": 0})
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


@router.post("/api/study/create-session")
async def create_study_session(data: StudySessionCreate, request: Request):
    """Create a collaborative study session"""
    user = await rt.get_current_user(request)
    await rt.enforce_text_policy(user["user_id"], data.topic, field_name="Topic")
    await rt.enforce_text_policy(user["user_id"], data.problem, field_name="Problem")

    session_id = f"study_{uuid.uuid4().hex[:12]}"
    session_doc = {
        "session_id": session_id,
        "created_by": user["user_id"],
        "participants": [user["user_id"]],
        "topic": data.topic.strip() or "General Study",
        "problem": data.problem.strip(),
        "solutions": [],
        "chat_messages": [],
        "status": "active",
        "created_at": rt.utcnow(),
    }

    await rt.db.study_sessions.insert_one(dict(session_doc))

    return {"status": "success", "session": session_doc}


@router.post("/api/study/{session_id}/join")
async def join_study_session(session_id: str, request: Request):
    """Join an existing study session"""
    user = await rt.get_current_user(request)
    session = await get_study_session_or_404(session_id)

    if user["user_id"] not in session["participants"]:
        await rt.enforce_not_blocked(user["user_id"], session["created_by"])
        await rt.db.study_sessions.update_one(
            {"session_id": session_id}, {"$addToSet": {"participants": user["user_id"]}}
        )

    session = await get_study_session_or_404(session_id)
    return {"status": "success", "session": session}


@router.post("/api/study/{session_id}/solution")
async def submit_solution(session_id: str, data: StudySolutionCreate, request: Request):
    """Submit a solution to the study problem (participants only)."""
    user = await rt.get_current_user(request)
    session = await get_study_session_or_404(session_id)
    if user["user_id"] not in session.get("participants", []):
        raise HTTPException(status_code=403, detail="Join this study session before submitting a solution.")
    await rt.enforce_text_policy(user["user_id"], data.content, field_name="Solution")

    solution = {
        "user_id": user["user_id"],
        "content": data.content.strip(),
        "created_at": rt.utcnow().isoformat(),
    }

    await rt.db.study_sessions.update_one({"session_id": session_id}, {"$push": {"solutions": solution}})

    return {"status": "success", "solution": solution}
