"""Serve the real Campuslink ASGI app for the browser end-to-end run.

The app is backend/server.py exactly as deployed, served by uvicorn on
127.0.0.1:8001 (the port the React build uses by default). Only the
infrastructure is swapped for local stand-ins, as in the pytest suite:
MongoDB is an in-memory mongomock_motor client, Redis is server.py's
in-memory fallback, and third-party keys are blank. Two demo students are
seeded with known passwords.
"""
import asyncio
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend" / "tests"))
from _env import load_server  # noqa: E402

server = load_server()
from mongomock_motor import AsyncMongoMockClient  # noqa: E402
import uvicorn  # noqa: E402

DEMO_PASSWORD = "DemoPass123!"
DEMO_USERS = [
    ("asha@iiitl.ac.in", "Asha Verma", ["Coding", "Music"]),
    ("bilal@iitb.ac.in", "Bilal Khan", ["Coding", "Startups"]),
]

mongo = AsyncMongoMockClient()
server.AsyncIOMotorClient = lambda *args, **kwargs: mongo


async def seed():
    for email, name, interests in DEMO_USERS:
        await server.db.users.insert_one({
            "user_id": f"user_{email.split('@')[0]}",
            "email": email,
            "password_hash": server.hash_password(DEMO_PASSWORD),
            "name": name,
            "college": server.get_college_from_email(email),
            "email_verified": True,
            "interests": interests,
            "looking_for": ["friends"],
            "bio": "",
            "online": False,
            "created_at": server.utcnow(),
        })


def main():
    uv = uvicorn.Server(uvicorn.Config(server.socket_app, host="127.0.0.1", port=8001, log_level="warning"))
    thread = threading.Thread(target=uv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not uv.started:
        if time.monotonic() > deadline or not thread.is_alive():
            raise SystemExit("uvicorn did not start")
        time.sleep(0.05)
    asyncio.run(seed())
    print("backend ready", flush=True)
    thread.join()


if __name__ == "__main__":
    main()
