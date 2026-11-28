# NBA Lineup Evaluator

A full-stack basketball analytics app that rolls possession-level play-by-play data up into **n-man lineup** performance (1 to 5 players), then shows it in a dashboard built for coaches and front-office staff.

- **Backend:** Django + Django REST Framework, PostgreSQL
- **Frontend:** Angular + Angular Material
- **Deploy:** Railway (Gunicorn + WhiteNoise on the backend, Express static server on the frontend)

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

`GET /api/v1/lineups/suggested-counter` scores every 5-man unit on defensive rebounding, net rating and forced turnovers, and returns the lineup best suited to beating big, glass-crashing frontcourts.

### Dashboard
- Sortable, filterable lineup table with lineup-size, team and minimum-possession filters
- Suggested counter-lineup card with a short coaching note
- Metric glossary modal listing each formula
- CSV export of the current filtered view
- Raw API response viewer at `/lineups-summary-api`

## Project structure

```
backend/
  app/helpers/lineups.py   # aggregation and derived metrics
  app/views/lineups.py     # API views and query-param parsing
  scripts/ingest_raw_data.py
  raw_data/                # sample dataset (fictional teams and players)
frontend/
  src/app/lineups-summary/ # main dashboard component
  server.js                # production static server + runtime config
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

The app is set up for Railway with a Postgres service, a `backend` service (root `backend/`) and a `frontend` service (root `frontend/`).

**Backend variables:** `DATABASE_URL`, `DJANGO_SECRET_KEY`, `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `DJANGO_SETTINGS_MODULE=app.settings`

**Frontend variables:** `BACKEND_PUBLIC_DOMAIN` (the backend's public origin, without `/api/v1`). The frontend reads it at runtime through `/config.js`, so changing it does not need a rebuild.

## About the data

The sample dataset in `backend/raw_data` uses fictional teams (Justice League, The Avengers, Tune Squad) and players. It holds possession-level records with the five offensive and five defensive players on the floor for each possession.

## Author

Khaalil Sutton
