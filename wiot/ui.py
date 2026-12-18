"""Terminal presentation: the selection menu (questionary) and the results (rich)."""

import shutil
from datetime import datetime
import sys

import questionary
from questionary.constants import INDICATOR_SELECTED, INDICATOR_UNSELECTED
from prompt_toolkit import PromptSession
from prompt_toolkit.formatted_text import to_formatted_text
from prompt_toolkit.layout.controls import FormattedTextControl
from questionary.prompts.common import InquirerControl
from rich import box
from rich.console import Console, Group
from rich.padding import Padding
from rich.panel import Panel
from rich.table import Table
from rich.cells import cell_len, set_cell_size
from rich.text import Text

from . import rank
from .live import PLATFORM_LABELS, describe
from .services import SERVICES

out = Console(highlight=False)
err = Console(stderr=True, highlight=False)

BRAND = {k: s.term for k, s in SERVICES.items()}
KIND = {"movie": "movie", "tv": "series"}
KIND_STYLE = {"movie": "#F5A524", "tv": "#17C964"}
MATRIX_MAX = 15  # up to this many countries, show a country × platform grid instead of lists

MENU_STYLE = questionary.Style([
    ("qmark", "fg:#A970FF bold"),
    ("question", "bold"),
    ("instruction", "fg:#6C7086 italic"),
    ("pointer", "fg:#A970FF bold"),
    ("highlighted", "bold"),
    ("selected", "fg:#17C964 noreverse"),  # prompt_toolkit defaults "selected" to reverse video
    ("answer", "fg:#17C964 bold"),
    ("title", ""),
    ("title-on", "bold"),
    ("badge-movie-on", "fg:#F5A524 bold"),
    ("badge-tv-on", "fg:#17C964 bold"),
    ("badge-movie-off", "fg:#585B70"),
    ("badge-tv-off", "fg:#585B70"),
    ("year", "fg:#9399B2"),
    ("movie", "fg:#F5A524"),
    ("tv", "fg:#17C964"),
    ("orig", "fg:#9399B2 italic"),
    ("overview", "fg:#7F849C italic"),
    ("skipped", "fg:#F5A524"),
])


# ── selection menu ────────────────────────────────────────────────────────────

def _fit(text: str, width: int) -> str:
    """Pad or cut to exactly `width` terminal cells (wide CJK characters count double)."""
    if cell_len(text) > width:
        return set_cell_size(text, width - 1) + "…"
    return set_cell_size(text, width)


def _plain(text: str) -> str:
    """For comparing titles: ignore case, spaces and punctuation ("ONE PIECE FILM Z" == "One Piece Film: Z")."""
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def _menu_labels(candidates: list[dict], width: int) -> list[list[tuple[str, str]]]:
    """Aligned columns: [M]/[S] · "title - original title" · year."""
    rows = []
    for h in candidates:
        d = describe(h)
        orig = d["original_title"] if d["original_title"] and _plain(d["original_title"]) != _plain(d["title"]) else ""
        rows.append((d, orig))
    name_w = min(max(cell_len(d["title"] + (f" - {o}" if o else "")) for d, o in rows), max(20, width - 12))
    labels = []
    for d, orig in rows:
        title = _fit(d["title"], name_w) if cell_len(d["title"]) >= name_w else d["title"]
        badge = "[M]" if d["media_type"] == "movie" else "[S]"
        parts = [(f"class:badge-{d['media_type']}", badge + " "), ("class:title", title)]
        room = name_w - cell_len(title)
        if orig and room > 5:
            parts.append(("class:orig", _fit(f" - {orig}", room)))
        else:
            parts.append(("class:title", " " * room))
        parts.append(("class:year", f"  {d['year'] or '????'}"))
        labels.append(parts)
    return labels


def _overview_lines(text: str, width: int, lines: int = 2) -> list[str]:
    """The description, wrapped to at most `lines` lines of `width` cells, '…' if cut."""
    words, out, line = (text or "").split(), [], ""
    for i, w in enumerate(words):
        if cell_len(line + " " + w) > width and line:
            out.append(line)
            line = ""
            if len(out) == lines:
                out[-1] = _fit(out[-1] + " " + " ".join(words[i:]), width)
                return out
        line = f"{line} {w}".strip()
    return out + ([_fit(line, width)] if line else [])


