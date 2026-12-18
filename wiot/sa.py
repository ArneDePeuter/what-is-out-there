"""Streaming Availability API (Movie of the Night): audio, subtitles and per-episode availability.

Docs: https://docs.movieofthenight.com  ·  data updated daily  ·  ~70 countries.
"""

import asyncio
import gzip
import json
import os
import random
import re
import time
from functools import lru_cache
from pathlib import Path

import httpx
import pycountry

from .services import SERVICES

SERVICE_IDS = {k: s.sa_id for k, s in SERVICES.items()}  # our platform -> SA service.id
INCLUDED_TYPES = {"subscription", "free"}  # not rent/buy, not add-on channels
CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "wiot"
SHOW_TTL = 24 * 3600  # the API's data is refreshed daily


class SAError(RuntimeError):
    pass


# ── languages ─────────────────────────────────────────────────────────────────

@lru_cache(maxsize=None)
def language_codes(text: str) -> frozenset[str]:
    """'nl' / 'dut' / 'nld' / 'Dutch' -> {'nld', 'dut'} (the API uses ISO 639-2, either variant)."""
    t = text.strip().lower()
    langs = pycountry.languages
    lang = (langs.get(alpha_2=t) if len(t) == 2 else None) or (langs.get(alpha_3=t) if len(t) == 3 else None)
    if lang is None and len(t) == 3:
        lang = next((l for l in langs if getattr(l, "bibliographic", None) == t), None)
    if lang is None:
        lang = next((l for l in langs if l.name.lower() == t), None)
    if lang is None:
        raise ValueError(f"unknown language: {text!r} (use e.g. en, nl, ja, or English names)")
    return frozenset({lang.alpha_3} | ({lang.bibliographic} if hasattr(lang, "bibliographic") else set()))


@lru_cache(maxsize=None)
def short(code: str) -> str:
    """ISO 639-2 -> shortest familiar code ('nld'/'dut' -> 'nl'; 'fil' stays 'fil')."""
    lang = pycountry.languages.get(alpha_3=code) or next(
        (l for l in pycountry.languages if getattr(l, "bibliographic", None) == code), None)
    return getattr(lang, "alpha_2", None) or code


Group = tuple[frozenset[str], ...]  # one requirement: tiers of equally good languages, best tier first


def parse_groups(values: list[str] | None) -> list[Group]:
    """Each --audio/--subs value is one requirement. ',' = next preference, ';' or '+' = equally good:
    "nl,en" prefers Dutch over English; "nl;en" takes either."""
    groups = []
    for v in values or []:
        tiers = []
        for part in v.split(","):
            names = [x for x in re.split(r"[;+]", part) if x.strip()]
            if names:
                tiers.append(frozenset().union(*(language_codes(x) for x in names)))
        if tiers:
            groups.append(tuple(dict.fromkeys(tiers)))
    return groups


def _shorts(codes) -> list[str]:
    return sorted({short(c) for c in codes})


def group_label(group: Group) -> str:
    return "/".join(c for tier in group for c in _shorts(tier))


# ── API client ────────────────────────────────────────────────────────────────

def credentials() -> tuple[str, dict[str, str]] | None:
    if key := os.environ.get("SA_API_KEY"):
        return "https://api.movieofthenight.com/v4", {"X-API-Key": key}
    if key := os.environ.get("RAPIDAPI_KEY"):
        return "https://streaming-availability.p.rapidapi.com", {
            "X-RapidAPI-Key": key, "X-RapidAPI-Host": "streaming-availability.p.rapidapi.com"}
    return None


