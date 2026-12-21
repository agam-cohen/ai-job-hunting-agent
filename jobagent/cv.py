"""Master CV parsing, job-specific tailoring (Google XYZ), truthfulness guard, and md/docx/pdf rendering."""
from __future__ import annotations

import copy
import io
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)


# ============================================================== model + parser
@dataclass
class Entry:
    title: str
    date: str = ""
    tags: list[str] = field(default_factory=list)
    bullets: list[str] = field(default_factory=list)
    relevance: float = 0.0


@dataclass
class CV:
    name: str
    sections: dict[str, list[Entry]]          # section -> entries (Summary/Skills use one untitled entry)
    order: list[str]

    def section(self, name: str) -> list[Entry]:
        for k, v in self.sections.items():
            if k.lower() == name.lower():
                return v
        return []


def parse_master_cv(text: str) -> CV:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    name, sections, order = "", {}, []
    cur_sec, cur_entry = None, None
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("# ") and not name:
            name = line[2:].strip()
        elif line.startswith("## "):
            cur_sec = line[3:].strip()
            sections[cur_sec], cur_entry = [], None
            order.append(cur_sec)
        elif line.startswith("### ") and cur_sec:
            parts = [p.strip() for p in line[4:].split("|")]
            title, date, tags = parts[0], "", []
            for p in parts[1:]:
                if p.lower().startswith("tags:"):
                    tags = [t.strip().lower() for t in p[5:].split(",") if t.strip()]
                elif p:
                    date = p
            cur_entry = Entry(title=title, date=date, tags=tags)
            sections[cur_sec].append(cur_entry)
        elif line.lstrip().startswith(("- ", "* ")) and cur_sec:
            if cur_entry is None:
                cur_entry = Entry(title="")
                sections[cur_sec].append(cur_entry)
            cur_entry.bullets.append(line.lstrip()[2:].strip())
        elif line.strip() and cur_sec:
            if cur_entry is None:
                cur_entry = Entry(title="")
                sections[cur_sec].append(cur_entry)
            cur_entry.bullets.append(line.strip())  # paragraph text (e.g. Summary)
    return CV(name=name, sections=sections, order=order)


# ============================================================== relevance
def _tokens(s: str) -> set[str]:
    return set(re.findall(r"[a-z][a-z0-9+#/.-]{1,}", s.lower()))


def entry_relevance(entry: Entry, jd_text: str, jd_skill_terms: set[str]) -> float:
    jd = jd_text.lower()
    tag_hits = sum(1 for t in entry.tags if t in jd)
    body = " ".join(entry.bullets).lower()
    skill_hits = sum(1 for t in jd_skill_terms if t in body or t in " ".join(entry.tags))
    overlap = len(_tokens(body) & _tokens(jd)) / (len(_tokens(body)) + 1)
    return tag_hits * 2.0 + skill_hits * 1.5 + overlap * 10


def bullet_relevance(b: str, jd_text: str) -> float:
    return len(_tokens(b) & _tokens(jd_text))


# ============================================================== truthfulness guard
NUM_RX = re.compile(r"\d+(?:[.,]\d+)?")


class TruthGuard:
    """Rejects rewritten bullets that introduce numbers or tools not present in the master CV."""

    def __init__(self, master_text: str, vocab_terms: list[str]):
        clean = re.sub(r"<!--.*?-->", "", master_text, flags=re.S)
        self.master_lower = clean.lower()
        self.master_numbers = set(NUM_RX.findall(clean))
        self.vocab = [t.strip().lower() for t in vocab_terms if t.strip() and len(t.strip()) > 1]

    def check(self, new: str) -> tuple[bool, str]:
        for n in NUM_RX.findall(new):
            if n not in self.master_numbers:
                return False, f"number '{n}' not in master CV"
        low = new.lower()
        for term in self.vocab:
            if re.search(rf"(?<![a-z]){re.escape(term)}(?![a-z])", low) and term not in self.master_lower:
                return False, f"tool/skill '{term}' not in master CV"
        return True, ""


