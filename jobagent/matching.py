"""Match score 0-100 with 'why you fit' + gaps.

Two layers:
  1. Offline scorer (always runs, free, deterministic): weighted skill coverage + role/seniority fit + domain fit.
  2. LLM scorer (if ANTHROPIC_API_KEY): reads the full JD + master CV, returns score, reasons and gaps.
     Final score = llm_weight * llm + (1 - llm_weight) * offline.
"""
from __future__ import annotations

import logging
import re

from jobagent.cv import CV, entry_relevance
from jobagent.models import Job, MatchResult

log = logging.getLogger(__name__)

DOMAIN_TERMS = ["machine learning", "deep learning", "data", "ai ", " ai", "artificial intelligence", "nlp", "llm",
                "software", "python", "backend", "algorithm", "analytics", "pipeline", "cloud", "genai", "research"]
YEARS_RX = re.compile(r"(\d+)\+?\s*(?:-|–|to)?\s*\d*\+?\s*(?:years?|yrs)\b(?:\s+of)?(?:\s+[\w/&-]+){0,5}?\s+experience"
                      r"|(\d+)\+?\s*(?:-|–)?\s*\d*\s*שנות ניסיון|ניסיון של (?:לפחות )?(\d+) שנ", re.I)
OPTIONAL_RX = re.compile(r"advantage|a plus|\bplus\b|preferred|nice to have|bonus|יתרון", re.I)
ADV_DEGREE_RX = re.compile(r"\b(m\.?sc|msc|master'?s?|ph\.?d)\b|תואר שני", re.I)
BSC_RX = re.compile(r"\b(b\.?sc|bsc|bachelor'?s?|b\.?a)\b|תואר ראשון|student|סטודנט", re.I)


WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "a": 1, "an": 1}
REMAIN_PATTERNS = [
    # (regex, unit) unit = months per matched number
    (re.compile(r"(\d+(?:\.\d+)?|one|two|three|four|five|six)\s+(?:full\s+)?(?:academic\s+)?semesters?\s+(?:remaining|left|until|to\s+go|of\s+studies)", re.I), 6),
    (re.compile(r"(\d+(?:\.\d+)?|one|two|three|a)\s+(?:and\s+a\s+half\s+)?(?:full\s+)?(?:academic\s+)?years?\s+(?:remaining|left)", re.I), 12),
    (re.compile(r"(\d+)\s*סמסטרים", re.I), 6),
]
HEB_REMAIN = re.compile(r"יתרת\s+(?:לימודים|תואר)[^\n]{0,25}?(שנתיים|שנה\s+וחצי|שנה|שלוש\s+שנים|(\d+(?:\.\d+)?)\s*(שנים|סמסטרים))")
GRAD_LATER = re.compile(r"graduat\w*\s+(?:date\s+)?(?:of|in|between)?\s*(?:\w+\s+)?(20\d\d)\s+(?:or\s+later|and\s+later|onwards|or\s+after)", re.I)


def remaining_requirement_months(text: str) -> tuple[int, int]:
    """(months of studies the job requires you to still have left, earliest graduation year accepted)."""
    req, grad_min = 0, 0
    for line in re.split(r"[\n•]+", text):
        if OPTIONAL_RX.search(line):
            continue
        for rx, unit in REMAIN_PATTERNS:
            for m in rx.finditer(line):
                n = m.group(1).lower()
                val = float(WORDNUM.get(n, n)) if not n.replace(".", "").isdigit() else float(n)
                if "and a half" in m.group(0).lower():
                    val += 0.5
                req = max(req, int(val * unit))
        h = HEB_REMAIN.search(line)
        if h:
            w = h.group(1)
            if w.startswith("שנתיים"): req = max(req, 24)
            elif "וחצי" in w: req = max(req, 18)
            elif w.startswith("שלוש"): req = max(req, 36)
            elif w.startswith("שנה"): req = max(req, 12)
            elif h.group(2):
                req = max(req, int(float(h.group(2)) * (6 if "סמסטר" in h.group(3) else 12)))
        g = GRAD_LATER.search(line)
        if g:
            grad_min = max(grad_min, int(g.group(1)))
    return req, grad_min


