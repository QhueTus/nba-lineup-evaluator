"""Check that PostgreSQL picks the same counter lineups as the Python scoring."""

import math
import random
from unittest.mock import patch
from uuid import UUID

from django.db import connection
from django.test import TestCase, tag

from app.helpers import counters
from app.helpers.counters import (
    COUNTER_TYPES,
    _round_sql,
    get_suggested_counter_lineup,
    pick_counter_lineup,
)
from app.helpers.lineups import STAT_FIELDS, get_lineup_league_summary_stats
from app.models import LineupTotal, Player, Team

SEASON, OTHER_SEASON = "2025-26", "2024-25"


def uid(number):
    return UUID(int=number)


def make_total(number, team, season=SEASON, **values):
    """Return an unsaved total for a lineup that no other number shares."""
    stats = {f"{side}_{stat}": 0 for side in ("off", "def") for stat in STAT_FIELDS}
    stats.update(off_possessions=20, def_possessions=20)
    stats.update(values)
    return LineupTotal(
        season=season,
        lineup_size=5,
        team_id=uid(team),
        player_ids=[uid(number * 10 + i) for i in range(5)],
        **stats,
    )


def random_total(rng, number, team, season=SEASON):
    """Use small numbers, so ties and stats with no attempts are common."""
    values = {}
    for side in ("off", "def"):
        values[f"{side}_possessions"] = rng.choice([0, 1, 3, 16, 20, 32])
        for stat in STAT_FIELDS:
            values[f"{side}_{stat}"] = rng.choice([0, 0, 1, 2, 3, 7, 11])
    values["off_possessions"] += not values["def_possessions"]
    return make_total(number, team, season, **values)


@tag("postgres")
class CounterScoringTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Team.objects.bulk_create(Team(id=uid(t), name=f"Team {t}") for t in (1, 2, 3))
        Player.objects.create(id=uid(10), team_id=uid(1), name="Player 10")

    def assert_all_match(self, season=SEASON, minimums=(1, 30)):
        for minimum in minimums:
            league = get_lineup_league_summary_stats(5, minimum, season=season)
            for counter in COUNTER_TYPES:
                for team in (None, *(str(uid(t)) for t in (1, 2, 3))):
                    with self.subTest(counter.id, team=team, minimum=minimum):
                        self.assertEqual(
                            get_suggested_counter_lineup(
                                counter.id, minimum, team, season
                            ),
                            pick_counter_lineup(league, counter, team),
                        )

    def test_random_totals_match(self):
        for seed in range(8):
            rng = random.Random(seed)
            LineupTotal.objects.all().delete()
            LineupTotal.objects.bulk_create(
                random_total(rng, n, rng.choice((1, 2)), season)
                for n in range(1, rng.choice((5, 60, 250)))
                for season in (SEASON, OTHER_SEASON)
            )
            for season in (SEASON, OTHER_SEASON):
                with self.subTest(seed=seed, season=season):
                    self.assert_all_match(season)

    def test_lineups_with_the_same_stats_match(self):
        # Every score is tied, so the sample size and then player IDs decide.
        LineupTotal.objects.bulk_create(
            make_total(n, 1 + n % 2, off_possessions=20 + n % 3) for n in range(1, 13)
        )
        self.assert_all_match()

    def test_one_group_of_players_on_two_teams_matches(self):
        totals = [make_total(1, team) for team in (2, 1)]
        LineupTotal.objects.bulk_create(totals)
        self.assert_all_match()

    def test_one_sided_and_missing_stats_match(self):
        LineupTotal.objects.bulk_create(
            [
                make_total(1, 1, off_possessions=40, def_possessions=0, off_points=99),
                make_total(2, 1, off_possessions=0, def_possessions=40, def_points=9),
                make_total(3, 2, off_points=20, def_points=21),
            ]
        )
        self.assert_all_match()

    def test_no_match_returns_none(self):
        self.assertIsNone(get_suggested_counter_lineup())
        LineupTotal.objects.bulk_create([make_total(1, 1)])
        self.assertIsNone(get_suggested_counter_lineup(min_possessions=41))
        self.assertIsNone(get_suggested_counter_lineup(season=OTHER_SEASON))
        self.assertIsNone(get_suggested_counter_lineup(team_id=str(uid(3))))
        # Only the usual way to write a team ID has ever matched.
        for team_id in ("x", str(uid(1)).replace("-", ""), f"{{{uid(1)}}}"):
            self.assertIsNone(get_suggested_counter_lineup(team_id=team_id))

    def test_few_rows_are_read_however_many_lineups_qualify(self):
        rng = random.Random(1)
        LineupTotal.objects.bulk_create(
            [random_total(rng, n, 1) for n in range(1, 400)]
            # These all tie, so without limiting ties, every row would be returned.
            + [make_total(n, 2) for n in range(400, 800)]
        )
        rows = []
        real = counters._scoring_sql

        def count_rows(*args):
            sql = real(*args)
            with connection.cursor() as cursor:
                params = [SEASON, 1, *([str(uid(2))] if args[1] else [])]
                cursor.execute(sql, params)
                rows.append(len(cursor.fetchall()))
            return sql

        with patch.object(counters, "_scoring_sql", count_rows):
            for counter in COUNTER_TYPES:
                for team in (None, str(uid(2))):
                    get_suggested_counter_lineup(counter.id, 1, team, SEASON)
        self.assertEqual(len(rows), 12)
        self.assertLessEqual(max(rows), 3)


@tag("postgres")
class RoundingTests(TestCase):
    def test_matches_python_for_ties_and_the_values_next_to_them(self):
        rng = random.Random(1)
        # Possible ratings, then ties (some exact, most not) and their neighbors
        values = [
            points * 100.0 / possessions
            for possessions in range(1, 130)
            for points in range(0, 3 * possessions, 7)
        ]
        values += [rng.choice(values) - rng.choice(values) for _ in range(5000)]
        for n in [*range(0, 4000), *(rng.randrange(40_000) for _ in range(5000))]:
            tie = (n + 0.5) / 100
            values += [tie, math.nextafter(tie, 0), math.nextafter(tie, 999)]
        values += [-v for v in values]
        with connection.cursor() as cursor:
            cursor.execute(
                f"""
                SELECT {_round_sql("x")}
                FROM unnest(%s::float8[]) WITH ORDINALITY AS t (x, n) ORDER BY n
                """,
                [values],
            )
            rounded = [row[0] for row in cursor.fetchall()]
        expected = [round(v, 2) for v in values]
        wrong = [(v, r, e) for v, r, e in zip(values, rounded, expected) if r != e]
        self.assertEqual((len(rounded), wrong[:5]), (len(values), []))