def _badge_selection(question, query: str, short: list[str], kinds: list[str], overviews: list[str],
                     width: int) -> None:
    """Show ticked/unticked on the [M]/[S] badge instead of questionary's ●/○ column;
    the highlighted row's description shows in a fixed area below the list. A single pick is echoed as `short[i]`."""
    control = next(w.content for w in question.application.layout.find_all_windows()
                   if isinstance(w.content, InquirerControl))
    original = control.text
    # Once answered, the question line becomes "✓ Selected: [S] This Is Us (2016), …" (no search text).
    # questionary draws the question as a PromptSession's message; find that session and swap the message.
    session = next(cell.cell_contents.__self__
                   for w in question.application.layout.find_all_windows()
                   if isinstance(w.content, FormattedTextControl) and callable(w.content.text)
                   for cell in (getattr(w.content.text, "__closure__", None) or ())
                   if isinstance(getattr(cell.cell_contents, "__self__", None), PromptSession))
    asking = session.message

    def prompt_tokens():
        if not control.is_answered:
            return to_formatted_text(asking)
        chosen = [c.value for c in control.get_selected_values()]
        if not chosen:
            return [("class:skipped", "✗ Nothing selected for "), ("class:question", f"\"{query}\"")]
        out = [("class:answer", "✓ "), ("class:question", "Selected: ")]
        for n, i in enumerate(chosen):
            badge, rest = short[i].split(" ", 1)
            out += ([("", ", ")] if n else []) + [(f"class:badge-{kinds[i]}-on", badge + " "), ("class:title-on", rest)]
        return out

    session.message = prompt_tokens

    def tokens():
        out, ticked = [], False
        for style, text in original():
            if text in (INDICATOR_SELECTED + " ", INDICATOR_UNSELECTED + " "):
                ticked = text.startswith(INDICATOR_SELECTED)
                continue
            if style.startswith("class:badge-"):
                style += "-on" if ticked else "-off"
            elif style == "class:title" and ticked:
                style = "class:title-on"
            out.append((style, text))
        # Description of the highlighted row in a fixed 2-line area below the list, so rows never move.
        current = control.pointed_at
        text = overviews[current] if 0 <= current < len(overviews) else ""
        lines = (_overview_lines(text, width - 4) + ["", ""])[:2]
        out.append(("", "\n"))
        for line in lines:
            out += [("", "\n"), ("class:overview", "   " + line)]
        return out

    control.text = tokens


def pick(query: str, candidates: list[dict], interactive: bool) -> list[dict]:
    if not candidates:
        err.print(f"[yellow]✗[/] no matches for [bold]{query}[/]")
        return []
    if not interactive or len(candidates) == 1:
        return candidates[:1]
    width = max(40, shutil.get_terminal_size().columns - 8)
    question = questionary.checkbox(
        f"{query}",
        choices=[questionary.Choice(label, value=i, checked=(i == 0))
                 for i, label in enumerate(_menu_labels(candidates, width))],
        instruction="  ↑↓ move · space select · enter confirm",
        qmark="❯",
        pointer="▸",
        style=MENU_STYLE,
    )
    short = []
    for h in candidates:
        d = describe(h)
        short.append(f"{'[M]' if d['media_type'] == 'movie' else '[S]'} {d['title']} ({d['year'] or '?'})")
    _badge_selection(question, query, short, [describe(h)["media_type"] for h in candidates],
                     [describe(h)["overview"] for h in candidates], width + 8)
    chosen = question.ask()
    if chosen is None:  # Ctrl-C
        sys.exit(130)
    return [candidates[i] for i in chosen]


# ── results ───────────────────────────────────────────────────────────────────

def _bar(n: int, total: int, color: str, width: int = 14) -> Text:
    filled = round(width * n / total) if total else 0
    if n and not filled:
        filled = 1
    return Text.assemble(("━" * filled, color), ("━" * (width - filled), "#313244"))


