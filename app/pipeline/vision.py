"""Anthropic vision client wrapper.

Wraps `anthropic.Anthropic` with helpers for sending one or more images to
Claude vision and parsing structured JSON back.
"""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

from anthropic import Anthropic

from app.config import ANTHROPIC_API_KEY, VISION_MODEL, assert_api_key


def _client() -> Anthropic:
    assert_api_key()
    return Anthropic(api_key=ANTHROPIC_API_KEY)


def _img_block(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    media = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
    data = base64.standard_b64encode(p.read_bytes()).decode()
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": media, "data": data},
    }


def call_vision(
    prompt: str,
    images: list[str | Path],
    *,
    system: str | None = None,
    max_tokens: int = 4096,
    temperature: float = 0.0,
) -> str:
    """Send images + text prompt to Claude vision; return raw text response."""
    blocks: list[dict[str, Any]] = []
    for img in images:
        blocks.append(_img_block(img))
    blocks.append({"type": "text", "text": prompt})

    msg = _client().messages.create(
        model=VISION_MODEL,
        max_tokens=max_tokens,
        temperature=temperature,
        system=system or "You are an expert construction estimator. Be precise and conservative.",
        messages=[{"role": "user", "content": blocks}],
    )
    parts: list[str] = []
    for c in msg.content:
        if hasattr(c, "text"):
            parts.append(c.text)
    return "\n".join(parts)


_JSON_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def parse_json(response: str) -> Any:
    """Extract JSON from a vision response that may include code fences or prose."""
    response = response.strip()
    # try fenced first
    m = _JSON_FENCE.search(response)
    if m:
        return json.loads(m.group(1).strip())
    # try the first { or [ to the matching closer
    for open_c, close_c in (("{", "}"), ("[", "]")):
        i = response.find(open_c)
        if i == -1:
            continue
        # naive but works for non-pathological JSON
        depth = 0
        for j, ch in enumerate(response[i:], start=i):
            if ch == open_c:
                depth += 1
            elif ch == close_c:
                depth -= 1
                if depth == 0:
                    return json.loads(response[i : j + 1])
    # last resort
    return json.loads(response)
