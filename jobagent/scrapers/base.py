from __future__ import annotations

import html as htmllib
import re

from bs4 import BeautifulSoup

from jobagent.models import Job


def html_to_text(s: str) -> str:
    """Job descriptions arrive as HTML (sometimes HTML-escaped HTML). Return readable plain text."""
    if not s:
        return ""
    if "&lt;" in s and "<" not in s:
        s = htmllib.unescape(s)
    soup = BeautifulSoup(s, "lxml")
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    for br in soup.find_all(["br"]):
        br.replace_with("\n")
    for li in soup.find_all("li"):
        li.insert_before("\n• ")
    for blk in soup.find_all(["p", "div", "h1", "h2", "h3", "h4", "ul", "ol"]):
        blk.insert_after("\n")
    text = soup.get_text()
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


class Scraper:
    """Subclasses implement list_jobs() and optionally fetch_details()."""

    type_name = "base"

    def __init__(self, company_cfg: dict, fetcher):
        self.cfg = company_cfg
        self.name = company_cfg["name"]
        self.fetcher = fetcher

    def list_jobs(self) -> list[Job]:
        raise NotImplementedError

    def fetch_details(self, job: Job) -> Job:
        """Fill job.description (and location) if the listing call didn't include it."""
        return job
