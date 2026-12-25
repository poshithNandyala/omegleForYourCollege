from typing import Annotated, List, Optional, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field

PUBLIC_PROFILE = {
    "_id": 0,
    "user_id": 1,
    "name": 1,
    "college": 1,
    "picture": 1,
    "bio": 1,
    "interests": 1,
    "looking_for": 1,
}


def validate_password_length(value: str) -> str:
    if len(value.encode("utf-8")) > 72:
        raise ValueError("Password must fit within 72 bytes.")
    return value


Password = Annotated[str, AfterValidator(validate_password_length)]

MATCH_PURPOSES = ("general", "study", "career", "projects")
DEFAULT_MATCH_PURPOSE = "general"
MatchPurpose = Literal["general", "study", "career", "projects"]


# Pydantic Models
class APIModel(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)


class UserRegister(APIModel):
    verification_token: str = Field(default="", max_length=128)
    email: EmailStr
    password: Password = Field(min_length=6)
    name: str = Field(min_length=2)
    interests: List[str] = Field(default_factory=list)
    looking_for: List[Literal["networking", "love", "cofounder", "study_buddy"]] = Field(default_factory=list)


class UserLogin(APIModel):
    email: EmailStr
    password: Password


class OTPRequest(APIModel):
    email: EmailStr


class OTPVerify(APIModel):
    email: EmailStr
    otp: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")


class ForgotPasswordRequest(APIModel):
    email: EmailStr


class ResetPasswordConfirm(APIModel):
    email: EmailStr
    otp: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    new_password: Password = Field(min_length=6, max_length=128)


class UserUpdate(APIModel):
    name: Optional[str] = Field(default=None, min_length=2)
    interests: Optional[List[str]] = None
    looking_for: Optional[List[Literal["networking", "love", "cofounder", "study_buddy"]]] = None
    bio: Optional[str] = Field(default=None, max_length=500)


class ConnectRequest(APIModel):
    mode: Literal["same_college", "same_wifi", "cross_college"]
    purpose: MatchPurpose = DEFAULT_MATCH_PURPOSE
    wifi_identifier: Optional[str] = Field(default=None, max_length=128)
    network_fingerprint: Optional[str] = Field(default=None, max_length=128)


class FriendRequest(APIModel):
    friend_user_id: str


class AIMatchRequest(APIModel):
    purpose: Literal["networking", "love", "cofounder", "study_buddy"]


class MessageSend(APIModel):
    receiver_id: str
    content: str


class BlockUserRequest(APIModel):
    target_user_id: str
    reason: Optional[str] = Field(default=None, max_length=200)


class ReportUserRequest(APIModel):
    reported_user_id: str
    reason: Literal["harassment", "hate", "spam", "sexual_content", "violence", "impersonation", "other"]
    details: Optional[str] = Field(default=None, max_length=1000)
    call_id: Optional[str] = Field(default=None, max_length=64)
    auto_block: bool = False


class StudySessionCreate(APIModel):
    topic: str = Field(default="General Study", min_length=1, max_length=120)
    problem: str = Field(default="", max_length=4000)


class StudySolutionCreate(APIModel):
    content: str = Field(min_length=1, max_length=4000)