def _heading(r: dict) -> Text:
    t = Text.assemble((r["title"], "bold"), ("  ", ""), (str(r["year"] or "?"), "#9399B2"), ("  ", ""),
                      (KIND[r["media_type"]], KIND_STYLE[r["media_type"]]))
    if r["original_title"] and r["original_title"] != r["title"]:
        t.append(f"  {r['original_title']}", "italic #9399B2")
    return t


def _lists(r: dict, platforms: list[str], countries: dict[str, str], names: bool, best: set):
    grid = Table.grid(padding=(0, 2))
    grid.add_column(no_wrap=True)
    grid.add_column(no_wrap=True)
    grid.add_column(no_wrap=True, justify="right")
    grid.add_column(ratio=1, overflow="fold")
    total = len(countries)
    for p in platforms:
        codes = sorted(r["availability"].get(p, []), key=list(countries).index)
        color = BRAND[p]
        if codes:
            listing = Text(style="#BAC2DE")
            for i, c in enumerate(codes):
                if i:
                    listing.append(", " if names else " ")
                if (c, p) in best:
                    listing.append("★", "bold #F9E2AF")
                listing.append(countries[c] if names else c, "bold #F9E2AF" if (c, p) in best else "")
            grid.add_row(Text(f"● {PLATFORM_LABELS[p]}", f"bold {color}"), _bar(len(codes), total, color),
                         Text(f"{len(codes)}/{total}", color), listing)
        else:
            grid.add_row(Text(f"○ {PLATFORM_LABELS[p]}", "#585B70"), _bar(0, total, color),
                         Text(f"0/{total}", "#585B70"), Text("not available", "italic #585B70"))
    return grid


def _matrix(r: dict, platforms: list[str], countries: dict[str, str], best: set):
    table = Table(box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False, header_style="bold")
    table.add_column("Country", style="#BAC2DE")
    for p in platforms:
        table.add_column(PLATFORM_LABELS[p], justify="center", header_style=f"bold {BRAND[p]}")
    sets = {p: set(r["availability"].get(p, [])) for p in platforms}
    for code, name in countries.items():
        table.add_row(f"{name} [#6C7086]{code}[/]",
                      *(Text("★", "bold #F9E2AF") if (code, p) in best
                        else Text("✓", f"bold {BRAND[p]}") if code in sets[p] else Text("·", "#45475A")
                        for p in platforms))
    return table


def _country_list(name: str, color: str, pairs: list[tuple[str, str]], platforms: list[str],
                  countries: dict[str, str], names: bool) -> Group:
    """Title + one wrapped line of countries per platform (or a single line when there's no platform)."""
    n = len({code for code, _ in pairs})
    title = Text.assemble((name, f"bold {color}"), (f"  {n} {'country' if n == 1 else 'countries'}", "#6C7086"))
    grid = Table.grid(padding=(0, 2))
    by_platform = {p: [c for c, q in pairs if q == p] for p in platforms} if platforms else {None: [c for c, _ in pairs]}
    if platforms:
        grid.add_column(no_wrap=True)
    grid.add_column(ratio=1, overflow="fold")
    for p, codes in by_platform.items():
        if not codes:
            continue
        listing = Text(", ".join(countries.get(c, c) for c in codes) if names else " ".join(codes), "#A6ADC8")
        grid.add_row(*([Text(PLATFORM_LABELS[p], BRAND[p])] if p else []), listing)
    return Group(title, Padding(grid, (1, 0, 0, 2)))


def _not_checked(skipped: list[str], show_all: bool) -> None:
    """Below all cards: your countries with no streaming data at all (the same for every title)."""
    if skipped and not show_all:
        n = len(skipped)
        out.print(Text(f"No streaming data for {n} of your {'country' if n == 1 else 'countries'}  (--all)",
                       "#6C7086"))
    elif skipped:
        out.print()
        out.print(Padding(_country_list("No streaming data", "#6C7086", [(c, None) for c in skipped], [], {}, False),
                          (0, 2)))
        out.print()


