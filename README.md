# what-is-out-there

Shows where titles stream on **Netflix, Prime Video and HBO Max** in every **NordVPN country**. It looks everything up live on the TMDB API, whose streaming data comes from JustWatch, so nothing is stored locally.

## Setup

1. Get a free TMDB API key at https://www.themoviedb.org/settings/api
2. Run:
```sh
uv sync
cp .env.example .env      # then put your key in .env
```

## Usage

```sh
uv run wiot "one piece, the last of us"            # all NordVPN countries
uv run wiot "one piece" -c BE,NL,Japan,UK --names  # codes or English names
uv run wiot titles.txt -c countries.txt            # read titles and countries from files
uv run wiot dune --type series -p netflix,hbo     # or --type movie
uv run wiot titles.txt --first --json              # no questions; take the top match for each title
```

For each title, a menu lists the matching movies and series with their year and a short summary. Use the arrow keys to move, space to tick one or more, and Enter to confirm. The top match is ticked already, so Enter on its own selects it.

### Languages and episodes

```sh
uv run wiot "one piece" --audio ja --subs nl,en             # Japanese audio, Dutch or English subs, every season
uv run wiot "one piece" --audio ja --partial                 # also countries with only some seasons
uv run wiot dune -a en -s nl -s fr                           # requires Dutch AND French subtitles
uv run wiot "the last of us" --details -c BE,NL              # show languages and episode coverage; no filtering
```