def requirements(text: str) -> tuple[int, bool]:
    """(min required years of experience, advanced degree required) from non-optional lines."""
    years, adv = [], False
    for line in re.split(r"[\n•]+", text):
        if not line.strip() or OPTIONAL_RX.search(line):
            continue
        for m in YEARS_RX.finditer(line):
            y = next((g for g in m.groups() if g), None)
            if y and y.isdigit() and int(y) < 20:
                years.append(int(y))
        if ADV_DEGREE_RX.search(line) and not BSC_RX.search(line):
            adv = True
    return (min(years) if years else 0), adv
STUDENT_RX = re.compile(r"new grad|graduate program|recent graduates?|graduating (?:in|by) 2027|class of 2027|2027 graduat|university graduates?|student position|student job|for students|students? (?:who|with|in their)|internship|\bintern\b|"
                        r"new grad|entry[- ]level|0-1 years|no (?:prior )?experience (?:required|needed)|"
                        r"semesters? (?:left|remaining|until)|years? (?:left|remaining) (?:of|in|until) (?:your |the )?(?:studies|degree)|"
                        r"currently (?:enrolled|pursuing|studying)|degree in progress|סטודנט|יתרת לימודים|ללא ניסיון", re.I)
TITLE_STUDENT_RX = re.compile(r"\bstudent\b|\bintern(?:ship)?\b|\bjunior\b|\bgraduate\b|new grad|entry[- ]level|\b2027\b|early career|university grad|סטודנט|ג'וניור|בוגר", re.I)


def _has(text: str, alias: str) -> bool:
    a = alias.lower()
    if a.strip() != a or not a.replace(" ", "").isalnum():
        return a in text  # aliases with spaces/punctuation: substring
    return re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", text) is not None


class OfflineMatcher:
    def __init__(self, profile: dict, cv: CV):
        self.profile = profile
        self.cv = cv
        self.skills = {k: v for k, v in profile.get("skills", {}).items() if not k.startswith("_")}
        self.gap_terms = profile.get("gap_vocabulary", {}).get("terms", [])
        self.negatives = profile.get("hard_negatives", {}).get("terms", [])
        self.grad_str = profile.get("candidate", {}).get("expected_graduation", "2027-07")

    def grad_year(self) -> int:
        return int(self.grad_str[:4])

    def months_left(self) -> int:
        from datetime import date
        y, m = (int(x) for x in self.grad_str.split("-")[:2])
        t = date.today()
        return max(0, (y - t.year) * 12 + (m - t.month))

    def match(self, job: Job, is_student_title: bool) -> MatchResult:
        text = f" {job.title}\n{job.description} ".lower()
        title = job.title.lower()

        # 1) skills coverage
        matched, matched_w = [], 0.0
        for name, spec in self.skills.items():
            if any(_has(text, a) for a in spec.get("aliases", [name])):
                matched.append(name)
                matched_w += spec.get("weight", 1)
        gaps = sorted({g.strip() for g in self.gap_terms if _has(text, g)})
        gap_w = len(gaps) * 1.5
        coverage = matched_w / (matched_w + gap_w) if (matched_w + gap_w) else 0.3
        breadth = min(1.0, matched_w / 14.0)       # reward jobs touching many of your strengths
        skill_score = 0.6 * coverage + 0.4 * breadth

        # 2) role / seniority fit
        is_student = is_student_title or bool(TITLE_STUDENT_RX.search(job.title)) or bool(STUDENT_RX.search(text))
        min_years, adv_degree = requirements(f"{job.title}\n{job.description}")
        req_left, grad_min = remaining_requirement_months(job.description or "")
        my_left = self.months_left()
        role = 1.0 if is_student else (0.75 if min_years <= 1 else 0.45 if min_years <= 2 else 0.15)

        # 3) domain fit
        dom_hits = sum(1 for d in DOMAIN_TERMS if d in text)
        domain = min(1.0, dom_hits / 5)

        score = 100 * (0.55 * skill_score + 0.30 * role + 0.15 * domain)
        # No work experience yet: required years of experience / an M.Sc. override a "Junior" title.
        too_close_to_graduation = (req_left and req_left > my_left + 2) or (grad_min and grad_min > self.grad_year())
        if min_years >= 2 or adv_degree or too_close_to_graduation:
            score = min(score, 45)
        elif min_years == 1 and not is_student_title:
            score = min(score, 60)
        elif not is_student and min_years >= 1:
            score = min(score, 50)
        neg_hits = [n for n in self.negatives if _has(title, n) or (_has(text, n) and n in ("verilog", "systemverilog", "rtl", "asic"))]
        if neg_hits:
            score -= 25
        score = int(max(0, min(100, round(score))))

        # explanation
        jd_terms = set(m.lower() for m in matched)
        rel = []
        for sec in ("Projects", "Experience"):
            for e in self.cv.section(sec):
                r = entry_relevance(e, text, jd_terms)
                if r > 2:
                    rel.append((r, e.title))
        rel.sort(reverse=True)
        relevant_entries = [t for _, t in rel[:3]]
        why = []
        if matched:
            why.append("Skills overlap: " + ", ".join(matched[:8]))
        if relevant_entries:
            why.append("Most relevant work: " + "; ".join(x.split(":")[0] for x in relevant_entries))
        if is_student:
            why.append("Student/junior-level role, fits your 3-4 days/week availability until July 2027")
        if min_years:
            why.append(f"Requires {min_years}+ years of experience")
        if adv_degree:
            why.append("Requires an advanced degree (M.Sc./Ph.D.)")
        if req_left and req_left > my_left + 2:
            why.append(f"Requires ~{req_left} months of studies remaining; you have ~{my_left} (graduating {self.grad_str})")
        if grad_min and grad_min > self.grad_year():
            why.append(f"Requires graduation in {grad_min} or later; you graduate in {self.grad_year()}")
        if neg_hits:
            why.append("Contains off-target signals: " + ", ".join(neg_hits[:3]))

        self.last_requirements = (min_years, adv_degree or bool(too_close_to_graduation))
        return MatchResult(score=score, why_fit=why, gaps=gaps[:8], matched_skills=matched,
                           relevant_entries=relevant_entries, is_student_role=is_student, method="offline")