def _rest_line(not_matching: int, no_data: int) -> Text | None:
    """'+ 54 countries not matching · 20 without language data  (--all)', counting countries."""
    bits = []
    if not_matching:
        bits.append(f"{not_matching} {'country' if not_matching == 1 else 'countries'} not matching")
    if no_data:
        bits.append(f"{no_data} without language data" if bits else
                    f"{no_data} {'country' if no_data == 1 else 'countries'} without language data")
    return Text("+ " + " · ".join(bits) + "  (--all)", "#6C7086") if bits else None


def basic_best(r: dict, platforms: list[str], countries: dict[str, str]) -> list[tuple[str, str]]:
    """No coverage or language data here: every (country, platform) in the best platform + country tier."""
    rows = [(code, p) for p in platforms for code in countries if code in r["availability"].get(p, [])]
    if not rows:
        return []
    scores = _scores([(code, p, None) for code, p in rows])
    top = min(sc for sc, _ in scores.values())
    tied = [(code, p) for code, p in rows if scores[(code, p)][0] == top]
    return sorted(tied, key=lambda e: (platforms.index(e[1]), list(countries).index(e[0])))


def show(results: list[dict], countries: dict[str, str], platforms: list[str], names: bool,
         skipped: list[str] | None = None, show_all: bool = False) -> None:
    out.print()
    for r in results:
        if not any(r["availability"].values()):
            body = Text("Not on " + ", ".join(PLATFORM_LABELS[p] for p in platforms) + " in these countries.",
                        "italic #6C7086")
        else:
            available = sum(len(v) for v in r["availability"].values())
            best = set(basic_best(r, platforms, countries))
            best = best if len(best) < available or available == 1 else set()  # several, all tied: no star
            body = _matrix(r, platforms, countries, best) if len(countries) <= MATRIX_MAX \
                else _lists(r, platforms, countries, names, best)
        on = [p for p in platforms if r["availability"].get(p)]
        border = BRAND[on[0]] if len(on) == 1 else ("#A6ADC8" if on else "#45475A")
        out.print(Panel(body, title=_heading(r), title_align="left", border_style=border,
                        subtitle=Text(f"tmdb {r['tmdb_id']}", "#585B70"), subtitle_align="right",
                        padding=(1, 2)))
    _not_checked(skipped or [], show_all)


# ── detailed view (languages / episodes) ──────────────────────────────────────

def _lang_cell(codes: list[str], groups, filtering: bool) -> Text:
    from .sa import short
    wanted = {code for g in groups for entry in g for code in entry}
    hit = [c for c in codes if c in wanted]
    rest = [c for c in codes if c not in wanted]
    t = Text()
    for c in dict.fromkeys(short(x) for x in hit):
        t.append(c + " ", "bold #17C964")
    if filtering and hit:
        if rest:
            t.append(f"+{len(set(map(short, rest)))}", "#6C7086")
    else:
        t.append(" ".join(dict.fromkeys(short(x) for x in rest)), "#A6ADC8")
    if not codes:
        t.append("unknown", "italic #585B70")
    return t


def _miss_key(code: str, platform: str, d: dict):
    """Closest misses first: fewest failing requirements, then most coverage, then your priorities."""
    fails = sum(d["fail"].values())
    cov = d["episodes"] or d["seasons"] if d["fail"]["coverage"] else \
        d["available"]["episodes"] or d["available"]["seasons"]
    ratio = cov[0] / cov[1] if cov and cov[1] else 1.0
    return (fails, -ratio, *_tiers(platform, code))


def _miss_lang_cell(codes: list[str], groups, failed: bool) -> Text:
    """Non-matching row: red "no xx" for a missing requirement, then what is there, dimmed."""
    from .sa import _hit, group_label, short
    have = set(codes)
    t = Text()
    if failed:
        t.append(" ".join(f"no {group_label(g)}" for g in groups if _hit(have, g) is None), "bold #F38BA8")
    wanted = {code for g in groups for entry in g for code in entry}
    hits = list(dict.fromkeys(short(c) for c in codes if c in wanted))
    rest = [c for c in dict.fromkeys(short(c) for c in codes) if c not in hits]
    if hits or rest:
        if t:
            t.append("  ")
        if hits:
            t.append(" ".join(hits) + (" " if rest else ""), GREY)
        shown = rest[:3] if hits or failed else rest[:4]
        if shown:
            t.append(" ".join(shown) + (f" +{len(rest) - len(shown)}" if len(rest) > len(shown) else ""),
                     GREY)
    elif not failed:
        t.append("unknown", "italic #45475A")
    return t


