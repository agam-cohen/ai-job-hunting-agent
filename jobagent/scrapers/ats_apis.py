"""Official public job-board APIs: Greenhouse, Lever, Comeet, Eightfold."""
from __future__ import annotations

from urllib.parse import urlencode

from jobagent.models import Job
from jobagent.scrapers.base import Scraper, html_to_text


class GreenhouseScraper(Scraper):
    """https://developers.greenhouse.io/job-board.html"""
    type_name = "greenhouse"

    def list_jobs(self) -> list[Job]:
        board = self.cfg["board"]
        data = self.fetcher.get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true")
        out = []
        for j in data.get("jobs", []):
            out.append(Job(
                company=self.name,
                external_id=str(j.get("id")),
                title=(j.get("title") or "").strip(),
                url=j.get("absolute_url") or "",
                location=(j.get("location") or {}).get("name", ""),
                description=html_to_text(j.get("content") or ""),
                posted_at=j.get("first_published") or j.get("updated_at") or "",
            ))
        return out


class LeverScraper(Scraper):
    """https://github.com/lever/postings-api"""
    type_name = "lever"

    def list_jobs(self) -> list[Job]:
        company = self.cfg["company"]
        data = self.fetcher.get_json(f"https://api.lever.co/v0/postings/{company}?mode=json")
        out = []
        for j in data:
            cats = j.get("categories") or {}
            desc = j.get("descriptionPlain") or html_to_text(j.get("description") or "")
            for lst in j.get("lists") or []:
                desc += "\n\n" + (lst.get("text") or "") + "\n" + html_to_text(lst.get("content") or "")
            out.append(Job(
                company=self.name,
                external_id=str(j.get("id")),
                title=(j.get("text") or "").strip(),
                url=j.get("hostedUrl") or "",
                location=cats.get("location") or ", ".join(cats.get("allLocations") or []),
                description=desc.strip(),
                posted_at=str(j.get("createdAt") or ""),
                extra={"commitment": cats.get("commitment", "")},
            ))
        return out


class ComeetScraper(Scraper):
    """Comeet careers API. company_uid + token are visible in the company's Comeet careers page source."""
    type_name = "comeet"

    def list_jobs(self) -> list[Job]:
        uid, token = self.cfg["company_uid"], self.cfg["token"]
        url = f"https://www.comeet.co/careers-api/2.0/company/{uid}/positions?" + urlencode({"token": token, "details": "true"})
        data = self.fetcher.get_json(url)
        out = []
        for p in data:
            loc = p.get("location") or {}
            desc = "\n\n".join(html_to_text(d.get("value") or "") for d in (p.get("details") or []))
            out.append(Job(
                company=self.name,
                external_id=str(p.get("uid")),
                title=(p.get("name") or "").strip(),
                url=p.get("url_active_page") or p.get("url_comeet_hosted_page") or "",
                location=", ".join(x for x in [loc.get("city"), loc.get("country")] if x),
                description=desc,
                posted_at=p.get("time_updated") or "",
                extra={"employment_type": p.get("employment_type", "")},
            ))
        return out


class EightfoldScraper(Scraper):
    """Eightfold-hosted career sites (Microsoft moved its careers site to Eightfold)."""
    type_name = "eightfold"
    PAGE = 10

    def list_jobs(self) -> list[Job]:
        base, domain = self.cfg["base_url"].rstrip("/"), self.cfg["domain"]
        out, seen = [], set()
        for page in range(int(self.cfg.get("max_pages", 10))):
            q = {"domain": domain, "start": page * self.PAGE, "num": self.PAGE,
                 "location": self.cfg.get("location", ""), "query": self.cfg.get("query", ""),
                 "sort_by": "timestamp"}
            data = self.fetcher.get_json(f"{base}/api/apply/v2/jobs?{urlencode(q)}")
            positions = data.get("positions") or []
            for p in positions:
                pid = str(p.get("id"))
                if pid in seen:
                    continue
                seen.add(pid)
                locs = p.get("locations") or [p.get("location") or ""]
                out.append(Job(
                    company=self.name,
                    external_id=pid,
                    title=(p.get("name") or "").strip(),
                    url=p.get("canonicalPositionUrl") or f"{base}/careers/job/{pid}",
                    location="; ".join(l for l in locs if l),
                    description=html_to_text(p.get("job_description") or ""),
                    posted_at=str(p.get("t_create") or ""),
                    extra={"pid": pid},
                ))
            if len(positions) < self.PAGE:
                break
        return out

    def fetch_details(self, job: Job) -> Job:
        if job.description:
            return job
        base, domain = self.cfg["base_url"].rstrip("/"), self.cfg["domain"]
        try:
            data = self.fetcher.get_json(f"{base}/api/apply/v2/jobs/{job.extra.get('pid', job.external_id)}?domain={domain}")
            job.description = html_to_text(data.get("job_description") or "")
        except Exception:
            pass
        return job
