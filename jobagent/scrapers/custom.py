"""Company-specific / platform-specific sources verified in Dec 2026."""
from __future__ import annotations

import json
import re
from urllib.parse import urlencode

from bs4 import BeautifulSoup

from jobagent.models import Job
from jobagent.scrapers.base import Scraper, html_to_text


def _loc_str(loc) -> str:
    if not loc:
        return ""
    if isinstance(loc, str):
        return loc
    return ", ".join(x for x in [loc.get("city") or loc.get("name"), loc.get("country")] if x)


# --------------------------------------------------------------------- Comeet (no token needed)
class ComeetHostedScraper(Scraper):
    """Comeet's public hosted job page embeds all positions as COMPANY_POSITIONS_DATA.
    Needs only the company slug + uid, e.g. https://www.comeet.com/jobs/cyera/17.008"""
    type_name = "comeet_hosted"

    def list_jobs(self) -> list[Job]:
        slug, uid = self.cfg["slug"], self.cfg["company_uid"]
        page = self.fetcher.get_text(f"https://www.comeet.com/jobs/{slug}/{uid}")
        m = re.search(r"COMPANY_POSITIONS_DATA\s*=\s*(\[.*?\]);\s*\n", page, re.S)
        if not m:
            raise ValueError("COMPANY_POSITIONS_DATA not found on Comeet page")
        out = []
        for p in json.loads(m.group(1)):
            if p.get("is_internal"):
                continue
            out.append(Job(company=self.name, external_id=f"comeet-{p.get('uid')}", title=(p.get("name") or "").strip(),
                           url=p.get("url_active_page") or p.get("url_comeet_hosted_page") or "",
                           location=_loc_str(p.get("location")), posted_at=p.get("time_updated") or "",
                           extra={"hosted": p.get("url_comeet_hosted_page"), "experience_level": p.get("experience_level") or "",
                                  "department": p.get("department") or ""}))
        return out

    def fetch_details(self, job: Job) -> Job:
        url = job.extra.get("hosted") or job.url
        page = self.fetcher.get_text(url)
        m = re.search(r"POSITION_DATA\s*=\s*(\{.*?\});\s*\n", page, re.S)
        text = ""
        if m:
            try:
                p = json.loads(m.group(1))
                text = "\n\n".join(f"{d.get('name', '')}\n{html_to_text(d.get('value') or '')}" for d in p.get("details") or [])
            except Exception:
                pass
        if not text:
            soup = BeautifulSoup(page, "lxml")
            main = soup.find("main") or soup.body or soup
            text = html_to_text(str(main))[:15000]
        lvl = job.extra.get("experience_level")
        job.description = (f"Experience level: {lvl}\n\n" if lvl else "") + text
        return job


# --------------------------------------------------------------------- Next.js sites (monday.com)
class NextDataPositionsScraper(Scraper):
    """Pages that embed their positions list in __NEXT_DATA__ (items with name + uid + location)."""
    type_name = "next_data"

    def list_jobs(self) -> list[Job]:
        page = self.fetcher.get_text(self.cfg["url"])
        soup = BeautifulSoup(page, "lxml")
        tag = soup.find("script", id="__NEXT_DATA__")
        if not tag:
            raise ValueError("__NEXT_DATA__ not found")
        data = json.loads(tag.string or "{}")
        found = []

        def walk(o, depth=0):
            if depth > 16:
                return
            if isinstance(o, list):
                if o and isinstance(o[0], dict) and {"name", "uid"} <= set(o[0]) and "location" in o[0]:
                    found.extend(o)
                    return
                for x in o:
                    walk(x, depth + 1)
            elif isinstance(o, dict):
                for v in o.values():
                    walk(v, depth + 1)
        walk(data)
        tmpl = self.cfg.get("job_url_template", "{uid}")
        out, seen = [], set()
        for p in found:
            uid = str(p.get("uid"))
            if uid in seen:
                continue
            seen.add(uid)
            out.append(Job(company=self.name, external_id=uid, title=(p.get("name") or "").strip(),
                           url=tmpl.format(uid=uid), location=_loc_str(p.get("location")),
                           extra={"department": p.get("department") or ""}))
        return out

    def fetch_details(self, job: Job) -> Job:
        page = self.fetcher.get_text(job.url)
        soup = BeautifulSoup(page, "lxml")
        for s in soup.find_all("script", type="application/ld+json"):
            try:
                d = json.loads(s.string or "")
                if isinstance(d, dict) and d.get("@type") == "JobPosting":
                    job.description = html_to_text(d.get("description", ""))
                    return job
            except Exception:
                pass
        main = soup.find("main") or soup.body or soup
        job.description = html_to_text(str(main))[:15000]
        return job


