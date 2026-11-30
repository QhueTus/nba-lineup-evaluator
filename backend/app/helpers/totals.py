"""Keep the stored lineup totals matched to the saved possessions.

PostgreSQL does the work, so no possessions are loaded into Python and a full
season never has to fit in memory. Call these functions in the same transaction
as the possession changes, so readers never see one without the other.
"""

from __future__ import annotations

from itertools import combinations
from typing import Any
from uuid import UUID

from django.db import connection, transaction

from app.helpers.lineups import STAT_FIELDS
from app.models import LineupTotal, Possession

# Only one transaction changes totals at a time. This number just has to be unique
# within the database. The lock is released when the transaction ends.
_LOCK_ID = 7_203_115

_KEYS = ("season", "lineup_size", "team_id", "player_ids")
_OFFENSE = ["off_possessions", *(f"off_{name}" for name in STAT_FIELDS)]
_DEFENSE = ["def_possessions", *(f"def_{name}" for name in STAT_FIELDS)]
_COUNTS = [*_OFFENSE, *_DEFENSE]
_COLUMNS = ", ".join([*_KEYS, *_COUNTS])


class TotalsOutOfSyncError(RuntimeError):
    """The stored totals do not match the saved possessions."""


def _combos_sql() -> str:
    """List which positions of a sorted five-player lineup make up each group."""
    return ", ".join(
        f"({size}, ARRAY[{', '.join(map(str, positions))}])"
        for size in range(1, 6)
        for positions in combinations(range(1, 6), size)
    )


def _side_sql(side: str, where: str) -> str:
    values = ["1", *(f"p.{name}" for name in STAT_FIELDS)]
    zeros = ["0"] * len(values)
    counts = [*values, *zeros] if side == "offensive" else [*zeros, *values]
    columns = ", ".join(f"{v} AS {name}" for v, name in zip(counts, _COUNTS))
    return f"""
        SELECT g.season, p.{side}_team_id AS team_id,
               ARRAY(SELECT x FROM unnest(p.{side}_player_ids) AS x ORDER BY x)
                   AS players,
               {columns}
        FROM possession p JOIN game g ON g.id = p.game_id
        WHERE {where}
    """


def _totals_sql(offense_where: str, defense_where: str) -> str:
    """Return a query that calculates totals from the matching possessions.

    Possessions are added up for each set of five players first. Splitting those
    into smaller groups is much less work than splitting every possession.
    """
    sums = ", ".join(f"SUM({name})::integer AS {name}" for name in _COUNTS)
    return f"""
        WITH sides AS (
            {_side_sql("offensive", offense_where)}
            UNION ALL
            {_side_sql("defensive", defense_where)}
        ), fives AS (
            SELECT season, team_id, players, {sums}
            FROM sides GROUP BY season, team_id, players
        ), combos (lineup_size, positions) AS (VALUES {_combos_sql()}),
        lineups AS (
            SELECT f.*, c.lineup_size,
                   ARRAY(SELECT f.players[i] FROM unnest(c.positions) AS i ORDER BY i)
                       AS player_ids
            FROM fives f CROSS JOIN combos c
            WHERE c.positions[c.lineup_size] <= cardinality(f.players)
        )
        SELECT {", ".join(_KEYS)}, {sums}
        FROM lineups GROUP BY {", ".join(_KEYS)}
    """


_GAME_SQL = _totals_sql("p.game_id = %s", "p.game_id = %s")
_TEAM_SQL = _totals_sql(
    "g.season = %s AND p.offensive_team_id = %s",
    "g.season = %s AND p.defensive_team_id = %s",
)


def lock_totals() -> None:
    """Wait for other changes to finish. Call this before changing possessions."""
    if not connection.in_atomic_block:
        raise transaction.TransactionManagementError(
            "Lineup totals must be changed inside a transaction."
        )
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [_LOCK_ID])


