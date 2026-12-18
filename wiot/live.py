"""Country resolution, title search and per-country availability, all live from TMDB."""

import asyncio
import re
import sys
from collections import defaultdict

import httpx
import pycountry

from .tmdb import TMDB

NORDVPN_COUNTRIES_URL = "https://api.nordvpn.com/v1/servers/countries"

# Snapshot of NordVPN's country list (2026-12-18), used if their API is unreachable.
NORDVPN_FALLBACK = (
    "AD AE AF AG AL AM AO AR AT AU AZ BA BB BD BE BF BG BH BJ BM BN BO BR BS BT BW BZ CA CH CL "
    "CO CR CV CY CZ DE DK DO DZ EC EE EG ES ET FI FJ FR GB GE GH GL GM GR GT GU GY HK HN HR HU "
    "ID IE IL IM IN IQ IS IT JE JM JO JP KE KG KH KM KR KW KY KZ LA LB LC LI LK LR LT LU LV LY "
    "MA MC MD ME MG MK MM MN MR MT MU MV MW MX MY MZ NG NL NO NP NZ PA PE PG PH PK PL PR PT PY "
    "QA RO RS SC SE SG SI SK SL SN SO SR SV TD TH TJ TN TR TT TW TZ UA US UY UZ VE VN YE ZA ZM"
).split()


def _is_channel(name: str) -> bool:
    # "HBO Max Amazon Channel" etc. are add-ons resold through another service, not the service itself.
    return "channel" in name


# Which TMDB provider names count as each platform; names differ per country
# (e.g. "Netflix basic with Ads", "Amazon Prime Video with Ads", "HBO Max" vs "Max").
PLATFORMS = {
    "netflix": lambda n: n.startswith("netflix") and not _is_channel(n),
    "prime": lambda n: "prime video" in n and not _is_channel(n),
    "hbo": lambda n: bool(re.match(r"^(hbo\b|max$|max (with ads|ad-free|basic|standard|premium|ultimate))", n))
    and not _is_channel(n),
}
PLATFORM_LABELS = {"netflix": "Netflix", "prime": "Prime Video", "hbo": "HBO Max"}
SUBSCRIPTION = ("flatrate", "ads")  # included in a subscription; rent/buy is ignored

ALIASES = {"UK": "GB", "ENGLAND": "GB", "USA": "US", "AMERICA": "US", "KOREA": "KR", "SOUTH KOREA": "KR"}


def nordvpn_countries() -> set[str]:
    try:
        r = httpx.get(NORDVPN_COUNTRIES_URL, timeout=20, headers={"User-Agent": "what-is-out-there"})
        r.raise_for_status()
        return {c["code"].upper() for c in r.json()}
    except (httpx.HTTPError, ValueError, KeyError) as e:
        print(f"warning: NordVPN country list unavailable ({e}); using built-in snapshot", file=sys.stderr)
        return set(NORDVPN_FALLBACK)


def _country_code(item: str, tmdb_regions: dict[str, str]) -> str | None:
    """ISO code for a code or English name; also countries TMDB has no data for (via pycountry)."""
    key = item.strip().upper()
    if key in ALIASES:
        return ALIASES[key]
    if key in tmdb_regions:
        return key
    by_name = {name.upper(): code for code, name in tmdb_regions.items()}
    if key in by_name:
        return by_name[key]
    country = pycountry.countries.get(alpha_2=key) if len(key) == 2 else None
    if country is None:
        try:
            country = pycountry.countries.lookup(item.strip())
        except LookupError:
            return None
    return country.alpha_2


def resolve_countries(requested: list[str] | None, tmdb_regions: dict[str, str]
                      ) -> tuple[dict[str, str], list[str]]:
    """({code: name} in the order given, [skipped codes without streaming data]).

    None = every NordVPN country. Unknown names/codes are an error; real countries without data are skipped.
    """
    if not requested:
        nord = nordvpn_countries()
        return ({c: tmdb_regions[c] for c in sorted(nord & tmdb_regions.keys())},
                sorted(nord - tmdb_regions.keys()))
    out, skipped, unknown = {}, [], []
    for item in requested:
        code = _country_code(item, tmdb_regions)
        if code is None:
            unknown.append(item)
        elif code in tmdb_regions:
            out[code] = tmdb_regions[code]
        elif code not in skipped:
            skipped.append(code)
    if unknown:
        raise ValueError(f"unknown country: {', '.join(unknown)}")
    return out, skipped  # in the order given: that order is the priority


async def search_all(api: TMDB, queries: list[str]) -> list[list[dict]]:
    return await asyncio.gather(*(api.search(q) for q in queries))


async def availability(api: TMDB, hits: list[dict], countries: dict[str, str],
                       platforms: list[str]) -> list[dict]:
    providers = await asyncio.gather(*(api.watch_providers(h["media_type"], h["id"]) for h in hits))
    results = []
    for h, by_country in zip(hits, providers):
        avail = defaultdict(set)
        for country, offers in by_country.items():
            if country not in countries:
                continue
            for kind in SUBSCRIPTION:
                for p in offers.get(kind, []):
                    name = p["provider_name"].lower()
                    for platform in platforms:
                        if PLATFORMS[platform](name):
                            avail[platform].add(country)
        results.append({**describe(h), "availability": {p: sorted(cs) for p, cs in sorted(avail.items())}})
    return results


def describe(h: dict) -> dict:
    date = h.get("release_date") or h.get("first_air_date") or ""
    return {
        "title": h.get("title") or h.get("name"),
        "original_title": h.get("original_title") or h.get("original_name"),
        "year": int(date[:4]) if date[:4].isdigit() else None,
        "media_type": h["media_type"],
        "tmdb_id": h["id"],
        "overview": h.get("overview") or "",
    }
