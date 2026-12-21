"""Minimal Anthropic Messages API client (plain requests, no SDK needed)."""
from __future__ import annotations

import json
import logging
import re

import requests

log = logging.getLogger(__name__)
API_URL = "https://api.anthropic.com/v1/messages"


class LLM:
    def __init__(self, api_key: str, model: str, max_tokens: int = 2500, temperature: float = 0.2):
        self.api_key = api_key
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.calls = 0

    def complete(self, system: str, user: str, max_tokens: int | None = None) -> str:
        self.calls += 1
        r = requests.post(
            API_URL,
            headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": self.model, "max_tokens": max_tokens or self.max_tokens, "temperature": self.temperature,
                  "system": system, "messages": [{"role": "user", "content": user}]},
            timeout=120,
        )
        if r.status_code >= 400:
            raise RuntimeError(f"Anthropic API {r.status_code}: {r.text[:300]}")
        data = r.json()
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")

    def complete_json(self, system: str, user: str, max_tokens: int | None = None) -> dict:
        text = self.complete(system + "\n\nRespond with a single JSON object only. No markdown fences, no prose.",
                             user, max_tokens)
        return parse_json(text)


def parse_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise


def make_llm(cfg) -> LLM | None:
    if not cfg.llm_available:
        return None
    return LLM(cfg.e("ANTHROPIC_API_KEY"), cfg.e("LLM_MODEL", cfg.s("llm.model", "claude-sonnet-5-5")),
               int(cfg.s("llm.max_tokens", 2500)), float(cfg.s("llm.temperature", 0.2)))
