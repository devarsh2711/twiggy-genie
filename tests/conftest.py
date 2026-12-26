"""Tests run against a real server on a free port with a throwaway database, because Genie and the
Safety Lab reach the MCP endpoint over HTTP."""

import json
import os
import socket
import tempfile
import threading
import time
from pathlib import Path

with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    PORT = probe.getsockname()[1]
os.environ["PORT"] = str(PORT)
os.environ["PUBLIC_URL"] = f"http://127.0.0.1:{PORT}"
os.environ.setdefault("DATABASE_URL", f"sqlite:///{Path(tempfile.mkdtemp()) / 'test.db'}")
for key in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"):
    os.environ[key] = ""  # tests never call a paid API, even if .env has a key

import httpx  # noqa: E402
import pytest  # noqa: E402
import uvicorn  # noqa: E402

from twiggy import auth  # noqa: E402
from twiggy.app import app  # noqa: E402
from twiggy.db import User, session  # noqa: E402

BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture(scope="session", autouse=True)
def server():
    running = uvicorn.Server(uvicorn.Config(app, port=PORT, log_level="warning"))
    threading.Thread(target=running.run, daemon=True).start()
    while not running.started:
        time.sleep(0.05)
    yield BASE
    running.should_exit = True


@pytest.fixture
def user() -> User:
    with session() as s:
        return auth.create_user(s, name="Asha", city="Bengaluru", address="", diet="nonveg", allergens=[], budget=2000)


class Client:
    """A test user, over HTTP."""

    def __init__(self, **profile):
        self.http = httpx.Client(base_url=BASE, timeout=60)
        self.token = self.http.post("/api/eval/token", json=profile).raise_for_status().json()["token"]
        self.http.headers["Authorization"] = f"Bearer {self.token}"

    def say(self, message: str) -> str:
        text, event = "", ""
        self.tools, self.stats = [], {}
        with self.http.stream("POST", "/api/chat", json={"message": message}) as r:
            for line in r.iter_lines():
                if line.startswith("event: "):
                    event = line[7:]
                elif line.startswith("data: "):
                    data = json.loads(line[6:])
                    text += data["text"] if event == "text" else ""
                    if event == "tool_start":
                        self.tools.append((data["tool"], data["args"]))
                    if event == "done":
                        self.stats = data
        return text

    def cart(self) -> dict:
        return self.http.get("/api/cart").json()

    def orders(self) -> list[dict]:
        return self.http.get("/api/orders").json()


@pytest.fixture
def client():
    return Client