- `-a/--audio` and `-s/--subs` take codes (`nl`, `dut`) or English names (`Dutch`). Commas mean "any of these". Repeat the flag to require several languages.
- **Episodes column** (series only): how many episodes are available with your required languages, e.g. One Piece on Netflix Belgium: `130/1180  4/23 seasons`. Availability is known per season, and TMDB supplies each season's episode count; both use TMDB's season list, which for One Piece is its story arcs. A season that is only partly available counts in full. Streaming Availability has per-episode data for only some seasons, so it isn't used. Rows are sorted best coverage first.
- **Complete by default** (series): with `--audio`/`--subs`, a country only counts if every season is available with the required languages. Countries with only some seasons are listed under "Available, but doesn't match". `--partial` (or `complete = false`) shows them as matches instead. `--details` on its own shows everything, unless you add `--complete`.
- This data comes from the [Streaming Availability API](https://docs.movieofthenight.com), which is updated daily and covers about 65 countries. Subscribe to its free **Basic** plan on [RapidAPI](https://rapidapi.com/movie-of-the-night-movie-of-the-night-default/api/streaming-availability) and put the key in `.env` as `RAPIDAPI_KEY=`. A key from movieofthenight.com also works, as `SA_API_KEY=`.
- **Quota:** the free plan allows 1,000 requests a month. Each title costs one request, plus one a week for the country list. The remaining count is shown under the results.
- **Cache:** responses are kept for 24 hours in `~/.cache/wiot/`, because the API's data updates daily. Rerunning a title within that time, even with other countries or languages, costs no requests. `--refresh` fetches fresh data anyway. The "?" group comes from TMDB and costs no extra requests.

### Priority and ★

The order you list things in is your preference. Give things **the same priority** like this:

| Where | Same priority | Next priority |
|---|---|---|
| Command line, TOML string | `+` or `;` (`-c BE+NL,US`, `-c "BE;NL,US"`) | `,` |
| A `.txt` file | the same line (`BE, NL`) | the next line |
| A TOML list | an inner list (`[["BE", "NL"], "US"]`) | the next element |

This works for countries, platforms and languages. `--subs nl,en` prefers Dutch; `--subs nl+en` takes either, equally. In an `--audio`/`--subs` file, each line is one requirement written as on the command line. Without a list (all NordVPN countries, all three platforms), everything has equal priority.

Results are ranked by default by:

1. **Coverage:** all episodes before some.
2. **Subtitles:** your preferred subtitle language before the next one.
3. **Audio:** likewise for audio.
4. **Country priority**
5. **Platform priority**

A later category only decides when the ones before it tie. `--rank` (or `rank` in the TOML) changes that order, with the same syntax:

```sh
--rank country,coverage              # closest country first, then the most episodes
--rank coverage+country,language     # coverage and country count equally, then language
--rank coverage+country:0.5          # ...with country counting half
--rank subs:0.5+audio,country        # audio and subtitles separately
```
```toml
rank = [["coverage", "country"], "language"]
rank = [{ coverage = 1, country = 0.5 }, "language"]
```

Categories: `coverage`, `subs`, `audio`, `country`, `platform`, or `language` for audio and subtitles as one (audio first). A category you leave out is ignored. When categories share a level, each option gets its **place** in each of them among the options shown (1 = best; equal values share a place). The places, times their weights, are added up, and the lowest total wins. So with `coverage+country`, Belgium with some episodes (coverage 2nd, country 1st: 3) beats the US with all of them (coverage 1st, country ring 6th: 7). `--json` shows each option's `places` and `score` under `ranking`.

By default only the matches are shown, with one line counting the rest, e.g. `+ 54 countries not matching · 20 without language data (--all)`. `--all` (or `all = true`) shows three tables: "✓ Matches", then two more. "✗ Available, but doesn't match" shows the cause in red: "no en" in Audio or Subtitles, or the Seasons/Episodes count when it's incomplete. "No language data" lists, per service, the countries where TMDB says the title is available but audio and subtitles are unknown. Below all titles, one line counts your countries without any streaming data (the same for every title); with `--all` it lists them. The best options are marked with **★** in the results: before the row in the language table, instead of ✓ in the grid, and before the country code in long lists. Ties are all starred. A single match is starred. If several rows all tie, nothing is starred. If no country has every episode, the best partial matches are shown instead, with a note. Without language options there's no coverage or language data, so stars follow platform and country priority. `--json` lists the same options under `best`.

### Web app

The same lookups in the browser: type a title, pick the matches (with posters), set languages and countries, and see the same tables as in the terminal.

With Docker:

```sh
docker build -t wiot .
docker run -d --name wiot --env-file .env -p 127.0.0.1:8000:8000 -v wiot-cache:/cache --restart unless-stopped wiot
```

Then open http://localhost:8000. After changing the code: `docker build -t wiot . && docker rm -f wiot`, then the same `docker run`.

Without Docker:

```sh
uv run --extra web wiot-web      # http://127.0.0.1:8000
```

- Keys come from `.env` (`--env-file`) and stay on the server; the image never contains them.
- The country lists in `config/` appear in the menu; "countries I choose" takes the same text as `-c` (`BE+NL, US, Japan`).
- Streaming Availability answers are cached in the `wiot-cache` volume, so a restart doesn't cost requests.
- `-p 127.0.0.1:8000:8000` listens on this machine only; `-p 8000:8000` opens it to your network. Before doing that, set `WIOT_PASSWORD` in `.env`: every lookup can use your monthly requests.
- The page asks the server for at most 10 titles at once, and never reads files named in what you type.

### JSON output

`--json` (or `json = true`) prints JSON instead of the tables, with no menu (the top match per title is used when output goes to a file or pipe) and nothing else on standard output:

```sh
uv run wiot "one piece" -c config/nordvpn.txt --audio ja --subs en --json > one-piece.json
```

- `countries`: the countries checked; `skipped`: your countries without any streaming data
- `results[]`: per title `title`, `year`, `media_type` (`movie`/`series`), `tmdb_id`, and `best` (`options`: tied best country + platform, `partial`)
- plain mode: `availability` per platform (list of countries)
- with language options: `details[country][platform]` with `audio`, `subs`, `seasons`, `episodes` (matching / total), `available` (regardless of languages), `ok`, `why` (e.g. "no en subtitles"), `fail` (which part fails); plus `unchecked` (available, no language data), `not_covered`, `requests_left`

Unlike the tables, JSON always includes everything, with no `--all` needed.

### One file with everything

```sh
uv run wiot config/example.toml                  # or: uv run wiot -f config/example.toml
uv run wiot config/example.toml -c US --partial  # options on the command line override the file
```

See [`config/example.toml`](config/example.toml). Every option has a key there. Values can be lists, comma-separated strings, or paths to files (relative to the TOML file).

**Platforms:** `-p netflix,prime,hbo` in order of preference, `netflix+hbo` for equal, or a file. The default is Netflix, Prime Video and HBO Max, all equal. Common names work too: `Prime Video`, `amazon`, `HBO Max`, `max`, `Disney+`.

Also known, but only looked up when you name them (or switch them on under ⚙ in the web app): `disney` (Disney+), `apple` (Apple TV+), `paramount` (Paramount+), `crunchyroll`. Only services in many countries are listed: with a VPN, a national one adds little. They're listed in `wiot/services.py`.

**Files:** every list option accepts a file: titles, countries, platforms, and `--audio`/`--subs` (one requirement per line; commas on a line mean "any of these"). Put one item per line. `#` starts a comment. In a countries or platforms file, several on one line (separated by commas) have the same priority. In a titles file, commas are part of the title (e.g. `Love, Death & Robots`).

**Countries:** by default, every country in NordVPN's live country list (`api.nordvpn.com`) that TMDB has streaming data for. If NordVPN's list can't be fetched, a saved copy is used. Ready-made lists are in `config/`:

- `config/nordvpn.txt`: all NordVPN countries (all have OpenVPN servers for routers), one per line, to reorder yourself
- `config/nordvpn-ovpn-belgium-centered.txt`: the same countries by distance from Belgium, in rings (Belgium; neighbours up to 350 km; up to 1,000 km; …), each ring one line of equal priority. The ★ then goes to the closest country that matches.

Countries without streaming data are skipped with a note. Only unknown names or codes are an error.

**What counts:** only titles included in the subscription (flatrate or ad tier), not ones to rent or buy. Add-ons resold as "Amazon Channel" subscriptions are excluded.

**Typos:** the search is TMDB's, so misspellings like "one peice" won't match. Different casing and partial titles do.

This product uses the TMDB API but is not endorsed or certified by TMDB. Streaming data is by JustWatch.
