"""The lookup itself, shared by the terminal (cli.py) and the web app (web.py).

Inputs here are already parsed: nothing in this module reads files named by its arguments,
so the web app can pass text from the browser safely.
"""
import asyncio
from datetime import datetime, timezone
import os
import re
from dataclasses import dataclass, field

from . import rank as rank_mod
from . import sa as sa_mod
from . import services
from .live import PLATFORMS, availability, describe, resolve_countries
from .tmdb import TMDB, TMDBError
from .ui import _miss_key, basic_best, basic_ranking, detailed_best, ranking, selection, set_priority

PLATFORM_ALIASES = services.ALIASES
EQUAL = re.compile(r"[;+]")  # joins items of the same priority in a string


class Error(Exception):
    """A problem with the input or an upstream API, worded for the user."""


def parse_tiers(text: str) -> list[list[str]]:
    """'BE;NL,US' -> [['BE', 'NL'], ['US']]: ',' starts the next tier, ';' or '+' joins equal items."""
    return dedupe_tiers(EQUAL.split(part) for part in text.split(","))


def dedupe_tiers(raw) -> list[list[str]]:
    tiers, seen = [], set()
    for tier in raw:
        items = [i.strip() for i in tier if i.strip() and i.strip().lower() not in seen]
        seen.update(i.lower() for i in items)
        if items:
            tiers.append(list(dict.fromkeys(items)))
    return tiers


def tmdb_credentials() -> str:
    cred = os.environ.get("TMDB_API_KEY") or os.environ.get("TMDB_READ_TOKEN")
    if not cred:
        raise Error("Set TMDB_API_KEY (v3 key or v4 read token): https://www.themoviedb.org/settings/api")
    return cred


@dataclass
class Settings:
    countries: list[list[str]] | None = None  # tiers of codes/names; None = every NordVPN country, equal
    platforms: list[list[str]] | None = None  # tiers; None = all three, equal
    audio: list[str] = field(default_factory=list)  # one requirement each, e.g. "nl,en"
    subs: list[str] = field(default_factory=list)
    complete: bool | None = None  # None = yes when filtering by language
    details: bool = False
    refresh: bool = False
    rank: list | None = None  # rank levels (rank.parse); None = default


@dataclass
class Plan:
    """Settings resolved against TMDB's country list; everything needed to fetch and rank."""
    countries: dict[str, str]
    skipped: list[str]
    country_rank: dict[str, int]
    platforms: list[str]
    platform_rank: dict[str, int]
    audio_groups: list
    sub_groups: list
    complete: bool
    detailed: bool
    filtering: bool
    refresh: bool
    rank: list | None


def plan(s: Settings, tmdb_regions: dict[str, str]) -> Plan:
    platform_tiers = s.platforms or [services.DEFAULT]
    if bad := [p for t in platform_tiers for p in t if p.lower() not in PLATFORM_ALIASES]:
        raise Error(f"unknown platform(s): {', '.join(bad)}; choose from {', '.join(PLATFORMS)}")
    platform_rank: dict[str, int] = {}
    for i, tier in enumerate(platform_tiers):
        for p in tier:
            platform_rank.setdefault(PLATFORM_ALIASES[p.lower()], i)
    try:
        audio_groups = sa_mod.parse_groups(s.audio)
        sub_groups = sa_mod.parse_groups(s.subs)
        requested = [c for t in s.countries for c in t] if s.countries else None
        countries, no_data = resolve_countries(requested, tmdb_regions)
        country_rank: dict[str, int] = {}
        for i, tier in enumerate(s.countries or []):
            for item in tier:
                for code in resolve_countries([item], tmdb_regions)[0]:
                    country_rank.setdefault(code, i)
    except ValueError as e:
        raise Error(str(e)) from None
    if not countries:
        raise Error("none of these countries have streaming data")
    detailed = bool(audio_groups or sub_groups or s.complete or s.details)
    complete = (not s.details) if s.complete is None else s.complete  # series: complete by default
    if detailed and not sa_mod.credentials():
        raise Error("Audio, subtitles and seasons need a Streaming Availability key: "
                    "SA_API_KEY (https://www.movieofthenight.com/about/api) or RAPIDAPI_KEY")
    return Plan(countries=countries, skipped=no_data if requested else [],
                country_rank={c: country_rank.get(c, 0) for c in countries},
                platforms=list(platform_rank), platform_rank=platform_rank,
                audio_groups=audio_groups, sub_groups=sub_groups, complete=complete, detailed=detailed,
                filtering=bool(audio_groups or sub_groups or complete), refresh=s.refresh, rank=s.rank)


async def search(cred: str, queries: list[str]) -> tuple[dict[str, str], list[list[dict]]]:
    """TMDB's country list and the matches per query, in parallel."""
    api = TMDB(cred, concurrency=10)
    try:
        regions, *found = await asyncio.gather(api.regions(), *(api.search(q) for q in queries))
        return regions, found
    except TMDBError as e:
        raise Error(str(e)) from None
    finally:
        await api.aclose()


async def regions(cred: str) -> dict[str, str]:
    api = TMDB(cred)
    try:
        return await api.regions()
    except TMDBError as e:
        raise Error(str(e)) from None
    finally:
        await api.aclose()


@dataclass
class Lookup:
    plan: Plan
    results: list[dict]
    covered: list[str] = field(default_factory=list)  # countries with language data
    uncovered: list[str] = field(default_factory=list)
    remaining: int | None = None
    cached: int = 0
    resets_at: float | None = None  # when the Streaming Availability quota resets (epoch seconds)


