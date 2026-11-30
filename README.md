# NBA Lineup Evaluator

A full-stack basketball analytics app that rolls possession-level play-by-play data up into **n-man lineup** performance (1 to 5 players), then shows it in a dashboard built for coaches and front-office staff.

- **Backend:** Django + Django REST Framework, PostgreSQL
- **Frontend:** Angular + Angular Material
- **Deploy:** Vercel services (one project and domain), or Railway (separate services)

## Features

### API
`GET /api/v1/lineups` aggregates every possession into every lineup combination of the requested size, on both offense and defense.

| Query param       | Default             | Description                                  |
| ----------------- | ------------------- | -------------------------------------------- |
| `lineup_size`     | `5`                 | Lineup size, 1 to 5 (1 gives player on/off)  |
| `min_possessions` | `0`                 | Drop lineups below a sample threshold        |
| `team_id`         | none                | Restrict to one team                         |
| `sort_by`         | `total_possessions` | Sort key for the response                    |

Each lineup record includes summed box-score stats for both ends, plus derived metrics:

- Offensive / defensive / **net rating** (points per 100 possessions)
- eFG%, FG%, TS%, FT rate
- Turnover rate (committed and forced)
- OREB% / DREB% (rebounds over rebound opportunities)

`GET /api/v1/lineups/suggested-counter` returns the 5-man lineup that scores highest for countering a type of opponent, plus the stats and weights used to choose it. It returns `{}` if no lineup qualifies, and a 400 error if `counter_type` isn't recognized.

| Query param       | Default      | Description                                                       |
| ----------------- | ------------ | ----------------------------------------------------------------- |
| `counter_type`    | `rebounding` | Type of opponent to counter (see below)                           |
| `team_id`         | none         | Only choose from one team. Scores still use the whole league      |
| `min_possessions` | `30`         | Minimum total possessions for a lineup to qualify (1 or higher)   |

| `counter_type`       | Stats and weights (↓ means lower is better)                                                                          |
| -------------------- | -------------------------------------------------------------------------------------------------------------------- |
| `rebounding`         | DREB% 40%, OREB% 25%, net rating 20% (cut in half first), forced TOV% 15%                                            |
| `perimeter_shooting` | Opponent 3PA rate ↓ 25%, opponent 3P% ↓ 25%, own 3P% 15%, own 3PA rate 15%, opponent eFG% ↓ 10%, net rating 10%      |
| `inside_scoring`     | Opponent 2P% ↓ 40% (all 2-point shots, because the data has no shot locations), DREB% 35%, blocks per defensive possession 25% |
| `ball_pressure`      | Own TOV% ↓ 60%, TS% 40%                                                                                              |
| `foul_drawing`       | Opponent FT rate ↓ 50%, fouls per defensive possession ↓ 50%                                                         |
| `elite_defense`      | Own eFG% 40%, OREB% 30%, own TOV% ↓ 30%                                                                              |

`rebounding` adds up the weighted stat values. The other types rank each stat against every qualifying lineup in the league, then combine those ranks using the weights. If a lineup has no attempts to measure for a stat, it gets a middle rank. The weights are judgment calls, not the result of a trained model.

`GET /api/v1/lineups/counter-types` lists the available types with their labels and descriptions.

`GET /api/v1/dataset` returns the loaded data's source, seasons, number of games, dates and teams. The dashboard uses it for the team filter and data credit.

### Dashboard
- Sortable, filterable lineup table with lineup-size, team and minimum-possession filters
- Suggested counter lineup with a picker for six opponent types. It shows the stats and weights behind each choice and follows the team filter
- Highlight cards for net rating, offensive rating and DREB%, limited to lineups with at least 30 total possessions (the table still shows smaller samples)
- Metric glossary modal listing each formula
- CSV export of the current filtered view
- Raw API response viewer at `/lineups-summary-api`

## Project structure

```
backend/
  app/helpers/lineups.py   # aggregation and derived metrics
  app/helpers/counters.py  # counter types, weights and scoring
  app/views/lineups.py     # API views and query-param parsing
  app/nba/                 # NBA.com downloads and possession builder
  app/management/commands/import_nba.py
  scripts/ingest_raw_data.py
  raw_data/                # sample dataset (fictional teams and players)
frontend/
  src/app/lineups-summary/ # main dashboard component
  server.js                # production static server + runtime config
```

## Tests

From `backend/`, with `DEBUG=True` or `DJANGO_SECRET_KEY` set:

```bash
python manage.py test app.tests    # no database needed
```

## Running locally

### 1. Database
Install PostgreSQL, then:

```sql
CREATE DATABASE nba_lineup_evaluator_db;
\c nba_lineup_evaluator_db
CREATE SCHEMA app;
```

Copy `.env.example` to `backend/.env` and set `DATABASE_URL` to match your Postgres user and password.

### 2. Backend (Python 3.12)

```bash
cd backend
python -m venv .venv
.venv/Scripts/activate        # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
PYTHONPATH=. python scripts/ingest_raw_data.py
python manage.py runserver    # http://localhost:8000
```

### 3. Frontend (Node 22)

```bash
cd frontend
npm install
npm start                     # http://localhost:4200
```

## Deployment

### Vercel

`vercel.json` deploys both apps as one project: `/api/*` goes to the `backend` service (Django) and everything else goes to the `frontend` service (Angular). The browser calls the API on the same domain, so leave `BACKEND_PUBLIC_DOMAIN` unset.

Set these in the Vercel project before the first deploy:

- `DATABASE_URL`: a hosted PostgreSQL database
- `DJANGO_SECRET_KEY`: required whenever `DEBUG` is off
- `ALLOWED_HOSTS`: the site's main `.vercel.app` hostname and any custom domains, separated by commas, without `https://` (for example, `your-project.vercel.app`). When access to system environment variables is enabled, the hostnames in Vercel's deployment, branch and production URL variables are added too, but the production one may not be the domain you use. Redeploy after changing it.

Before using the app, create the `app` schema in that database, then run the migrations and ingest script against it.

### Railway

The app is also set up for Railway with a Postgres service, a `backend` service (root `backend/`) and a `frontend` service (root `frontend/`).

**Backend variables:** `DATABASE_URL`, `DJANGO_SECRET_KEY`, `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `DJANGO_SETTINGS_MODULE=app.settings`

**Frontend variables:** `BACKEND_PUBLIC_DOMAIN` (the backend's public origin, without `/api/v1`). The frontend reads it at runtime through `/config.js`, so changing it does not need a rebuild.

## About the data

The app can use either of these, but not both in the same database:

- **Sample data:** `backend/raw_data` has fictional teams (Justice League, The Avengers, Tune Squad) and players.
- **NBA data:** regular season games from [NBA.com](https://www.nba.com/), downloaded with [nba_api](https://github.com/swar/nba_api).

Each possession lists the five offensive and five defensive players on court.

### NBA data terms

NBA statistics are subject to the [NBA.com Terms of Use](https://www.nba.com/termsofuse), which limit how statistics can be used and published. Read them before publishing NBA data. Giving credit is required, but it does not grant permission by itself.

When NBA data is loaded, the dashboard and CSV exports credit NBA.com and nba_api. Keep that credit if you change them. Downloaded files are saved in `backend/nba_cache`, which Git ignores. Do not commit them.

Possessions and lineup metrics are calculated by this project and are not official NBA statistics. This project is not affiliated with or endorsed by the NBA or nba_api.

### Import NBA games

Run the import from your own computer. NBA.com does not respond to many cloud servers, and the deployed API does not install nba_api.

From `backend`, with the virtual environment active:

```bash
pip install -r requirements-import.txt

# Download and check games without using the database
python manage.py import_nba --team BOS --limit 10 --dry-run

# Save them to the database in DATABASE_URL
python manage.py migrate
python manage.py import_nba --team BOS --limit 10
```

If the database has the sample data, the import stops. To switch to NBA data, add `--replace-existing`. **This deletes every game, team, player and possession in the database.** If any selected game fails, nothing is replaced. Check the database name and host that the command prints first.

| Option               | Description                                                          |
| -------------------- | -------------------------------------------------------------------- |
| `--team BOS`         | Import one team's games, using its abbreviation                      |
| `--all-teams`        | Import every team's games (see the limits below)                     |
| `--season 2025-26`   | Season to import (default: `2025-26`)                                |
| `--limit 10`         | Use only the first N games of the season                             |
| `--dry-run`          | Download and check games without using the database                  |
| `--refresh`          | Download and import the selected games again                         |
| `--replace-existing` | Delete all existing data first                                       |
| `--delay 1.5`        | Seconds to wait between NBA.com requests                             |

To add games, run the command again with a higher `--limit` and without `--replace-existing`. Games already in the database are skipped, and saved downloads are reused, so you can also rerun it after it stops.

With `--team`, opponents are included only for their games against that team. Their samples are much smaller, so comparisons between teams are not fair.

### How possessions are built

NBA.com does not provide a possession table. The importer combines play-by-play (what happened) with game rotations (when each player was on court). Each possession is credited to the players on court when its points were last scored. If there were no points, it uses the players on court when the possession ended.

A game is saved only if both teams' points, field goals, 3-pointers, free throws, assists, steals and blocks match NBA.com. If not, the game is skipped and reported.

During development, the builder was compared with official box scores for 25 games from 2025-26. The 14 chosen at random were not used to develop it. Across all 50 team totals:

- Those totals, personal fouls and offensive rebounding percentage (to within rounding) all matched.
- Possession counts matched 45 times and were one short 5 times.
- Player plus/minus, based on possessions, matched for 512 of 561 player totals. The rest were off by 1 or 2 points.

Small plus/minus differences are expected:

- A possession has one lineup, even if players change during it.
- Technical free throws are not part of a possession, so they are added to the shooting team's next possession, or its last one if there is no next one.

Clear-path fouls did not come up in these games.

Run the tests, which use made-up plays and need no database:

```bash
python manage.py test app
```

### Expanding to the full league

The importer already supports this. It handles each game separately, can continue after stopping, uses permanent IDs, stores each game's season and does not assume a player stays on one team. With `--all-teams`, a 1,230-game season needs about 2,460 game requests. At the default delay, that takes over an hour. Use `--limit` to add games in stages.

**Do not load a full season into the live site yet.** The API reads every possession and recalculates every lineup for each request, then sends all the results at once. This works for about 10 games, but a full season has roughly 125 times as many. Before loading one:

1. **Calculate lineup totals in advance.** After each import, store totals by season, team, lineup size and players, and have the API read those instead of every possession.
2. **Move paging, sorting and player search to the API.** The dashboard currently loads every matching lineup. The highlight cards and CSV export will also need API support.
3. **Filter by season.** Seasons are stored, but the API combines all of them. Until this is added, import only one season.
4. **Measure the results.** Check database size, response size and response time before updating the live site.

## Author

Khaalil Sutton
