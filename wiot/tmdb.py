"""Minimal async TMDB v3 client with concurrency limiting and retry on 429/5xx."""

import asyncio
import random

import httpx

BASE_URL = "https://api.themoviedb.org/3"


class TMDBError(RuntimeError):
    pass


class TMDB:
    def __init__(self, credential: str, concurrency: int = 20):
        headers = {"Accept": "application/json"}
        self._auth_params: dict[str, str] = {}
        # v4 "API Read Access Token" is a JWT (starts with eyJ); otherwise a v3 api_key.
        if credential.startswith("eyJ"):
            headers["Authorization"] = f"Bearer {credential}"
        else:
            self._auth_params["api_key"] = credential
        self._client = httpx.AsyncClient(base_url=BASE_URL, headers=headers, timeout=30)
        self._sem = asyncio.Semaphore(concurrency)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get(self, path: str, **params) -> dict:
        clean = {k: v for k, v in params.items() if v is not None}
        query = {**self._auth_params, **clean}
        last = "no response"
        for attempt in range(7):
            async with self._sem:
                try:
                    r = await self._client.get(path, params=query)
                except httpx.TransportError as e:
                    r, last = None, type(e).__name__
            if r is not None:
                if r.status_code == 200:
                    return r.json()
                last = f"HTTP {r.status_code}"
                if r.status_code == 401:
                    raise TMDBError("TMDB rejected the credential (HTTP 401): check TMDB_API_KEY")
                if r.status_code != 429 and r.status_code < 500:
                    # Never put the URL in the message: it carries the api_key.
                    raise TMDBError(f"{last} for {path} {clean}")
            retry_after = r.headers.get("Retry-After") if r is not None else None
            delay = float(retry_after) if retry_after else min(2**attempt, 30)
            await asyncio.sleep(delay + random.random())
        raise TMDBError(f"giving up on {path} {clean} after retries ({last})")

    async def regions(self) -> dict[str, str]:
        data = await self.get("/watch/providers/regions", language="en-US")
        return {r["iso_3166_1"]: r["english_name"] for r in data["results"]}

    async def search(self, query: str) -> list[dict]:
        data = await self.get("/search/multi", query=query, include_adult="false", language="en-US")
        return [h for h in data["results"] if h.get("media_type") in ("movie", "tv")]

    async def watch_providers(self, media_type: str, tmdb_id: int) -> dict[str, dict]:
        data = await self.get(f"/{media_type}/{tmdb_id}/watch/providers")
        return data.get("results", {})

    async def imdb_id(self, media_type: str, tmdb_id: int) -> str | None:
        data = await self.get(f"/{media_type}/{tmdb_id}/external_ids")
        return data.get("imdb_id") or None

    async def season_episodes(self, tmdb_id: int) -> dict[str, int]:
        """Regular seasons of a series: {season name: episode count} (specials excluded)."""
        data = await self.get(f"/tv/{tmdb_id}")
        return {s["name"]: s.get("episode_count") or 0 for s in data.get("seasons", []) if s.get("season_number")}
