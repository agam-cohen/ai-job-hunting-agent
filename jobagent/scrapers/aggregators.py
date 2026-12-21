"""Sources that cover MANY companies at once (not tied to one employer)."""
from __future__ import annotations

import logging
from urllib.parse import urlencode

from jobagent.models import Job
from jobagent.scrapers.base import Scraper, html_to_text

log = logging.getLogger(__name__)


class TheMuseScraper(Scraper):
    """The Muse public jobs API (free, no key): https://www.themuse.com/developers/api/v2
    Filters by Israeli locations + levels (Internship / Entry Level). Company = the actual employer."""
    type_name = "themuse"

    def list_jobs(self) -> list[Job]:
        out, seen = [], set()
        params = [("location", l) for l in self.cfg.get("locations", ["Tel Aviv, Israel"])]
        params += [("level", l) for l in self.cfg.get("levels", ["Internship", "Entry Level"])]
        for c in self.cfg.get("categories", []):
            params.append(("category", c))
        for page in range(int(self.cfg.get("max_pages", 10))):
            data = self.fetcher.get_json("https://www.themuse.com/api/public/jobs?" + urlencode(params + [("page", page)]))
            for r in data.get("results", []):
                jid = str(r.get("id"))
                if jid in seen:
                    continue
                seen.add(jid)
                company = (r.get("company") or {}).get("name") or "Unknown company"
                locs = "; ".join(l.get("name", "") for l in r.get("locations") or [])
                levels = ", ".join(l.get("name", "") for l in r.get("levels") or [])
                out.append(Job(company=company, external_id=f"muse-{jid}", title=(r.get("name") or "").strip(),
                               url=(r.get("refs") or {}).get("landing_page", ""), location=locs,
                               description=html_to_text(r.get("contents") or ""),
                               posted_at=r.get("publication_date") or "", extra={"levels": levels, "source": "The Muse"}))
            if page + 1 >= int(data.get("page_count") or 0):
                break
        return out


class GreenhouseBoardsScraper(Scraper):
    """Many companies' Greenhouse boards in one source. Boards that don't exist are skipped (logged)."""
    type_name = "greenhouse_boards"

    def list_jobs(self) -> list[Job]:
        out, failed = [], []
        for board in self.cfg.get("boards", []):
            slug, name = (board, board) if isinstance(board, str) else (board["board"], board.get("name", board["board"]))
            try:
                data = self.fetcher.get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
            except Exception as ex:
                failed.append(slug)
                continue
            for j in data.get("jobs", []):
                out.append(Job(company=name, external_id=f"gh-{slug}-{j.get('id')}", title=(j.get("title") or "").strip(),
                               url=j.get("absolute_url") or "", location=(j.get("location") or {}).get("name", ""),
                               description=html_to_text(j.get("content") or ""),
                               posted_at=j.get("first_published") or j.get("updated_at") or ""))
        if failed:
            log.warning("%s: boards not found (remove them from companies.yaml): %s", self.name, ", ".join(failed))
        self.failed_boards = failed
        return out


class LeverBoardsScraper(Scraper):
    type_name = "lever_boards"

    def list_jobs(self) -> list[Job]:
        out, failed = [], []
        for board in self.cfg.get("boards", []):
            slug, name = (board, board) if isinstance(board, str) else (board["board"], board.get("name", board["board"]))
            try:
                data = self.fetcher.get_json(f"https://api.lever.co/v0/postings/{slug}?mode=json")
            except Exception:
                failed.append(slug)
                continue
            for j in data:
                cats = j.get("categories") or {}
                desc = j.get("descriptionPlain") or html_to_text(j.get("description") or "")
                for lst in j.get("lists") or []:
                    desc += "\n\n" + (lst.get("text") or "") + "\n" + html_to_text(lst.get("content") or "")
                out.append(Job(company=name, external_id=f"lv-{slug}-{j.get('id')}", title=(j.get("text") or "").strip(),
                               url=j.get("hostedUrl") or "", location=cats.get("location") or "", description=desc.strip(),
                               posted_at=str(j.get("createdAt") or "")))
        if failed:
            log.warning("%s: boards not found: %s", self.name, ", ".join(failed))
        self.failed_boards = failed
        return out
