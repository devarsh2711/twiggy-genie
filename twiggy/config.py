"""Settings, read once from the environment (and from a local .env file if there is one)."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.strip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()


def _database_url() -> str:
    url = os.getenv("DATABASE_URL") or f"sqlite:///{ROOT / 'twiggy.db'}"
    # Hosts hand out postgres:// or postgresql://; SQLAlchemy needs to be told which driver to use.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


PORT = int(os.getenv("PORT", "8000"))
DATABASE_URL = _database_url()
# Render sets RENDER_EXTERNAL_URL by itself, so PUBLIC_URL is only needed on other hosts.
PUBLIC_URL = (os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL") or f"http://localhost:{PORT}").rstrip("/")
# Genie is an ordinary MCP client of our own server; it connects over loopback.
INTERNAL_MCP_URL = os.getenv("INTERNAL_MCP_URL", f"http://127.0.0.1:{PORT}/mcp")

LLM_BASE_URL = os.getenv("LLM_BASE_URL", "")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "")  # one model, or several separated by commas, best first
LLM_REASONING = os.getenv("LLM_REASONING", "")  # "low" keeps thinking models quick; empty = not sent
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS") or 12)  # longest silence we accept

HIGH_VALUE_LIMIT = 2000  # rupees; above this the user is asked a second time
CONFIRMATION_TTL_SECONDS = int(os.getenv("CONFIRMATION_TTL_SECONDS", "600"))
MAX_QUANTITY = 50
# Seconds after placing at which the simulator enters each stage.
SIMULATOR_SPEED = float(os.getenv("SIMULATOR_SPEED", "1"))
