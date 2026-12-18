import argparse
import asyncio
import json
import os
import re
import sys

from dotenv import load_dotenv

from .live import PLATFORMS, availability, describe, resolve_countries, search_all
from . import config as config_mod
from . import sa as sa_mod
from .tmdb import TMDB, TMDBError
from . import rank as rank_mod
from .ui import basic_best, basic_ranking, detailed_best, err, pick, ranking, set_priority, show, show_details


PLATFORM_ALIASES = {
    "netflix": "netflix",
    "prime": "prime", "prime video": "prime", "amazon": "prime", "amazon prime": "prime",
    "amazon prime video": "prime", "primevideo": "prime",
    "hbo": "hbo", "hbo max": "hbo", "hbomax": "hbo", "max": "hbo",
}


def read_list(value: str, split_file_lines_on_commas: bool) -> list[str]:
    """A path to a file (one item per line, # comments) or a comma-separated list."""
    if os.path.isfile(value):
        with open(value, encoding="utf-8") as f:
            lines = [ln.split("#", 1)[0].strip() for ln in f]
        items = [part for ln in lines for part in (ln.split(",") if split_file_lines_on_commas else [ln])]
    else:
        items = value.split(",")
    return list(dict.fromkeys(i.strip() for i in items if i.strip()))  # dedupe, keep order


EQUAL = re.compile(r"[;+]")  # joins items of the same priority on the command line / in strings


def read_tiers(value: str) -> list[list[str]]:
    """Priority tiers, best first. A file: one tier per line (items on a line, split by , ; or +, are equal).
    A string: ',' starts the next tier, ';' or '+' joins equal items ("BE;NL,US" = BE and NL, then US)."""
    if os.path.isfile(value):
        with open(value, encoding="utf-8") as f:
            raw = [re.split(r"[,;+]", ln.split("#", 1)[0]) for ln in f]
    else:
        raw = [EQUAL.split(part) for part in value.split(",")]
    tiers, seen = [], set()
    for tier in raw:
        items = [i.strip() for i in tier if i.strip() and i.strip().lower() not in seen]
        seen.update(i.lower() for i in items)
        if items:
            tiers.append(list(dict.fromkeys(items)))
    return tiers


def config_tiers(value) -> list[list[str]]:
    """TOML: a string works like the command line; in a list, each element is a tier
    (an inner list, or a string with , ; or +, holds equal items)."""
    if isinstance(value, str):
        return read_tiers(value)
    tiers = []
    for element in value:
        items = element if isinstance(element, list) else re.split(r"[,;+]", element)
        items = [i.strip() for i in items if i.strip()]
        if items:
            tiers.append(items)
    return tiers


def for_json(r: dict) -> dict:
    """Output uses 'series', like the rest of the tool (TMDB says 'tv')."""
    return {**r, "media_type": "series" if r["media_type"] == "tv" else r["media_type"]}


def read_requirements(values: list[str] | None) -> list[str]:
    """--audio/--subs values: a file gives one requirement per line; otherwise the value itself."""
    out = []
    for v in values or []:
        if os.path.isfile(v):
            with open(v, encoding="utf-8") as f:
                out += [ln.split("#", 1)[0].strip() for ln in f if ln.split("#", 1)[0].strip()]
        else:
            out.append(v)
    return out


