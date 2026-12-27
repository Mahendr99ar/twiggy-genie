"""All settings come from environment variables, read once at startup."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """Tiny .env reader for local use. Real environment variables win."""
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()

IS_PRODUCTION = os.getenv("ENVIRONMENT", "development") == "production"

JWT_SECRET = os.getenv("JWT_SECRET", "")
if not JWT_SECRET:
    if IS_PRODUCTION:
        raise RuntimeError("Set JWT_SECRET before running in production")
    JWT_SECRET = "local-development-secret-not-for-production"

# Neon gives postgresql://...; SQLAlchemy needs to be told to use the psycopg 3 driver.
DATABASE_URL = os.getenv("DATABASE_URL") or f"sqlite:///{ROOT / 'twiggy.db'}"
DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)
DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
LLM_CHAIN = os.getenv(
    "LLM_CHAIN",
    "gemini:gemini-3.8-flash,gemini:gemini-3.5-flash-lite,"
    "groq:openai/gpt-oss-120b,groq:openai/gpt-oss-20b",
)

PORT = int(os.getenv("PORT", "8000"))
# Genie talks to the MCP server over HTTP, exactly like any outside client does.
MCP_URL = os.getenv("MCP_URL") or f"http://127.0.0.1:{PORT}/mcp"

SIM_SPEED = float(os.getenv("SIM_SPEED", "1"))

TOKEN_DAYS = 60
CONFIRMATION_TTL_SECONDS = 600
HIGH_VALUE_LIMIT = 2000
MAX_QUANTITY = 20
