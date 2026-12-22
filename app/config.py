"""All settings in one place, read from environment variables / .env."""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

# Both providers speak the OpenAI chat-completions format, so one client serves both.
PROVIDERS = {
    "groq": ("https://api.groq.com/openai/v1", "openai/gpt-oss-120b"),
    "ollama": ("http://localhost:11434/v1", "qwen2.5-coder:7b"),
}


@dataclass(frozen=True)
class Settings:
    tickets_file: Path
    db_path: Path
    as_of: str | None
    provider: str
    base_url: str
    model: str
    api_key: str


def load_settings() -> Settings:
    provider = os.getenv("LLM_PROVIDER", "groq").strip().lower()
    if provider not in PROVIDERS:
        raise ValueError(f"LLM_PROVIDER must be one of {list(PROVIDERS)}, got '{provider}'")
    base_url, default_model = PROVIDERS[provider]
    return Settings(
        tickets_file=ROOT / os.getenv("TICKETS_FILE", "data/support_tickets.csv"),
        db_path=ROOT / "data" / "tickets.db",
        as_of=os.getenv("AS_OF") or None,
        provider=provider,
        base_url=os.getenv("LLM_BASE_URL", base_url),
        model=os.getenv("LLM_MODEL") or default_model,
        api_key=os.getenv("GROQ_API_KEY", "").strip(),
    )
