import pytest
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient

from _env import load_server, reset_in_memory_state

server = load_server()


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch):
    """Give every test an empty in-memory MongoDB and empty in-memory queues."""
    mongo = AsyncMongoMockClient()
    monkeypatch.setattr(server, "client", mongo)
    monkeypatch.setattr(server, "db", mongo[server.DB_NAME])
    monkeypatch.setattr(server, "APP_ENV", "development")
    reset_in_memory_state(server)
    yield
    reset_in_memory_state(server)


@pytest.fixture
def api(monkeypatch):
    """TestClient over the real ASGI entrypoint (`server.socket_app`, the Socket.IO
    wrapper uvicorn serves). Entering the context runs the real FastAPI
    lifespan: config validation, index creation and admin seeding, against an
    in-memory Motor client instead of MongoDB Atlas."""
    mongo = AsyncMongoMockClient()
    monkeypatch.setattr(server, "AsyncIOMotorClient", lambda *args, **kwargs: mongo)
    with TestClient(server.socket_app) as client:
        yield client


@pytest.fixture(scope="session")
def redis_url():
    from _env import start_local_redis

    process, url_or_reason = start_local_redis()
    if process is None:
        pytest.skip(f"Redis-backed tests skipped: {url_or_reason}")
    yield url_or_reason
    process.terminate()
    process.wait(timeout=10)


@pytest.fixture
def live_server(monkeypatch):
    """Serve the real ASGI app (`server.socket_app`) with uvicorn on a free loopback
    port in a background thread, with the real lifespan and an in-memory
    Motor client. Yields the base URL."""
    import socket
    import threading
    import time

    import uvicorn

    mongo = AsyncMongoMockClient()
    monkeypatch.setattr(server, "AsyncIOMotorClient", lambda *args, **kwargs: mongo)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    uvicorn_server = uvicorn.Server(
        uvicorn.Config(server.socket_app, host="127.0.0.1", port=port, log_level="warning", loop="asyncio")
    )
    thread = threading.Thread(target=uvicorn_server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not uvicorn_server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            raise RuntimeError("uvicorn did not start")
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    uvicorn_server.should_exit = True
    thread.join(timeout=15)