class SA:
    def __init__(self, base_url: str, headers: dict[str, str], concurrency: int = 4, refresh: bool = False):
        self._client = httpx.AsyncClient(base_url=base_url, headers=headers, timeout=60)
        self._sem = asyncio.Semaphore(concurrency)
        self.remaining: int | None = None  # requests left in the current quota period
        self.resets_at: float | None = None  # when that period ends (epoch seconds), if the API says
        self.refresh = refresh  # ignore cached shows (still writes fresh ones)
        self.from_cache = 0  # shows answered from the cache this run

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get(self, path: str, **params) -> dict | None:
        """JSON body, or None on 404."""
        for attempt in range(5):
            async with self._sem:
                try:
                    r = await self._client.get(path, params=params)
                except httpx.TransportError:
                    r = None
            if r is not None:
                left = r.headers.get("x-ratelimit-api-request-remaining")
                if left and left.isdigit():
                    self.remaining = int(left)
                reset = r.headers.get("x-ratelimit-api-request-reset")  # seconds until the quota resets
                if reset and reset.isdigit():
                    self.resets_at = time.time() + int(reset)
                if r.status_code == 200:
                    return r.json()
                if r.status_code == 404:
                    return None
                if r.status_code in (401, 403):
                    if "not subscribed" in r.text.lower():
                        raise SAError("Your RapidAPI key works, but isn't subscribed to Streaming Availability: "
                                      "subscribe to its Basic (free) plan on RapidAPI first")
                    raise SAError("Streaming Availability rejected the key (check SA_API_KEY / RAPIDAPI_KEY in .env)")
                if r.status_code == 429:
                    if "quota" in r.text.lower() or "exceeded" in r.text.lower():
                        raise SAError("Streaming Availability quota used up (free plan: 1000 requests a month)")
                elif r.status_code < 500:
                    raise SAError(f"Streaming Availability: HTTP {r.status_code} for {path}: {r.text[:200]}")
            await asyncio.sleep(min(2**attempt, 20) + random.random())
        raise SAError(f"Streaming Availability: giving up on {path}")

    async def countries(self) -> set[str]:
        """Supported country codes (upper-case), cached for a week (saves a request per run)."""
        cache = CACHE / "sa_countries.json"
        try:
            data = json.loads(cache.read_text())
            if time.time() - data["at"] < 7 * 86400:
                return set(data["codes"])
        except (OSError, ValueError, KeyError):
            pass
        body = await self.get("/countries")
        items = body.values() if isinstance(body, dict) else (body or [])
        codes = sorted({c["countryCode"].upper() for c in items})
        CACHE.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"at": time.time(), "codes": codes}))
        return set(codes)

    async def show(self, show_id: str, media_type: str) -> dict | None:
        """show_id: 'tv/37854' / 'movie/550' (TMDB) or an IMDb id 'tt0388629'."""
        # Season level: per-episode data is ~350 KB per episode (One Piece would be hundreds of MB).
        granularity = "season" if media_type == "tv" else "show"
        path = CACHE / "shows" / f"{show_id.replace('/', '-')}.{granularity}.json.gz"
        if not self.refresh:
            try:
                if time.time() - path.stat().st_mtime < SHOW_TTL:
                    cached = json.loads(gzip.decompress(path.read_bytes()))
                    self.from_cache += 1
                    return cached["show"]  # None = "not in their database", also worth remembering
            except (OSError, ValueError, KeyError):
                pass
        body = await self.get(f"/shows/{show_id}", series_granularity=granularity, output_language="en")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(gzip.compress(json.dumps({"show": body}).encode(), compresslevel=5))
        tmp.replace(path)
        return body

    def remember_quota(self) -> tuple[int | None, float | None]:
        """(requests left, when the quota resets): from this run's responses, else the last values seen (all
        answered from cache). A saved count from before the reset is stale: then None, unknown until the next request."""
        f = CACHE / "sa_quota.json"
        if self.remaining is not None:
            CACHE.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({"remaining": self.remaining, "at": time.time(), "resets_at": self.resets_at}))
            return self.remaining, self.resets_at
        try:
            saved = json.loads(f.read_text())
        except (OSError, ValueError):
            return None, None
        if saved.get("resets_at") and time.time() >= saved["resets_at"]:
            return None, None
        return saved.get("remaining"), saved.get("resets_at")


def prune_cache() -> None:
    """Delete cached shows older than the TTL so the cache doesn't grow forever."""
    for f in (CACHE / "shows").glob("*.json.gz"):
        try:
            if time.time() - f.stat().st_mtime > SHOW_TTL:
                f.unlink()
        except OSError:
            pass


# ── evaluation ────────────────────────────────────────────────────────────────

def _options(streaming_options: dict, country: str, service: str) -> list[dict]:
    return [o for o in streaming_options.get(country.lower(), [])
            if o["service"]["id"] == service and o["type"] in INCLUDED_TYPES]


def _langs(options: list[dict]) -> tuple[set[str], set[str]]:
    audio = {a["language"] for o in options for a in o.get("audios", [])}
    subs = {s["locale"]["language"] for o in options for s in o.get("subtitles", [])}
    return audio, subs


def _hit(have: set[str], group: Group) -> int | None:
    """Index of the most preferred language of `group` that's present, or None."""
    return next((i for i, entry in enumerate(group) if have & entry), None)


def _satisfies(audio: set[str], subs: set[str], audio_groups, sub_groups) -> bool:
    return all(_hit(audio, g) is not None for g in audio_groups) and \
        all(_hit(subs, g) is not None for g in sub_groups)


