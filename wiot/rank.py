"""Which option is best: categories compared level by level, in an order you choose.

A level holds one or more categories. Within a level each option gets its *place* per category
(1 = best value among the options being compared, equal values share a place); the level's score
is the sum of places, each times its weight. Lower wins; a tie moves on to the next level.
With one category per level and weight 1 this is a plain "first by X, then by Y" ordering.
"""
import re

NAMES = {
    "coverage": "coverage", "episodes": "coverage", "seasons": "coverage",
    "language": "language", "languages": "language", "lang": "language",
    "audio": "audio", "subs": "subs", "subtitles": "subs",
    "platform": "platform", "platforms": "platform", "service": "platform", "services": "platform",
    "country": "country", "countries": "country",
}
Level = list[tuple[str, float]]  # [(category, weight), ...]
DEFAULT: list[Level] = [[("coverage", 1.0)], [("subs", 1.0)], [("audio", 1.0)], [("country", 1.0)], [("platform", 1.0)]]
_levels: list[Level] = DEFAULT


def _item(text: str, weight=None) -> tuple[str, float]:
    """'country', 'country:0.5', 'country=0.5' or 'country*0.5'."""
    m = re.fullmatch(r"\s*([A-Za-z]+)\s*(?:[:=*]\s*(\d*\.?\d+))?\s*", str(text))
    if not m or m[1].lower() not in NAMES:
        raise ValueError(f"unknown rank category {str(text).strip()!r}; use coverage, language (or audio, subs), platform, country")
    if weight is None:
        weight = float(m[2]) if m[2] else 1.0
    if isinstance(weight, bool) or not isinstance(weight, (int, float)) or weight < 0:
        raise ValueError(f"rank weight for {m[1]} must be a number, 0 or more")
    return NAMES[m[1].lower()], float(weight)


def parse(value) -> list[Level]:
    """CLI: "coverage+country:0.5,language" (',' = next level, '+'/';' = same level).
    TOML: ["coverage", "language"], [["coverage", "country"], "language"], [{coverage = 1, country = 0.5}, ...]."""
    levels: list[Level] = []
    if isinstance(value, str):
        levels = [[_item(x) for x in re.split(r"[;+]", part) if x.strip()] for part in value.split(",")]
    elif isinstance(value, list):
        for entry in value:
            if isinstance(entry, str):
                levels.append([_item(entry)])
            elif isinstance(entry, list) and all(isinstance(x, str) for x in entry):
                levels.append([_item(x) for x in entry])
            elif isinstance(entry, dict):
                levels.append([_item(k, v) for k, v in entry.items()])
            else:
                raise ValueError("rank entries must be a category, a list of categories, or {category = weight}")
    else:
        raise ValueError("rank must be a string or a list")
    levels = [lv for lv in levels if lv]
    seen: set[str] = set()
    for lv in levels:
        for cat, _ in lv:
            if cat in seen:
                raise ValueError(f"rank: {cat} is listed twice")
            seen.add(cat)
    if "language" in seen and seen & {"audio", "subs"}:
        raise ValueError("rank: use either language, or audio and subs separately")
    if not levels:
        raise ValueError("rank is empty")
    return levels


def set_levels(levels: list[Level] | None) -> None:
    global _levels
    _levels = levels or DEFAULT


def levels() -> list[Level]:
    return _levels


def describe(lv: list[Level] | None = None) -> str:
    """'coverage + country ×0.5, then language'."""
    return ", then ".join(" + ".join(c if w == 1 else f"{c} ×{w:g}" for c, w in level) for level in lv or _levels)


def score(rows: list[tuple[object, dict]]) -> dict[object, tuple[tuple[float, ...], dict[str, int]]]:
    """rows: [(key, {category: value (lower is better)})] -> {key: (score per level, place per category)}.
    Places are relative to these rows, so the same option can get another place among other options."""
    cats = {c for lv in _levels for c, _ in lv}
    positions = {c: {v: i for i, v in enumerate(sorted({vals[c] for _, vals in rows}), 1)} for c in cats}
    result = {}
    for key, vals in rows:
        places = {c: positions[c][vals[c]] for c in cats}
        result[key] = (tuple(round(sum(w * places[c] for c, w in lv), 9) for lv in _levels), places)
    return result
