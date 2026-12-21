"""Workday career sites (NVIDIA, Intel, Salesforce, ...).

Uses the same public JSON endpoints the career site itself calls:
  POST https://{host}/wday/cxs/{tenant}/{site}/jobs            -> listing (20 per page)
  GET  https://{host}/wday/cxs/{tenant}/{site}{externalPath}    -> job detail
"""
from __future__ import annotations

import logging

from jobagent.models import Job
from jobagent.scrapers.base import Scraper, html_to_text

log = logging.getLogger(__name__)
PAGE = 20


class WorkdayScraper(Scraper):
    type_name = "workday"

    @property
    def api_base(self) -> str:
        c = self.cfg
        return f"https://{c['host']}/wday/cxs/{c['tenant']}/{c['site']}"

    @property
    def public_base(self) -> str:
        c = self.cfg
        return f"https://{c['host']}/en-US/{c['site']}"

    def list_jobs(self) -> list[Job]:
        jobs: list[Job] = []
        seen: set[str] = set()
        max_pages = int(self.cfg.get("max_pages", 10))
        queries = self.cfg.get("search_texts") or [self.cfg.get("search_text", "")]
        for q in queries:
            self._search(q, max_pages, jobs, seen)
        return jobs

    def _search(self, query, max_pages, jobs, seen):
        for page in range(max_pages):
            payload = {"appliedFacets": self.cfg.get("applied_facets", {}) or {},
                       "limit": PAGE, "offset": page * PAGE,
                       "searchText": query}
            data = self.fetcher.post_json(f"{self.api_base}/jobs", payload)
            postings = data.get("jobPostings") or []
            for p in postings:
                path = p.get("externalPath") or ""
                if not path or path in seen:
                    continue
                seen.add(path)
                bullets = p.get("bulletFields") or []
                ext_id = bullets[0] if bullets else path.rsplit("_", 1)[-1]
                jobs.append(Job(
                    company=self.name,
                    external_id=str(ext_id),
                    title=(p.get("title") or "").strip(),
                    url=f"{self.public_base}{path}",
                    location=p.get("locationsText") or "",
                    posted_at=p.get("postedOn") or "",
                    extra={"externalPath": path},
                ))
            total = data.get("total") or 0
            if len(postings) < PAGE or (total and (page + 1) * PAGE >= total):
                break

    def fetch_details(self, job: Job) -> Job:
        path = job.extra.get("externalPath")
        if not path:
            return job
        data = self.fetcher.get_json(f"{self.api_base}{path}")
        info = data.get("jobPostingInfo") or {}
        job.description = html_to_text(info.get("jobDescription", ""))
        locs = [info.get("location")] + (info.get("additionalLocations") or [])
        job.location = "; ".join(l for l in locs if l) or job.location
        if info.get("externalUrl"):
            job.url = info["externalUrl"]
        if info.get("startDate"):
            job.posted_at = info["startDate"]
        return job
