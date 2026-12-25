from dotenv import load_dotenv

load_dotenv()

import os
import uuid
import secrets
import asyncio
import hashlib
import hmac
import logging
import ipaddress
import json
import re
import time
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any, Literal
from contextlib import asynccontextmanager

import bcrypt
import httpx
import jwt
import resend
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from services.database import create_indexes
from schemas import (
    DEFAULT_MATCH_PURPOSE,
    MATCH_PURPOSES,
)

# Keep existing diagnostic and benchmark imports working.
from services.rtc import (  # noqa: F401
    STUN_ATTR_ERROR_CODE,
    STUN_ATTR_LIFETIME,
    STUN_ATTR_MESSAGE_INTEGRITY,
    STUN_ATTR_NONCE,
    STUN_ATTR_REALM,
    STUN_ATTR_REQUESTED_TRANSPORT,
    STUN_ATTR_USERNAME,
    STUN_BINDING_REQUEST,
    STUN_BINDING_SUCCESS,
    STUN_MAGIC_COOKIE,
    TURN_ALLOCATE_REQUEST,
    TURN_ALLOCATE_SUCCESS,
    TURN_REFRESH_REQUEST,
    _parse_ice_server_url,
    _parse_stun_attributes,
    _stun_attr,
    _stun_error_detail,
    _stun_message,
    _turn_error_hint,
    check_stun_url,
    check_turn_url,
)
from motor.motor_asyncio import AsyncIOMotorClient
import socketio
from pymongo.errors import PyMongoError, ServerSelectionTimeoutError
from redis.asyncio import Redis
from redis.exceptions import RedisError

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

DEFAULT_ADMIN_EMAIL = "admin@campuslink.ac.in"
LAN_ORIGIN_REGEX = (
    r"^https?://("
    r"localhost|127\.0\.0\.1|0\.0\.0\.0|"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}"
    r")(:\d+)?$"
)


