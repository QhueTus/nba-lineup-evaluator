# NBA Lineup Evaluator

A full-stack basketball analytics app that rolls possession-level play-by-play data up into **n-man lineup** performance (1 to 5 players), then shows it in a dashboard built for coaches and front-office staff.

- **Backend:** Django + Django REST Framework, PostgreSQL
- **Frontend:** Angular + Angular Material
- **Deploy:** Vercel services (one project and domain), or Railway (separate services)

## Features

### API
`GET /api/v1/lineups` returns one page of lineups of the requested size, with offensive and defensive stats. It reads lineup totals that are stored when games are imported (see [Stored lineup totals](#stored-lineup-totals)).

| Query param       | Default             | Description                                  |
| ----------------- | ------------------- | -------------------------------------------- |
| `lineup_size`     | `5`                 | Lineup size, 1 to 5 (1 gives player on/off)  |
| `min_possessions` | `0`                 | Drop lineups below a sample threshold        |
| `team_id`         | none                | Restrict to one team                         |
| `season`          | newest season       | One season, such as `2025-26`                |
| `search`          | none                | Part of a player's name                      |
| `sort_by`         | `total_possessions` | Possessions, points or any metric below      |
| `sort_dir`        | `desc`              | `desc` (highest first) or `asc`              |
| `page`            | `1`                 | Page number. Past the end, returns the last page |
| `page_size`       | `25`                | Lineups per page, up to 100                  |

The response has `season` (blank for the sample data), `count` (all matching lineups), `page`, `page_size`, `total_pages` and `results`. An unknown `season`, `sort_by` or `sort_dir` returns a 400 error. The `sort_by` error lists every allowed value. Ties go to the lineup with more possessions.

**Results never combine seasons.** Every lineup endpoint except `counter-types` accepts `season` and uses the newest season if it is left out.

Each lineup record includes summed box-score stats for both ends, plus derived metrics:

- Offensive / defensive / **net rating** (points per 100 possessions)
- eFG%, FG%, TS%, FT rate
- Turnover rate (committed and forced)
- OREB% / DREB% (rebounds over rebound opportunities)

`GET /api/v1/lineups/highlights` returns the top lineups for net rating, offensive rating and DREB%, chosen from every lineup that matches `season`, `lineup_size`, `team_id` and `min_possessions`. They need at least 30 total possessions, or `min_possessions` if it is higher.

`GET /api/v1/lineups/export` returns every matching lineup as a CSV. It accepts the same options as `/api/v1/lineups`, except paging. The credit to NBA.com and nba_api is added unless all the loaded data is the fictional sample.

`GET /api/v1/lineups/suggested-counter` returns the 5-man lineup that scores highest for countering a type of opponent, plus the stats and weights used to choose it. It returns `{}` if no lineup qualifies, and a 400 error if `counter_type` isn't recognized.

| Query param       | Default      | Description                                                       |
| ----------------- | ------------ | ----------------------------------------------------------------- |
| `counter_type`    | `rebounding` | Type of opponent to counter (see below)                           |
| `team_id`         | none         | Only choose from one team. Scores still use the whole league      |
| `season`          | newest season | Only score and choose lineups from one season                    |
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

PostgreSQL scores the lineups and sends back only the top ones. Each stat's Python and SQL formulas are defined together in `counters.py`, so change both. The PostgreSQL tests check that they choose the same lineup.

`GET /api/v1/lineups/counter-types` lists the available types with their labels and descriptions.

`GET /api/v1/dataset` returns the loaded data's source, seasons, number of games, dates and teams. It also has each season's number of games and dates. The dashboard uses it for the season and team filters and the data credit.

### Dashboard
- Sortable, searchable lineup table with season, lineup-size, team and minimum-possession filters
- Suggested counter lineup with a picker for six opponent types. It shows the stats and weights behind each choice and follows the season and team filters
- Highlight cards for net rating, offensive rating and DREB%, limited to lineups with at least 30 total possessions (the table still shows smaller samples)
- Metric glossary modal listing each formula
- CSV export of every lineup that matches the filters, not just the current page
- Raw API response viewer at `/lineups-summary-api`

## Project structure

```
backend/
  app/helpers/lineups.py   # filtering, sorting, paging and derived metrics
  app/helpers/totals.py    # keeps stored lineup totals matched to possessions
  app/helpers/exports.py   # CSV export and data credit
  app/helpers/counters.py  # counter types, weights and scoring
  app/views/lineups.py     # API views and query-param parsing
  app/nba/                 # NBA.com downloads and possession builder
  app/management/commands/import_nba.py
  app/management/commands/rebuild_lineup_totals.py
  scripts/ingest_raw_data.py
  raw_data/                # sample dataset (fictional teams and players)
frontend/
  src/app/lineups-summary/ # main dashboard component
  server.js                # production static server + runtime config
```

## Tests

From `backend/`, with `DEBUG=True` or `DJANGO_SECRET_KEY` set:

```bash
python manage.py test app.tests --exclude-tag=postgres    # no database needed
python manage.py test app.tests                           # needs PostgreSQL
```

The PostgreSQL tests create and delete their own database, named after the one in `DATABASE_URL` with `test_` in front. Use a local PostgreSQL server, not the live one. They compare every lineup size and all six counter types with the earlier calculation (kept in `app/tests/legacy_lineups.py`), using the sample data. They also compare counter scoring in PostgreSQL and Python, including ties, missing stats and rounding, and check that CSV names and order match the table. They also cover resumed, refreshed and replaced imports.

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

- **Sample data:** `backend/raw_data` has fictional teams (Justice League, The Avengers, Tune Squad) and players. It has no season.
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

The tests for this use made-up plays and need no database (see [Tests](#tests)).

### Stored lineup totals

The `lineup_total` table has one row for each season, team and group of 1 to 5 teammates. Offensive and defensive totals are in separate columns. PostgreSQL calculates them from the saved possessions.

- **Importing games:** `import_nba` updates a game's possessions and totals in the same transaction. If an import stops, the game being saved is undone, and rerunning the import continues from there. `--refresh` subtracts the game's old totals before adding its new ones.
- **Replacing all data:** `--replace-existing` and `scripts/ingest_raw_data.py` rebuild every total before saving their changes. The API uses the old data until they finish.
- **Upgrading:** the `0003_lineup_total` migration creates the table and fills it from the games already saved, in one transaction. It does not change games or possessions.

If you change possessions any other way, rebuild the totals:

```bash
python manage.py rebuild_lineup_totals --check    # compare without changing anything
python manage.py rebuild_lineup_totals
```

### Updating the live site

`/api/v1/lineups` now returns a page instead of a list, so deploy the backend and frontend together (Vercel does this). Anyone with the dashboard already open needs to reload it.

1. Do not run imports until every step is finished. The old import does not update the new totals.
2. From `backend`, using the new code, set `DATABASE_URL` to the live database. Use Neon's direct connection string, not the pooled one (its hostname includes `-pooler`).
3. Before deploying, run `python manage.py migrate`. The current site keeps working because it does not use the new table.
4. Run `python manage.py rebuild_lineup_totals --check`. Check that it prints the live database's name and host, then `All lineup totals are correct`.
5. Deploy the new code, then check the dashboard, a CSV export and the data credit.

If something goes wrong, redeploy the previous version and leave the new table in place. If you import games with the old code after that, run `python manage.py rebuild_lineup_totals` using the new code before deploying it again. On Railway, the start command runs the migration before the API starts.

### Expanding to the full league

The app supports a full season. The importer handles each game separately, can continue after stopping and uses permanent IDs. Totals use the team from each possession, so a traded player's lineups stay with the right team. With `--all-teams`, a 1,230-game season needs about 2,460 game requests. At the default delay, that takes over an hour. Use `--limit` to add games in stages, and check database storage and data transfer after each one.

These results are from a generated 1,230-game season with 248,460 possessions, using PostgreSQL 18 on a laptop. No NBA data was used. Times will be slower on a small hosted database, especially when it has just woken up. The laptop may have slept during longer runs, so treat the import and rebuild times as rough.

| Players | Stored rows | Highest possible* |
| ------- | ----------- | ----------------- |
| 1       | 600         | 600               |
| 2       | 5,700       | 5,700             |
| 3       | 33,804      | 34,200            |
| 4       | 98,059      | 145,350           |
| 5       | 50,122      | 465,120           |

*Every combination of 20 players on each of 30 teams. In practice, 5-player lineups are also limited by how many each team uses per game. The 10 real games imported first averaged 19.2, compared with 22.4 in the generated season.

| Database size (1 GB limit on Neon Free)                | Size   |
| ------------------------------------------------------ | ------ |
| After saving all 1,230 games one at a time             | 229 MB |
| After refreshing 100 games' totals                     | 256 MB |
| Old and new totals during a rebuild                    | 324 MB |
| Old and new data during `--replace-existing`           | 440 MB |

These sizes include indexes and PostgreSQL's system tables. Space from old rows is reused, but the database does not shrink on its own. Check its size before adding another season. Saving a game's totals took about 40 ms, and rebuilding all 188,285 totals took about 23 seconds.

| Request                              | Time        | Response (gzip)   | Sent by the database |
| ------------------------------------ | ----------- | ----------------- | -------------------- |
| 10 lineups, any size                 | 17-221 ms   | 21-25 KB (4-5 KB) | 9-12 KB              |
| 100 lineups (the most per page)      | 243 ms      | 234 KB (17 KB)    | 64 KB                |
| Last page or player search (4-player) | 338-477 ms | 21-24 KB (2-4 KB) | 9-14 KB              |
| Highlights                           | 320-360 ms  | 8 KB (2 KB)       | 14 KB                |

Counter requests and CSV exports used to send far more data. These results are from a second generated season with the same number of games and possessions, where 2,019 five-player lineups reach 30 possessions. A proxy counted every byte PostgreSQL sent. Before and after, all 14 counter responses (every type at both minimums, plus one type for one team at each) and both CSVs were identical.

| Request                                        | Sent before | Sent now | Time before | Time now    |
| ---------------------------------------------- | ----------- | -------- | ----------- | ----------- |
| Counter lineup, 2,019 qualify (the default)    | 1,058 KB    | 5.4 KB   | 0.27-0.31 s | 0.10-0.13 s |
| Counter lineup, all 45,129 (`min_possessions=1`) | 21.6 MB   | 5.4 KB   | 4.2-4.6 s   | 0.4-2.4 s   |
| CSV, all 116,579 4-player lineups              | 34.7 MB     | 5.9 MB   | 6.5 s       | 4.6 s       |
| CSV, all 45,129 5-player lineups               | 14.5 MB     | 2.4 MB   | 2.5 s       | 1.9 s       |

- **Counter lineups:** PostgreSQL scores every qualifying lineup in the league, then sends only the top ones. The amount sent stays about the same however many qualify. It still sends all team names, plus the chosen lineup's totals and player names. Fetching only the columns needed for scoring in Python would still have sent about 185-245 KB for 2,019 lineups, or 4-5 MB with `min_possessions=1`.
- **CSV exports:** PostgreSQL sends player and team numbers instead of IDs, plus the totals needed to calculate the metrics. Every matching lineup is still included, with the credit when it is required. Larger files still send more data.
- **No caching:** every request reads one season from one consistent view of the database. Nothing is cached that could show old data, partial totals or data without its credit.

How these compare with the limits, checked on November 30, 2026 ([Neon](https://neon.com/docs/introduction/plans), [Vercel](https://vercel.com/docs/functions/limitations)):

- **Neon Free storage (1 GB per project):** one season fits, even while replacing all of its data. Child branches also count toward the limit.
- **Neon Free data transfer (5 GB per project each month):** **this is still the tightest limit.** Data sent from Neon to Vercel counts. If it runs out, Neon suspends the database until the next month or until you upgrade. Based on the results above, 5 GB is about 926,000 counter requests, or about 850 of the largest CSVs (144 before). Other requests and connections also count. These endpoints are public and nothing limits how often they are used, so someone could still use up the 5 GB with repeated exports. See [Limiting data transfer](#limiting-data-transfer).
- **Neon Free compute (100 CU-hours per project each month):** that is 400 hours at 0.25 CU. The database sleeps after 5 minutes without use, so the first request after that takes longer. Compute use was not measured on Neon. PostgreSQL now does the counter scoring, so large requests could take longer on a small Neon compute.
- **Vercel response size (4.5 MB, unless streamed):** the largest page is 234 KB. The first season's largest CSV was 15.1 MB, which is over the limit, but 1.5 MB with gzip. Compressed sizes were not measured for the second season. It is also streamed. Browsers ask for gzip, but a tool that does not depends on streaming, which was not tested on Vercel.
- **Vercel Hobby duration and memory (300 seconds and 2 GB):** locally, the slowest request now takes 4.6 seconds. The largest CSV export used about 18 MB of Python memory, and the largest counter request used about 0.1 MB (233 MB before).

### Limiting data transfer

No limits or service settings have been added. These are the options for Vercel Hobby and Neon Free, based on their documentation as of November 30, 2026. Check them again before relying on them.

| Option | What it does | Tradeoffs |
| ------ | ------------ | --------- |
| [Vercel rate limit](https://vercel.com/docs/vercel-firewall/vercel-waf/rate-limiting) | Limits requests from each IP address (or JA4 digest) over 10 seconds to 10 minutes. Hobby allows one rate limit rule, which counts toward its 3 custom rules, and includes 1,000,000 allowed requests. | Visitors over the limit normally get a 429 error, and people who share an IP share its limit. Each region counts separately. It is **not a monthly cap**: three of the largest CSVs every 10 minutes from one IP would use 5 GB in about 47 hours (about 8 hours before). |
| [Vercel log rule](https://vercel.com/docs/vercel-firewall/vercel-waf/custom-rules) | Records matching requests, such as exports, without blocking them. Try this before adding a limit. | Uses one of the 3 custom rules and does not protect the database. |
| [Vercel Attack Mode](https://vercel.com/docs/vercel-firewall/attack-mode) | Can be turned on for 1, 6 or 24 hours on any plan. | For emergencies. Visitors would notice it. |
| [Neon usage](https://neon.com/docs/introduction/monitor-usage) | Data transfer is shown on the Projects page. The project API also returns `data_transfer_bytes`. | Someone has to check it. The documentation does not mention usage emails for Free. |
| [Neon quota](https://neon.com/docs/guides/consumption-limits) | Suspends the database after a set amount of data transfer. The documentation does not say which plans can use it. | **It does not keep the site running**, because reaching it also suspends the database. |
| [Neon Launch](https://neon.com/docs/introduction/plans) | Pay for what you use, with no monthly minimum. Each project includes 500 GB a month, then transfer is $0.10/GB. Emails are sent at 80% and 100% of a spending amount you choose. | Compute and storage are also charged. The emails cover total spending, not just transfer, and do not stop usage. |

Vercel [Spend Management](https://vercel.com/docs/spend-management) is not available on Hobby. If Hobby runs out of an included amount, that feature may stop working until 30 days have passed.

If exports need a limit, start with a log rule for `/api/v1/lineups/export` to see normal use. Then consider using Hobby's one rate limit rule for that path, because exports send the most data per request. Only a limit on total use that every server shares, such as a daily export allowance stored in the database, could cap monthly use. Visitors would notice it, and it has not been built.

## Author

Khaalil Sutton