GREY = "#6C7086"


def _red_count(pair) -> Text:
    return Text("?" if pair is None else f"{pair[0]}/{pair[1]}", "bold #F38BA8")


def _dim_count(pair) -> Text:
    if pair is None:
        return Text("?", "#45475A")
    return Text(f"all {pair[1]}" if pair[0] == pair[1] else f"{pair[0]}/{pair[1]}", "#6C7086")


def _count_cell(pair) -> Text:
    """'all 23' (green) / '4/23' (orange) / '?' when unknown."""
    if pair is None:
        return Text("?", "#6C7086")
    ok, total = pair
    if ok == total:
        return Text(f"all {total}", "bold #17C964")
    return Text(f"{ok}/{total}", "#F5A524")


def _coverage(d: dict) -> float:
    """Share of episodes (else seasons) that qualify; movies: 1."""
    c = d["episodes"] or d["seasons"]
    return c[0] / c[1] if c and c[1] else 1.0


_RANK: dict[str, dict[str, int]] = {"platform": {}, "country": {}}


def set_priority(platform_rank: dict[str, int], country_rank: dict[str, int]) -> None:
    """Tier per platform / country (0 = most preferred; equal numbers = equal priority)."""
    _RANK["platform"], _RANK["country"] = dict(platform_rank), dict(country_rank)


def _tiers(platform: str, code: str) -> tuple[int, int]:
    return _RANK["platform"].get(platform, 0), _RANK["country"].get(code, 0)


def _values(d: dict | None, platform: str, code: str) -> dict:
    """Per rank category, lower is better. No detail (plain mode): coverage and language count as equal."""
    return {"coverage": -_coverage(d) if d else 0, "language": d["pref"] if d else (),
            "audio": d.get("pref_audio", ()) if d else (), "subs": d.get("pref_subs", ()) if d else (),
            "platform": _RANK["platform"].get(platform, 0), "country": _RANK["country"].get(code, 0)}


def _scores(rows: list[tuple[str, str, dict | None]]) -> dict:
    """{(country, platform): (score per rank level, place per category)} among these rows."""
    return rank.score([((code, p), _values(d, p, code)) for code, p, d in rows])


def _included(r: dict, covered: list[str], platforms: list[str], include) -> list[tuple[str, str, dict]]:
    return [(code, p, d) for code in covered for p in platforms
            if (d := r["details"].get(code, {}).get(p)) and include(d)]


def _ranked(r: dict, covered: list[str], platforms: list[str], include):
    """[(country, [(platform, detail), ...]), ...], best first; a country ranks by its best row."""
    rows = _included(r, covered, platforms, include)
    scores = _scores(rows)
    groups: dict[str, list] = {}
    for code, p, d in rows:
        groups.setdefault(code, []).append((p, d))
    ranked = []
    for code, entries in groups.items():
        entries.sort(key=lambda e: scores[(code, e[0])][0])
        ranked.append((code, entries))
    ranked.sort(key=lambda g: scores[(g[0], g[1][0][0])][0])
    return ranked


def selection(r: dict, filtering: bool):
    """(include, fallback): rows to show are the matches; if nothing is complete, the best partial ones."""
    rows = [d for ps in r["details"].values() for d in ps.values()]
    if not filtering:
        return (lambda d: True), False
    if any(d["ok"] for d in rows):
        return (lambda d: d["ok"]), False
    return (lambda d: d["lang_ok"]), any(d["lang_ok"] for d in rows)


def _detailed_top(r: dict, covered: list[str], platforms: list[str], include):
    """All (country, platform, detail) rows tied for first place, in display order."""
    rows = [(code, p, d) for code, entries in _ranked(r, covered, platforms, include) for p, d in entries]
    if not rows:
        return []
    scores = _scores(rows)
    top = min(sc for sc, _ in scores.values())
    return [(code, p, d) for code, p, d in rows if scores[(code, p)][0] == top]