def _preference(audio: set[str], subs: set[str], audio_groups, sub_groups) -> tuple[int, ...]:
    """Lower is better: per requirement, the position of the language that's present (audio first)."""
    return tuple(_hit(audio, g) if _hit(audio, g) is not None else 99 for g in audio_groups) + \
        tuple(_hit(subs, g) if _hit(subs, g) is not None else 99 for g in sub_groups)


def _chosen(have: set[str], groups) -> list[str]:
    """Per requirement, the languages of the best tier that's present, as short codes ("nl" or "nl/en")."""
    out = []
    for g in groups:
        i = _hit(have, g)
        if i is not None:
            out.append("/".join(_shorts(have & g[i])))
    return out


def _why_not(audio, subs, audio_groups, sub_groups, episodes=None) -> str:
    """Short reason a title that IS on the service fails the requirements."""
    reasons = [f"no {group_label(g)} audio" for g in audio_groups if _hit(audio, g) is None]
    reasons += [f"no {group_label(g)} subtitles" for g in sub_groups if _hit(subs, g) is None]
    if not reasons and episodes:
        ok, total = episodes
        reasons.append(f"only {ok}/{total} episodes" if ok else "languages never in the same season")
    return ", ".join(reasons)


def evaluate(show: dict, countries: list[str], platforms: list[str], audio_groups, sub_groups,
             complete: bool, episode_counts: dict[str, int] | None = None) -> dict[str, dict[str, dict]]:
    """{country: {platform: {audio, subs, seasons, episodes, lang_ok, ok, pref, chosen, why}}}.

    lang_ok: the languages are there (in at least one season); ok: also complete when `complete` is set.
    pref: language preference rank (lower is better); chosen: the preferred languages that are there.

    Series are judged per season: a season counts if it's on the service with the required languages.
    Its weight is its episode count from TMDB (same season list), so coverage is in episodes;
    "episodes" is None when the seasons can't be matched to TMDB's.
    """
    seasons = show.get("seasons") or []
    weights = [(episode_counts or {}).get(s.get("title")) for s in seasons]
    if None in weights or not any(weights):
        weights = None
    out: dict[str, dict[str, dict]] = {}
    for country in countries:
        for platform in platforms:
            service = SERVICE_IDS[platform]
            if seasons:
                avail = [(_options(e.get("streamingOptions", {}), country, service)) for e in seasons]
                avail = [opts for opts in avail if opts]
                if not avail:
                    continue
                per_season = [_options(e.get("streamingOptions", {}), country, service) for e in seasons]
                good_idx = [i for i, opts in enumerate(per_season)
                            if opts and _satisfies(*_langs(opts), audio_groups, sub_groups)]
                good = [per_season[i] for i in good_idx]
                audio, subs = _langs([o for opts in avail for o in opts])
                good_audio, good_subs = _langs([o for opts in good for o in opts]) if good else (audio, subs)
                season_cov = (len(good), len(seasons))
                eps = (sum(weights[i] for i in good_idx), sum(weights)) if weights else None
                avail_idx = [i for i, opts in enumerate(per_season) if opts]
                avail_cov = ((len(avail_idx), len(seasons)),
                             (sum(weights[i] for i in avail_idx), sum(weights)) if weights else None)
                lang_ok = bool(good)
                ok = lang_ok and (not complete or len(good) == len(seasons))
            else:
                opts = _options(show.get("streamingOptions", {}), country, service)
                if not opts:
                    continue
                audio, subs = _langs(opts)
                good_audio, good_subs = audio, subs
                season_cov = eps = None
                avail_cov = (None, None)
                lang_ok = ok = _satisfies(audio, subs, audio_groups, sub_groups)
            # What fails, for highlighting: a language that's never there, or too few seasons.
            no_audio = any(_hit(audio, g) is None for g in audio_groups)
            no_subs = any(_hit(subs, g) is None for g in sub_groups)
            fail = {"audio": no_audio, "subs": no_subs,
                    "coverage": not ok and not no_audio and not no_subs}  # incomplete, or never in one season
            out.setdefault(country, {})[platform] = {
                "audio": sorted(audio, key=short), "subs": sorted(subs, key=short),
                "seasons": season_cov, "episodes": eps, "lang_ok": lang_ok, "ok": ok,
                "available": {"seasons": avail_cov[0], "episodes": avail_cov[1]}, "fail": fail,
                "pref": _preference(good_audio, good_subs, audio_groups, sub_groups),
                "pref_audio": _preference(good_audio, set(), audio_groups, []),
                "pref_subs": _preference(set(), good_subs, [], sub_groups),
                "chosen": {"audio": _chosen(good_audio, audio_groups), "subs": _chosen(good_subs, sub_groups)},
                "why": "" if ok else _why_not(audio, subs, audio_groups, sub_groups, eps or season_cov),
            }
    return out
