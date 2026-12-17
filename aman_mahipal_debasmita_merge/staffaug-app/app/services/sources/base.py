from dataclasses import dataclass, field


@dataclass
class SearchQuery:
    title: str
    skills: list = field(default_factory=list)
    location: str = ""
    min_exp: float | None = None
    max_exp: float | None = None


class SourceNotAvailable(Exception):
    """Raised by connectors that need a partner contract / are not integrated yet."""


class SourceConnector:
    key = ""
    name = ""
    # api = live API integrated here; search = search-engine X-ray; partner = contract/ATS partnership needed
    category = "api"
    requires_api_key = True
    implemented = True
    website = ""
    description = ""
    access_note = ""
    settings_hint = ""
    default_enabled = False

    def is_ready(self, cfg) -> bool:
        return bool(self.implemented and cfg and cfg.enabled and (cfg.api_key or not self.requires_api_key))

    def search(self, query: SearchQuery, cfg, limit: int) -> list[dict]:
        """Return a list of candidate dicts with keys matching Candidate columns plus 'external_id'."""
        raise SourceNotAvailable(f"{self.name} is not integrated. {self.access_note}")
