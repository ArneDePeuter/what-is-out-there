<h1 align="center">what is out there</h1>

<p align="center"><b>Where can I watch this, in my language, with every episode?</b><br>
One question, asked of every streaming service in every country you can reach.</p>

<p align="center"><img src="docs/img/web.jpg" alt="The web app: a question with blanks for the title and languages, posters to pick the right match, and a table of countries where One Piece streams with Japanese audio and English subtitles" width="760"></p>

## What it does

- **Asks the question you actually have.** Not just "is it on Netflix", but "where does it have Japanese audio, English subtitles and all 23 seasons".
- **Looks everywhere at once.** Every country on your list and every service you use, in a single lookup.
- **Points at the best option.** A ★ marks where to watch, ranked by episodes, languages, then your preferred countries and services. You choose the order.
- **Tells you why the rest fail.** "No English subtitles" or "only 4 of 23 seasons", instead of a silent no.
- **Runs where you are.** A web app that works on your phone, or a command-line tool with JSON output.

<p align="center">
  <img src="docs/img/phone-pick.jpg" alt="Picking a title on a phone" width="260">
  &nbsp;&nbsp;
  <img src="docs/img/phone-results.jpg" alt="Results on a phone, one block per country" width="260">
</p>

<p align="center"><img src="docs/img/terminal.png" alt="The same lookup in the terminal: a table of countries with Japanese audio, English subtitles and all 23 seasons, the United States and Canada starred" width="760"></p>

## Get started

**1. Keys.** Copy `.env.example` to `.env` and fill in:

- `TMDB_API_KEY`: where titles stream. Free at [themoviedb.org](https://www.themoviedb.org/settings/api).
- `RAPIDAPI_KEY`: audio, subtitles and seasons, from the [Streaming Availability API](https://rapidapi.com/movie-of-the-night-movie-of-the-night-default/api/streaming-availability). The free plan has 1,000 requests a month. Optional: without it, you only see where a title streams.

**2. Run the web app** and open http://localhost:8000:

```sh
docker build -t wiot .
docker run -d --name wiot --env-file .env -p 127.0.0.1:8000:8000 \
  -v wiot-cache:/cache --restart unless-stopped wiot
```

**Or the command line**, with [uv](https://docs.astral.sh/uv/):

```sh
uv sync
uv run wiot "one piece" -c BE,NL,US --audio ja --subs nl,en
```

## More

- [**Web app**](docs/web.md): running it, opening it on your phone, updating it
- [**Command line**](docs/cli.md): every option, from languages and priorities to ranking, JSON and config files
- [`config/`](config/): ready-made country lists
- [`wiot/services.py`](wiot/services.py): the streaming services it knows

**Good to know:** only titles included in a subscription count, not rentals or add-on channels. Language data covers about 65 countries; elsewhere you only see that a title is there. A lookup with languages costs one API request per title, and repeating it within 24 hours is free.

*This product uses the TMDB API but is not endorsed or certified by TMDB. Streaming data is by JustWatch and the Streaming Availability API.*
