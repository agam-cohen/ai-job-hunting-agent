"""Cheap title/location prefilter so only plausible roles get scored."""
from __future__ import annotations

import re

from jobagent.models import Job

ISRAEL_HINTS = ["israel", "isr", "tel aviv", "tel-aviv", "herzliya", "haifa", "yokneam", "yokne'am", "beer sheva",
                "be'er sheva", "beersheba", "petah", "petach", "ra'anana", "raanana", "jerusalem", "rehovot",
                "netanya", "kiryat", "modiin", "modi'in", "hod hasharon", "airport city", "or yehuda", "rishon",
                "yehud", "lod", "ramla", "ramat gan", "holon", "bat yam", "givatayim", "bnei brak", "ness ziona", "nes ziona", "yavne", "gedera", "ashkelon", "kiryat gat", "rosh haayin", "rosh ha'ayin", "kfar saba", "dimona", "ראשון", "נס ציונה", "רמת גן", "חולון", "לוד", "אשקלון", "קריית גת", "כפר סבא", "ראש העין", "נתניה", "karmiel", "ashdod", "ישראל", "תל אביב", "חיפה", "באר שבע", "יקנעם", "פתח תקווה",
                "הרצליה", "ירושלים", "רחובות", "כרמיאל", "אשדוד", "יהוד", "מודיעין", "קריית"]


class Prefilter:
    def __init__(self, profile: dict):
        p = profile.get("prefilter", {})
        self.exclude = re.compile(p.get("exclude_title_regex", r"$^"), re.I)
        self.include = re.compile(p.get("include_title_regex", r"."), re.I)
        self.student = re.compile(p.get("student_title_regex", r"student|intern|junior"), re.I)
        self.exclude_domain = re.compile(p.get("exclude_domain_title_regex", r"$^"), re.I)
        self.require_israel = bool(p.get("require_israel_location", True))
        self.excluded_locs = [x.lower() for x in p.get("excluded_locations", [])]

    def location_allowed(self, job: Job) -> bool:
        """False only if every listed location is in an excluded area."""
        loc = (job.location or "").lower()
        if not loc or not self.excluded_locs or re.fullmatch(r"\d+\s+locations?", loc.strip()):
            return True
        parts = [x.strip() for x in re.split(r"[;|/]|\bor\b", loc) if x.strip()]
        def blocked(part):
            return any(e in part for e in self.excluded_locs)
        return not all(blocked(pt) for pt in parts)

    def is_israel(self, job: Job) -> bool:
        loc = (job.location or "").lower()
        if not loc or re.fullmatch(r"\d+\s+locations?", loc.strip()):
            return True  # unknown / "2 Locations" (Workday): checked again after details are fetched
        return any(h in loc for h in ISRAEL_HINTS)

    def check(self, job: Job) -> tuple[bool, str]:
        t = job.title or ""
        if not t:
            return False, "no title"
        if self.exclude.search(t) and not self.student.search(t):
            return False, "seniority"
        if self.exclude_domain.search(t):
            return False, "off-target field"
        if not self.include.search(t):
            return False, "not a target role"
        if self.require_israel and not self.is_israel(job):
            return False, "not in Israel"
        if not self.location_allowed(job):
            return False, "excluded location"
        return True, "ok"

    def is_student_title(self, title: str) -> bool:
        return bool(self.student.search(title or ""))
