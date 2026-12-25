import uuid

import runtime as rt
from fastapi import APIRouter, HTTPException, Request
from schemas import PUBLIC_PROFILE, AIMatchRequest

router = APIRouter(tags=["Suggestions"])


def load_llm_chat_classes():
    """Return (LlmChat, UserMessage) when the optional LLM integration is
    installed and configured, else None so callers use their fixed fallback
    without logging an error on every request."""
    if not rt.EMERGENT_LLM_KEY:
        return None
    try:
        from emergentintegrations.llm.chat import LlmChat, UserMessage
    except ImportError:
        return None
    return LlmChat, UserMessage


@router.post("/api/ai/suggest-match")
async def ai_suggest_match(data: AIMatchRequest, request: Request):
    """Get AI-powered match suggestions"""
    user = await rt.get_current_user(request)
    blocks = await rt.db.blocks.find(
        {
            "$or": [
                {"user_id": user["user_id"]},
                {"blocked_user_id": user["user_id"]},
            ]
        },
        {"_id": 0, "user_id": 1, "blocked_user_id": 1},
    ).to_list(500)
    blocked_ids = {
        block["blocked_user_id"] if block["user_id"] == user["user_id"] else block["user_id"]
        for block in blocks
    }

    # Get potential matches from same college or cross-college
    potential_users = await rt.db.users.find(
        {"user_id": {"$ne": user["user_id"], "$nin": list(blocked_ids)}, "looking_for": data.purpose},
        PUBLIC_PROFILE,
    ).to_list(20)

    if not potential_users:
        return {"suggestions": [], "message": "No matching users found"}

    llm = load_llm_chat_classes()
    if llm is None:
        return {"suggestions": potential_users[:5], "ai_analysis": None, "error": "AI analysis unavailable"}
    LlmChat, UserMessage = llm
    try:
        chat = LlmChat(
            api_key=rt.EMERGENT_LLM_KEY,
            session_id=f"match_{user['user_id']}_{uuid.uuid4().hex[:8]}",
            system_message="""You are a matchmaking AI for Campuslink, a verified college video chat and networking app.
            Analyze user profiles and suggest the best matches based on compatibility.
            Consider interests, goals, and what they're looking for.
            Return JSON with top 3 matches and reasons.""",
        ).with_model("gemini", "gemini-3-flash-preview")

        user_profile = f"Name: {user.get('name')}, College: {user.get('college')}, Interests: {user.get('interests', [])}, Looking for: {data.purpose}, Bio: {user.get('bio', '')}"

        candidates = "\n".join(
            [
                f"- {u.get('name')} from {u.get('college')}: Interests: {u.get('interests', [])}, Bio: {u.get('bio', '')}"
                for u in potential_users[:10]
            ]
        )

        prompt = f"""Find the best matches for this user:

User Profile: {user_profile}

Candidates:
{candidates}

Return JSON: {{"matches": [{{"name": "...", "reason": "short reason"}}]}}"""

        response = await chat.send_message(UserMessage(text=prompt))

        return {"suggestions": potential_users[:5], "ai_analysis": response}
    except Exception as e:
        rt.logger.warning(f"AI matching failed, returning unranked suggestions: {e}")
        return {"suggestions": potential_users[:5], "ai_analysis": None, "error": "AI analysis unavailable"}


# Conversation starters for each match purpose, used when no AI key is set
# (and as the fallback when the AI call fails).
MATCH_PURPOSE_TOPICS = {
    "general": "anything: campus life, hobbies and making friends",
    "study": "studying: subjects, doubts and exam preparation",
    "career": "careers: internships, placements and interviews",
    "projects": "projects: hackathons, teammates and startup ideas",
}
FALLBACK_ICE_BREAKERS = {
    "general": [
        "What's your favorite spot on campus?",
        "Any exciting projects you're working on?",
        "What got you interested in your field?",
    ],
    "study": [
        "Which subject are you preparing for right now?",
        "What's one topic you could explain to someone else?",
        "How do you usually plan for exams?",
    ],
    "career": [
        "Are you looking for an internship or a full-time role?",
        "Which roles or companies are you aiming for?",
        "What has helped you most in interview preparation?",
    ],
    "projects": [
        "What are you building, or hoping to build?",
        "Which skills is your team missing right now?",
        "Any hackathons coming up that you're interested in?",
    ],
}


@router.post("/api/ai/ice-breaker")
async def get_ice_breaker(request: Request):
    """Get AI-generated ice breaker suggestions"""
    user = await rt.get_current_user(request)
    body = await request.json()
    other_user_id = body.get("other_user_id")

    if not other_user_id:
        raise HTTPException(status_code=400, detail="other_user_id required")

    other_user = await rt.db.users.find_one({"user_id": other_user_id}, PUBLIC_PROFILE)
    if not other_user:
        raise HTTPException(status_code=404, detail="User not found")
    await rt.enforce_not_blocked(user["user_id"], other_user_id)

    purpose = rt.normalize_match_purpose(body.get("purpose"))
    fallback_ice_breakers = list(FALLBACK_ICE_BREAKERS[purpose])
    llm = load_llm_chat_classes()
    if llm is None:
        return {"ice_breakers": fallback_ice_breakers}
    LlmChat, UserMessage = llm
    try:
        chat = LlmChat(
            api_key=rt.EMERGENT_LLM_KEY,
            session_id=f"icebreaker_{uuid.uuid4().hex[:8]}",
            system_message="""You are a friendly conversation starter AI for Campuslink, a verified college video chat app.
            Generate 3 casual, fun ice breaker questions or conversation starters.
            Make them relevant to both users' interests and college life.
            Keep them short and engaging.""",
        ).with_model("gemini", "gemini-3-flash-preview")

        prompt = f"""Generate ice breakers for these two students:

User 1: {user.get("name")} from {user.get("college")}, interests: {user.get("interests", [])}
User 2: {other_user.get("name")} from {other_user.get("college")}, interests: {other_user.get("interests", [])}
They both chose to talk about: {MATCH_PURPOSE_TOPICS[purpose]}.

Give 3 short, fun conversation starters on that topic."""

        response = await chat.send_message(UserMessage(text=prompt))

        return {"ice_breakers": response}
    except Exception as e:
        rt.logger.warning(f"Ice breaker generation failed, using fallback: {e}")
        return {"ice_breakers": fallback_ice_breakers}
