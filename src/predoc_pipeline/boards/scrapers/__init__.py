"""Importing this package registers every scraper type in ``SCRAPERS``."""

from . import (  # noqa: F401
    bite_jobs,
    econjobmarket_ads,
    emply_embedded,
    eth_softfactors,
    institute_jobs,
    link_scan,
    linkedin_scraper,
    official_research,
    official_university,
    predoc_org,
    prospective_jobs,
    rss,
    text_table,
    university_ats,
)
from .base import SCRAPERS, BaseScraper, SourceSkipped

__all__ = ["SCRAPERS", "BaseScraper", "SourceSkipped"]
