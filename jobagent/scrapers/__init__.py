from jobagent.scrapers.ats_apis import ComeetScraper, EightfoldScraper, GreenhouseScraper, LeverScraper
from jobagent.scrapers.aggregators import GreenhouseBoardsScraper, LeverBoardsScraper, TheMuseScraper
from jobagent.scrapers.custom import (AmazonScraper, ComeetHostedScraper, ElbitScraper, MicrosoftScraper,
                                      NextDataPositionsScraper, RafaelScraper)
from jobagent.scrapers.html_links import HtmlLinksScraper
from jobagent.scrapers.workday import WorkdayScraper

REGISTRY = {cls.type_name: cls for cls in
            [WorkdayScraper, GreenhouseScraper, LeverScraper, ComeetScraper, EightfoldScraper, HtmlLinksScraper,
             TheMuseScraper, GreenhouseBoardsScraper, LeverBoardsScraper,
             ComeetHostedScraper, NextDataPositionsScraper, AmazonScraper, MicrosoftScraper, ElbitScraper, RafaelScraper]}


def build_scraper(company_cfg: dict, fetcher):
    t = company_cfg.get("type")
    if t not in REGISTRY:
        raise ValueError(f"{company_cfg.get('name')}: unknown scraper type '{t}'. Known: {sorted(REGISTRY)}")
    return REGISTRY[t](company_cfg, fetcher)
