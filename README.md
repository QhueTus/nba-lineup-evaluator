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

The sample dataset in `backend/raw_data` uses fictional teams (Justice League, The Avengers, Tune Squad) and players. It holds possession-level records with the five offensive and five defensive players on the floor for each possession.

## Author

Khaalil Sutton
