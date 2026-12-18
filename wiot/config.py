"""Load every CLI option from one TOML file (command-line options override it).

    titles    = ["One Piece", "The Last of Us"]      # or "titles.txt"
    countries = ["BE", "NL", "Japan"]                # or "countries.txt" / "BE,NL"
    platforms = ["netflix", "hbo"]                   # or "netflix,hbo" / a file
    audio     = ["ja"]                               # each entry is one requirement
    subs      = [["nl", "en"]]                       # a list (or "nl,en") = any of these
    type      = "series"                             # "movie" | "series"
    complete  = true
"""

import tomllib
from pathlib import Path

LIST_KEYS = {"titles", "countries", "platforms"}
LANG_KEYS = {"audio", "subs"}
BOOL_KEYS = {"first", "names", "json", "complete", "details", "refresh", "all"}
OTHER_KEYS = {"type", "candidates", "rank"}
KEYS = LIST_KEYS | LANG_KEYS | BOOL_KEYS | OTHER_KEYS


class ConfigError(ValueError):
    pass


def load(path: str) -> dict:
    """Validated config; strings that name a file (relative to the TOML) become absolute paths."""
    p = Path(path)
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except OSError as e:
        raise ConfigError(f"can't read {path}: {e.strerror}")
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}")
    if unknown := sorted(set(data) - KEYS):
        raise ConfigError(f"{path}: unknown key(s) {', '.join(unknown)}; valid: {', '.join(sorted(KEYS))}")

    def resolve(value: str) -> str:
        candidate = p.parent / value
        return str(candidate) if candidate.is_file() else value

    out: dict = {}
    for key, value in data.items():
        if key in LIST_KEYS:
            if isinstance(value, str):
                out[key] = resolve(value)  # comma list or file, handled like the CLI option
            elif isinstance(value, list) and all(
                    isinstance(v, str) or (key != "titles" and isinstance(v, list)
                                           and all(isinstance(x, str) for x in v)) for v in value):
                out[key] = value  # titles as-is (they may contain commas); others: each element is a tier
            else:
                raise ConfigError(f"{path}: {key} must be a string or a list"
                                  + (" of strings" if key == "titles" else " (inner lists = equal priority)"))
        elif key in LANG_KEYS:
            items = value if isinstance(value, list) else [value]
            groups = []
            for item in items:
                if isinstance(item, str):
                    groups.append(resolve(item))
                elif isinstance(item, list) and all(
                        isinstance(v, str) or (isinstance(v, list) and all(isinstance(x, str) for x in v))
                        for v in item):
                    # list = alternatives in order of preference; an inner list = equally good
                    groups.append(",".join(";".join(v) if isinstance(v, list) else v for v in item))
                else:
                    raise ConfigError(f"{path}: {key} entries must be strings or lists")
            out[key] = groups
        elif key in BOOL_KEYS:
            if not isinstance(value, bool):
                raise ConfigError(f"{path}: {key} must be true or false")
            out[key] = value
        elif key == "type":
            kind = {"movie": "movie", "movies": "movie", "tv": "tv", "series": "tv"}.get(str(value).lower())
            if not kind:
                raise ConfigError(f"{path}: type must be \"movie\" or \"series\"")
            out[key] = kind
        elif key == "rank":
            from .rank import parse
            try:
                parse(value)  # check now, so the error names the file
            except ValueError as e:
                raise ConfigError(f"{path}: {e}") from None
            out[key] = value
        elif key == "candidates":
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ConfigError(f"{path}: candidates must be a positive whole number")
            out[key] = value
    return out
