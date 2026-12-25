import asyncio
from typing import List

import runtime as rt
from fastapi import APIRouter, Request
from services.rtc import check_stun_url, check_turn_url

router = APIRouter(tags=["Health"])


@router.get("/api/turn-check")
async def turn_check(request: Request):
    """Live-verify STUN reachability and TURN credentials from this server.

    Performs a real TURN Allocate handshake against every configured TURN URL,
    so a passing result is cryptographic proof the relay accepts our
    credentials. Safe to expose: it returns only booleans, latencies, and
    error strings.
    """
    await rt.enforce_rate_limit(
        f"turn-check:{rt.get_request_ip(request)}",
        limit_name="turn_check",
        override_message="Too many connectivity checks. Try again in a few minutes.",
    )

    ice_configuration = await rt.resolve_ice_configuration()
    stun_targets: List[str] = []
    turn_targets: List[tuple] = []
    for server in ice_configuration["ice_servers"]:
        urls = server.get("urls")
        url_list = urls if isinstance(urls, list) else [urls]
        for server_url in url_list:
            if not server_url:
                continue
            if server_url.startswith("stun:"):
                stun_targets.append(server_url)
            elif server_url.startswith(("turn:", "turns:")):
                turn_targets.append((server_url, server.get("username", ""), server.get("credential", "")))

    checks = [check_stun_url(url) for url in stun_targets[:2]]
    checks.extend(check_turn_url(url, username, credential) for url, username, credential in turn_targets[:6])
    results = await asyncio.gather(*checks)

    turn_results = [result for result in results if result["kind"] == "turn"]
    stun_results = [result for result in results if result["kind"] == "stun"]
    return {
        "checker_version": 4,
        "credentials_source": ice_configuration["credentials_source"],
        "metered_error": ice_configuration.get("metered_error"),
        "turn_enabled": ice_configuration["turn_enabled"],
        "turn_working": any(result["ok"] for result in turn_results) if turn_results else False,
        "stun_working": any(result["ok"] for result in stun_results) if stun_results else False,
        "results": results,
        "checked_at": rt.utcnow().isoformat(),
    }


@router.get("/api/rtc-config")
async def get_rtc_config(request: Request):
    # The ICE configuration includes TURN credentials, so only signed-in users
    # may read it (otherwise anyone could use the relay at our expense).
    await rt.get_current_user(request)
    ice_configuration = await rt.resolve_ice_configuration()
    return {
        "ice_servers": ice_configuration["ice_servers"],
        "turn_enabled": ice_configuration["turn_enabled"],
        "credentials_source": ice_configuration["credentials_source"],
        "turn_required": rt.turn_required(),
        "daily_enabled": rt.DAILY_READY,
        "call_provider": rt.call_provider_strategy(),
    }


@router.get("/api/health")
async def health_check():
    db_connected = await rt.ping_database()
    redis_connected = await rt.ping_redis() if rt.REDIS_URL else False
    online_count = await rt.get_online_user_count() if redis_connected or not rt.REDIS_URL else 0
    service_ready = db_connected and (not rt.REDIS_URL or redis_connected)
    ice_configuration = await rt.resolve_ice_configuration()

    return {
        "status": "healthy" if service_ready else "degraded",
        "timestamp": rt.utcnow().isoformat(),
        "online_users": online_count,
        "environment": rt.APP_ENV,
        "same_wifi_strategy": "multi_bucket_ip_plus_browser_fingerprint",
        "turn_enabled": ice_configuration["turn_enabled"],
        "credentials_source": ice_configuration["credentials_source"],
        "turn_required": rt.turn_required(),
        "daily_enabled": rt.DAILY_READY,
        "call_provider": rt.call_provider_strategy(),
        "database_connected": db_connected,
        "redis_connected": redis_connected,
    }


@router.get("/api/stats")
async def get_stats():
    """Get platform statistics"""
    redis_ready = not rt.REDIS_URL or await rt.ping_redis()
    online_count = await rt.get_online_user_count() if redis_ready else 0
    if not await rt.ping_database():
        return {
            "status": "degraded",
            "database_connected": False,
            "total_users": 0,
            "online_users": online_count,
            "total_calls": 0,
        }

    total_users = await rt.db.users.count_documents({})
    total_calls = await rt.db.call_history.count_documents({})

    return {
        "status": "healthy" if redis_ready else "degraded",
        "database_connected": True,
        "total_users": total_users,
        "online_users": online_count,
        "total_calls": total_calls,
    }