# --------------------------------------------------------------------- Amazon
class AmazonScraper(Scraper):
    """amazon.jobs public search JSON."""
    type_name = "amazon"

    def list_jobs(self) -> list[Job]:
        out, seen = [], set()
        for q in self.cfg.get("queries", [""]):
            for page in range(int(self.cfg.get("max_pages", 5))):
                params = {"country": self.cfg.get("country", "ISR"), "result_limit": 100, "offset": page * 100,
                          "base_query": q, "sort": "recent"}
                data = self.fetcher.get_json("https://www.amazon.jobs/en/search.json?" + urlencode(params))
                jobs = data.get("jobs") or []
                for j in jobs:
                    jid = str(j.get("id_icims") or j.get("id"))
                    if jid in seen:
                        continue
                    seen.add(jid)
                    pref = html_to_text(j.get("preferred_qualifications") or "")
                    pref = "\n".join(f"{l} (preferred - advantage)" for l in pref.splitlines() if l.strip())
                    desc = "\n\n".join([html_to_text(j.get("description") or ""),
                                         "Basic qualifications:\n" + html_to_text(j.get("basic_qualifications") or ""),
                                         "Preferred qualifications:\n" + pref])
                    if j.get("is_intern") or j.get("university_job"):
                        desc = "Internship / university (student) position.\n\n" + desc
                    locs = [j.get("normalized_location") or j.get("location") or ""]
                    for x in j.get("locations") or []:
                        try:
                            x = json.loads(x) if isinstance(x, str) else x
                            locs.append(x.get("normalizedLocation") or x.get("location") or "")
                        except Exception:
                            pass
                    title = (j.get("title") or "").strip()
                    for city in ("Tel Aviv", "Tel-Aviv", "Herzliya", "Jerusalem", "Petah Tikva", "Haifa"):
                        if city.lower() in title.lower():
                            locs.append(f"{city}, ISR")
                    out.append(Job(company=self.name, external_id=jid, title=title,
                                   url="https://www.amazon.jobs" + (j.get("job_path") or ""),
                                   location="; ".join(dict.fromkeys(l for l in locs if l)),
                                   description=desc, posted_at=j.get("posted_date") or ""))
                if len(jobs) < 100:
                    break
        return out


# --------------------------------------------------------------------- Microsoft (Eightfold "pcsx")
class MicrosoftScraper(Scraper):
    type_name = "microsoft"
    BASE = "https://apply.careers.microsoft.com"

    def list_jobs(self) -> list[Job]:
        out, seen = [], set()
        for q in self.cfg.get("queries", [""]):
            for page in range(int(self.cfg.get("max_pages", 10))):
                params = {"domain": "microsoft.com", "query": q, "location": self.cfg.get("location", "Israel"),
                          "start": page * 10}
                data = (self.fetcher.get_json(f"{self.BASE}/api/pcsx/search?" + urlencode(params)) or {}).get("data") or {}
                pos = data.get("positions") or []
                for p in pos:
                    pid = str(p.get("id"))
                    if pid in seen:
                        continue
                    seen.add(pid)
                    out.append(Job(company=self.name, external_id=pid, title=(p.get("name") or "").strip(),
                                   url=self.BASE + (p.get("positionUrl") or f"/careers/job/{pid}"),
                                   location="; ".join(p.get("locations") or []), extra={"pid": pid}))
                if len(pos) < 10:
                    break
        return out

    def fetch_details(self, job: Job) -> Job:
        d = (self.fetcher.get_json(f"{self.BASE}/api/pcsx/position_details?" + urlencode(
            {"position_id": job.extra.get("pid", job.external_id), "domain": "microsoft.com", "hl": "en"})) or {}).get("data") or {}
        job.description = html_to_text(d.get("jobDescription") or "")
        return job


# --------------------------------------------------------------------- Elbit Systems
class ElbitScraper(Scraper):
    """elbitsystemscareer.com publishes every job in one JSON file (with region: North/Center/Shfela/South/...)."""
    type_name = "elbit"

    def list_jobs(self) -> list[Job]:
        data = self.fetcher.get_json("https://elbitsystemscareer.com/cron/jobs.json")
        out = []
        for j in data:
            area = j.get("area") or ""
            desc = "\n\n".join(html_to_text(j.get(k) or "") for k in ("description", "requirements", "skills"))
            out.append(Job(company=self.name, external_id=str(j.get("jobId")), title=(j.get("jobTitle") or "").strip(),
                           url=f"https://elbitsystemscareer.com/job/?jid={j.get('jobId')}",
                           location=f"{area} region, Israel" if area else "Israel",
                           description=desc, posted_at=j.get("openDate") or "",
                           extra={"division": j.get("employerName") or ""}))
        return out


# --------------------------------------------------------------------- Rafael
class RafaelScraper(Scraper):
    """career.rafael.co.il internal JSON API. jt=2 means student position; site names come from the homepage."""
    type_name = "rafael"
    BASE = "https://career.rafael.co.il"

    def list_jobs(self) -> list[Job]:
        sites = {}
        try:
            home = self.fetcher.get_text(self.BASE + "/")
            m = re.search(r"var areas_sites\s*=\s*(\[.*?\]);", home, re.S)
            if m:
                sites = {s["id"]: s["tl"] for s in json.loads(m.group(1))}
        except Exception:
            pass
        data = (self.fetcher.get_json(self.BASE + "/api/jobs") or {}).get("data") or []
        out = []
        for j in data:
            locs = [f"{sites.get(a, f'site {a}')}, Israel" for a in (j.get("ar") or [])]
            out.append(Job(company=self.name, external_id=str(j.get("id")), title=(j.get("tl") or "").strip(),
                           url=f"{self.BASE}/job/{j.get('id')}", location="; ".join(locs) or "Israel",
                           extra={"student": 2 in (j.get("jt") or [])}))
        return out

    def fetch_details(self, job: Job) -> Job:
        d = (self.fetcher.get_json(f"{self.BASE}/api/job/{job.external_id}") or {}).get("data") or {}
        text = html_to_text(d.get("description") or "")
        if d.get("isJobStudent") or job.extra.get("student"):
            text = "משרת סטודנט (student position).\n\n" + text
        job.description = text
        return job