def parse_bool_env(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def strip_wrapping_quotes(value: str) -> str:
    cleaned = value.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {'"', "'"}:
        return cleaned[1:-1].strip()
    return cleaned


def strip_env_assignment_prefix(value: str, name: str) -> str:
    cleaned = strip_wrapping_quotes(value)
    prefix = f"{name}="
    if cleaned.startswith(prefix):
        return cleaned[len(prefix) :].strip()
    return cleaned


def parse_csv_env(name: str, default: str = "") -> List[str]:
    raw_value = strip_env_assignment_prefix(os.environ.get(name, default), name)
    values: List[str] = []
    for item in raw_value.split(","):
        cleaned = strip_env_assignment_prefix(item, name).rstrip("/")
        if cleaned:
            values.append(cleaned)
    return values


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# Configuration
APP_ENV = os.environ.get("APP_ENV", "development").strip().lower()
MONGO_URL = os.environ.get("MONGO_URL")
DB_NAME = os.environ.get("DB_NAME", "campuslink")
JWT_SECRET = os.environ.get("JWT_SECRET")
JWT_ALGORITHM = "HS256"
RESEND_API_KEY = os.environ.get("RESEND_API_KEY")
RESEND_FROM = os.environ.get("RESEND_FROM", "noreply@poshithcompany.in")
EMERGENT_LLM_KEY = os.environ.get("EMERGENT_LLM_KEY")
TRUST_PROXY_HEADERS = parse_bool_env("TRUST_PROXY_HEADERS", False)
ALLOW_LAN_ORIGINS = parse_bool_env("ALLOW_LAN_ORIGINS", True)
ALLOW_WIFI_IDENTIFIER_OVERRIDE = parse_bool_env("ALLOW_WIFI_IDENTIFIER_OVERRIDE", False)
COOKIE_SECURE = parse_bool_env("COOKIE_SECURE", APP_ENV != "development")
COOKIE_SAMESITE = os.environ.get("COOKIE_SAMESITE", "none" if COOKIE_SECURE else "lax").strip().lower()
COOKIE_DOMAIN = os.environ.get("COOKIE_DOMAIN")
MATCH_PENDING_TTL_SECONDS = int(os.environ.get("MATCH_PENDING_TTL_SECONDS", "30"))
# A waiting client refreshes its queue state on every poll (650 ms), so a short
# TTL only expires users who stopped polling (closed tab, lost network).
MATCH_QUEUE_TTL_SECONDS = int(os.environ.get("MATCH_QUEUE_TTL_SECONDS", "20"))
# Upper bound on queue entries one FindMatch call inspects before giving up and
# waiting, so a long run of stale or incompatible entries cannot stall a request.
MATCH_SCAN_LIMIT = int(os.environ.get("MATCH_SCAN_LIMIT", "8"))
# What a student wants to talk about. Each search carries one purpose and the
# purpose is part of the queue key, so students are only ever paired with
# others who chose the same purpose. "general" keeps older clients working.
ACCESS_TOKEN_TTL_MINUTES = int(os.environ.get("ACCESS_TOKEN_TTL_MINUTES", "720"))
REFRESH_TOKEN_TTL_DAYS = int(os.environ.get("REFRESH_TOKEN_TTL_DAYS", "30"))
OTP_MAX_VERIFY_ATTEMPTS = int(os.environ.get("OTP_MAX_VERIFY_ATTEMPTS", "5"))
LOGIN_LOCKOUT_FAILURES = 5
LOGIN_LOCKOUT_MINUTES = 15
CALL_PARTICIPANTS_CACHE_TTL_SECONDS = 600
BLOCK_CACHE_TTL_SECONDS = int(os.environ.get("BLOCK_CACHE_TTL_SECONDS", "30"))
BLOCK_CACHE_MAX_ENTRIES = int(os.environ.get("BLOCK_CACHE_MAX_ENTRIES", "50000"))
OTP_VERIFICATION_TTL_MINUTES = int(os.environ.get("OTP_VERIFICATION_TTL_MINUTES", "30"))
OTP_RATE_LIMIT_WINDOW_MINUTES = int(os.environ.get("OTP_RATE_LIMIT_WINDOW_MINUTES", "10"))
OTP_RATE_LIMIT_MAX_REQUESTS = int(os.environ.get("OTP_RATE_LIMIT_MAX_REQUESTS", "3"))
MONGO_SERVER_SELECTION_TIMEOUT_MS = int(os.environ.get("MONGO_SERVER_SELECTION_TIMEOUT_MS", "5000"))
MONGO_CONNECT_TIMEOUT_MS = int(os.environ.get("MONGO_CONNECT_TIMEOUT_MS", "5000"))
MONGO_SOCKET_TIMEOUT_MS = int(os.environ.get("MONGO_SOCKET_TIMEOUT_MS", "5000"))
REDIS_URL = os.environ.get("REDIS_URL")
REDIS_NAMESPACE = os.environ.get("REDIS_NAMESPACE", "campuslink")
REQUIRE_REDIS_IN_PRODUCTION = parse_bool_env("REQUIRE_REDIS_IN_PRODUCTION", True)
REQUIRE_TURN_IN_PRODUCTION = parse_bool_env("REQUIRE_TURN_IN_PRODUCTION", True)
DAILY_ENABLED = parse_bool_env("DAILY_ENABLED", False)
STUN_URLS = parse_csv_env("STUN_URLS", "stun:stun.l.google.com:19302,stun:stun1.l.google.com:19302")
TURN_URLS = parse_csv_env("TURN_URL")
TURN_USERNAME = os.environ.get("TURN_USERNAME")
TURN_CREDENTIAL = os.environ.get("TURN_CREDENTIAL")


# Easiest TURN setup: set METERED_APP_NAME (the <app> in <app>.metered.live)
# and METERED_API_KEY, and the backend fetches always-valid TURN credentials
# from Metered's API — no manual TURN_USERNAME/TURN_CREDENTIAL copying.
def normalize_metered_app_name(raw_value: str) -> str:
    """Accept 'myapp', 'myapp.metered.live', or a full URL — keep just 'myapp'."""
    cleaned = strip_wrapping_quotes(raw_value).strip().lower()
    cleaned = re.sub(r"^https?://", "", cleaned)
    cleaned = cleaned.split(".metered.live")[0]
    return cleaned.strip("/ .")


METERED_APP_NAME = normalize_metered_app_name(os.environ.get("METERED_APP_NAME", ""))
METERED_API_KEY = strip_wrapping_quotes(os.environ.get("METERED_API_KEY", "")).strip()
ICE_CACHE_TTL_SECONDS = int(os.environ.get("ICE_CACHE_TTL_SECONDS", "3600"))
DAILY_API_KEY = os.environ.get("DAILY_API_KEY")
DAILY_DOMAIN = strip_wrapping_quotes(os.environ.get("DAILY_DOMAIN", "")).rstrip("/")
DAILY_ROOM_PRIVACY = (
    strip_wrapping_quotes(os.environ.get("DAILY_ROOM_PRIVACY", "private")).lower() or "private"
)
DAILY_ROOM_EXP_MINUTES = int(os.environ.get("DAILY_ROOM_EXP_MINUTES", "30"))
DAILY_SFU_SWITCHOVER = float(os.environ.get("DAILY_SFU_SWITCHOVER", "0.5"))
CORS_ORIGINS = parse_csv_env(
    "CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000,http://localhost:8001,http://127.0.0.1:8001"
)

# Initialize Resend
resend.api_key = RESEND_API_KEY

if COOKIE_SAMESITE not in {"lax", "strict", "none"}:
    raise RuntimeError("COOKIE_SAMESITE must be one of: lax, strict, none")

if COOKIE_SAMESITE == "none" and not COOKIE_SECURE:
    logger.warning("COOKIE_SAMESITE=none requires secure cookies. Falling back to lax.")
    COOKIE_SAMESITE = "lax"

AUTH_COOKIE_KWARGS = {
    "httponly": True,
    "secure": COOKIE_SECURE,
    "samesite": COOKIE_SAMESITE,
    "max_age": ACCESS_TOKEN_TTL_MINUTES * 60,
    "path": "/",
}

REFRESH_COOKIE_KWARGS = {
    "httponly": True,
    "secure": COOKIE_SECURE,
    "samesite": COOKIE_SAMESITE,
    "max_age": REFRESH_TOKEN_TTL_DAYS * 24 * 60 * 60,
    "path": "/",
}

if COOKIE_DOMAIN:
    AUTH_COOKIE_KWARGS["domain"] = COOKIE_DOMAIN
    REFRESH_COOKIE_KWARGS["domain"] = COOKIE_DOMAIN

TURN_ENABLED = bool(TURN_URLS and TURN_USERNAME and TURN_CREDENTIAL)
DAILY_READY = bool(DAILY_ENABLED and DAILY_API_KEY and DAILY_DOMAIN)
DAILY_API_BASE_URL = "https://api.daily.co/v1"

RATE_LIMITS = {
    # OTP emails per client IP across all addresses (the per-address limit of
    # OTP_RATE_LIMIT_MAX_REQUESTS per window is kept in MongoDB).
    "auth_send_otp_ip": (60, 60 * 60),
    "auth_forgot_password_ip": (30, 60 * 60),
    "auth_forgot_password_email": (OTP_RATE_LIMIT_MAX_REQUESTS, OTP_RATE_LIMIT_WINDOW_MINUTES * 60),
    "auth_reset_password_ip": (30, 15 * 60),
    # Failed logins per client IP across all accounts, and per account across
    # all IPs. The per-(IP, account) lockout is kept in MongoDB.
    "auth_login_fail_ip": (50, 15 * 60),
    "auth_login_fail_account": (20, 15 * 60),
    "auth_refresh": (30, 60),
    "profile_update": (10, 10 * 60),
    "friend_add": (20, 10 * 60),
    "match_find": (240, 60),
    "match_cancel": (60, 60),
    "report_create": (10, 60 * 60),
    "block_create": (30, 60 * 60),
    "friend_message": (60, 60),
    "socket_register": (10, 60),
    "socket_friend_call": (20, 60),
    "socket_offer": (40, 60),
    "socket_answer": (40, 60),
    "socket_ice": (600, 60),
    "socket_chat": (60, 60),
    "socket_screen_share": (30, 60),
    "turn_check": (6, 300),
}

PROFILE_CONTACT_PATTERNS = [
    re.compile(r"\b\d{10}\b"),
    re.compile(r"\b[\w\.-]+@[\w\.-]+\.\w{2,}\b"),
    re.compile(r"(instagram|telegram|snapchat|whatsapp|discord)\s*[:@]?\s*\w+", re.IGNORECASE),
]

MODERATION_BLOCK_PATTERNS = [
    re.compile(r"\b(kill yourself|kys|rape|nude pics|child porn|bomb threat)\b", re.IGNORECASE),
    re.compile(r"\b(fuck|shit|bitch|asshole|bastard)\b", re.IGNORECASE),
]

REPORT_REASONS = {"harassment", "hate", "spam", "sexual_content", "violence", "impersonation", "other"}

# Indian college email domains (comprehensive list)
INDIAN_COLLEGE_DOMAINS = [
    # IITs
    "iitb.ac.in",
    "iitd.ac.in",
    "iitk.ac.in",
    "iitm.ac.in",
    "iitkgp.ac.in",
    "iith.ac.in",
    "iitbbs.ac.in",
    "iitdh.ac.in",
    "iitgn.ac.in",
    "iitgoa.ac.in",
    "iitj.ac.in",
    "iitmandi.ac.in",
    "iitp.ac.in",
    "iitr.ac.in",
    "iitism.ac.in",
    "iitbhilai.ac.in",
    "iittp.ac.in",
    "iiti.ac.in",
    "iitpkd.ac.in",
    # NITs
    "nitk.ac.in",
    "nitw.ac.in",
    "nitt.edu",
    "nitc.ac.in",
    "nits.ac.in",
    "nitp.ac.in",
    "mnnit.ac.in",
    "nitj.ac.in",
    "nitrkl.ac.in",
    "svnit.ac.in",
    "nitdgp.ac.in",
    "manit.ac.in",
    "nita.ac.in",
    "nitap.ac.in",
    "nitdelhi.ac.in",
    "nitgoa.ac.in",
    "nitmeghalaya.ac.in",
    "nitm.ac.in",
    "nitnagaland.ac.in",
    "nitpy.ac.in",
    "nitsikkim.ac.in",
    "nitsri.ac.in",
    "nituk.ac.in",
    "vnit.ac.in",
    # IIITs
    "iiita.ac.in",
    "iiitd.ac.in",
    "iiitdm.ac.in",
    "iiitdwd.ac.in",
    "iiitg.ac.in",
    "iiitk.ac.in",
    "iiitl.ac.in",
    "iiitn.ac.in",
    "iiitkalyani.ac.in",
    "iiitkottayam.ac.in",
    "iiitkurnool.ac.in",
    "iiitmk.ac.in",
    "iiitnr.ac.in",
    "iiitpune.ac.in",
    "iiitranchi.ac.in",
    "iiitrpr.ac.in",
    "iiits.ac.in",
    "iiitvadodara.ac.in",
    "iiitdmj.ac.in",
    # IISERs
    "iiserbpr.ac.in",
    "iiserkol.ac.in",
    "iisermohali.ac.in",
    "iiserpune.ac.in",
    "iisertvm.ac.in",
    "iiserbhopal.ac.in",
    "iisertirupati.ac.in",
    "iiserberhampur.ac.in",
    # IISc
    "iisc.ac.in",
    # BITS
    "bits-pilani.ac.in",
    "pilani.bits-pilani.ac.in",
    "goa.bits-pilani.ac.in",
    "hyderabad.bits-pilani.ac.in",
    "dubai.bits-pilani.ac.in",
    # VIT, SRM, Manipal
    "vit.ac.in",
    "vitstudent.ac.in",
    "srmist.edu.in",
    "srmuniv.ac.in",
    "learner.manipal.edu",
    "manipal.edu",
    "mahe.edu",
    # DTU, NSUT, IGDTUW, IIIT Delhi
    "dtu.ac.in",
    "nsut.ac.in",
    "igdtuw.ac.in",
    # Central Universities
    "du.ac.in",
    "jnu.ac.in",
    "bhu.ac.in",
    "ecc.ac.in",
    "amu.ac.in",
    "uohyd.ac.in",
    # State Universities & Colleges
    "annauniv.edu",
    "psgtech.ac.in",
    "coimbatore.bits-pilani.ac.in",
    "pes.edu",
    "pesu.pes.edu",
    "msrit.edu",
    "bmsit.in",
    "rvce.edu.in",
    "nmit.ac.in",
    "sit.ac.in",
    "dsce.edu.in",
    "bmsce.ac.in",
    # More colleges
    "tcgcrest.in",
    "srmsec.ac.in",
    "thapar.edu",
    "lpu.in",
    "amity.edu",
    "sharda.ac.in",
    "bennett.edu.in",
    "jiit.ac.in",
    "jecrc.ac.in",
    # Generic student domains
    "ac.in",
    "edu.in",
    "ernet.in",
]

INDIAN_COLLEGE_DOMAINS_SET = frozenset(INDIAN_COLLEGE_DOMAINS)

# Placeholder domains used for local testing only. They are accepted solely
# when APP_ENV == "development" (subdomains included) and rejected everywhere
# else, even though they would otherwise pass the .ac.in / .edu.in suffix rule.
DEV_ONLY_TEST_DOMAINS = ("test.edu.in", "college.ac.in")


def email_domain(email: str) -> str:
    return email.strip().lower().rsplit("@", 1)[-1]


def is_dev_only_test_domain(domain: str) -> bool:
    return any(
        domain == test_domain or domain.endswith(f".{test_domain}") for test_domain in DEV_ONLY_TEST_DOMAINS
    )


def is_valid_college_email(email: str) -> bool:
    """Check if email belongs to an Indian college domain"""
    domain = email_domain(email)

    if is_dev_only_test_domain(domain):
        return APP_ENV == "development"

    # Whitelisted domain or one of its sub-domains (e.g. student.nitt.edu).
    # Matching is on whole labels, so look-alikes such as evilnitt.edu or
    # nitt.edu.example.com are rejected.
    if domain_matches_whitelist(domain, INDIAN_COLLEGE_DOMAINS_SET):
        return True

    # Check if domain ends with common Indian education suffixes
    for suffix in [".ac.in", ".edu.in", ".ernet.in"]:
        if domain.endswith(suffix):
            return True

    return False


def domain_matches_whitelist(domain: str, whitelist: frozenset) -> bool:
    labels = domain.split(".")
    return any(".".join(labels[index:]) in whitelist for index in range(len(labels) - 1))


# Display names for well-known institutions, keyed by email domain. Lookup
# also walks up subdomains (e.g. smail.iitm.ac.in -> iitm.ac.in) so student
# mail hosts resolve to their institute. Unknown domains fall back to the
# formatted domain name below.
KNOWN_COLLEGE_NAMES: Dict[str, str] = {
    # IITs
    "iitb.ac.in": "IIT Bombay",
    "iitd.ac.in": "IIT Delhi",
    "iitk.ac.in": "IIT Kanpur",
    "iitm.ac.in": "IIT Madras",
    "iitkgp.ac.in": "IIT Kharagpur",
    "iitr.ac.in": "IIT Roorkee",
    "iitg.ac.in": "IIT Guwahati",
    "iith.ac.in": "IIT Hyderabad",
    "iitbhu.ac.in": "IIT (BHU) Varanasi",
    "iitism.ac.in": "IIT (ISM) Dhanbad",
    "iitbbs.ac.in": "IIT Bhubaneswar",
    "iitdh.ac.in": "IIT Dharwad",
    "iitgn.ac.in": "IIT Gandhinagar",
    "iitgoa.ac.in": "IIT Goa",
    "iitj.ac.in": "IIT Jodhpur",
    "iitmandi.ac.in": "IIT Mandi",
    "iitp.ac.in": "IIT Patna",
    "iitrpr.ac.in": "IIT Ropar",
    "iitbhilai.ac.in": "IIT Bhilai",
    "iittp.ac.in": "IIT Tirupati",
    "iiti.ac.in": "IIT Indore",
    "iitpkd.ac.in": "IIT Palakkad",
    # NITs
    "nitk.ac.in": "NIT Karnataka, Surathkal",
    "nitw.ac.in": "NIT Warangal",
    "nitt.edu": "NIT Tiruchirappalli",
    "nitc.ac.in": "NIT Calicut",
    "nits.ac.in": "NIT Silchar",
    "nitp.ac.in": "NIT Patna",
    "mnnit.ac.in": "MNNIT Allahabad",
    "nitj.ac.in": "NIT Jalandhar",
    "nitrkl.ac.in": "NIT Rourkela",
    "svnit.ac.in": "SVNIT Surat",
    "nitdgp.ac.in": "NIT Durgapur",
    "manit.ac.in": "MANIT Bhopal",
    "nita.ac.in": "NIT Agartala",
    "nitap.ac.in": "NIT Arunachal Pradesh",
    "nitdelhi.ac.in": "NIT Delhi",
    "nitgoa.ac.in": "NIT Goa",
    "nitmeghalaya.ac.in": "NIT Meghalaya",
    "nitnagaland.ac.in": "NIT Nagaland",
    "nitpy.ac.in": "NIT Puducherry",
    "nitsikkim.ac.in": "NIT Sikkim",
    "nitsri.ac.in": "NIT Srinagar",
    "nituk.ac.in": "NIT Uttarakhand",
    "vnit.ac.in": "VNIT Nagpur",
    # IIITs
    "iiitl.ac.in": "IIIT Lucknow",
    "iiita.ac.in": "IIIT Allahabad",
    "iiitd.ac.in": "IIIT Delhi",
    "iiit.ac.in": "IIIT Hyderabad",
    "iiitb.ac.in": "IIIT Bangalore",
    "iiitm.ac.in": "ABV-IIITM Gwalior",
    "iiitdm.ac.in": "IIITDM Kancheepuram",
    "iiitdmj.ac.in": "IIITDM Jabalpur",
    "iiitkurnool.ac.in": "IIITDM Kurnool",
    "iiitdwd.ac.in": "IIIT Dharwad",
    "iiitg.ac.in": "IIIT Guwahati",
    "iiitn.ac.in": "IIIT Nagpur",
    "iiitkalyani.ac.in": "IIIT Kalyani",
    "iiitkottayam.ac.in": "IIIT Kottayam",
    "iiitnr.ac.in": "IIIT Naya Raipur",
    "iiitpune.ac.in": "IIIT Pune",
    "iiitranchi.ac.in": "IIIT Ranchi",
    "iiits.ac.in": "IIIT Sri City",
    "iiitvadodara.ac.in": "IIIT Vadodara",
    # IISc & IISERs
    "iisc.ac.in": "IISc Bangalore",
    "iiserbpr.ac.in": "IISER Berhampur",
    "iiserberhampur.ac.in": "IISER Berhampur",
    "iiserkol.ac.in": "IISER Kolkata",
    "iisermohali.ac.in": "IISER Mohali",
    "iiserpune.ac.in": "IISER Pune",
    "iisertvm.ac.in": "IISER Thiruvananthapuram",
    "iiserbhopal.ac.in": "IISER Bhopal",
    "iisertirupati.ac.in": "IISER Tirupati",
    # BITS
    "bits-pilani.ac.in": "BITS Pilani",
    "pilani.bits-pilani.ac.in": "BITS Pilani",
    "goa.bits-pilani.ac.in": "BITS Pilani, Goa Campus",
    "hyderabad.bits-pilani.ac.in": "BITS Pilani, Hyderabad Campus",
    "dubai.bits-pilani.ac.in": "BITS Pilani, Dubai Campus",
    # VIT, SRM, Manipal
    "vit.ac.in": "VIT Vellore",
    "vitstudent.ac.in": "VIT Vellore",
    "srmist.edu.in": "SRM Institute of Science and Technology",
    "srmuniv.ac.in": "SRM Institute of Science and Technology",
    "manipal.edu": "Manipal Academy of Higher Education",
    # Delhi technical universities
    "dtu.ac.in": "Delhi Technological University",
    "nsut.ac.in": "Netaji Subhas University of Technology",
    "igdtuw.ac.in": "IGDTUW Delhi",
    # Central universities
    "du.ac.in": "University of Delhi",
    "jnu.ac.in": "Jawaharlal Nehru University",
    "bhu.ac.in": "Banaras Hindu University",
    "amu.ac.in": "Aligarh Muslim University",
    "uohyd.ac.in": "University of Hyderabad",
    # State universities & private institutes
    "annauniv.edu": "Anna University",
    "psgtech.ac.in": "PSG College of Technology",
    "pes.edu": "PES University",
    "msrit.edu": "M S Ramaiah Institute of Technology",
    "rvce.edu.in": "RV College of Engineering",
    "bmsce.ac.in": "BMS College of Engineering",
    "bmsit.in": "BMS Institute of Technology and Management",
    "dsce.edu.in": "Dayananda Sagar College of Engineering",
    "nmit.ac.in": "Nitte Meenakshi Institute of Technology",
    "sit.ac.in": "Siddaganga Institute of Technology",
    "thapar.edu": "Thapar Institute of Engineering and Technology",
    "lpu.in": "Lovely Professional University",
    "amity.edu": "Amity University",
    "sharda.ac.in": "Sharda University",
    "bennett.edu.in": "Bennett University",
    "jiit.ac.in": "JIIT Noida",
    "tcgcrest.in": "TCG CREST",
}


def lookup_known_college(domain: str) -> Optional[str]:
    labels = domain.split(".")
    for index in range(len(labels) - 1):
        name = KNOWN_COLLEGE_NAMES.get(".".join(labels[index:]))
        if name:
            return name
    return None


def get_college_from_email(email: str) -> str:
    """Extract college name from email domain"""
    domain = email_domain(email)
    known_name = lookup_known_college(domain)
    if known_name:
        return known_name

    # Remove common suffixes to get college identifier
    for suffix in [".ac.in", ".edu.in", ".ernet.in", ".edu", ".in"]:
        if domain.endswith(suffix):
            domain = domain[: -len(suffix)]
            break
    return domain.replace(".", " ").title()


# MongoDB client
client = None
db = None
db_last_error: Optional[str] = None
redis_client: Optional[Redis] = None
redis_last_error: Optional[str] = None
socket_manager = (
    socketio.AsyncRedisManager(
        REDIS_URL,
        channel=f"{REDIS_NAMESPACE}:socketio",
        write_only=False,
        logger=logger,
    )
    if REDIS_URL
    else None
)

# Socket.IO for real-time communication
sio = socketio.AsyncServer(
    async_mode="asgi",
    client_manager=socket_manager,
    cors_allowed_origins="*" if ALLOW_LAN_ORIGINS else CORS_ORIGINS,
    ping_timeout=30,
    ping_interval=25,
    max_http_buffer_size=1_000_000,
)

# Matching queues
matching_queues: Dict[str, List[str]] = {}
match_queue_states: Dict[str, Dict[str, str]] = {}

# Active connections
active_users: Dict[str, int] = {}  # local-dev fallback only {user_id: open socket count}
sid_user_map: Dict[str, str] = {}
active_calls = {}  # local-dev fallback only
pending_matches: Dict[
    str, Dict[str, Any]
] = {}  # {user_id: {matched_user_id, call_id, mode, created_at, is_initiator}}
call_ready_states: Dict[str, set[str]] = {}
in_memory_rate_limits: Dict[str, List[float]] = {}


async def get_db():
    return db


def redis_key(*parts: str) -> str:
    return ":".join([REDIS_NAMESPACE, *parts])


def normalize_queue_fragment(value: Optional[str], default: str = "unknown") -> str:
    normalized = re.sub(r"[^a-z0-9._-]+", "-", (value or default).strip().lower())
    normalized = normalized.strip("-")
    return normalized or default


def user_room(user_id: str) -> str:
    return f"user:{user_id}"


def normalize_match_purpose(value: Optional[str]) -> str:
    return value if value in MATCH_PURPOSES else DEFAULT_MATCH_PURPOSE


def queue_key_for(
    mode: str,
    college: Optional[str] = None,
    wifi: Optional[str] = None,
    purpose: Optional[str] = DEFAULT_MATCH_PURPOSE,
) -> str:
    """One queue per (purpose, mode, bucket). Because the purpose is part of
    the key, the scan, claim and repair steps never see a candidate who chose
    a different purpose."""
    purpose_fragment = normalize_match_purpose(purpose)
    if mode == "same_college":
        return redis_key("queue", purpose_fragment, "college", normalize_queue_fragment(college))
    if mode == "same_wifi":
        return redis_key("queue", purpose_fragment, "wifi", normalize_queue_fragment(wifi))
    return redis_key("queue", purpose_fragment, "global")


def match_queue_state_key(user_id: str) -> str:
    return redis_key("match", "queue-state", user_id)


def pending_match_key(user_id: str) -> str:
    return redis_key("match", "pending", user_id)


def call_ready_state_key(call_id: str) -> str:
    return redis_key("call", "ready", call_id)


def online_users_key() -> str:
    return redis_key("presence", "users")


def online_user_counts_key() -> str:
    return redis_key("presence", "counts")


def turn_required() -> bool:
    return APP_ENV == "production" and REQUIRE_TURN_IN_PRODUCTION


def call_mode_prefers_daily(mode: Optional[str]) -> bool:
    return (mode or "").strip().lower() in {"cross_college", "friend"}


def preferred_call_provider(mode: Optional[str] = None) -> str:
    if DAILY_READY and call_mode_prefers_daily(mode):
        return "daily"
    return "webrtc"


def resolve_call_provider(mode: Optional[str], requested_provider: Optional[str] = None) -> str:
    normalized_provider = (requested_provider or "").strip().lower()
    if normalized_provider == "daily":
        if not DAILY_READY:
            raise HTTPException(status_code=503, detail="Daily is not configured for this deployment.")
        return "daily"
    if normalized_provider == "webrtc":
        return "webrtc"
    return preferred_call_provider(mode)


def call_provider_strategy() -> str:
    if DAILY_READY:
        return "webrtc_for_same_modes_with_daily_fallback_daily_for_cross_modes"
    return "webrtc_only"


def build_daily_domain_url() -> str:
    if not DAILY_DOMAIN:
        return ""
    if DAILY_DOMAIN.startswith(("http://", "https://")):
        return DAILY_DOMAIN.rstrip("/")
    return f"https://{DAILY_DOMAIN}".rstrip("/")


def build_daily_room_name(call_id: str) -> str:
    suffix = re.sub(r"[^a-zA-Z0-9_-]", "-", call_id).lower()
    return f"campuslink-{suffix}"


def build_daily_room_url(room_name: str) -> str:
    return f"{build_daily_domain_url()}/{room_name}"


async def create_daily_room(call_id: str) -> Dict[str, Any]:
    room_name = build_daily_room_name(call_id)
    payload = {
        "name": room_name,
        "privacy": DAILY_ROOM_PRIVACY,
        "properties": {
            "exp": int((utcnow() + timedelta(minutes=DAILY_ROOM_EXP_MINUTES)).timestamp()),
            "sfu_switchover": DAILY_SFU_SWITCHOVER,
            "enable_screenshare": True,
        },
    }
    headers = {"Authorization": f"Bearer {DAILY_API_KEY}"}
    async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client_http:
        response = await client_http.post(f"{DAILY_API_BASE_URL}/rooms", json=payload, headers=headers)
        if response.status_code not in {200, 201, 409}:
            detail = response.text.strip() or "Could not create Daily room."
            raise HTTPException(status_code=502, detail=f"Daily room error: {detail}")
        if response.status_code == 409:
            response = await client_http.get(f"{DAILY_API_BASE_URL}/rooms/{room_name}", headers=headers)
            if response.status_code != 200:
                detail = response.text.strip() or "Could not fetch existing Daily room."
                raise HTTPException(status_code=502, detail=f"Daily room lookup error: {detail}")

    room = response.json()
    room_url = room.get("url") or build_daily_room_url(room_name)
    return {
        "name": room.get("name") or room_name,
        "url": room_url,
    }


async def create_daily_meeting_token(room_name: str, user: Dict[str, Any]) -> str:
    payload = {
        "properties": {
            "room_name": room_name,
            "user_name": user.get("name") or user["user_id"],
            "user_id": user["user_id"],
            "exp": int((utcnow() + timedelta(minutes=DAILY_ROOM_EXP_MINUTES)).timestamp()),
        }
    }
    headers = {"Authorization": f"Bearer {DAILY_API_KEY}"}
    async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client_http:
        response = await client_http.post(
            f"{DAILY_API_BASE_URL}/meeting-tokens", json=payload, headers=headers
        )
    if response.status_code not in {200, 201}:
        detail = response.text.strip() or "Could not create Daily meeting token."
        raise HTTPException(status_code=502, detail=f"Daily token error: {detail}")

    token = response.json().get("token")
    if not token:
        raise HTTPException(status_code=502, detail="Daily token response was empty.")
    return token


async def ensure_daily_call_session(call: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
    room_name = call.get("provider_room_name")
    room_url = call.get("provider_room_url")
    if not room_name or not room_url:
        room = await create_daily_room(call["call_id"])
        room_name = room["name"]
        room_url = room["url"]
        await db.call_history.update_one(
            {"call_id": call["call_id"]},
            {
                "$set": {
                    "provider": "daily",
                    "provider_room_name": room_name,
                    "provider_room_url": room_url,
                    "updated_at": utcnow(),
                }
            },
        )

    token = await create_daily_meeting_token(room_name, user)
    return {
        "provider": "daily",
        "room_name": room_name,
        "room_url": room_url,
        "token": token,
        "domain": build_daily_domain_url(),
    }


def json_dumps(data: Dict[str, Any]) -> str:
    return json.dumps(data, separators=(",", ":"), default=str)


def json_loads(raw_value: Any) -> Dict[str, Any]:
    if isinstance(raw_value, bytes):
        raw_value = raw_value.decode("utf-8")
    if isinstance(raw_value, str):
        return json.loads(raw_value)
    return raw_value


async def ping_redis() -> bool:
    global redis_last_error

    if redis_client is None:
        redis_last_error = "Redis client is not initialized."
        return False

    try:
        await redis_client.ping()
        redis_last_error = None
        return True
    except RedisError as exc:
        redis_last_error = str(exc)
        logger.error("Redis ping failed: %s", exc)
        return False


async def get_online_user_count() -> int:
    if redis_client is None:
        return len(active_users)

    count = await redis_client.scard(online_users_key())
    return int(count)


async def mark_user_online(user_id: str) -> None:
    if redis_client is None:
        active_users[user_id] = active_users.get(user_id, 0) + 1
        return

    await redis_client.hincrby(online_user_counts_key(), user_id, 1)
    await redis_client.sadd(online_users_key(), user_id)


async def mark_user_offline(user_id: str) -> None:
    if redis_client is None:
        remaining = active_users.get(user_id, 0) - 1
        if remaining > 0:
            active_users[user_id] = remaining
        else:
            active_users.pop(user_id, None)
        return

    remaining = await redis_client.hincrby(online_user_counts_key(), user_id, -1)
    if remaining <= 0:
        await redis_client.hdel(online_user_counts_key(), user_id)
        await redis_client.srem(online_users_key(), user_id)


def content_is_disallowed(
    text: Optional[str], *, field_name: str, forbid_contact: bool = False
) -> Optional[str]:
    if not text:
        return None

    normalized = " ".join(text.lower().split())
    for pattern in MODERATION_BLOCK_PATTERNS:
        if pattern.search(normalized):
            return f"{field_name} contains language that is not allowed."

    if forbid_contact:
        for pattern in PROFILE_CONTACT_PATTERNS:
            if pattern.search(text):
                return f"{field_name} cannot contain contact details or social handles."

    if len(normalized) >= 30 and len(set(normalized)) <= 4:
        return f"{field_name} looks like spam."

    return None


async def record_moderation_incident(
    user_id: str,
    content: str,
    reason: str,
    field_name: str,
) -> None:
    if db is None:
        return

    await db.moderation_incidents.insert_one(
        {
            "incident_id": f"mod_{uuid.uuid4().hex[:12]}",
            "user_id": user_id,
            "field_name": field_name,
            "reason": reason,
            "content": content,
            "created_at": utcnow(),
        }
    )


async def enforce_text_policy(
    user_id: str,
    text: Optional[str],
    *,
    field_name: str,
    forbid_contact: bool = False,
) -> None:
    issue = content_is_disallowed(text, field_name=field_name, forbid_contact=forbid_contact)
    if issue:
        await record_moderation_incident(user_id, text or "", issue, field_name)
        raise HTTPException(status_code=400, detail=issue)


async def are_users_blocked(user_id: str, other_user_id: str) -> bool:
    if db is None:
        return False

    blocked = await db.blocks.find_one(
        {
            "$or": [
                {"user_id": user_id, "blocked_user_id": other_user_id},
                {"user_id": other_user_id, "blocked_user_id": user_id},
            ]
        },
        {"_id": 1},
    )
    return blocked is not None


# Short-lived per-instance cache so high-frequency signaling relays (ICE
# candidates, offers, chat) do not hit MongoDB on every packet.
block_pair_cache: Dict[str, tuple[float, bool]] = {}


def block_pair_cache_key(user_id: str, other_user_id: str) -> str:
    first, second = sorted((user_id, other_user_id))
    return f"{first}|{second}"


def set_block_pair_cache(user_id: str, other_user_id: str, blocked: bool) -> None:
    if len(block_pair_cache) >= BLOCK_CACHE_MAX_ENTRIES:
        block_pair_cache.clear()
    expires_at = utcnow().timestamp() + BLOCK_CACHE_TTL_SECONDS
    block_pair_cache[block_pair_cache_key(user_id, other_user_id)] = (expires_at, blocked)


async def are_users_blocked_cached(user_id: str, other_user_id: str) -> bool:
    cached = block_pair_cache.get(block_pair_cache_key(user_id, other_user_id))
    if cached and cached[0] > utcnow().timestamp():
        return cached[1]

    blocked = await are_users_blocked(user_id, other_user_id)
    set_block_pair_cache(user_id, other_user_id, blocked)
    return blocked


def block_events_channel() -> str:
    return redis_key("events", "block-cache")


def apply_block_cache_event(pair_key: str, blocked: Optional[bool]) -> None:
    """Apply a block-cache change received from any instance. `blocked=None`
    means "forget this pair" (an unblock: the other direction may still be
    blocked, so the next lookup must go back to MongoDB)."""
    if blocked is None:
        block_pair_cache.pop(pair_key, None)
        return
    if len(block_pair_cache) >= BLOCK_CACHE_MAX_ENTRIES:
        block_pair_cache.clear()
    block_pair_cache[pair_key] = (utcnow().timestamp() + BLOCK_CACHE_TTL_SECONDS, blocked)


async def publish_block_change(user_id: str, other_user_id: str, blocked: Optional[bool]) -> None:
    """Update this instance's block cache and tell every other instance over
    Redis publish/subscribe, so a new block takes effect everywhere at once
    instead of after the other instances' cache entries expire."""
    pair_key = block_pair_cache_key(user_id, other_user_id)
    apply_block_cache_event(pair_key, blocked)
    if redis_client is None:
        return
    try:
        await redis_client.publish(block_events_channel(), json_dumps({"pair": pair_key, "blocked": blocked}))
    except RedisError as exc:
        logger.warning("Could not publish block-cache change: %s", exc)


async def listen_for_block_changes() -> None:
    """Background task: apply block-cache changes published by any instance."""
    while True:
        pubsub = None
        try:
            pubsub = redis_client.pubsub()
            await pubsub.subscribe(block_events_channel())
            async for message in pubsub.listen():
                if message.get("type") != "message":
                    continue
                event = json_loads(message.get("data"))
                pair_key = event.get("pair")
                if isinstance(pair_key, str) and "|" in pair_key:
                    blocked = event.get("blocked")
                    apply_block_cache_event(pair_key, None if blocked is None else bool(blocked))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # connection loss: resubscribe after a pause
            logger.warning("Block-cache listener error, retrying: %s", exc)
            await asyncio.sleep(1)
        finally:
            if pubsub is not None:
                try:
                    await pubsub.aclose()
                except Exception:
                    pass


# Participants of a call never change, so relays look them up once per call.
call_participants_cache: Dict[str, tuple[float, tuple]] = {}


async def get_call_participants(call_id: Optional[str]) -> tuple:
    if not call_id or not isinstance(call_id, str):
        return ()
    cached = call_participants_cache.get(call_id)
    now_ts = utcnow().timestamp()
    if cached and cached[0] > now_ts:
        return cached[1]

    call = await db.call_history.find_one({"call_id": call_id}, {"_id": 0, "participants": 1})
    participants = tuple(call.get("participants", [])) if call else ()
    if participants:
        if len(call_participants_cache) >= BLOCK_CACHE_MAX_ENTRIES:
            call_participants_cache.clear()
        call_participants_cache[call_id] = (now_ts + CALL_PARTICIPANTS_CACHE_TTL_SECONDS, participants)
    return participants


async def relay_allowed(user_id: str, target_id: str, call_id: Optional[str]) -> bool:
    """A signalling or chat relay is allowed only between the two participants
    of the call it names, and only while the pair is not blocked."""
    participants = await get_call_participants(call_id)
    if user_id not in participants or target_id not in participants or user_id == target_id:
        return False
    return not await are_users_blocked_cached(user_id, target_id)


async def enforce_not_blocked(user_id: str, other_user_id: str) -> None:
    if await are_users_blocked(user_id, other_user_id):
        raise HTTPException(status_code=403, detail="This interaction is unavailable due to a block.")


async def are_friends(user_id: str, other_user_id: str) -> bool:
    if db is None:
        return False

    friendship = await db.friends.find_one(
        {"user_id": user_id, "friend_id": other_user_id},
        {"_id": 1},
    )
    return friendship is not None


def require_verified(user):
    if user.get("email_verified") is not True:
        raise HTTPException(status_code=403, detail="A verified college email is required.")


async def decode_access_token_value(token: str) -> Dict[str, Any]:
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        if payload.get("type") != "access":
            raise HTTPException(status_code=401, detail="Invalid token type")

        user = await db.users.find_one({"user_id": payload["sub"]}, {"_id": 0, "password_hash": 0})
        if not user:
            raise HTTPException(status_code=401, detail="User not found")

        require_verified(user)
        if int(payload.get("tv", 0)) < int(user.get("token_version", 0)):
            raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")

        return user
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")


async def increment_rate_limit(key: str, limit: int, window_seconds: int) -> int:
    now_ts = utcnow().timestamp()

    if redis_client is not None:
        namespaced_key = redis_key("rate", key)
        count = await redis_client.incr(namespaced_key)
        if count == 1:
            await redis_client.expire(namespaced_key, window_seconds)
        return int(count)

    attempts = in_memory_rate_limits.setdefault(key, [])
    cutoff = now_ts - window_seconds
    attempts[:] = [attempt for attempt in attempts if attempt >= cutoff]
    attempts.append(now_ts)
    return len(attempts)


async def enforce_rate_limit(
    key: str,
    *,
    limit_name: str,
    override_message: Optional[str] = None,
) -> None:
    limit, window_seconds = RATE_LIMITS[limit_name]
    current = await increment_rate_limit(key, limit, window_seconds)
    if current > limit:
        detail = override_message or "Too many requests. Please slow down."
        raise HTTPException(status_code=429, detail=detail)


async def peek_rate_limit(key: str, limit_name: str) -> bool:
    """True when `key` has already reached its limit (without counting a hit)."""
    limit, window_seconds = RATE_LIMITS[limit_name]
    if redis_client is not None:
        current = decode_redis_string(await redis_client.get(redis_key("rate", key)))
        return int(current or 0) >= limit

    cutoff = utcnow().timestamp() - window_seconds
    attempts = in_memory_rate_limits.get(key, [])
    return sum(1 for attempt in attempts if attempt >= cutoff) >= limit


async def count_rate_limit_hit(key: str, limit_name: str) -> None:
    limit, window_seconds = RATE_LIMITS[limit_name]
    await increment_rate_limit(key, limit, window_seconds)


async def clear_rate_limit(key: str) -> None:
    if redis_client is not None:
        await redis_client.delete(redis_key("rate", key))
    in_memory_rate_limits.pop(key, None)


async def socket_rate_limited(sid: str, key: str, limit_name: str, detail: str) -> bool:
    limit, window_seconds = RATE_LIMITS[limit_name]
    current = await increment_rate_limit(key, limit, window_seconds)
    if current > limit:
        await sio.emit("error", {"detail": detail}, to=sid)
        return True
    return False


async def get_socket_user_id(sid: str) -> Optional[str]:
    user_id = sid_user_map.get(sid)
    if user_id:
        return user_id

    try:
        session = await sio.get_session(sid)
    except KeyError:
        return None
    return session.get("user_id")


def decode_redis_string(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


async def get_match_queue_state(user_id: str) -> Optional[Dict[str, str]]:
    if redis_client is None:
        state = match_queue_states.get(user_id)
        return dict(state) if state else None

    raw_state = await redis_client.get(match_queue_state_key(user_id))
    if raw_state is None:
        return None
    return json_loads(raw_state)


async def set_match_queue_state(
    user_id: str,
    *,
    queue: str,
    mode: str,
    college: str = "",
    wifi: str = "",
    purpose: str = DEFAULT_MATCH_PURPOSE,
) -> None:
    state = {
        "queue": queue,
        "mode": mode,
        "college": college,
        "wifi": wifi,
        "purpose": normalize_match_purpose(purpose),
    }
    if redis_client is None:
        match_queue_states[user_id] = state
        return

    await redis_client.set(
        match_queue_state_key(user_id),
        json_dumps(state),
        ex=MATCH_QUEUE_TTL_SECONDS,
    )


async def clear_match_queue_state(user_id: str) -> None:
    if redis_client is None:
        match_queue_states.pop(user_id, None)
        return

    await redis_client.delete(match_queue_state_key(user_id))


async def pop_queued_user(queue: str) -> Optional[str]:
    if redis_client is None:
        queue_users = matching_queues.get(queue)
        if not queue_users:
            return None
        candidate_id = queue_users.pop(0)
        if not queue_users:
            matching_queues.pop(queue, None)
        return candidate_id

    candidate_id = await redis_client.lpop(queue)
    return decode_redis_string(candidate_id)


async def enqueue_user(user_id: str, queue: str) -> None:
    if redis_client is None:
        queue_users = matching_queues.setdefault(queue, [])
        if user_id not in queue_users:
            queue_users.append(user_id)
        return

    await redis_client.rpush(queue, user_id)
    await redis_client.expire(queue, MATCH_QUEUE_TTL_SECONDS)


async def remove_user_from_queues(user_id: str) -> None:
    state = await get_match_queue_state(user_id)
    if not state:
        return

    queue = state.get("queue")
    await clear_match_queue_state(user_id)
    if not queue:
        return

    if redis_client is None:
        queue_users = matching_queues.get(queue, [])
        matching_queues[queue] = [
            queued_user_id for queued_user_id in queue_users if queued_user_id != user_id
        ]
        if not matching_queues[queue]:
            matching_queues.pop(queue, None)
        return

    await redis_client.lrem(queue, 0, user_id)


async def create_match(user1: Dict[str, str], user2: Dict[str, str]) -> Dict[str, Any]:
    call_id = f"call_{uuid.uuid4().hex[:12]}"
    purpose = normalize_match_purpose(user1.get("purpose"))
    call_doc: Dict[str, Any] = {
        "call_id": call_id,
        "participants": [user1["user_id"], user2["user_id"]],
        "mode": user1["mode"],
        "purpose": purpose,
        "status": "matched",
        "created_at": utcnow(),
    }
    if user1["mode"] == "same_wifi":
        call_doc["same_wifi_bucket"] = user1.get("wifi") or user2.get("wifi")

    await db.call_history.insert_one(call_doc)
    await set_pending_match(
        user2["user_id"],
        {
            "matched_user_id": user1["user_id"],
            "call_id": call_id,
            "mode": user1["mode"],
            "purpose": purpose,
            "is_initiator": False,
            "created_at": utcnow().isoformat(),
        },
    )
    return {
        "matched_user_id": user2["user_id"],
        "call_id": call_id,
        "mode": user1["mode"],
        "purpose": purpose,
        "is_initiator": True,
        "created_at": utcnow().isoformat(),
    }


MATCH_CLAIM_TTL_SECONDS = 10


def queue_state_is_claimed(state: Optional[Dict[str, str]]) -> bool:
    return bool(state and state.get("claimed"))


async def claim_match_queue_state(user_id: str) -> Optional[Dict[str, str]]:
    """Atomically take a waiting user for pairing. The live queue state is
    swapped for a short-lived `claimed` marker in one step, and only the
    request that saw the live state may pair that user. A second claimer sees
    the marker and backs off, and the user's own poll sees it and waits for
    the pending match instead of starting a second search, so nobody can be
    paired twice even if the queue list holds duplicate entries."""
    if redis_client is None:
        state = match_queue_states.get(user_id)
        if not state or queue_state_is_claimed(state):
            return None
        match_queue_states[user_id] = {"claimed": "1"}
        return dict(state)

    state_key = match_queue_state_key(user_id)
    async with redis_client.pipeline(transaction=True) as pipe:
        pipe.get(state_key)
        pipe.set(state_key, json_dumps({"claimed": "1"}), ex=MATCH_CLAIM_TTL_SECONDS, xx=True)
        raw_state, _ = await pipe.execute()
    if raw_state is None:
        return None
    state = json_loads(raw_state)
    return None if queue_state_is_claimed(state) else state


async def peek_queue(queue: str, count: int) -> List[str]:
    if redis_client is None:
        return list(matching_queues.get(queue, [])[:count])
    return [decode_redis_string(item) for item in await redis_client.lrange(queue, 0, count - 1)]


async def requeue_front(queue: str, user_ids: List[str]) -> None:
    """Put skipped candidates back at the head of the queue in their order."""
    if not user_ids:
        return
    if redis_client is None:
        existing = [user_id for user_id in matching_queues.get(queue, []) if user_id not in user_ids]
        matching_queues[queue] = list(dict.fromkeys(user_ids)) + existing
        return
    await redis_client.lpush(queue, *reversed(user_ids))
    await redis_client.expire(queue, MATCH_QUEUE_TTL_SECONDS)


async def remove_queue_entries(queue: str, user_id: str) -> None:
    if redis_client is None:
        remaining = [queued for queued in matching_queues.get(queue, []) if queued != user_id]
        if remaining:
            matching_queues[queue] = remaining
        else:
            matching_queues.pop(queue, None)
        return
    await redis_client.lrem(queue, 0, user_id)


async def is_compatible_candidate(
    user_id: str,
    mode: str,
    college: str,
    candidate_state: Dict[str, str],
    candidate_id: str,
) -> bool:
    if mode == "cross_college" and candidate_state.get("college") == college:
        return False
    return not await are_users_blocked_cached(user_id, candidate_id)


def match_party(
    user_id: str,
    state: Dict[str, str],
    fallback_mode: str,
    fallback_purpose: str = DEFAULT_MATCH_PURPOSE,
) -> Dict[str, str]:
    return {
        "user_id": user_id,
        "mode": state.get("mode", fallback_mode),
        "college": state.get("college", ""),
        "wifi": state.get("wifi", ""),
        "purpose": state.get("purpose") or fallback_purpose,
    }


async def scan_queue_for_partner(
    user_id: str,
    queue: str,
    mode: str,
    college: str,
) -> Optional[tuple[str, Dict[str, str]]]:
    """Pop up to MATCH_SCAN_LIMIT entries from the head of `queue` looking for
    a partner. Stale entries (no live queue state) and the requester's own old
    entries are dropped; incompatible candidates (same college in cross-college
    mode, or a blocked pair) are set aside and put back at the head in order."""
    skipped: List[str] = []
    partner: Optional[tuple[str, Dict[str, str]]] = None
    for _ in range(MATCH_SCAN_LIMIT):
        candidate_id = await pop_queued_user(queue)
        if not candidate_id:
            break
        if candidate_id == user_id or candidate_id in skipped:
            continue
        candidate_state = await get_match_queue_state(candidate_id)
        if (
            not candidate_state
            or queue_state_is_claimed(candidate_state)
            or candidate_state.get("queue") != queue
        ):
            continue
        if not await is_compatible_candidate(user_id, mode, college, candidate_state, candidate_id):
            skipped.append(candidate_id)
            continue
        claimed_state = await claim_match_queue_state(candidate_id)
        if claimed_state is None:
            continue
        partner = (candidate_id, claimed_state)
        break

    await requeue_front(queue, skipped)
    return partner


async def claim_waiting_partner(
    user_id: str,
    queue: str,
    mode: str,
    college: str,
    wifi: str,
    purpose: str = DEFAULT_MATCH_PURPOSE,
) -> Optional[Dict[str, Any]]:
    """Repair step for a user who is already waiting. Two users can both find
    an empty queue and enqueue at the same moment; neither would ever pop the
    other. On each poll the waiting user looks at the entries *ahead* of it and
    claims the first compatible one. Only looking ahead means two waiting users
    never try to claim each other at once."""
    entries = await peek_queue(queue, MATCH_SCAN_LIMIT + 1)
    if user_id not in entries:
        if len(entries) <= MATCH_SCAN_LIMIT:
            # Our entry was dropped (e.g. by a scan that raced a state refresh):
            # put it back so the user keeps being visible to new arrivals.
            await enqueue_user(user_id, queue)
        return None

    for candidate_id in entries[: entries.index(user_id)]:
        if candidate_id == user_id:
            continue
        candidate_state = await get_match_queue_state(candidate_id)
        if queue_state_is_claimed(candidate_state):
            continue
        if not candidate_state or candidate_state.get("queue") != queue:
            await remove_queue_entries(queue, candidate_id)
            continue
        if not await is_compatible_candidate(user_id, mode, college, candidate_state, candidate_id):
            continue

        own_state = await claim_match_queue_state(user_id)
        if own_state is None:
            return None  # someone just paired us; the pending match will arrive
        partner_state = await claim_match_queue_state(candidate_id)
        if partner_state is None:
            await set_match_queue_state(
                user_id, queue=queue, mode=mode, college=college, wifi=wifi, purpose=purpose
            )
            return None
        await remove_queue_entries(queue, user_id)
        await remove_queue_entries(queue, candidate_id)
        match = await create_match(
            match_party(user_id, own_state, mode, purpose),
            match_party(candidate_id, partner_state, mode, purpose),
        )
        await clear_match_queue_state(user_id)
        await clear_match_queue_state(candidate_id)
        return match
    return None


async def find_match(
    user_id: str,
    mode: Literal["same_college", "same_wifi", "cross_college"],
    college: str,
    wifi: str,
    purpose: str = DEFAULT_MATCH_PURPOSE,
) -> Optional[Dict[str, Any]]:
    purpose = normalize_match_purpose(purpose)
    queue = queue_key_for(mode, college=college, wifi=wifi, purpose=purpose)
    current_state = await get_match_queue_state(user_id)

    if queue_state_is_claimed(current_state):
        return None  # another request is pairing this user right now

    if current_state:
        current_queue = current_state.get("queue")
        if current_queue == queue:
            await set_match_queue_state(
                user_id, queue=queue, mode=mode, college=college, wifi=wifi, purpose=purpose
            )
            if redis_client is not None:
                await redis_client.expire(queue, MATCH_QUEUE_TTL_SECONDS)
            return await claim_waiting_partner(user_id, queue, mode, college, wifi, purpose)
        # A different mode, bucket or purpose: leave the old queue first.
        await remove_user_from_queues(user_id)

    partner = await scan_queue_for_partner(user_id, queue, mode, college)
    if partner is None:
        await set_match_queue_state(
            user_id, queue=queue, mode=mode, college=college, wifi=wifi, purpose=purpose
        )
        await enqueue_user(user_id, queue)
        return None

    candidate_id, candidate_state = partner
    match = await create_match(
        {
            "user_id": user_id,
            "mode": mode,
            "college": college,
            "wifi": wifi,
            "purpose": purpose,
        },
        match_party(candidate_id, candidate_state, mode, purpose),
    )
    await clear_match_queue_state(candidate_id)
    return match


async def get_pending_match(user_id: str) -> Optional[Dict[str, Any]]:
    if redis_client is None:
        return pending_matches.pop(user_id, None)

    raw_value = await redis_client.get(pending_match_key(user_id))
    if raw_value is None:
        return None

    await redis_client.delete(pending_match_key(user_id))
    return json_loads(raw_value)


async def set_pending_match(user_id: str, data: Dict[str, Any]) -> None:
    if redis_client is None:
        pending_matches[user_id] = data
        return

    await redis_client.set(
        pending_match_key(user_id),
        json_dumps(data),
        ex=MATCH_PENDING_TTL_SECONDS,
    )


async def mark_call_ready(call_id: str, user_id: str) -> set[str]:
    if redis_client is None:
        ready_peers = call_ready_states.setdefault(call_id, set())
        ready_peers.add(user_id)
        return set(ready_peers)

    ready_key = call_ready_state_key(call_id)
    await redis_client.sadd(ready_key, user_id)
    await redis_client.expire(ready_key, MATCH_PENDING_TTL_SECONDS)
    raw_members = await redis_client.smembers(ready_key)
    return {member.decode("utf-8") if isinstance(member, bytes) else member for member in raw_members}


async def clear_call_ready_state(call_id: Optional[str]) -> None:
    if not call_id:
        return
    if redis_client is None:
        call_ready_states.pop(call_id, None)
        return
    await redis_client.delete(call_ready_state_key(call_id))


async def discard_pending_match(user_id: str) -> Optional[Dict[str, Any]]:
    if redis_client is None:
        pending = pending_matches.pop(user_id, None)
        if not pending:
            return None

        matched_user_id = pending.get("matched_user_id")
        counterpart_pending = pending_matches.get(matched_user_id)
        if counterpart_pending and counterpart_pending.get("matched_user_id") == user_id:
            pending_matches.pop(matched_user_id, None)
        return pending

    current_key = pending_match_key(user_id)
    raw_pending = await redis_client.get(current_key)
    if raw_pending is None:
        return None

    pending = json_loads(raw_pending)
    await redis_client.delete(current_key)

    matched_user_id = pending.get("matched_user_id")
    if matched_user_id:
        other_key = pending_match_key(matched_user_id)
        other_raw = await redis_client.get(other_key)
        if other_raw is not None:
            other_pending = json_loads(other_raw)
            if other_pending.get("matched_user_id") == user_id:
                await redis_client.delete(other_key)

    return pending


async def ping_database() -> bool:
    global db_last_error

    if client is None:
        db_last_error = "Mongo client is not initialized."
        return False

    try:
        await client.admin.command("ping")
        db_last_error = None
        return True
    except PyMongoError as exc:
        db_last_error = str(exc)
        logger.error("MongoDB ping failed: %s", exc)
        return False


def validate_runtime_configuration() -> None:
    missing = [name for name, value in [("MONGO_URL", MONGO_URL), ("JWT_SECRET", JWT_SECRET)] if not value]
    if missing:
        raise RuntimeError(f"Missing required environment variables: {', '.join(missing)}")

    if APP_ENV == "production" and REQUIRE_REDIS_IN_PRODUCTION and not REDIS_URL:
        raise RuntimeError("REDIS_URL is required in production.")

    if APP_ENV != "development" and len(JWT_SECRET) < 32:
        raise RuntimeError("JWT_SECRET must be at least 32 characters outside development.")

    if not RESEND_API_KEY:
        logger.warning("RESEND_API_KEY is not configured. OTP emails will fail.")

    if not EMERGENT_LLM_KEY:
        logger.warning("EMERGENT_LLM_KEY is not configured. AI features will fall back.")


def set_auth_cookies(response: Response, access_token: str, refresh_token: str) -> None:
    response.set_cookie(key="access_token", value=access_token, **AUTH_COOKIE_KWARGS)
    response.set_cookie(key="refresh_token", value=refresh_token, **REFRESH_COOKIE_KWARGS)


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(
        "access_token",
        path="/",
        secure=COOKIE_SECURE,
        httponly=True,
        samesite=COOKIE_SAMESITE,
        domain=COOKIE_DOMAIN,
    )
    response.delete_cookie(
        "refresh_token",
        path="/",
        secure=COOKIE_SECURE,
        httponly=True,
        samesite=COOKIE_SAMESITE,
        domain=COOKIE_DOMAIN,
    )


def get_request_ip(request: Request) -> str:
    if TRUST_PROXY_HEADERS:
        forwarded_for = request.headers.get("x-forwarded-for")
        if forwarded_for:
            return forwarded_for.split(",")[0].strip()

    if request.client and request.client.host:
        return request.client.host

    return "unknown"


def dedupe_preserve_order(values: List[str]) -> List[str]:
    seen = set()
    ordered: List[str] = []
    for value in values:
        if not value or value in seen:
            continue
        seen.add(value)
        ordered.append(value)
    return ordered


def derive_same_network_buckets(
    request: Request,
    wifi_identifier: Optional[str] = None,
    network_fingerprint: Optional[str] = None,
) -> List[str]:
    if ALLOW_WIFI_IDENTIFIER_OVERRIDE and wifi_identifier:
        return [f"custom:{wifi_identifier.strip().lower()}"]

    client_ip = get_request_ip(request)
    buckets: List[str] = []
    normalized_fingerprint = network_fingerprint.strip().lower() if network_fingerprint else None

    try:
        address = ipaddress.ip_address(client_ip)
    except ValueError:
        buckets.append(f"ip:{client_ip}")
        if normalized_fingerprint:
            buckets.append(f"fingerprint:{normalized_fingerprint}")
        return dedupe_preserve_order(buckets)

    if isinstance(address, ipaddress.IPv4Address):
        if not address.is_private and not address.is_loopback:
            buckets.append(f"ipv4-host:{address.compressed}")
        prefixes = [24] if (address.is_private or address.is_loopback) else [32, 24]
    else:
        prefixes = (
            [64, 56] if (address.is_private or address.is_link_local or address.is_loopback) else [64, 56, 48]
        )

    for prefix in prefixes:
        network = ipaddress.ip_network(f"{address}/{prefix}", strict=False)
        family = "ipv4" if isinstance(address, ipaddress.IPv4Address) else "ipv6"
        buckets.append(f"{family}:{network.network_address}/{network.prefixlen}")

    if normalized_fingerprint:
        buckets.append(f"fingerprint:{normalized_fingerprint}")

    return dedupe_preserve_order(buckets)


def derive_wifi_bucket(
    request: Request,
    wifi_identifier: Optional[str] = None,
    network_fingerprint: Optional[str] = None,
) -> str:
    buckets = derive_same_network_buckets(request, wifi_identifier, network_fingerprint)
    return buckets[0] if buckets else "unknown"


def build_ice_servers() -> List[Dict[str, Any]]:
    ice_servers: List[Dict[str, Any]] = [{"urls": url} for url in STUN_URLS]
    if TURN_ENABLED:
        ice_servers.append(
            {
                "urls": TURN_URLS if len(TURN_URLS) > 1 else TURN_URLS[0],
                "username": TURN_USERNAME,
                "credential": TURN_CREDENTIAL,
            }
        )
    return ice_servers


METERED_READY = bool(METERED_APP_NAME and METERED_API_KEY)
_metered_ice_cache: Dict[str, Any] = {"servers": None, "expires_at": 0.0, "last_error": None}


async def fetch_metered_ice_servers() -> Optional[List[Dict[str, Any]]]:
    """Fetch fresh TURN credentials from Metered's API, cached for a while."""
    if not METERED_READY:
        _metered_ice_cache["last_error"] = (
            "METERED_APP_NAME and/or METERED_API_KEY are not set in the environment."
        )
        return None

    now = time.monotonic()
    if _metered_ice_cache["servers"] is not None and _metered_ice_cache["expires_at"] > now:
        return _metered_ice_cache["servers"]
    if _metered_ice_cache["servers"] is None and _metered_ice_cache["expires_at"] > now:
        return None  # negative cache after a recent failure

    url = f"https://{METERED_APP_NAME}.metered.live/api/v1/turn/credentials"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client_http:
            response = await client_http.get(url, params={"apiKey": METERED_API_KEY})
        if response.status_code == 200:
            servers = response.json()
            if isinstance(servers, list) and servers:
                _metered_ice_cache["servers"] = servers
                _metered_ice_cache["expires_at"] = now + ICE_CACHE_TTL_SECONDS
                _metered_ice_cache["last_error"] = None
                return servers
            _metered_ice_cache["last_error"] = f"Metered returned an unexpected payload: {str(servers)[:120]}"
        else:
            _metered_ice_cache["last_error"] = (
                f"Metered API answered HTTP {response.status_code} for app "
                f"'{METERED_APP_NAME}': {response.text[:160]}"
            )
        logger.warning("Metered credential fetch failed: %s", _metered_ice_cache["last_error"])
    except Exception as exc:
        _metered_ice_cache["last_error"] = f"Metered API unreachable: {type(exc).__name__}: {exc}"
        logger.warning("Metered credential fetch error: %s", exc)

    _metered_ice_cache["servers"] = None
    _metered_ice_cache["expires_at"] = now + 60  # retry after a minute
    return None


async def resolve_ice_configuration() -> Dict[str, Any]:
    """Best available ICE servers: Metered API first, static env fallback."""
    metered_servers = await fetch_metered_ice_servers()
    if metered_servers:
        return {
            "ice_servers": metered_servers,
            "turn_enabled": True,
            "credentials_source": "metered_api",
            "metered_error": None,
        }
    return {
        "ice_servers": build_ice_servers(),
        "turn_enabled": TURN_ENABLED,
        "credentials_source": "static_env",
        "metered_error": _metered_ice_cache.get("last_error"),
    }


# Password functions
def hash_password(password: str) -> str:
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    if not hashed_password:
        return False
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except ValueError:
        return False


def generate_otp_code() -> str:
    """Generate a cryptographically random 6-digit numeric verification code."""
    return "".join(str(secrets.randbelow(10)) for _ in range(6))


def hash_password_reset_otp(email: str, otp: str) -> str:
    """Hash a password reset OTP so plaintext reset codes are never stored at rest."""
    secret = (JWT_SECRET or "").encode("utf-8")
    return hmac.new(secret, f"pwreset:{email}:{otp}".encode("utf-8"), hashlib.sha256).hexdigest()


def build_auth_code_email_html(title: str, intro: str, code: str, expires_note: str) -> str:
    """Render a consistent Campuslink HTML card for one-time email verification codes."""
    return f"""
    <div style="font-family: 'Outfit', sans-serif; max-width: 500px; margin: 0 auto; padding: 40px; background: #FFF8E7;">
        <div style="background: #FFFFFF; border: 2px solid #121212; padding: 32px; box-shadow: 4px 4px 0px #121212;">
            <h1 style="font-family: 'Bricolage Grotesque', sans-serif; color: #121212; margin: 0 0 24px 0; font-size: 28px;">
                {title}
            </h1>
            <p style="color: #4A4A4A; font-size: 16px; line-height: 1.6; margin: 0 0 24px 0;">
                {intro}
            </p>
            <div style="background: #FF49DB; border: 2px solid #121212; padding: 16px; text-align: center; box-shadow: 4px 4px 0px #121212;">
                <span style="font-size: 32px; font-weight: bold; letter-spacing: 8px; color: #121212;">{code}</span>
            </div>
            <p style="color: #4A4A4A; font-size: 14px; margin-top: 24px;">
                {expires_note}
            </p>
        </div>
    </div>
    """


# JWT functions
def create_access_token(user_id: str, email: str, token_version: int = 0) -> str:
    payload = {
        "sub": user_id,
        "email": email,
        "exp": utcnow() + timedelta(minutes=ACCESS_TOKEN_TTL_MINUTES),
        "type": "access",
        "tv": int(token_version),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def create_refresh_token(user_id: str, jti: Optional[str] = None) -> str:
    payload = {
        "sub": user_id,
        "exp": utcnow() + timedelta(days=REFRESH_TOKEN_TTL_DAYS),
        "type": "refresh",
        "jti": jti or uuid.uuid4().hex,
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


async def issue_session_tokens(
    response: Response,
    user_id: str,
    email: str,
    token_version: Optional[int] = None,
) -> str:
    """Create an access token and a rotating refresh token, record the refresh
    token's id so it can be rotated or revoked, and set both cookies."""
    if token_version is None:
        user_doc = await db.users.find_one({"user_id": user_id}, {"token_version": 1})
        token_version = int((user_doc or {}).get("token_version", 0))
    jti = uuid.uuid4().hex
    now = utcnow()
    await db.refresh_tokens.insert_one(
        {
            "jti": jti,
            "user_id": user_id,
            "revoked": False,
            "created_at": now,
            "expires_at": now + timedelta(days=REFRESH_TOKEN_TTL_DAYS),
        }
    )
    access_token = create_access_token(user_id, email, token_version=token_version)
    set_auth_cookies(response, access_token, create_refresh_token(user_id, jti))
    return access_token


def decode_refresh_token_value(token: str) -> Dict[str, Any]:
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid session.")
    if payload.get("type") != "refresh" or not payload.get("jti") or not payload.get("sub"):
        raise HTTPException(status_code=401, detail="Invalid session.")
    return payload


# Auth helper
async def get_current_user(request: Request) -> dict:
    token = request.cookies.get("access_token")
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]

    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")

    return await decode_access_token_value(token)


# Lifespan
@asynccontextmanager
async def lifespan(app: FastAPI):
    global client, db, redis_client
    validate_runtime_configuration()
    client = AsyncIOMotorClient(
        MONGO_URL,
        serverSelectionTimeoutMS=MONGO_SERVER_SELECTION_TIMEOUT_MS,
        connectTimeoutMS=MONGO_CONNECT_TIMEOUT_MS,
        socketTimeoutMS=MONGO_SOCKET_TIMEOUT_MS,
        retryWrites=True,
    )
    db = client[DB_NAME]

    db_reachable = await ping_database()
    redis_reachable = True
    if REDIS_URL:
        redis_client = Redis.from_url(REDIS_URL, decode_responses=False)
        redis_reachable = await ping_redis()
    else:
        redis_client = None
    block_listener = asyncio.create_task(listen_for_block_changes()) if redis_client is not None else None

    if not db_reachable:
        logger.warning("Backend started without a healthy MongoDB connection.")
    if REDIS_URL and not redis_reachable:
        logger.warning("Backend started without a healthy Redis connection.")

    if APP_ENV == "production":
        if not db_reachable:
            if block_listener is not None:
                block_listener.cancel()
            if redis_client is not None:
                await redis_client.aclose()
            client.close()
            raise RuntimeError("MongoDB must be reachable before Campuslink starts in production.")
        if REQUIRE_REDIS_IN_PRODUCTION and REDIS_URL and not redis_reachable:
            if block_listener is not None:
                block_listener.cancel()
            if redis_client is not None:
                await redis_client.aclose()
            client.close()
            raise RuntimeError("Redis must be reachable before Campuslink starts in production.")

    # Create indexes
    if db_reachable:
        await create_indexes(db, OTP_RATE_LIMIT_WINDOW_MINUTES)

        # Seed admin
        await seed_admin()

    logger.info("Campuslink backend started")
    yield

    if block_listener is not None:
        block_listener.cancel()
        try:
            await block_listener
        except asyncio.CancelledError:
            pass
    if redis_client is not None:
        await redis_client.aclose()
    client.close()
    logger.info("Campuslink backend stopped")


async def seed_admin():
    admin_email = os.environ.get("ADMIN_EMAIL", DEFAULT_ADMIN_EMAIL)
    admin_password = os.environ.get("ADMIN_PASSWORD", "").strip()

    if not admin_email or not admin_password:
        logger.info("Admin seeding skipped because ADMIN_EMAIL or ADMIN_PASSWORD is not set.")
        return

    if admin_password in {"CampusLink@2024", "change-me-strong-admin-password"}:
        logger.warning("Skipping admin seeding because the retired default password was supplied.")
        return

    existing = await db.users.find_one({"email": admin_email})
    if existing is None:
        user_id = f"user_{uuid.uuid4().hex[:12]}"
        await db.users.insert_one(
            {
                "user_id": user_id,
                "email": admin_email,
                "password_hash": hash_password(admin_password),
                "name": "Admin",
                "role": "admin",
                "college": "Campuslink HQ",
                "email_verified": True,
                "interests": [],
                "looking_for": [],
                "bio": "Campuslink Administrator",
                "created_at": utcnow(),
                "online": False,
            }
        )
        logger.info(f"Admin user created: {admin_email}")
    elif existing.get("role") != "admin":
        logger.warning("Skipping admin seeding because the address belongs to a student.")
    elif not verify_password(admin_password, existing.get("password_hash", "")):
        await db.users.update_one(
            {"email": admin_email}, {"$set": {"password_hash": hash_password(admin_password)}}
        )
        logger.info("Admin password updated")


# FastAPI app
app = FastAPI(title="Campuslink API", lifespan=lifespan)


@app.exception_handler(ServerSelectionTimeoutError)
async def mongo_timeout_exception_handler(request: Request, exc: ServerSelectionTimeoutError):
    global db_last_error
    db_last_error = str(exc)
    return JSONResponse(
        status_code=503,
        content={
            "detail": "Database is unavailable. Check MongoDB Atlas connectivity, TLS, and IP access list.",
            "error_type": "database_unavailable",
        },
    )


@app.exception_handler(PyMongoError)
async def mongo_exception_handler(request: Request, exc: PyMongoError):
    global db_last_error
    db_last_error = str(exc)
    return JSONResponse(
        status_code=503,
        content={
            "detail": "Database request failed. Check MongoDB configuration and connectivity.",
            "error_type": "database_error",
        },
    )


# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_origin_regex=LAN_ORIGIN_REGEX if ALLOW_LAN_ORIGINS else None,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount Socket.IO
socket_app = socketio.ASGIApp(sio, other_asgi_app=app)