def main() -> None:
    load_dotenv()  # finds the project .env (searching up from this package); real env vars win
    ap = argparse.ArgumentParser(
        prog="wiot",
        description="Where is a title streaming on Netflix / Prime Video / HBO Max, per NordVPN country.",
        epilog='examples:  wiot "one piece, the last of us" -c BE,NL,JP   |   wiot titles.txt -c countries.txt'
               "   |   wiot search.toml",
    )
    ap.add_argument("titles", nargs="*",
                    help="comma-separated titles, a file with one title per line, or a .toml file with all options")
    ap.add_argument("-f", "--config", metavar="TOML", help="read options from a TOML file; flags given here win")
    ap.add_argument("-c", "--countries",
                    help="codes or names in order of preference (BE,Japan,UK); BE+NL or 'BE;NL' = equal; "
                         "or a file (one priority per line); default: all NordVPN countries, equal")
    ap.add_argument("-p", "--platforms",
                    help="netflix, prime, hbo (also 'Prime Video', amazon, max) in order of preference; "
                         "netflix+hbo = equal; or a file; default: all three, equal")
    ap.add_argument("--type", type=str.lower, choices=["movie", "series", "tv"],
                    help="only movies or only series ('tv' also works)")
    ap.add_argument("-n", "--candidates", type=int, help="matches to offer per title (default 8)")
    ap.add_argument("--first", action="store_true", help="don't ask, take the best match for each title")
    ap.add_argument("--names", action="store_true", help="show country names instead of codes")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--rank", metavar="ORDER",
                    help="what decides the best option, in order: coverage, subs, audio, country, platform (or language = audio, then subs); "
                         "',' = next, '+' = counts equally, ':0.5' = weight "
                         "(default: coverage,subs,audio,country,platform)")
    lang = ap.add_argument_group(
        "languages & seasons (Streaming Availability API, ~65 countries; needs RAPIDAPI_KEY or SA_API_KEY in .env)")
    lang.add_argument("-a", "--audio", action="append", metavar="LANGS",
                      help="require an audio language: 'ja', 'nl,en' (either, Dutch preferred), 'nl+en' (either, "
                           "equal); repeat the flag to require several; or a file, one requirement per line")
    lang.add_argument("-s", "--subs", action="append", metavar="LANGS",
                      help="require a subtitle language; same rules as --audio")
    lang.add_argument("--complete", action=argparse.BooleanOptionalAction, default=None,
                      help="series: only countries where every season is there with those languages "
                           "(default with --audio/--subs; --no-complete or --partial to also show partial ones)")
    lang.add_argument("--partial", dest="complete", action="store_false", default=None,
                      help="same as --no-complete")
    lang.add_argument("--all", dest="all", action="store_true",
                      help="also show countries where it's available but doesn't match, and ones without language data")
    lang.add_argument("--refresh", action="store_true",
                      help="ignore the 24-hour cache and fetch fresh data (costs requests)")
    lang.add_argument("-d", "--details", action="store_true",
                      help="show audio, subtitles and seasons per country without filtering")
    args = ap.parse_args()

    # A lone .toml positional is the config file.
    if not args.config and len(args.titles) == 1 and args.titles[0].endswith(".toml") and os.path.isfile(args.titles[0]):
        args.config, args.titles = args.titles[0], []
    try:
        cfg = config_mod.load(args.config) if args.config else {}
    except config_mod.ConfigError as e:
        sys.exit(str(e))
    for key in config_mod.BOOL_KEYS - {"complete"}:  # a flag on the command line can only switch these on
        setattr(args, key, getattr(args, key) or cfg.get(key, False))
    if args.complete is None:  # None = not given on the command line
        args.complete = cfg.get("complete")
    args.type = {"series": "tv"}.get(args.type, args.type) or cfg.get("type")  # TMDB calls series "tv"
    args.candidates = args.candidates or cfg.get("candidates", 8)
    args.audio = args.audio or cfg.get("audio")
    args.subs = args.subs or cfg.get("subs")
    try:
        rank_mod.set_levels(rank_mod.parse(args.rank or cfg["rank"]) if args.rank or "rank" in cfg else None)
    except ValueError as e:
        sys.exit(str(e))

    cred = os.environ.get("TMDB_API_KEY") or os.environ.get("TMDB_READ_TOKEN")
    if not cred:
        sys.exit("Set TMDB_API_KEY in .env (v3 key or v4 read token): https://www.themoviedb.org/settings/api")
    def from_cli_or_config(key: str, cli_value, split: bool):
        if cli_value:
            return read_list(cli_value, split_file_lines_on_commas=split)
        value = cfg.get(key)
        if isinstance(value, list):
            return list(dict.fromkeys(v.strip() for v in value if v.strip()))
        return read_list(value, split_file_lines_on_commas=split) if value else None

    def tiers_from_cli_or_config(key: str, cli_value) -> list[list[str]] | None:
        if cli_value:
            return read_tiers(cli_value)
        return config_tiers(cfg[key]) if cfg.get(key) else None

    # Platforms: no list = all three, equal priority.
    platform_tiers = tiers_from_cli_or_config("platforms", args.platforms) or [list(PLATFORMS)]
    if bad := [p for t in platform_tiers for p in t if p.lower() not in PLATFORM_ALIASES]:
        sys.exit(f"unknown platform(s): {', '.join(bad)}; choose from {', '.join(PLATFORMS)}")
    platform_rank: dict[str, int] = {}
    for i, tier in enumerate(platform_tiers):
        for p in tier:
            platform_rank.setdefault(PLATFORM_ALIASES[p.lower()], i)
    platforms = list(platform_rank)
    queries = from_cli_or_config("titles", " ".join(args.titles), False)
    if not queries:
        sys.exit("no titles given (as arguments, or `titles = [...]` in a TOML file)")
    country_tiers = tiers_from_cli_or_config("countries", args.countries)
    requested = [c for t in country_tiers for c in t] if country_tiers else None
    try:
        audio_groups = sa_mod.parse_groups(read_requirements(args.audio))
        sub_groups = sa_mod.parse_groups(read_requirements(args.subs))
    except ValueError as e:
        sys.exit(str(e))
    detailed = bool(audio_groups or sub_groups or args.complete or args.details)
    # Series must be complete by default when filtering by language; --details alone shows everything.
    if args.complete is None:
        args.complete = not args.details
    sa_creds = sa_mod.credentials()
    if detailed and not sa_creds:
        sys.exit("--audio/--subs/--complete/--details need a Streaming Availability key in .env:\n"
                 "  SA_API_KEY=...    free at https://www.movieofthenight.com/about/api  (or RAPIDAPI_KEY=...)")
    interactive = not args.first and sys.stdin.isatty() and sys.stdout.isatty()

    # Phase 1: country list + all title searches in parallel.
    async def phase1():
        api = TMDB(cred, concurrency=10)
        try:
            return await asyncio.gather(api.regions(), search_all(api, queries))
        finally:
            await api.aclose()

    try:
        with err.status(f"Searching TMDB for {len(queries)} title(s)…", spinner="dots"):
            tmdb_regions, found = asyncio.run(phase1())
        countries, no_data = resolve_countries(requested, tmdb_regions)
        country_rank = {}  # no list = all countries equal
        for i, tier in enumerate(country_tiers or []):
            for item in tier:
                for code in resolve_countries([item], tmdb_regions)[0]:
                    country_rank.setdefault(code, i)
        set_priority(platform_rank, {c: country_rank.get(c, 0) for c in countries})
    except (TMDBError, ValueError) as e:
        sys.exit(str(e))
    skipped = no_data if requested else []  # only worth mentioning for countries you listed yourself
    if not countries:
        sys.exit("none of these countries have streaming data")

    # Phase 2: ask which match(es) were meant (prompt_toolkit runs its own event loop, so outside asyncio).
    selected, seen = [], set()
    for query, candidates in zip(queries, found):
        if args.type:
            candidates = [h for h in candidates if h["media_type"] == args.type]
        for h in pick(query, candidates[: args.candidates], interactive):
            if (key := (h["media_type"], h["id"])) not in seen:
                seen.add(key)
                selected.append(h)
    if not selected:
        sys.exit(1)

    if detailed:
        run_detailed(args, cred, sa_creds, selected, countries, platforms, audio_groups, sub_groups, skipped)
        return

    # Phase 3: one watch/providers call per selected title covers every country.
    async def phase3():
        api = TMDB(cred, concurrency=10)
        try:
            return await availability(api, selected, countries, platforms)
        finally:
            await api.aclose()

    try:
        with err.status(f"Checking {len(countries)} countries…", spinner="dots"):
            results = asyncio.run(phase3())
    except TMDBError as e:
        sys.exit(str(e))

    if args.json:
        for r in results:
            r.pop("overview", None)
        for r in results:
            options = [{"country": c, "platform": p} for c, p in basic_best(r, platforms, countries)]
            r["best"] = {"options": options, "partial": False} if options else None
            r["ranking"] = basic_ranking(r, platforms, countries)
        print(json.dumps({"rank": rank_mod.describe(), "countries": countries, "skipped": skipped,
                          "results": [for_json(r) for r in results]},
                         ensure_ascii=False, indent=2))
    else:
        show(results, countries, platforms, args.names, skipped, args.all)


