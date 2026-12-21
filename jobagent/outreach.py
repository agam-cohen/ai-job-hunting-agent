"""Recruiter note + LinkedIn search links + connection/follow-up drafts.

No LinkedIn automation: this only builds search URLs and ready-to-copy text (LinkedIn ToS-safe).
"""
from __future__ import annotations

import logging
import re
from urllib.parse import quote, quote_plus

from jobagent.models import Job, MatchResult

log = logging.getLogger(__name__)
CONNECT_LIMIT = 200   # LinkedIn free accounts: 200 chars per invitation note


def linkedin_links(job: Job, profile: dict) -> dict:
    co = job.company.split("(")[0].strip()
    uni = profile.get("candidate", {}).get("university", "Ben-Gurion University")
    team_kw = _team_keyword(job)

    def people(q: str) -> str:
        return f"https://www.linkedin.com/search/results/people/?keywords={quote(q)}&origin=GLOBAL_SEARCH_HEADER"

    def google(q: str) -> str:
        return f"https://www.google.com/search?q={quote_plus(q)}"

    return {
        "Recruiters / talent acquisition": people(f"{co} recruiter Israel"),
        f"Team members ({team_kw})": people(f"{co} {team_kw} Israel"),
        "BGU alumni at the company": people(f"{co} {uni}"),
        "Google X-ray (recruiters)": google(f'site:linkedin.com/in "{co}" ("recruiter" OR "talent acquisition") Israel'),
        "Google X-ray (BGU alumni)": google(f'site:linkedin.com/in "{co}" "Ben-Gurion" Israel'),
    }


def _team_keyword(job: Job) -> str:
    t = job.title.lower()
    for kw, label in [("machine learning", "machine learning"), ("ml", "machine learning"), ("ai", "AI"),
                      ("data engineer", "data engineering"), ("data", "data"), ("algorithm", "algorithms"),
                      ("nlp", "NLP"), ("backend", "backend"), ("devops", "devops"), ("security", "security"),
                      ("software", "software engineering")]:
        if kw in t.split() or kw in t:
            return label
    return "engineering"


SYSTEM_OUTREACH = """You write short, natural, specific outreach for a student job seeker in Israel.
Tone: warm, confident, concise, no clichés ("I hope this finds you well", "passionate"), no exaggeration.
Use only facts from the candidate CV. Mention one concrete, relevant project. English."""


def build_outreach(job: Job, match: MatchResult, profile: dict, cv_text: str, llm=None) -> dict:
    links = linkedin_links(job, profile)
    name = profile.get("candidate", {}).get("name", "")
    if llm is not None:
        try:
            user = (f"CANDIDATE: {name}, {profile.get('candidate', {}).get('degree')} at "
                    f"{profile.get('candidate', {}).get('university')}, graduating {profile.get('candidate', {}).get('expected_graduation')}. "
                    f"Availability: {profile.get('targets', {}).get('availability')}\n\nCV:\n{cv_text[:5000]}\n\n"
                    f"JOB: {job.title} at {job.company}\n{job.description[:3500]}\n\nWHY FIT: {match.why_fit}\n\n"
                    'Return {"recruiter_note": "80-120 words for an application form or email to the recruiter, '
                    'ending with availability", "linkedin_connect": "max 190 characters connection request '
                    'to a recruiter/team member, mention the role", "linkedin_followup": "60-90 word follow-up '
                    'message after they accept"}')
            out = llm.complete_json(SYSTEM_OUTREACH, user, max_tokens=800)
            connect = str(out.get("linkedin_connect", "")).strip()
            if len(connect) > CONNECT_LIMIT:
                connect = connect[:CONNECT_LIMIT - 1].rsplit(" ", 1)[0] + "…"
            return {"recruiter_note": str(out.get("recruiter_note", "")).strip(), "linkedin_connect": connect,
                    "linkedin_followup": str(out.get("linkedin_followup", "")).strip(), "links": links}
        except Exception as ex:
            log.warning("LLM outreach failed: %s (using templates)", ex)
    return {**template_outreach(job, match, profile), "links": links}


def template_outreach(job: Job, match: MatchResult, profile: dict) -> dict:
    c = profile.get("candidate", {})
    first = c.get("name", "").split()[0] if c.get("name") else ""
    proj = (match.relevant_entries[0].split(":")[0].split("(")[0].strip()
            if match.relevant_entries else "my distributed search engine project")
    skills = ", ".join(match.matched_skills[:4]) or "Python and data engineering"
    role_kind = "position" if re.search(r"student|intern|junior", job.title, re.I) else ("student position" if match.is_student_role else "role")
    note = (f"Hi, I'm {c.get('name')}, a {c.get('degree')} student at {c.get('university')} "
            f"(graduating July 2027). I'm applying for the {job.title} {role_kind}".rstrip() + f" at {job.company}. "
            f"My most relevant work is {proj}, and the role's core requirements ({skills}) are skills I use in my projects. "
            f"I'd love to bring that hands-on experience to your team. "
            f"I'm available 3-4 days a week during my studies. My tailored CV is attached. Thank you for your time!")
    connect = (f"Hi! I'm a Data Engineering student at BGU applying for {job.title} at {job.company}. "
               f"I'd be glad to connect and hear about the team.")
    if len(connect) > CONNECT_LIMIT:
        connect = f"Hi! BGU Data Engineering student applying for a role at {job.company}. Would be glad to connect."
    follow = (f"Thanks for connecting! I applied for the {job.title} position at {job.company}. "
              f"I've been working on {proj}, which seems close to what the team does. "
              f"If you're open to it, I'd really appreciate 10 minutes to hear what the team looks for, "
              f"or a pointer to the right person. Thanks, {first}")
    return {"recruiter_note": note, "linkedin_connect": connect, "linkedin_followup": follow}
