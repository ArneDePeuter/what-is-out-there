"""The streaming services wiot knows: one row each, shared by the CLI, the web app and both data sources."""

import re
from dataclasses import dataclass
from typing import Callable


def _is_channel(name: str) -> bool:
    # "HBO Max Amazon Channel", "Paramount Plus Apple TV channel" etc. are add-ons resold through
    # another service, not the service itself.
    return "channel" in name


@dataclass(frozen=True)
class Service:
    label: str
    matches: Callable[[str], bool]  # a TMDB provider name (lowercased) -> is it this service?
    sa_id: str                      # the Streaming Availability API's service id
    web: str                        # brand colour on the light web page
    term: str                       # brand colour on a dark terminal
    default: bool = False           # looked up when no services are given (CLI) / on at first (web)


def _starts(*prefixes: str) -> Callable[[str], bool]:
    return lambda n: n.startswith(prefixes) and not _is_channel(n)


# Only services in many countries: with a VPN, a national one (VRT MAX, NPO) adds little.
# The default three are the ones subscribed to; the rest are there to switch on.
# TMDB provider names differ per country ("Netflix basic with Ads", "Max", "Paramount Plus Essential").
SERVICES: dict[str, Service] = {
    "netflix": Service("Netflix", _starts("netflix"), "netflix", "#E50914", "#E50914", default=True),
    "prime": Service("Prime Video", lambda n: "prime video" in n and not _is_channel(n), "prime",
                     "#0089BA", "#00A8E1", default=True),
    "hbo": Service("HBO Max", lambda n: bool(re.match(
        r"^(hbo\b|max$|max (with ads|ad-free|basic|standard|premium|ultimate))", n)) and not _is_channel(n),
        "hbo", "#7B3FE4", "#A970FF", default=True),
    "disney": Service("Disney+", _starts("disney plus", "disney+"), "disney", "#1A3DB5", "#5B7CFF"),
    "apple": Service("Apple TV+", lambda n: bool(re.fullmatch(r"apple tv( ?\+| plus)?", n)), "apple",
                     "#3A3F4B", "#D0D4DC"),
    "paramount": Service("Paramount+", _starts("paramount plus", "paramount+"), "paramount", "#0057D9", "#4D8DFF"),
    "crunchyroll": Service("Crunchyroll", _starts("crunchyroll"), "crunchyroll", "#D9600F", "#F47521"),
}

DEFAULT = [k for k, s in SERVICES.items() if s.default]

# Other names people type for a service.
ALIASES = {
    **{k: k for k in SERVICES},
    **{s.label.lower(): k for k, s in SERVICES.items()},
    "amazon": "prime", "amazon prime": "prime", "amazon prime video": "prime", "primevideo": "prime",
    "hbomax": "hbo", "max": "hbo",
    "disney plus": "disney", "disneyplus": "disney",
    "apple tv": "apple", "apple tv plus": "apple", "appletv": "apple",
    "paramount plus": "paramount", "paramountplus": "paramount",
}