def detailed_best(r: dict, covered: list[str], platforms: list[str], filtering: bool):
    """([(country, platform), ...] tied for best, partial) or None."""
    include, fallback = selection(r, filtering)
    top = _detailed_top(r, covered, platforms, include)
    return ([(code, p) for code, p, _ in top], fallback) if top else None


def ranking(r: dict, covered: list[str], platforms: list[str], filtering: bool) -> list[dict]:
    """For --json: every ranked option, best first, with its places and score per level."""
    include, _ = selection(r, filtering)
    rows = _included(r, covered, platforms, include)
    scores = _scores(rows)
    return [{"country": code, "platform": p, "places": scores[(code, p)][1], "score": list(scores[(code, p)][0])}
            for code, entries in _ranked(r, covered, platforms, include) for p, _ in entries]


def basic_ranking(r: dict, platforms: list[str], countries: dict[str, str]) -> list[dict]:
    rows = [(code, p, None) for p in platforms for code in countries if code in r["availability"].get(p, [])]
    scores = _scores(rows)
    rows.sort(key=lambda e: (scores[(e[0], e[1])][0], platforms.index(e[1]), list(countries).index(e[0])))
    return [{"country": code, "platform": p, "places": {c: v for c, v in scores[(code, p)][1].items()
                                                        if c in ("platform", "country")},
             "score": list(scores[(code, p)][0])} for code, p, _ in rows]


def _place(code: str, countries: dict[str, str], names: bool) -> str:
    return f"{countries[code]} [#6C7086]{code}[/]" if names else code