SYSTEM_MATCH = """You are a precise technical recruiter in Israel evaluating fit between a candidate and a job.
Be honest and calibrated: 90+ = exceptional fit, 70-89 = strong fit worth applying, 50-69 = partial, <50 = poor.
The score must reflect the realistic chance of getting at least an interview.
Consider: required vs nice-to-have skills, seniority (the candidate is a B.Sc. student graduating July 2027,
available 3-4 days/week now, with NO professional work experience beyond projects, freelance web work and tutoring;
any role that is not explicitly student/intern/junior/graduate, or that requires years of experience, scores below 50),
domain fit (AI/ML/data/software), and Israeli student-role conventions (e.g. "1.5-2 years of studies left").
Only cite candidate evidence that literally appears in the CV."""


def llm_match(llm, job: Job, master_cv_text: str, targets: dict) -> dict:
    cv_clean = re.sub(r"<!--.*?-->", "", master_cv_text, flags=re.S)
    user = (f"CANDIDATE TARGETS: {targets}\n\nCANDIDATE CV:\n{cv_clean}\n\n"
            f"JOB: {job.title} at {job.company} ({job.location})\n{job.description[:7000]}\n\n"
            'Return {"score": int 0-100, "why_fit": [max 4 short bullets citing specific CV projects/skills/coursework], '
            '"gaps": [max 5 missing requirements, most important first], "is_student_role": bool, '
            '"one_line_verdict": "..."}')
    return llm.complete_json(SYSTEM_MATCH, user, max_tokens=900)


def score_job(job: Job, offline: OfflineMatcher, is_student_title: bool, llm=None, cfg=None) -> MatchResult:
    m = offline.match(job, is_student_title)
    if llm is None:
        return m
    try:
        out = llm_match(llm, job, cfg.master_cv_text, cfg.profile.get("targets", {}))
        w = float(cfg.s("matching.llm_weight", 0.8))
        llm_score = int(out.get("score", m.score))
        m.score = int(round(w * llm_score + (1 - w) * m.score))
        m.why_fit = [str(x) for x in (out.get("why_fit") or [])][:4] or m.why_fit
        m.gaps = [str(x) for x in (out.get("gaps") or [])][:5] or m.gaps
        m.is_student_role = bool(out.get("is_student_role", m.is_student_role))
        m.notes = str(out.get("one_line_verdict", ""))
        m.method = "blended"
        yrs, adv = getattr(offline, "last_requirements", (0, False))
        if yrs >= 2 or adv:
            m.score = min(m.score, 45)
        if not m.is_student_role:
            m.score = min(m.score, 55)
            m.why_fit.append("Not a student/junior role: kept below threshold")
    except Exception as ex:
        log.warning("LLM match failed for %s/%s: %s (using offline score)", job.company, job.title, ex)
    return m