# ============================================================== tailoring
SYSTEM_TAILOR = """You are an expert technical resume writer for Israeli tech companies.
You rewrite resume bullets using Google's XYZ formula: "Accomplished [X] as measured by [Y], by doing [Z]".

ABSOLUTE RULES (truthfulness):
- Use ONLY facts present in the provided bullets. Never invent numbers, metrics, users, percentages, team sizes,
  tools, technologies, employers or outcomes. If a bullet has no metric, write a strong XYZ-style bullet whose
  [Y] is a concrete qualitative outcome already stated (e.g. "so that sensitive values never reach the agent").
- You may reorder clauses, choose stronger verbs, and mirror the job's terminology ONLY where it truthfully
  describes the same thing (e.g. "NER" for named-entity recognition).
- Keep each bullet under 30 words. Start with a past-tense action verb. No first person.
- Keep the same number of bullets per entry or fewer (drop the least relevant one if needed)."""


def tailor_cv(cv: CV, job, match, cfg, llm=None, guard: TruthGuard | None = None) -> tuple[CV, list[str]]:
    """Returns (tailored CV, list of human-readable changes)."""
    t = copy.deepcopy(cv)
    jd = f"{job.title}\n{job.description}"
    jd_terms = set(s.lower() for s in match.matched_skills)
    changes: list[str] = []
    max_proj = int(cfg.s("tailoring.max_projects", 4))
    max_bul = int(cfg.s("tailoring.max_bullets_per_entry", 3))
    max_exp = int(cfg.s("tailoring.max_experience_entries", 2))

    # --- reorder + trim projects / experience by relevance
    for sec_name, cap in (("Projects", max_proj), ("Experience", max_exp)):
        entries = t.section(sec_name)
        if not entries:
            continue
        before = [e.title for e in entries]
        n = len(entries)
        for i, e in enumerate(entries):
            # job relevance + a priority bonus for entries listed earlier in master_cv.md (your strongest first)
            e.relevance = entry_relevance(e, jd, jd_terms) + (n - i) * 1.5
        if sec_name == "Projects":
            entries.sort(key=lambda e: e.relevance, reverse=True)
        # Experience keeps the order you wrote in master_cv.md
        kept = entries[:cap]
        dropped = [e.title for e in entries[cap:]]
        t.sections[_key(t, sec_name)] = kept
        if [e.title for e in kept] != before[:len(kept)]:
            changes.append(f"{sec_name} reordered by relevance: " + " → ".join(_short(e.title) for e in kept))
        if dropped:
            changes.append(f"Dropped to keep one page: {', '.join(_short(d) for d in dropped)}")
        for e in kept:
            if len(e.bullets) > 1:
                e.bullets.sort(key=lambda b: bullet_relevance(b, jd), reverse=True)
            e.bullets = e.bullets[:max_bul]

    # --- skills: put job-relevant items first within each line
    for e in t.section("Skills"):
        new_bullets = []
        for line in e.bullets:
            if ":" in line:
                head, items = line.split(":", 1)
                parts = [p.strip() for p in items.split(",")]
                parts.sort(key=lambda p: -int(any(w in jd.lower() for w in _tokens(p))))
                new_bullets.append(f"{head}: {', '.join(parts)}")
            else:
                new_bullets.append(line)
        e.bullets = new_bullets
    # skill lines with more JD hits move up
    if t.section("Skills"):
        e = t.section("Skills")[0]
        e.bullets.sort(key=lambda l: -sum(1 for w in _tokens(l) if w in jd.lower()))

    # --- LLM XYZ rewrite (optional)
    if llm is not None:
        try:
            changes += _llm_rewrite(t, job, match, llm, guard)
        except Exception as ex:  # never fail the run because of the LLM
            log.warning("LLM rewrite failed for %s: %s", job.title, ex)
            changes.append("XYZ rewrite skipped (LLM error) – master CV bullets used as written")
    else:
        changes.append("Offline mode: bullets kept as written in master CV (add ANTHROPIC_API_KEY for XYZ rewrites)")

    return t, changes


