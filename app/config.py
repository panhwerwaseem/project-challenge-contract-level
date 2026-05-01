"""Central config — env-var driven so no secrets live in code."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
VISION_MODEL = os.getenv("VISION_MODEL", "claude-sonnet-4-5")

UPLOAD_DIR = ROOT / os.getenv("UPLOAD_DIR", "uploads")
OUTPUT_DIR = ROOT / os.getenv("OUTPUT_DIR", "outputs")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

RENDER_DPI = int(os.getenv("RENDER_DPI", "220"))
_max = os.getenv("MAX_PAGES", "").strip()
MAX_PAGES: int | None = int(_max) if _max else None


def assert_api_key() -> None:
    if not ANTHROPIC_API_KEY:
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set. Copy .env.example to .env and fill it in."
        )
