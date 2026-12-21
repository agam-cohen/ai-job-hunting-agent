"""Command line:  python -m jobagent <command>

  run                 full daily pipeline (scrape, score, tailor, notify)
  run --no-notify     same, but only writes output/digests/*.html
  check-scrapers      list what each source returns right now (nothing saved)
  list [--status S]   show tracked jobs
  show <job_id>       full details + recruiter note + LinkedIn drafts
  set-status <job_id> <Status> [--note "..."]   New|Low match|Prepared|Applied|Interview|Offer|Rejected|Archived
  stats               counts per status + last runs
  test-email / test-whatsapp   send a test message
  check-env           show which .env values are set (values hidden)
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from logging.handlers import RotatingFileHandler

from jobagent.config import ENV_KEYS, load_config
from jobagent.models import STATUSES


def _setup_logging(cfg, verbose: bool):
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    fh = RotatingFileHandler(cfg.logs_dir / "agent.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    root.handlers = [sh, fh]
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # Windows console + Hebrew titles
    except Exception:
        pass
    ap = argparse.ArgumentParser(prog="jobagent", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--no-notify", action="store_true")
    r.add_argument("--company", action="append", help="limit to company name (repeatable)")
    r.add_argument("--offline", action="store_true", help="ignore the LLM key for this run")
    c = sub.add_parser("check-scrapers")
    c.add_argument("--company", action="append")
    c.add_argument("--details", action="store_true", help="also fetch the first job's description")
    l = sub.add_parser("list")
    l.add_argument("--status", choices=STATUSES)
    l.add_argument("-n", type=int, default=40)
    s = sub.add_parser("show")
    s.add_argument("job_id")
    ss = sub.add_parser("set-status")
    ss.add_argument("job_id")
    ss.add_argument("status", choices=STATUSES)
    ss.add_argument("--note", default="")
    sub.add_parser("stats")
    sub.add_parser("rescore", help="send New/Low match jobs back for scoring on the next run")
    sub.add_parser("test-email")
    sub.add_parser("test-whatsapp")
    sub.add_parser("check-env")
    args = ap.parse_args(argv)

    cfg = load_config()
    _setup_logging(cfg, args.verbose)

    if args.cmd == "run":
        from jobagent.pipeline import run
        summary = run(cfg, notify=not args.no_notify, only=args.company, llm=None if args.offline else "auto")
        print(json.dumps({k: v for k, v in summary.items()}, indent=2, ensure_ascii=False))
        return 0 if not summary["errors"] else 2

    if args.cmd == "check-scrapers":
        from jobagent.filters import Prefilter
        from jobagent.pipeline import make_fetcher
        from jobagent.scrapers import build_scraper
        f, pre = make_fetcher(cfg), Prefilter(cfg.profile)
        for comp in cfg.companies:
            if args.company and comp["name"].lower() not in [x.lower() for x in args.company]:
                continue
            if not comp.get("enabled", True):
                print(f"-- {comp['name']}: disabled")
                continue
            try:
                sc = build_scraper(comp, f)
                jobs = sc.list_jobs()
                passed = [j for j in jobs if pre.check(j)[0]]
                print(f"OK {comp['name']:<30} {len(jobs):4d} listed, {len(passed):3d} pass prefilter")
                for j in passed[:5]:
                    print(f"     · {j.title}  [{j.location}]  {j.url}")
                if args.details and jobs:
                    j = sc.fetch_details(passed[0] if passed else jobs[0])
                    print(f"     description: {len(j.description)} chars: {j.description[:200]!r}")
            except Exception as ex:
                print(f"XX {comp['name']:<30} {type(ex).__name__}: {str(ex)[:200]}")
        return 0

    from jobagent.db import DB
    db = DB(cfg.db_path)

    if args.cmd == "list":
        for r in db.list(args.status, args.n):
            print(f"{r['job_id']:<24} {str(r['score'] or '-'):>3}  {r['status']:<10} {r['company']:<20} {r['title'][:60]}")
        return 0
    if args.cmd == "show":
        r = db.get(args.job_id)
        if not r:
            print("not found")
            return 1
        d = dict(r)
        d.pop("description", None)
        for k in ("why_fit", "gaps", "cv_changes", "linkedin_links"):
            try:
                d[k] = json.loads(d[k]) if d.get(k) else d.get(k)
            except Exception:
                pass
        print(json.dumps(d, indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "set-status":
        r = db.get(args.job_id)
        if not r:
            print("not found")
            return 1
        db.set_status(r["job_id"], args.status, args.note)
        print(f"{r['job_id']}: {r['status']} → {args.status}")
        return 0
    if args.cmd == "rescore":
        n = db.conn.execute("UPDATE jobs SET status='New', score=NULL WHERE passed_prefilter=1 "
                            "AND status IN ('New','Low match')").rowcount
        db.conn.commit()
        print(f"{n} jobs will be re-scored on the next run")
        return 0
    if args.cmd == "stats":
        print(json.dumps(db.counts_by_status(), indent=2, ensure_ascii=False))
        for r in db.conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 5"):
            print(f"run {r['id']} {r['started_at']} listed={r['n_listed']} new={r['n_new']} "
                  f"scored={r['n_scored']} prepared={r['n_prepared']} notified={r['notified']} err={r['error'] or ''}")
        return 0
    if args.cmd == "test-email":
        from jobagent.notify.senders import send_email
        send_email(cfg, "Job agent: test email", "<p>It works ✅</p>", "It works")
        print("sent")
        return 0
    if args.cmd == "test-whatsapp":
        from jobagent.notify.senders import send_whatsapp
        send_whatsapp(cfg, "Job agent: test message ✅")
        print("sent")
        return 0
    if args.cmd == "check-env":
        for k in ENV_KEYS:
            v = cfg.e(k)
            shown = ("set" if v else "-") if any(x in k for x in ("KEY", "PASSWORD", "TOKEN", "SID")) else (v or "-")
            print(f"{k:<22} {shown}")
        print(f"\nLLM: {'on' if cfg.llm_available else 'off (offline matcher)'}")
        return 0
    return 1