def show_details(results, countries, covered, uncovered, platforms, audio_groups, sub_groups,
                 filtering: bool, names: bool, remaining: int | None = None, cached: int = 0,
                 show_all: bool = False, skipped: list[str] | None = None,
                 resets_at: float | None = None) -> None:
    out.print()
    for r in results:
        per_platform = {p: 0 for p in platforms}
        if not r["found"]:
            body = Text("No language data for this title (not in the Streaming Availability database).",
                        "italic #6C7086")
        else:
            series = r["media_type"] == "tv"
            include, fallback = selection(r, filtering)
            ranked = _ranked(r, covered, platforms, include)
            top = {(c, p) for c, p, _ in _detailed_top(r, covered, platforms, include)}
            if len(top) > 1 and len(top) == sum(len(e) for _, e in ranked):
                top = set()  # several rows, all tied: nothing to single out

            # 1. Matches.
            match_rows = []
            for code, entries in ranked:
                first = True
                for p, d in entries:
                    per_platform[p] += 1
                    cells = [Text("★", "bold #F9E2AF") if (code, p) in top else Text(""),
                             Text.from_markup(_place(code, countries, names), style="#BAC2DE") if first else Text(""),
                             Text(PLATFORM_LABELS[p], f"bold {BRAND[p]}"),
                             _lang_cell(d["audio"], audio_groups, filtering),
                             _lang_cell(d["subs"], sub_groups, filtering)]
                    if series:
                        cells += [_count_cell(d["seasons"]), _count_cell(d["episodes"])]
                    match_rows.append(cells)
                    first = False

            # 2. Available, but not matching: closest first, failing cells in red.
            flat = []
            if filtering:
                flat = sorted(((code, p, d) for code in covered for p in platforms
                               if (d := r["details"].get(code, {}).get(p)) and not include(d)),
                              key=lambda e: _miss_key(*e))
            miss_rows = []
            for code, p, d in (flat if show_all else []):
                # Everything grey; only the reason it fails is in (bold) red.
                cells = [Text("✗", GREY),
                         Text(Text.from_markup(_place(code, countries, names)).plain, GREY),
                         Text(PLATFORM_LABELS[p], GREY),
                         _miss_lang_cell(d["audio"], audio_groups, d["fail"]["audio"]),
                         _miss_lang_cell(d["subs"], sub_groups, d["fail"]["subs"])]
                if series:
                    if d["fail"]["coverage"]:
                        cells += [_red_count(d["seasons"]), _red_count(d["episodes"])]
                    else:
                        cells += [_dim_count(d["available"]["seasons"]), _dim_count(d["available"]["episodes"])]
                miss_rows.append(cells)

            # 3. Countries without language data: available per TMDB, languages unknown.
            unknown = sorted(((code, p) for p in platforms for code in r.get("unchecked", {}).get(p, [])),
                             key=lambda e: (*_tiers(e[1], e[0]), list(countries).index(e[0])))
            unknown_rows: list = []  # shown as a list, not a table

            # Separate tables (so each group can have a title), with identical column widths.
            headers = ["", "Country", "Service", "Audio", "Subtitles"] + (["Seasons", "Episodes"] if series else [])
            every = match_rows + miss_rows + unknown_rows
            fixed = {i: max([cell_len(headers[i])] + [row[i].cell_len for row in every])
                     for i in range(len(headers)) if i not in (3, 4)}

            def table(rows_: list, title: Text | None = None) -> Table:
                t = Table(box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False,
                          header_style="bold" if title is None else "#7F849C",
                          expand=True, border_style="#45475A", title=title, title_justify="left",
                          title_style="")
                for i, name in enumerate(headers):
                    if i in (3, 4):
                        t.add_column(name, ratio=1 if i == 3 else 2, overflow="fold")
                    else:
                        t.add_column(name, no_wrap=True, width=fixed[i],
                                     justify="right" if name in ("Seasons", "Episodes") else "left")
                for row in rows_:
                    t.add_row(*row)
                return t

            parts = []
            if fallback:
                parts += [Text("No country has every episode with these languages; best partial matches:",
                               "#F5A524"), Text("")]
            elif filtering and not match_rows:
                parts += [Text("No country matches these requirements.", "italic #6C7086"), Text("")]
            titled = bool(miss_rows or (show_all and unknown))  # titles only when there's more than one section
            tables = []
            def title(name: str, color: str, rows_: list) -> Text:
                n = len({row[1].plain for row in rows_ if row[1].plain})  # countries, not rows
                return Text.assemble((name, f"bold {color}"),
                                     (f"  {n} {'country' if n == 1 else 'countries'}", "#6C7086"), ("\n", ""))

            if match_rows:
                tables.append(table(match_rows, title("Matches", "#17C964", match_rows) if titled else None))
            if miss_rows:
                tables.append(table(miss_rows, title("Not matching", "#F38BA8", miss_rows)))

            for i, t in enumerate(tables):
                if i:
                    parts.append(Text(""))
                parts.append(t)
            if show_all and unknown:
                if tables:
                    parts.append(Text(""))
                parts.append(_country_list("No language data", "#89B4FA", unknown, platforms, countries, names))
            matched = {code for code, entries in ranked}
            rest = _rest_line(len({code for code, _, _ in flat} - matched),
                              len({code for code, _ in unknown} - matched))
            if not show_all and rest:
                if match_rows:
                    parts.append(Text(""))
                parts.append(rest)
            elif not every:
                parts.append(Text("Not on these platforms here.", "italic #6C7086"))
            body = Group(*parts)
        on = [p for p in platforms if per_platform[p]]
        border = BRAND[on[0]] if len(on) == 1 else ("#A6ADC8" if on else "#45475A")
        out.print(Panel(body, title=_heading(r), title_align="left", border_style=border,
                        subtitle=Text(f"tmdb {r['tmdb_id']}", "#585B70"), subtitle_align="right",
                        padding=(1, 2)))

    _not_checked(skipped or [], show_all)
    unmatched = [r["title"] for r in results
                 if any(d["seasons"] and not d["episodes"] for ps in r["details"].values() for d in ps.values())]
    if unmatched:
        out.print(Text("Episodes \"?\": season titles didn't match TMDB's for " + ", ".join(unmatched)
                       + ", so episode counts are unknown there.", "#F5A524"))
    if remaining is not None:
        color = "#F38BA8" if remaining < 50 else "#6C7086"
        note = f" · {cached} from the 24-hour cache" if cached else ""
        until = f" until {datetime.fromtimestamp(resets_at):%-d %B}" if resets_at else ""
        out.print(Text(f"Streaming Availability requests left{until}: {remaining}{note}", color))
