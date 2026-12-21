"""Loads config/*.json|yaml|md and .env into one Config object."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Config:
    root: Path
    profile: dict
    companies: list[dict]
    settings: dict
    master_cv_text: str
    env: dict = field(default_factory=dict)

    # ---- paths ----
    @property
    def db_path(self) -> Path:
        return self.root / "data" / "jobs.db"

    @property
    def resumes_dir(self) -> Path:
        return self.root / "output" / "resumes"

    @property
    def digests_dir(self) -> Path:
        return self.root / "output" / "digests"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    # ---- helpers ----
    def s(self, dotted: str, default=None):
        """settings lookup: cfg.s('matching.threshold', 70)"""
        cur = self.settings
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def e(self, key: str, default: str = "") -> str:
        v = self.env.get(key)
        return v if v not in (None, "") else default

    @property
    def llm_available(self) -> bool:
        return bool(self.s("llm.enabled", True) and self.e("ANTHROPIC_API_KEY"))


ENV_KEYS = [
    "ANTHROPIC_API_KEY", "LLM_MODEL",
    "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_APP_PASSWORD", "EMAIL_TO",
    "WHATSAPP_PROVIDER", "CALLMEBOT_PHONE", "CALLMEBOT_APIKEY",
    "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_WHATSAPP_FROM", "TWILIO_WHATSAPP_TO",
    "CV_SOURCE_PATH",
]


def load_config(root: Path | None = None) -> Config:
    root = Path(root or os.environ.get("JOBAGENT_ROOT") or ROOT)
    load_dotenv(root / ".env", override=False)
    cfg_dir = root / "config"
    def pick(name: str, example: str) -> Path:
        """Use your personal file if it exists, otherwise the committed example."""
        return cfg_dir / name if (cfg_dir / name).exists() else cfg_dir / example

    profile = json.loads(pick("profile.json", "profile.example.json").read_text(encoding="utf-8"))
    companies = (yaml.safe_load((cfg_dir / "companies.yaml").read_text(encoding="utf-8")) or {}).get("companies", [])
    settings = yaml.safe_load((cfg_dir / "settings.yaml").read_text(encoding="utf-8")) or {}
    master_cv = pick("master_cv.md", "master_cv.example.md").read_text(encoding="utf-8")
    env = {k: os.environ.get(k, "") for k in ENV_KEYS}
    cfg = Config(root=root, profile=profile, companies=companies or [], settings=settings,
                 master_cv_text=master_cv, env=env)
    for d in (cfg.resumes_dir, cfg.digests_dir, cfg.logs_dir, cfg.db_path.parent):
        d.mkdir(parents=True, exist_ok=True)
    return cfg
