from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

STATUSES = ["New", "Low match", "Prepared", "Applied", "Interview", "Offer", "Rejected", "Archived"]


@dataclass
class Job:
    company: str
    external_id: str
    title: str
    url: str
    location: str = ""
    description: str = ""          # plain text
    posted_at: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def job_id(self) -> str:
        raw = f"{self.company}|{self.external_id}".lower()
        slug = "".join(c for c in self.company.lower() if c.isalnum())[:12]
        return f"{slug}-{hashlib.sha1(raw.encode()).hexdigest()[:10]}"


@dataclass
class MatchResult:
    score: int
    why_fit: list[str]
    gaps: list[str]
    matched_skills: list[str]
    relevant_entries: list[str]
    is_student_role: bool
    method: str = "offline"        # offline | llm | blended
    notes: str = ""


@dataclass
class Tailored:
    cv_md_path: str = ""
    cv_docx_path: str = ""
    cv_pdf_path: str = ""
    changes: list[str] = field(default_factory=list)
    recruiter_note: str = ""
    linkedin_links: dict = field(default_factory=dict)
    linkedin_connect: str = ""
    linkedin_followup: str = ""
