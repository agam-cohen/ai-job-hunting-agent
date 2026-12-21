"""Builds the daily digest (HTML email, plain text, WhatsApp summary) from DB rows."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape


def _row_to_view(r) -> dict:
    d = dict(r)
    for k, default in (("why_fit", []), ("gaps", []), ("cv_changes", []), ("linkedin_links", {})):
        try:
            d[k] = json.loads(d.get(k) or "null") or default
        except Exception:
            d[k] = default
    d["cv_files"] = [Path(p).name for p in (d.get("cv_pdf_path"), d.get("cv_docx_path"), d.get("cv_md_path")) if p]
    d["score"] = d.get("score") or 0
    return d


def build_digest(cfg, prepared_rows, low_rows, followup_rows, counts, health, n_new, llm_on) -> dict:
    prepared = [_row_to_view(r) for r in prepared_rows][: int(cfg.s("digest.max_jobs", 15))]
    max_att = int(cfg.s("digest.max_attachments", 10)) if cfg.s("digest.attach_files", True) else 0
    attachments = []
    for j in prepared:
        if len(attachments) < max_att and j.get("cv_pdf_path") and Path(j["cv_pdf_path"]).exists():
            attachments.append(j["cv_pdf_path"])
            j["attached"] = True
    low = [_row_to_view(r) for r in low_rows]
    followups = [dict(r) for r in followup_rows]
    env = Environment(loader=FileSystemLoader(str(cfg.root / "templates")), autoescape=select_autoescape(["html", "j2"]))
    ctx = dict(date=datetime.now().strftime("%a %d %b %Y"), prepared=prepared, low=low, followups=followups,
               counts=counts, health=health, n_new=n_new, threshold=cfg.s("matching.threshold", 70),
               n_sources=len(health), n_sources_ok=sum(1 for h in health.values() if h.get("ok")),
               followup_days=cfg.s("digest.followup_after_days", 7), llm=llm_on)
    html = env.get_template("digest.html.j2").render(**ctx)
    subject = (f"[Review before applying] {datetime.now():%d/%m}: {len(prepared)} strong match{'es' if len(prepared) != 1 else ''}"
               + (f" (top: {prepared[0]['company']} {prepared[0]['score']})" if prepared else ""))
    return {"subject": subject, "html": html, "text": _plain(prepared, low, health),
            "whatsapp": _whatsapp(prepared, n_new), "attachments": attachments,
            "job_ids": [j["job_id"] for j in prepared]}


def _plain(prepared, low, health) -> str:
    lines = []
    for j in prepared:
        lines += [f"[{j['score']}] {j['title']} – {j['company']} ({j.get('location') or 'Israel'})", j["url"],
                  "Why: " + " | ".join(j["why_fit"]), "Gaps: " + ", ".join(j["gaps"]),
                  "CV: " + ", ".join(j["cv_files"]), "", "Recruiter note:", j.get("recruiter_note") or "", "",
                  "LinkedIn connect: " + (j.get("linkedin_connect") or ""), "-" * 60]
    if not prepared:
        lines.append("No new high-match roles today.")
    if low:
        lines.append("Below threshold: " + "; ".join(f"{j['title']} ({j['company']}, {j['score']})" for j in low))
    bad = [n for n, h in health.items() if not h.get("ok")]
    if bad:
        lines.append("Sources with errors: " + ", ".join(bad))
    return "\n".join(lines)


def _whatsapp(prepared, n_new) -> str:
    if not prepared:
        return f"Job agent: no new strong matches today ({n_new} new postings checked)."
    head = f"Job agent: {len(prepared)} strong match{'es' if len(prepared) != 1 else ''} today"
    items = [f"\n{i}. *{j['title']}* – {j['company']} ({j['score']}/100)\n{j['url']}"
             for i, j in enumerate(prepared[:6], 1)]
    return head + "".join(items) + "\nFull CVs + recruiter notes in your email."


def save_digest_html(cfg, digest: dict) -> Path:
    p = cfg.digests_dir / f"digest_{datetime.now():%Y-%m-%d_%H%M}.html"
    p.write_text(digest["html"], encoding="utf-8")
    return p