def _llm_rewrite(t: CV, job, match, llm, guard: TruthGuard | None) -> list[str]:
    payload_entries = []
    for sec in ("Projects", "Experience"):
        for i, e in enumerate(t.section(sec)):
            payload_entries.append({"id": f"{sec}:{i}", "title": e.title, "bullets": e.bullets})
    summary = " ".join(t.section("Summary")[0].bullets) if t.section("Summary") else ""
    user = (
        f"JOB TITLE: {job.title}\nCOMPANY: {job.company}\n\nJOB DESCRIPTION:\n{job.description[:6000]}\n\n"
        f"CANDIDATE SUMMARY (rewrite in max 45 words for this job, same facts only):\n{summary}\n\n"
        f"ENTRIES (rewrite every bullet in XYZ form, truthful, tuned to the job's keywords):\n"
        f"{_json(payload_entries)}\n\n"
        'Return: {"summary": "...", "entries": [{"id": "...", "bullets": ["..."]}], '
        '"keywords_emphasized": ["..."]}'
    )
    out = llm.complete_json(SYSTEM_TAILOR, user)
    changes, rewritten, rejected = [], 0, 0
    by_id = {e["id"]: e for e in out.get("entries", []) if isinstance(e, dict) and "id" in e}
    for sec in ("Projects", "Experience"):
        for i, e in enumerate(t.section(sec)):
            new = by_id.get(f"{sec}:{i}", {}).get("bullets") or []
            final = []
            for j, b in enumerate(new[: len(e.bullets)]):
                ok, why = guard.check(b) if guard else (True, "")
                if ok:
                    final.append(b.strip())
                    rewritten += 1
                else:
                    rejected += 1
                    log.info("Guard rejected bullet (%s): %s", why, b)
                    final.append(e.bullets[j] if j < len(e.bullets) else "")
            if final:
                e.bullets = [b for b in final if b]
    new_sum = (out.get("summary") or "").strip()
    if new_sum and t.section("Summary"):
        ok, why = guard.check(new_sum) if guard else (True, "")
        if ok:
            t.section("Summary")[0].bullets = [new_sum]
            changes.append("Summary rewritten for this role")
    changes.append(f"Rewrote {rewritten} bullets in XYZ form" + (f" ({rejected} rewrites rejected by truth-guard, originals kept)" if rejected else ""))
    kws = out.get("keywords_emphasized") or []
    if kws:
        changes.append("Emphasized keywords: " + ", ".join(map(str, kws[:10])))
    return changes


def _key(cv: CV, name: str) -> str:
    for k in cv.sections:
        if k.lower() == name.lower():
            return k
    return name


def _short(s: str) -> str:
    return s.split(":")[0].split("(")[0].strip()[:40]


def _json(o) -> str:
    import json
    return json.dumps(o, ensure_ascii=False, indent=1)


# ============================================================== rendering
def contact_line(profile: dict) -> str:
    c = profile.get("candidate", {})
    parts = [c.get("email"), c.get("phone"), c.get("linkedin"), c.get("github"), c.get("location")]
    return "  |  ".join(p for p in parts if p)


def render_md(cv: CV, profile: dict) -> str:
    out = [f"# {cv.name}", contact_line(profile), ""]
    for sec in cv.order:
        entries = cv.sections.get(sec) or []
        if not entries:
            continue
        out.append(f"## {sec}")
        for e in entries:
            if e.title:
                out.append(f"**{e.title}**" + (f" — *{e.date}*" if e.date else ""))
            if sec.lower() == "summary":
                out.extend(e.bullets)
            else:
                out.extend(f"- {b}" for b in e.bullets)
            out.append("")
    return "\n".join(out).strip() + "\n"


def _md_inline_to_rl(s: str) -> str:
    from xml.sax.saxutils import escape
    return escape(s)


def render_pdf_bytes(cv: CV, profile: dict) -> tuple[bytes, int]:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import HRFlowable, ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm, title=f"{cv.name} - CV", author=cv.name)
    base = "Helvetica"
    st = {
        "name": ParagraphStyle("name", fontName=base + "-Bold", fontSize=18, leading=22, alignment=TA_CENTER),
        "contact": ParagraphStyle("contact", fontName=base, fontSize=9, leading=11, alignment=TA_CENTER,
                                  textColor=colors.HexColor("#333333")),
        "sec": ParagraphStyle("sec", fontName=base + "-Bold", fontSize=11, leading=13, spaceBefore=6,
                              textColor=colors.HexColor("#1F3A5F")),
        "etitle": ParagraphStyle("et", fontName=base + "-Bold", fontSize=10.5, leading=13),
        "date": ParagraphStyle("dt", fontName=base + "-Oblique", fontSize=9.5, leading=13, alignment=2),
        "body": ParagraphStyle("body", fontName=base, fontSize=10, leading=12.6),
    }
    story = [Paragraph(_md_inline_to_rl(cv.name), st["name"]),
             Paragraph(_md_inline_to_rl(contact_line(profile)), st["contact"]), Spacer(1, 4)]
    for sec in cv.order:
        entries = cv.sections.get(sec) or []
        if not entries:
            continue
        story += [Paragraph(sec.upper(), st["sec"]),
                  HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#1F3A5F"), spaceAfter=3)]
        for e in entries:
            if e.title:
                tbl = Table([[Paragraph(_md_inline_to_rl(e.title), st["etitle"]),
                              Paragraph(_md_inline_to_rl(e.date), st["date"])]], colWidths=["78%", "22%"])
                tbl.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                                         ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                                         ("VALIGN", (0, 0), (-1, -1), "TOP")]))
                story.append(tbl)
            if sec.lower() in ("summary",):
                for b in e.bullets:
                    story.append(Paragraph(_md_inline_to_rl(b), st["body"]))
            elif e.bullets:
                story.append(ListFlowable(
                    [ListItem(Paragraph(_md_inline_to_rl(b), st["body"]), leftIndent=10) for b in e.bullets],
                    bulletType="bullet", start="•", leftIndent=10, bulletFontSize=8))
            story.append(Spacer(1, 2))
    pages = {"n": 0}

    def _count(canvas, _doc):
        pages["n"] = canvas.getPageNumber()

    doc.build(story, onFirstPage=_count, onLaterPages=_count)
    return buf.getvalue(), pages["n"]