async def fetch(cred: str, hits: list[dict], p: Plan) -> Lookup:
    """Plain: one TMDB call per title. With languages: one Streaming Availability request per title
    (plus its country list, cached weekly), TMDB season sizes, and plain availability where SA has no data."""
    api = TMDB(cred, concurrency=10)
    try:
        if not p.detailed:
            results = await availability(api, hits, p.countries, p.platforms)
            for h, r in zip(hits, results):
                r["poster"] = h.get("poster_path")
            return Lookup(p, results)
        sa_mod.prune_cache()
        sa = sa_mod.SA(*sa_mod.credentials(), refresh=p.refresh)
        try:
            supported = await sa.countries()
            unchecked = {c: n for c, n in p.countries.items() if c not in supported}

            async def one(h):
                body = await sa.show(f"{h['media_type']}/{h['id']}", h["media_type"])
                if body is None and (imdb := await api.imdb_id(h["media_type"], h["id"])):
                    body = await sa.show(imdb, h["media_type"])
                return body

            async def counts(h):  # episodes per season, to weigh season coverage
                return await api.season_episodes(h["id"]) if h["media_type"] == "tv" else None

            async def plain():
                return await availability(api, hits, unchecked, p.platforms) if unchecked else \
                    [{"availability": {}} for _ in hits]

            shows, eps, basic = await asyncio.gather(asyncio.gather(*(one(h) for h in hits)),
                                                     asyncio.gather(*(counts(h) for h in hits)), plain())
            (remaining, resets_at), cached = sa.remember_quota(), sa.from_cache
        finally:
            await sa.aclose()
    except (TMDBError, sa_mod.SAError) as e:
        raise Error(str(e)) from None
    finally:
        await api.aclose()

    covered = [c for c in p.countries if c in supported]
    results = []
    for h, body, n, pl in zip(hits, shows, eps, basic):
        r = describe(h)
        r["poster"] = h.get("poster_path")
        r["found"] = body is not None
        r["unchecked"] = pl["availability"]  # {platform: [countries]} available, but no language data
        r["details"] = sa_mod.evaluate(body, covered, p.platforms, p.audio_groups, p.sub_groups, p.complete,
                                       n) if body else {}
        results.append(r)
    return Lookup(p, results, covered, [c for c in p.countries if c not in supported], remaining, cached, resets_at)


def _date(epoch: float | None) -> str | None:
    return datetime.fromtimestamp(epoch, timezone.utc).date().isoformat() if epoch else None


def apply(p: Plan) -> None:
    """Set the module-wide ranking state. Call it right before ranking, with no await in between."""
    set_priority(p.platform_rank, p.country_rank)
    rank_mod.set_levels(p.rank)


def _series(r: dict) -> dict:
    return {**r, "media_type": "series" if r["media_type"] == "tv" else r["media_type"]}


def report(lk: Lookup) -> dict:
    """Everything as JSON-ready data (the CLI's --json output, and the web app's answer)."""
    p = lk.plan
    apply(p)
    if not p.detailed:
        results = []
        for r in lk.results:
            options = [{"country": c, "platform": pl} for c, pl in basic_best(r, p.platforms, p.countries)]
            results.append(_series({**{k: v for k, v in r.items() if k != "overview"},
                                    "best": {"options": options, "partial": False} if options else None,
                                    "ranking": basic_ranking(r, p.platforms, p.countries)}))
        return {"mode": "plain", "rank": rank_mod.describe(), "countries": p.countries,
                "platforms": p.platforms, "skipped": p.skipped, "results": results}

    out = {"mode": "detailed", "rank": rank_mod.describe(),
           "countries": {c: p.countries[c] for c in lk.covered}, "not_covered": lk.uncovered,
           "all_countries": p.countries, "platforms": p.platforms, "skipped": p.skipped,
           "requested": {"audio": [sa_mod.group_label(g) for g in p.audio_groups],
                         "subs": [sa_mod.group_label(g) for g in p.sub_groups]},
           "filtering": p.filtering, "requests_left": lk.remaining, "requests_reset": _date(lk.resets_at), "from_cache": lk.cached, "results": []}
    for r in lk.results:
        rows = {c: {pl: {**d, "audio": [sa_mod.short(x) for x in d["audio"]],
                         "subs": [sa_mod.short(x) for x in d["subs"]],
                         "missing": {"audio": [sa_mod.group_label(g) for g in p.audio_groups
                                               if sa_mod._hit(set(d["audio"]), g) is None],
                                     "subs": [sa_mod.group_label(g) for g in p.sub_groups
                                              if sa_mod._hit(set(d["subs"]), g) is None]}}
                    for pl, d in ps.items()}
                for c, ps in r["details"].items()}
        best = detailed_best(r, lk.covered, p.platforms, p.filtering)
        best = {"options": [{"country": c, "platform": pl} for c, pl in best[0]], "partial": best[1]} \
            if best else None
        include, _ = selection(r, p.filtering)
        misses = sorted(((c, pl, d) for c in lk.covered for pl in p.platforms
                         if (d := r["details"].get(c, {}).get(pl)) and not include(d)),
                        key=lambda e: _miss_key(*e)) if p.filtering else []
        out["results"].append(_series({**{k: v for k, v in r.items() if k != "overview"},
                                       "best": best, "ranking": ranking(r, lk.covered, p.platforms, p.filtering),
                                       "not_matching": [{"country": c, "platform": pl} for c, pl, _ in misses],
                                       "details": rows}))
    return out
