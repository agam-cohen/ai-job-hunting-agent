"""Daily run: scrape → dedupe → prefilter → score → tailor + outreach → digest → notify."""
from __future__ import annotations

import logging
import shutil
from datetime import datetime, timedelta

from jobagent.cv import TruthGuard, fit_one_page, parse_master_cv, render_docx, render_md, safe_filename, tailor_cv
from jobagent.db import DB
from jobagent.filters import Prefilter
from jobagent.http import Fetcher
from jobagent.llm import make_llm
from jobagent.matching import OfflineMatcher, score_job
from jobagent.models import Tailored
from jobagent.notify.digest import build_digest, save_digest_html
from jobagent.notify.senders import send_email, send_whatsapp
from jobagent.outreach import build_outreach
from jobagent.scrapers import build_scraper

log = logging.getLogger("jobagent")


def make_fetcher(cfg):
    return Fetcher(cfg.s("http.user_agent", "Mozilla/5.0"), float(cfg.s("http.timeout_seconds", 25)),
                   float(cfg.s("http.delay_between_requests", 1.0)))


def run(cfg, fetcher=None, notify: bool = True, only: list[str] | None = None, llm="auto") -> dict:
    fetcher = fetcher or make_fetcher(cfg)
    db = DB(cfg.db_path)
    run_id = db.start_run()
    started = datetime.now().astimezone()
    llm = make_llm(cfg) if llm == "auto" else llm
    log.info("Run %s started (LLM: %s)", run_id, "on" if llm else "off – offline scoring")

    cv = parse_master_cv(cfg.master_cv_text)
    pre = Prefilter(cfg.profile)
    matcher = OfflineMatcher(cfg.profile, cv)
    vocab = cfg.profile.get("gap_vocabulary", {}).get("terms", []) + [
        a for s in cfg.profile.get("skills", {}).values() if isinstance(s, dict) for a in s.get("aliases", [])]
    guard = TruthGuard(cfg.master_cv_text, vocab)
    threshold = int(cfg.s("matching.threshold", 70))
    max_scored = int(cfg.s("matching.max_scored_per_run", 40))

    health, n_listed, n_new, candidates = {}, 0, 0, []
    for c in cfg.companies:
        if not c.get("enabled", True) or (only and c["name"].lower() not in [o.lower() for o in only]):
            continue
        try:
            scraper = build_scraper(c, fetcher)
            jobs = scraper.list_jobs()
            fb = getattr(scraper, "failed_boards", [])
            health[c["name"]] = {"ok": True, "count": len(jobs), "error": (f"boards not found: {', '.join(fb)}" if fb else "")}
            n_listed += len(jobs)
            for job in jobs:
                if db.is_seen(job):
                    db.touch(job)
                    row = db.get(job.job_id)
                    if row and row["status"] == "New" and row["passed_prefilter"]:
                        candidates.append((scraper, job))   # retry jobs a previous run failed to finish
                    continue
                n_new += 1
                ok, reason = pre.check(job)
                db.insert_job(job, passed_prefilter=ok, status="New" if ok else "Archived")
                if ok:
                    candidates.append((scraper, job))
            db.commit()
            log.info("%-28s %4d listed", c["name"], len(jobs))
        except Exception as ex:
            msg = f"{type(ex).__name__}: {str(ex)[:160]}"
            health[c["name"]] = {"ok": False, "count": 0, "error": msg}
            log.error("%s failed: %s", c["name"], msg)

    # student roles first so the LLM budget goes to the most relevant postings
    candidates.sort(key=lambda sj: not pre.is_student_title(sj[1].title))
    n_scored = n_prepared = 0
    for scraper, job in candidates:
        try:
            if not job.description:
                scraper.fetch_details(job)
                db.update_description(job)
            ok, reason = pre.check(job)  # re-check with the full location
            if not ok:
                db.set_status(job.job_id, "Archived", f"prefilter after details: {reason}")
                continue
            use_llm = llm if n_scored < max_scored else None
            m = score_job(job, matcher, pre.is_student_title(job.title), use_llm, cfg)
            n_scored += 1
            db.save_match(job.job_id, m)
            if cfg.s("matching.student_or_junior_only", True) and not m.is_student_role:
                m.score = min(m.score, threshold - 1)
                db.save_match(job.job_id, m)
            if m.score < threshold:
                db.set_status(job.job_id, "Low match")
                continue
            t = prepare_application(cfg, cv, job, m, use_llm, guard)
            db.save_tailored(job.job_id, t)
            db.set_status(job.job_id, "Prepared")
            n_prepared += 1
            log.info("Prepared %s – %s (%d)", job.company, job.title, m.score)
        except Exception as ex:
            log.exception("Failed processing %s / %s: %s", job.company, job.title, ex)
        db.commit()

    # digest
    digest = build_digest(
        cfg, db.pending_digest(),
        db.low_matches_since((started - timedelta(minutes=1)).isoformat(timespec="seconds"),
                             int(cfg.s("digest.include_low_matches", 5))),
        db.followups_due(int(cfg.s("digest.followup_after_days", 7))),
        db.counts_by_status(), health, n_new, bool(llm))
    html_path = save_digest_html(cfg, digest)
    notified, notify_errors = False, []
    if notify and (digest["job_ids"] or cfg.s("digest.send_when_empty", True)):
        if cfg.s("notifications.email", True):
            try:
                send_email(cfg, digest["subject"], digest["html"], digest["text"], digest["attachments"])
                notified = True
            except Exception as ex:
                notify_errors.append(f"email: {ex}")
                log.error("Email failed: %s", ex)
        wa_ready = (cfg.e("WHATSAPP_PROVIDER", "none").lower() == "callmebot" and cfg.e("CALLMEBOT_APIKEY")) or \
                   (cfg.e("WHATSAPP_PROVIDER", "none").lower() == "twilio" and cfg.e("TWILIO_AUTH_TOKEN"))
        if cfg.s("notifications.whatsapp", False) and wa_ready:
            try:
                send_whatsapp(cfg, digest["whatsapp"])
                notified = True
            except Exception as ex:
                notify_errors.append(f"whatsapp: {ex}")
                log.error("WhatsApp failed: %s", ex)
        if notified:
            db.mark_notified(digest["job_ids"])

    db.finish_run(run_id, n_listed=n_listed, n_new=n_new, n_scored=n_scored, n_prepared=n_prepared,
                  source_health=health, notified=int(notified), error="; ".join(notify_errors) or None)
    db.close()
    summary = dict(run_id=run_id, listed=n_listed, new=n_new, scored=n_scored, prepared=n_prepared,
                   notified=notified, digest_html=str(html_path), health=health, errors=notify_errors,
                   llm_calls=getattr(llm, "calls", 0))
    log.info("Run done: %s", {k: v for k, v in summary.items() if k != "health"})
    return summary


