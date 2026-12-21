"""Generic fallback for career sites without a public API.

Fetches server-rendered listing pages and collects links matching `link_regex`
(first capture group = job id). Optionally fetches each job page for the description.
Reads JSON-LD JobPosting blocks on detail pages when present (many sites embed them for Google Jobs).
"""
from __future__ import annotations

import json
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from jobagent.models import Job
from jobagent.scrapers.base import Scraper, html_to_text


class HtmlLinksScraper(Scraper):
    type_name = "html_links"

    def list_jobs(self) -> list[Job]:
        rx = re.compile(self.cfg["link_regex"])
        base = self.cfg.get("base_url", "")
        out: dict[str, Job] = {}
        for list_url in self.cfg.get("list_urls", []):
            page = self.fetcher.get_text(list_url)
            soup = BeautifulSoup(page, "lxml")
            for a in soup.find_all("a", href=True):
                href = a["href"]
                m = rx.search(href)
                if not m:
                    continue
                jid = m.group(1)
                if jid in out:
                    continue
                title = " ".join(a.get_text(" ", strip=True).split())
                if not title:
                    # title may sit in a heading near the link
                    h = a.find(["h2", "h3", "h4", "span"])
                    title = h.get_text(" ", strip=True) if h else ""
                out[jid] = Job(company=self.name, external_id=jid, title=title[:200],
                               url=urljoin(base or list_url, href),
                               location=self.cfg.get("default_location", ""))
        return list(out.values())

    def fetch_details(self, job: Job) -> Job:
        if not self.cfg.get("fetch_details", True):
            return job
        page = self.fetcher.get_text(job.url)
        soup = BeautifulSoup(page, "lxml")
        # 1) JSON-LD JobPosting
        for s in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(s.string or "")
            except Exception:
                continue
            for d in (data if isinstance(data, list) else [data]):
                if isinstance(d, dict) and d.get("@type") == "JobPosting":
                    job.description = html_to_text(d.get("description", ""))
                    job.title = d.get("title") or job.title
                    loc = d.get("jobLocation")
                    locs = loc if isinstance(loc, list) else [loc] if loc else []
                    names = []
                    for l in locs:
                        addr = (l or {}).get("address") or {}
                        names.append(", ".join(x for x in [addr.get("addressLocality"), addr.get("addressCountry")
                                                           if isinstance(addr.get("addressCountry"), str) else ""] if x))
                    if any(names):
                        job.location = "; ".join(n for n in names if n)
                    job.posted_at = d.get("datePosted") or job.posted_at
                    return job
        # 2) fallback: main/article text
        main = soup.find("main") or soup.find("article") or soup.body or soup
        job.description = html_to_text(str(main))[:15000]
        if not job.title:
            h1 = soup.find("h1")
            job.title = h1.get_text(" ", strip=True) if h1 else job.title
        return job
