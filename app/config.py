"""Configuration and constant-time token authentication."""

from __future__ import annotations

import hmac
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
TOKEN_FILE = BASE_DIR / ".bridge_token"
ICON_CACHE_DIR = BASE_DIR / "icon_cache"


def _int_env(name: str, default: int, low: int, high: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError:
        return default
    return max(low, min(high, val))


def load_or_create_token(token_file: Path = TOKEN_FILE) -> str:
    """Return BRIDGE_TOKEN from env or persist a freshly generated token."""
    env_token = os.getenv("BRIDGE_TOKEN", "").strip()
    if env_token:
        return env_token
    if token_file.exists():
        saved = token_file.read_text(encoding="utf-8").strip()
        if saved:
            return saved
    token = secrets.token_urlsafe(24)
    token_file.write_text(token, encoding="utf-8")
    return token


def verify_token(provided: str | None, expected: str) -> bool:
    """Constant-time comparison to prevent timing side-channel attacks."""
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    token: str
    uia_max_depth: int
    uia_max_nodes: int
    uia_poll_interval_ms: int


def get_settings() -> Settings:
    return Settings(
        host=os.getenv("BRIDGE_HOST", "0.0.0.0").strip() or "0.0.0.0",
        port=_int_env("BRIDGE_PORT", 8765, 1024, 65535),
        token=load_or_create_token(),
        uia_max_depth=_int_env("UIA_MAX_DEPTH", 7, 2, 12),
        uia_max_nodes=_int_env("UIA_MAX_NODES", 250, 20, 600),
        uia_poll_interval_ms=_int_env("UIA_POLL_INTERVAL_MS", 600, 200, 5000),
    )
