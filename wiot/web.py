"""Web interface: `uvicorn wiot.web:app` (or `wiot-web`). Same lookups as the CLI, via wiot.core.

Text from the browser is only ever parsed as text: country lists come from the presets in the
config folder (by name, from a fixed list) or from what was typed, never from a path.
"""
import base64
import os
import re
import secrets
import time
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import core
from . import rank as rank_mod
from . import services
from .live import describe

load_dotenv()
STATIC = Path(__file__).parent / "static"
CONFIG_DIR = Path(os.environ.get("WIOT_CONFIG_DIR") or Path(__file__).parent.parent / "config")
PASSWORD = os.environ.get("WIOT_PASSWORD", "")
MAX_TITLES = 10  # per check: each title can cost one Streaming Availability request
HIT_KEYS = ("id", "media_type", "title", "name", "original_title", "original_name", "release_date",
            "first_air_date", "overview", "poster_path")

app = FastAPI(title="wiot", docs_url=None, redoc_url=None)


@app.middleware("http")
async def password(request: Request, call_next):
    """Optional HTTP Basic auth (any user name) when WIOT_PASSWORD is set."""
    if PASSWORD and request.url.path != "/healthz":
        given = ""
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("basic "):
            try:
                given = base64.b64decode(auth[6:]).decode().split(":", 1)[1]
            except (ValueError, IndexError, UnicodeDecodeError):
                given = ""
        if not secrets.compare_digest(given.encode(), PASSWORD.encode()):
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="wiot"'})
    return await call_next(request)


@app.exception_handler(core.Error)
async def user_error(_request: Request, e: core.Error):
    return JSONResponse({"error": str(e)}, status_code=400)


# ── presets (config/*.txt) ────────────────────────────────────────────────────

def presets() -> dict[str, Path]:
    return {f.stem: f for f in sorted(CONFIG_DIR.glob("*.txt"))} if CONFIG_DIR.is_dir() else {}


def preset_tiers(name: str) -> list[list[str]]:
    path = presets().get(name)
    if path is None:
        raise core.Error(f"unknown country list: {name}")
    with path.open(encoding="utf-8") as f:
        return core.dedupe_tiers(re.split(r"[,;+]", ln.split("#", 1)[0]) for ln in f)


_regions: tuple[float, dict] | None = None


async def regions(cred: str) -> dict[str, str]:
    """TMDB's country list, kept for a day."""
    global _regions
    if _regions is None or time.time() - _regions[0] > 86400:
        _regions = (time.time(), await core.regions(cred))
    return _regions[1]


# ── API ───────────────────────────────────────────────────────────────────────

@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html")


@app.get("/healthz")
async def healthz():
    return {"ok": True}


def language_names() -> list[dict]:
    """Languages with a two-letter code, by name: [{"code": "ja", "name": "Japanese"}, ...]."""
    import pycountry
    out = {}
    for lang in pycountry.languages:
        if code := getattr(lang, "alpha_2", None):
            name = getattr(lang, "common_name", None) or lang.name
            out[code] = re.sub(r"\s*\(.*\)$", "", name).split(";")[0].strip().removeprefix("Modern ")
    return sorted(({"code": c, "name": n} for c, n in out.items()), key=lambda l: l["name"])


@app.get("/api/options")
async def options():
    from . import sa as sa_mod
    return {"presets": list(presets()), "languages": bool(sa_mod.credentials()),
            "language_names": language_names(),
            "rank": rank_mod.describe(rank_mod.DEFAULT).replace(", then ", ","),
            "platforms": [{"id": k, "label": s.label, "color": s.web, "default": s.default}
                          for k, s in services.SERVICES.items()]}


@app.get("/api/search")
async def search(q: str, type: str | None = None):
    q = q.strip()
    if not q:
        return []
    cred = core.tmdb_credentials()
    _, (found,) = await core.search(cred, [q])
    if type in ("movie", "tv"):
        found = [h for h in found if h["media_type"] == type]
    return [{**describe(h), "poster": h.get("poster_path"), "hit": {k: h[k] for k in HIT_KEYS if k in h}}
            for h in found[:12]]


class Check(BaseModel):
    hits: list[dict] = Field(min_length=1)
    preset: str | None = None  # a config/*.txt name; else `countries` text; neither = all NordVPN countries
    countries: str = ""
    platforms: str = ""
    audio: list[str] = []
    subs: list[str] = []
    complete: bool | None = None
    details: bool = False
    refresh: bool = False
    rank: str = ""


@app.post("/api/check")
async def check(body: Check):
    if len(body.hits) > MAX_TITLES:
        raise core.Error(f"at most {MAX_TITLES} titles at once")
    hits = []
    for h in body.hits:
        if h.get("media_type") not in ("movie", "tv") or not isinstance(h.get("id"), int):
            raise HTTPException(422, "bad title")
        hits.append({k: h[k] for k in HIT_KEYS if k in h})
    try:
        levels = rank_mod.parse(body.rank) if body.rank.strip() else None
    except ValueError as e:
        raise core.Error(str(e)) from None
    if body.preset:
        countries = preset_tiers(body.preset)
    else:
        countries = core.parse_tiers(body.countries) or None
    settings = core.Settings(
        countries=countries, platforms=core.parse_tiers(body.platforms) or None,
        audio=[a for a in body.audio if a.strip()], subs=[s for s in body.subs if s.strip()],
        complete=body.complete, details=body.details, refresh=body.refresh, rank=levels)
    cred = core.tmdb_credentials()
    plan = core.plan(settings, await regions(cred))
    lookup = await core.fetch(cred, hits, plan)
    return core.report(lookup)  # synchronous: the ranking state it sets can't be changed in between


def main() -> None:
    import uvicorn
    uvicorn.run("wiot.web:app", host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 8000)))