def run_detailed(args, cred, sa_creds, selected, countries, platforms, audio_groups, sub_groups,
                 skipped: list[str]) -> None:
    """One Streaming Availability request per title (plus one for its country list, cached weekly)."""
    async def fetch():
        sa_mod.prune_cache()
        api, sa = TMDB(cred, concurrency=5), sa_mod.SA(*sa_creds, refresh=args.refresh)
        try:
            supported = await sa.countries()
            unchecked = {c: n for c, n in countries.items() if c not in supported}

            async def one(h):
                body = await sa.show(f"{h['media_type']}/{h['id']}", h["media_type"])
                if body is None and (imdb := await api.imdb_id(h["media_type"], h["id"])):
                    body = await sa.show(imdb, h["media_type"])
                return body
            async def counts(h):  # free TMDB call: episodes per season, to weigh season coverage
                return await api.season_episodes(h["id"]) if h["media_type"] == "tv" else None
            # Countries without language data: plain availability from TMDB (free), shown as "?" rows.
            async def plain():
                return await availability(api, selected, unchecked, platforms) if unchecked else \
                    [{"availability": {}} for _ in selected]
            shows, eps, basic = await asyncio.gather(asyncio.gather(*(one(h) for h in selected)),
                                                     asyncio.gather(*(counts(h) for h in selected)), plain())
            return supported, shows, eps, basic, (sa.remember_quota(), sa.from_cache)
        finally:
            await api.aclose()
            await sa.aclose()

    try:
        with err.status(f"Fetching languages and seasons for {len(selected)} title(s)…", spinner="dots"):
            supported, shows, episode_counts, basic, (remaining, cached) = asyncio.run(fetch())
    except (sa_mod.SAError, TMDBError) as e:
        sys.exit(str(e))

    covered = [c for c in countries if c in supported]
    uncovered = [c for c in countries if c not in supported]
    filtering = bool(audio_groups or sub_groups or args.complete)
    results = []
    for h, body, counts, plain in zip(selected, shows, episode_counts, basic):
        r = describe(h)
        r.pop("overview", None)
        r["found"] = body is not None
        r["unchecked"] = plain["availability"]  # {platform: [countries]} where languages are unknown
        r["details"] = sa_mod.evaluate(body, covered, platforms, audio_groups, sub_groups, args.complete,
                                       counts) if body else {}
        results.append(r)

    if args.json:
        out = {"rank": rank_mod.describe(), "countries": {c: countries[c] for c in covered}, "not_covered": uncovered, "skipped": skipped,
               "requests_left": remaining, "from_cache": cached, "results": []}
        for r in results:
            rows = {c: {p: {**d, "audio": [sa_mod.short(x) for x in d["audio"]],
                            "subs": [sa_mod.short(x) for x in d["subs"]]}
                        for p, d in ps.items()}
                    for c, ps in r["details"].items()}
            best = detailed_best(r, covered, platforms, filtering)
            best = {"options": [{"country": c, "platform": p} for c, p in best[0]], "partial": best[1]} \
                if best else None
            out["results"].append(for_json({**r, "best": best,
                                            "ranking": ranking(r, covered, platforms, filtering), "details": rows}))  # every available combo; "ok"/"why" say if it matches
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        show_details(results, countries, covered, uncovered, platforms, audio_groups, sub_groups,
                     filtering, args.names, remaining, cached, args.all, skipped)


if __name__ == "__main__":
    main()