def prepare_application(cfg, cv, job, m, llm, guard) -> Tailored:
    tailored, changes = tailor_cv(cv, job, m, cfg, llm, guard)
    try:
        tailored, pdf_bytes, fit_notes = fit_one_page(tailored, cfg.profile)
        changes += fit_notes
    except Exception as ex:
        log.error("PDF rendering unavailable (%s) - writing DOCX/MD only", ex)
        pdf_bytes = None
    stem = safe_filename(job.company, job.title)
    folder = cfg.resumes_dir
    out = Tailored(changes=changes)
    md_path = folder / f"{stem}.md"
    md_path.write_text(render_md(tailored, cfg.profile), encoding="utf-8")
    out.cv_md_path = str(md_path)
    fmts = cfg.s("tailoring.formats", ["md", "docx", "pdf"])
    if "pdf" in fmts and pdf_bytes:
        p = folder / f"{stem}.pdf"
        p.write_bytes(pdf_bytes)
        out.cv_pdf_path = str(p)
    if "docx" in fmts:
        p = folder / f"{stem}.docx"
        try:
            render_docx(tailored, cfg.profile, p)
            out.cv_docx_path = str(p)
        except Exception as ex:
            log.warning("DOCX render failed: %s", ex)
    o = build_outreach(job, m, cfg.profile, cfg.master_cv_text, llm)
    out.recruiter_note, out.linkedin_connect, out.linkedin_followup = o["recruiter_note"], o["linkedin_connect"], o["linkedin_followup"]
    out.linkedin_links = o["links"]
    return out
