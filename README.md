# what-is-out-there

Where can I watch this title, in which language, and with every episode? `wiot` checks Netflix, Prime Video and HBO Max (and optionally Disney+, Apple TV+, Paramount+ and Crunchyroll) in every NordVPN country, and marks the best place to watch with a ★.

It runs as a **web app** in a container, or as a **command-line tool**. Everything is looked up live; nothing is stored except a 24-hour cache.

## Setup

You need API keys in a `.env` file:

```sh
cp .env.example .env
```

- `TMDB_API_KEY`: where titles stream. Free at https://www.themoviedb.org/settings/api.
- `RAPIDAPI_KEY`: audio, subtitles and seasons, from the [Streaming Availability API](https://rapidapi.com/movie-of-the-night-movie-of-the-night-default/api/streaming-availability) (free **Basic** plan, 1,000 requests a month). Optional: without it, you only see where a title streams.

## Run

**Web app** ([docs/web.md](docs/web.md)):

```sh
docker build -t wiot .
docker run -d --name wiot --env-file .env -p 127.0.0.1:8000:8000 -v wiot-cache:/cache --restart unless-stopped wiot
```

Then open http://localhost:8000.

**Command line** ([docs/cli.md](docs/cli.md)), with [uv](https://docs.astral.sh/uv/):

```sh
uv sync
uv run wiot "one piece" -c BE,NL,US --audio ja --subs nl,en
```

## Good to know

- Only titles included in a subscription count, not ones to rent or buy, and not add-ons like "HBO Max Amazon Channel".
- Language data covers about 65 countries. Elsewhere you only see that a title is there.
- A lookup with languages costs one API request per title; repeating it within 24 hours is free.
- The country lists are in [`config/`](config/), the streaming services in [`wiot/services.py`](wiot/services.py).

This product uses the TMDB API but is not endorsed or certified by TMDB. Streaming data is by JustWatch and the Streaming Availability API.