def fit_one_page(cv: CV, profile: dict) -> tuple[CV, bytes, list[str]]:
    """Drop the least relevant bullets/entries until the PDF is one page. Font size is never reduced."""
    notes = []
    cur = copy.deepcopy(cv)
    for _ in range(25):
        pdf, n = render_pdf_bytes(cur, profile)
        if n <= 1:
            return cur, pdf, notes
        # candidate to drop: last bullet of the lowest-relevance entry with >1 bullet, else last entry
        removed = False
        for sec in ("Experience", "Projects"):
            entries = cur.section(sec)
            multi = [e for e in entries if len(e.bullets) > 1]
            if multi:
                target = min(multi, key=lambda e: e.relevance)
                notes.append(f"Trimmed a bullet from '{_short(target.title)}' to fit one page")
                target.bullets.pop()
                removed = True
                break
        if not removed:
            for sec in ("Experience", "Projects"):
                entries = cur.section(sec)
                if len(entries) > 1:
                    gone = entries.pop()
                    notes.append(f"Removed '{_short(gone.title)}' to fit one page")
                    removed = True
                    break
        if not removed:
            break
    pdf, _ = render_pdf_bytes(cur, profile)
    notes.append("Warning: could not fit on one page")
    return cur, pdf, notes


def render_docx(cv: CV, profile: dict, path: Path):
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

    d = Document()
    for s in d.sections:
        s.left_margin = s.right_margin = Mm(15)
        s.top_margin = s.bottom_margin = Mm(12)
    normal = d.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), "Calibri")
    normal.paragraph_format.space_after = Pt(0)

    p = d.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(cv.name)
    r.bold, r.font.size = True, Pt(18)
    p = d.add_paragraph(contact_line(profile))
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.runs[0].font.size = Pt(9)

    for sec in cv.order:
        entries = cv.sections.get(sec) or []
        if not entries:
            continue
        h = d.add_paragraph()
        h.paragraph_format.space_before = Pt(6)
        hr = h.add_run(sec.upper())
        hr.bold, hr.font.size, hr.font.color.rgb = True, Pt(11), RGBColor(0x1F, 0x3A, 0x5F)
        _bottom_border(h)
        for e in entries:
            if e.title:
                ep = d.add_paragraph()
                er = ep.add_run(e.title)
                er.bold = True
                if e.date:
                    dr = ep.add_run(f"   {e.date}")
                    dr.italic, dr.font.size = True, Pt(9.5)
            for b in e.bullets:
                if sec.lower() == "summary":
                    d.add_paragraph(b)
                else:
                    bp = d.add_paragraph(b, style="List Bullet")
                    bp.paragraph_format.space_after = Pt(0)
    d.save(str(path))


def _bottom_border(paragraph):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    pPr = paragraph._p.get_or_add_pPr()
    bdr = OxmlElement("w:pBdr")
    b = OxmlElement("w:bottom")
    for k, v in (("w:val", "single"), ("w:sz", "6"), ("w:space", "1"), ("w:color", "1F3A5F")):
        b.set(qn(k), v)
    bdr.append(b)
    pPr.append(bdr)


def safe_filename(*parts: str) -> str:
    s = "_".join(parts)
    s = re.sub(r"[^\w\s.-]", "", s, flags=re.U)
    s = re.sub(r"\s+", "-", s.strip())
    return s[:90]
