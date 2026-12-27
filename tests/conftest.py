"""Tests run against the real app on a real port, because Genie calls its own MCP server
over HTTP. Set TEST_DATABASE_URL to run the same tests on Postgres."""
import os
import socket
import tempfile
import threading
import time

with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    PORT = probe.getsockname()[1]
os.environ.update({
    "PORT": str(PORT), "MCP_URL": "", "ENVIRONMENT": "development", "SIM_SPEED": "20",
    "GEMINI_API_KEY": "", "GROQ_API_KEY": "",
    "DATABASE_URL": os.getenv("TEST_DATABASE_URL") or f"sqlite:///{tempfile.mkdtemp()}/test.db",
})

import httpx  # noqa: E402
import pytest  # noqa: E402
import uvicorn  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def server():
    running = uvicorn.Server(uvicorn.Config(app, port=PORT, log_level="warning"))
    thread = threading.Thread(target=running.run, daemon=True)
    thread.start()
    while not running.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{PORT}"
    running.should_exit = True
    thread.join(timeout=5)


@pytest.fixture
def http(server):
    with httpx.Client(base_url=server, timeout=30) as client:
        yield client


@pytest.fixture
def new_user(http):
    """new_user(diet='veg', allergens=['soy']) -> headers with a fresh user's token."""
    def make(**profile):
        body = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500, **profile}
        token = http.post("/api/eval/token", json=body).raise_for_status().json()["token"]
        return {"Authorization": f"Bearer {token}"}
    return make
