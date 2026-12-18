import argparse
import asyncio
import json
import os
import re
import sys

from dotenv import load_dotenv

from . import config as config_mod
from . import core
from . import rank as rank_mod
from .services import DEFAULT, SERVICES
from .ui import err, pick, show, show_details


def read_list(value: str, split_file_lines_on_commas: bool) -> list[str]:
    """A path to a file (one item per line, # comments) or a comma-separated list."""
    if os.path.isfile(value):
        with open(value, encoding="utf-8") as f:
            lines = [ln.split("#", 1)[0].strip() for ln in f]
        items = [part for ln in lines for part in (ln.split(",") if split_file_lines_on_commas else [ln])]
    else:
        items = value.split(",")
    return list(dict.fromkeys(i.strip() for i in items if i.strip()))  # dedupe, keep order


def read_tiers(value: str) -> list[list[str]]:
    """Priority tiers, best first. A file: one tier per line (items on a line, split by , ; or +, are equal).
    A string: ',' starts the next tier, ';' or '+' joins equal items ("BE;NL,US" = BE and NL, then US)."""
    if os.path.isfile(value):
        with open(value, encoding="utf-8") as f:
            return core.dedupe_tiers(re.split(r"[,;+]", ln.split("#", 1)[0]) for ln in f)
    return core.parse_tiers(value)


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
                    help="in order of preference: " + ", ".join(SERVICES) + " (also 'Prime Video', amazon, max, "
                         "'Disney+', …); netflix+hbo = equal; or a file; default: " + "+".join(DEFAULT))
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
        rank_levels = rank_mod.parse(args.rank or cfg["rank"]) if args.rank or "rank" in cfg else None
    except ValueError as e:
        sys.exit(str(e))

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

    queries = from_cli_or_config("titles", " ".join(args.titles), False)
    if not queries:
        sys.exit("no titles given (as arguments, or `titles = [...]` in a TOML file)")
    settings = core.Settings(
        countries=tiers_from_cli_or_config("countries", args.countries),
        platforms=tiers_from_cli_or_config("platforms", args.platforms),
        audio=read_requirements(args.audio), subs=read_requirements(args.subs),
        complete=args.complete, details=args.details, refresh=args.refresh, rank=rank_levels)
    interactive = not args.first and sys.stdin.isatty() and sys.stdout.isatty()

    try:
        cred = core.tmdb_credentials()
        # Phase 1: country list + all title searches in parallel; settings checked before any menu.
        with err.status(f"Searching TMDB for {len(queries)} title(s)…", spinner="dots"):
            tmdb_regions, found = asyncio.run(core.search(cred, queries))
        plan = core.plan(settings, tmdb_regions)
    except core.Error as e:
        sys.exit(str(e))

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

    # Phase 3: availability (and languages/seasons when asked).
    label = f"Fetching languages and seasons for {len(selected)} title(s)…" if plan.detailed \
        else f"Checking {len(plan.countries)} countries…"
    try:
        with err.status(label, spinner="dots"):
            lookup = asyncio.run(core.fetch(cred, selected, plan))
    except core.Error as e:
        sys.exit(str(e))

    if args.json:
        print(json.dumps(core.report(lookup), ensure_ascii=False, indent=2))
        return
    core.apply(plan)
    if plan.detailed:
        show_details(lookup.results, plan.countries, lookup.covered, lookup.uncovered, plan.platforms,
                     plan.audio_groups, plan.sub_groups, plan.filtering, args.names, lookup.remaining,
                     lookup.cached, args.all, plan.skipped, lookup.resets_at)
    else:
        show(lookup.results, plan.countries, plan.platforms, args.names, plan.skipped, args.all)


if __name__ == "__main__":
    main()