def add_game(game_id: UUID) -> None:
    """Add a game's saved possessions. Call this after saving them."""
    updates = ", ".join(f"{c} = t.{c} + EXCLUDED.{c}" for c in _COUNTS)
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            INSERT INTO lineup_total AS t ({_COLUMNS})
            {_GAME_SQL}
            ON CONFLICT ({", ".join(_KEYS)}) DO UPDATE SET {updates}
            """,
            [game_id, game_id],
        )


def remove_game(game_id: UUID) -> None:
    """Subtract a game's saved possessions.

    Call this before deleting them or changing the game's season. It does nothing
    for a game that has not been saved.
    """
    updates = ", ".join(f"{c} = t.{c} - d.{c}" for c in _COUNTS)
    matches = " AND ".join(f"t.{key} = d.{key}" for key in _KEYS)
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            WITH d AS MATERIALIZED ({_GAME_SQL}),
            updated AS (
                UPDATE lineup_total t SET {updates} FROM d
                WHERE {matches}
                  AND t.off_possessions >= d.off_possessions
                  AND t.def_possessions >= d.def_possessions
                RETURNING 1
            )
            SELECT (SELECT COUNT(*) FROM d), (SELECT COUNT(*) FROM updated)
            """,
            [game_id, game_id],
        )
        expected, updated = cursor.fetchone()
        if expected != updated:
            raise TotalsOutOfSyncError(
                "The stored lineup totals do not match the saved possessions. "
                "Run: python manage.py rebuild_lineup_totals"
            )
        cursor.execute(
            """
            DELETE FROM lineup_total t
            USING (
                SELECT g.season, p.offensive_team_id AS team_id
                FROM possession p JOIN game g ON g.id = p.game_id
                WHERE p.game_id = %s
                UNION
                SELECT g.season, p.defensive_team_id
                FROM possession p JOIN game g ON g.id = p.game_id
                WHERE p.game_id = %s
            ) AS played
            WHERE t.season = played.season AND t.team_id = played.team_id
              AND t.off_possessions = 0 AND t.def_possessions = 0
            """,
            [game_id, game_id],
        )


def _season_teams() -> list[tuple[str, UUID]]:
    keys: set[tuple[str, UUID]] = set()
    for side in ("offensive_team_id", "defensive_team_id"):
        keys.update(
            Possession.objects.order_by().values_list("game__season", side).distinct()
        )
    return sorted(keys)


def _team_params(season: str, team_id: UUID) -> list[Any]:
    return [season, team_id, season, team_id]


def rebuild_totals() -> int:
    """Replace all totals, one season and team at a time. Returns the row count.

    Readers see the old totals until the transaction ends.
    """
    with transaction.atomic():
        lock_totals()
        LineupTotal.objects.all().delete()
        rows = 0
        with connection.cursor() as cursor:
            for season, team_id in _season_teams():
                cursor.execute(
                    f"INSERT INTO lineup_total ({_COLUMNS}) {_TEAM_SQL}",
                    _team_params(season, team_id),
                )
                rows += cursor.rowcount
            # Without current statistics, PostgreSQL could plan later queries as if
            # the table were still small.
            cursor.execute("ANALYZE lineup_total")
        return rows


def count_wrong_totals() -> int:
    """Return how many totals are missing, extra or different."""
    with transaction.atomic(), connection.cursor() as cursor:
        # Keep imports from changing data partway through the check.
        lock_totals()
        season_teams = _season_teams()
        wrong = 0
        for season, team_id in season_teams:
            cursor.execute(
                f"""
                WITH expected AS MATERIALIZED ({_TEAM_SQL}),
                stored AS MATERIALIZED (
                    SELECT {_COLUMNS} FROM lineup_total
                    WHERE season = %s AND team_id = %s
                ),
                different AS (
                    (SELECT * FROM expected EXCEPT SELECT * FROM stored)
                    UNION ALL
                    (SELECT * FROM stored EXCEPT SELECT * FROM expected)
                )
                SELECT COUNT(DISTINCT (lineup_size, player_ids)) FROM different
                """,
                [*_team_params(season, team_id), season, team_id],
            )
            wrong += cursor.fetchone()[0]

        # Totals for a season and team that have no possessions
        cursor.execute(
            "SELECT season, team_id, COUNT(*) FROM lineup_total GROUP BY 1, 2"
        )
        known = set(season_teams)
        for season, team_id, count in cursor.fetchall():
            if (season, team_id) not in known:
                wrong += count
        return wrong
