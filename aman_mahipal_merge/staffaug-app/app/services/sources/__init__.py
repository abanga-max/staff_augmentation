from ...extensions import db
from ...models import SourceConfig
from .base import SearchQuery, SourceConnector, SourceNotAvailable  # noqa: F401
from .connectors import ApolloSource, GitHubSource, PeopleDataLabsSource, SerpApiXraySource
from .partners import PARTNER_SOURCES

REGISTRY: dict[str, SourceConnector] = {
    c.key: c for c in [GitHubSource(), PeopleDataLabsSource(), ApolloSource(), SerpApiXraySource(), *PARTNER_SOURCES]
}

CATEGORY_LABELS = {
    "api": "Live API connectors",
    "search": "Search-engine sourcing",
    "partner": "Job portals (contract / partnership required)",
    "provider": "Commercial data providers (paid API, not yet integrated)",
}

# Values used in Candidate.source for manual / bulk entries
# "internal" is the historical key for profiles a recruiter entered directly; whether someone is one of our
# employees is Candidate.is_internal, shown with the Internal / External labels.
IMPORT_SOURCES = {"internal": "Direct entry", "referral": "Employee Referral", "career_site": "Career Site",
                  "naukri": "Naukri", "linkedin": "LinkedIn", "indeed": "Indeed", "dice": "Dice",
                  "foundit": "foundit", "shine": "Shine", "instahyre": "Instahyre", "other": "Other"}


def source_label(key):
    if key in IMPORT_SOURCES:
        return IMPORT_SOURCES[key]
    return REGISTRY[key].name if key in REGISTRY else (key or "").title()


def sync_source_configs():
    existing = {c.key for c in SourceConfig.query.all()}
    for key, conn in REGISTRY.items():
        if key not in existing:
            db.session.add(SourceConfig(key=key, enabled=conn.default_enabled))
    db.session.commit()


def ready_sources():
    cfgs = {c.key: c for c in SourceConfig.query.all()}
    return [(REGISTRY[k], cfgs[k]) for k in REGISTRY if k in cfgs and REGISTRY[k].is_ready(cfgs[k])]
