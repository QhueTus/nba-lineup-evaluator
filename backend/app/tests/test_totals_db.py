"""Tests for stored lineup totals. These need PostgreSQL."""

import csv
import io
import tempfile
from decimal import ROUND_HALF_UP, Decimal
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

from django.apps import apps
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase, tag

from app.helpers.counters import COUNTER_TYPES, pick_counter_lineup
from app.helpers.lineups import (
    HIGHLIGHT_FIELDS,
    SORT_FIELDS,
    get_lineup_league_summary_stats,
)
from app.helpers.totals import (
    TotalsOutOfSyncError,
    add_game,
    count_wrong_totals,
    lock_totals,
    rebuild_totals,
    remove_game,
)
from app.management.commands import import_nba
from app.management.commands.import_nba import nba_uuid
from app.models import Game, LineupTotal, Player, Possession, Team
from app.nba.possessions import STAT_FIELDS, BuiltPossession
from app.tests.legacy_lineups import (
    get_lineup_league_summary_stats as get_legacy_lineups,
)
from scripts.ingest_raw_data import ingest_all

URL = "/api/v1/lineups"
BOSTON, NEW_YORK = 1, 2


def lineup_key(record):
    return record["team_id"], tuple(record["player_ids"])


def all_totals():
    """Return every total without its ID, which changes after a rebuild."""
    fields = [f.attname for f in LineupTotal._meta.fields if f.name != "id"]
    return sorted(LineupTotal.objects.values_list(*fields))


class SampleDataTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        ingest_all()
        cls.legacy = {size: get_legacy_lineups(size) for size in range(1, 6)}

    def get(self, path="", expected_status=200, **params):
        response = self.client.get(f"{URL}{path}", params)
        self.assertEqual(response.status_code, expected_status)
        return response.json()

    def get_all_pages(self, **params):
        records, page = [], 1
        while True:
            data = self.get(page=page, page_size=100, **params)
            records += data["results"]
            if page >= data["total_pages"]:
                self.assertEqual(len(records), data["count"])
                return records
            page += 1


@tag("postgres")
class MatchesEarlierResultsTests(SampleDataTestCase):
    def test_every_record_matches_for_every_lineup_size(self):
        for size, legacy in self.legacy.items():
            with self.subTest(size=size):
                current = self.get_all_pages(lineup_size=size)
                self.assertEqual(len(current), len(legacy))
                self.assertEqual(
                    {lineup_key(r): r for r in current},
                    {lineup_key(r): r for r in legacy},
                )

    def test_filters_match(self):
        team_id = str(Team.objects.order_by("name").first().id)
        for size in self.legacy:
            for minimum in (0, 1, 30, 100):
                for team in (None, team_id):
                    with self.subTest(size=size, minimum=minimum, team=team):
                        expected = get_legacy_lineups(size, minimum, team)
                        current = get_lineup_league_summary_stats(size, minimum, team)
                        self.assertEqual(
                            {lineup_key(r): r for r in current},
                            {lineup_key(r): r for r in expected},
                        )

    def test_every_sort_matches_for_every_lineup_size(self):
        for size, legacy in self.legacy.items():
            for field in SORT_FIELDS:
                for direction in ("asc", "desc"):
                    with self.subTest(size=size, field=field, direction=direction):
                        current = self.get_all_pages(
                            lineup_size=size, sort_by=field, sort_dir=direction
                        )
                        expected = sorted(
                            (r[field] for r in legacy), reverse=direction == "desc"
                        )
                        self.assertEqual([r[field] for r in current], expected)

    def test_all_counter_types_match_with_and_without_a_team(self):
        teams = [None, *(str(pk) for pk in Team.objects.values_list("id", flat=True))]
        for minimum in (1, 30, 60):
            league = get_legacy_lineups(5, minimum)
            for counter in COUNTER_TYPES:
                for team in teams:
                    with self.subTest(counter.id, team=team, minimum=minimum):
                        params = {
                            "counter_type": counter.id,
                            "min_possessions": minimum,
                            **({"team_id": team} if team else {}),
                        }
                        expected = pick_counter_lineup(league, counter, team) or {}
                        self.assertEqual(
                            self.get("/suggested-counter", **params), expected
                        )

    def test_search_matches_the_dashboards_earlier_search(self):
        name = Player.objects.order_by("name").first().name
        for size, legacy in self.legacy.items():
            for search in (name, name.upper(), f"  {name[:3].lower()} ", "%", "_", "\\"):
                with self.subTest(size=size, search=search):
                    text = search.strip().lower()
                    expected = {
                        lineup_key(r)
                        for r in legacy
                        if any(text in p["name"].lower() for p in r["players"])
                    }
                    current = self.get_all_pages(lineup_size=size, search=search)
                    self.assertEqual({lineup_key(r) for r in current}, expected)

    def test_highlights_consider_every_matching_lineup(self):
        team_id = str(Team.objects.order_by("name").first().id)
        for size in self.legacy:
            for minimum in (0, 45):
                for team in (None, team_id):
                    with self.subTest(size=size, minimum=minimum, team=team):
                        data = self.get(
                            "/highlights",
                            lineup_size=size,
                            min_possessions=minimum,
                            team_id=team or "",
                        )
                        cutoff = max(30, minimum)
                        eligible = get_legacy_lineups(size, cutoff, team)
                        self.assertEqual(data["min_possessions"], cutoff)
                        for field in HIGHLIGHT_FIELDS:
                            if not eligible:
                                self.assertIsNone(data[field])
                                continue
                            best = max(r[field] for r in eligible)
                            self.assertEqual(data[field][field], best)
                            self.assertIn(data[field], eligible)

    def test_highlights_show_when_lineups_match_but_none_qualify(self):
        Possession.objects.exclude(
            id__in=list(Possession.objects.values_list("id", flat=True)[:3])
        ).delete()
        rebuild_totals()
        data = self.get("/highlights")
        self.assertTrue(data["has_lineups"])
        self.assertTrue(all(data[field] is None for field in HIGHLIGHT_FIELDS))
        self.assertFalse(self.get("/highlights", min_possessions=50)["has_lineups"])


@tag("postgres")
class LineupApiTests(SampleDataTestCase):
    def test_pages_do_not_overlap(self):
        first = self.get(lineup_size=2, page_size=10)
        second = self.get(lineup_size=2, page_size=10, page=2)
        self.assertEqual((first["page"], second["page"]), (1, 2))
        self.assertEqual(len(first["results"]), 10)
        keys = {lineup_key(r) for r in first["results"] + second["results"]}
        self.assertEqual(len(keys), 20)

    def test_page_limits(self):
        data = self.get(lineup_size=2, page=10**12, page_size=10**12)
        self.assertEqual(data["page_size"], 100)
        self.assertEqual(data["page"], data["total_pages"])
        self.assertTrue(data["results"])
        data = self.get(page="x", page_size=0, min_possessions=10**30)
        self.assertEqual((data["page"], data["page_size"], data["count"]), (1, 1, 0))
        self.assertEqual(data["results"], [])

    def test_only_listed_sorts_are_allowed(self):
        for params in (
            {"sort_by": "team__name"},
            {"sort_by": "id; DROP TABLE lineup_total"},
            {"sort_dir": "up"},
        ):
            for path in ("", "/export"):
                with self.subTest(path, params=params):
                    self.assertIn("detail", self.get(path, 400, **params))

    def test_unusual_text_is_not_an_error(self):
        self.assertEqual(self.get(team_id="not-a-team")["count"], 0)
        self.assertEqual(self.get("/suggested-counter", team_id="not-a-team"), {})
        self.assertEqual(self.get(search="no one has this name")["count"], 0)
        self.assertEqual(self.get(search="\x00")["count"], len(self.legacy[5]))

    def test_dataset_keeps_its_fields(self):
        data = self.client.get("/api/v1/dataset").json()
        self.assertEqual(data["source"], "sample")
        self.assertEqual((data["seasons"], data["season_details"]), ([], []))
        self.assertEqual((data["games"], len(data["teams"])), (7, 3))


@tag("postgres")
class ExportTests(SampleDataTestCase):
    def export(self, **params):
        response = self.client.get(f"{URL}/export", params)
        self.assertEqual(response.status_code, 200)
        text = b"".join(response.streaming_content).decode()
        return response, list(csv.reader(io.StringIO(text)))

    def test_includes_every_matching_row_in_table_order(self):
        params = {
            "lineup_size": 4,
            "search": "a",
            "sort_by": "net_rating",
            "sort_dir": "asc",
        }
        records = self.get_all_pages(**params)
        with patch("app.helpers.exports.ROWS_PER_PIECE", 7):
            response, rows = self.export(**params)
        self.assertIn("nba_lineup_scout_4man.csv", response["Content-Disposition"])
        self.assertEqual(rows[0][:3], ["Team", "Personnel", "Possessions"])
        self.assertGreater(len(records), 100)
        self.assertEqual(rows[1:], [self.earlier_csv_row(r) for r in records])

    def test_every_value_matches_the_dashboards_earlier_export(self):
        for size, legacy in self.legacy.items():
            with self.subTest(size=size):
                rows = self.export(lineup_size=size)[1][1:]
                expected = [self.earlier_csv_row(r) for r in legacy]
                self.assertEqual(sorted(rows), sorted(expected))

    @staticmethod
    def earlier_csv_row(record):
        def to_fixed(value):
            # Same as JavaScript's toFixed(1)
            exact = Decimal(value or 0.0)
            return str(exact.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))

        return [
            record["team_name"],
            ", ".join(p["name"] for p in record["players"]),
            str(record["total_possessions"]),
            to_fixed(record["offensive_rating"]),
            to_fixed(record["defensive_rating"]),
            to_fixed(record["net_rating"]),
            to_fixed(record["offensive_efg_pct"] * 100) + "%",
            to_fixed(record["defensive_dreb_pct"]) + "%",
            to_fixed(record["offensive_ts_pct"] * 100) + "%",
        ]

    def test_credit_is_left_out_only_for_sample_data(self):
        self.assertNotIn("NBA.com", str(self.export()[1]))
        for source, expected in (
            ("nba", "Statistics from NBA.com"),
            ("other", "Statistics may be from NBA.com"),
        ):
            with self.subTest(source):
                game = Game.objects.first()
                Game.objects.filter(id=game.id).update(source=source)
                credit = self.export()[1][-1]
                self.assertEqual(len(credit), 1)
                self.assertIn(expected, credit[0])
                self.assertIn("nba_api", credit[0])
                self.assertIn("not official NBA statistics", credit[0])


def built(offense, defense, points, offense_players, defense_players):
    possession = BuiltPossession(offense, defense, 1, 0.0, 100.0)
    possession.offensive_players = tuple(offense_players)
    possession.defensive_players = tuple(defense_players)
    possession.stats.update(points=points, fg_attempted=1, fg_made=int(points > 0))
    return possession


def make_game(points=(2, 3, 0), boston=range(11, 16)):
    new_york = range(21, 26)
    return [
        built(BOSTON, NEW_YORK, points[0], boston, new_york),
        built(NEW_YORK, BOSTON, points[1], new_york, boston),
        built(BOSTON, NEW_YORK, points[2], boston, new_york),
    ]


class FakeClient:
    """Stands in for NBA.com. Each test sets the games that it returns."""

    games: dict[str, list[BuiltPossession]] = {}

    def __init__(self, *args, **kwargs):
        pass

    def schedule(self, season):
        return [
            {
                "GAME_ID": game_id,
                "GAME_DATE": "2025-10-21",
                "WL": "W",
                "TEAM_ID": team_id,
                "TEAM_ABBREVIATION": name,
                "TEAM_NAME": name,
            }
            for game_id in self.games
            for team_id, name in ((BOSTON, "BOS"), (NEW_YORK, "NYK"))
        ]


def fake_build(command, client, game):
    possessions = client.games[game.nba_id]
    if isinstance(possessions, Exception):
        raise possessions
    names = {BOSTON: {}, NEW_YORK: {}}
    for p in possessions:
        for player in p.offensive_players:
            names[p.offense][player] = f"Player {player}"
    return possessions, names


class ImportTestMixin:
    def run_import(self, games, season="2025-26", **options):
        FakeClient.games = games
        with (
            patch.object(import_nba, "NBAClient", FakeClient),
            patch.object(import_nba.Command, "build", fake_build),
        ):
            call_command(
                "import_nba",
                all_teams=True,
                season=season,
                cache_dir=Path(tempfile.gettempdir()) / "unused",
                stdout=io.StringIO(),
                stderr=io.StringIO(),
                **options,
            )

    def assert_totals_match(self):
        """Check stored totals against a rebuild and the old calculation."""
        self.assertEqual(count_wrong_totals(), 0)
        stored = all_totals()
        rebuild_totals()
        self.assertEqual(stored, all_totals())
        for size in range(1, 6):
            # The old calculation combines seasons, so compare one at a time.
            seasons = set(Game.objects.values_list("season", flat=True))
            if len(seasons) == 1:
                self.assertEqual(
                    {
                        lineup_key(r): r
                        for r in get_lineup_league_summary_stats(size)
                    },
                    {lineup_key(r): r for r in get_legacy_lineups(size)},
                )


@tag("postgres")
class ImportTotalsTests(ImportTestMixin, TransactionTestCase):
    def test_new_games_and_resumed_imports(self):
        self.run_import({"1": make_game()})
        self.assert_totals_match()
        first = all_totals()
        # Importing it again skips the saved game, so it is not counted twice.
        self.run_import({"1": make_game()})
        self.assertEqual(all_totals(), first)
        self.run_import({"1": make_game(), "2": make_game(boston=range(12, 17))})
        self.assertEqual(Game.objects.count(), 2)
        self.assert_totals_match()

    def test_import_stopped_partway_can_be_resumed(self):
        games = {"1": make_game(), "2": make_game((3, 3, 3))}
        real_add = import_nba.add_game

        def stop_on_second(game_id):
            if game_id == nba_uuid("game", "2"):
                raise KeyboardInterrupt
            real_add(game_id)

        with patch.object(import_nba, "add_game", stop_on_second):
            with self.assertRaises(KeyboardInterrupt):
                self.run_import(games)
        # The second game's possessions and totals were both undone.
        self.assertEqual(Game.objects.count(), 1)
        self.assertEqual(Possession.objects.count(), 3)
        self.assert_totals_match()
        self.run_import(games)
        self.assertEqual(Game.objects.count(), 2)
        self.assert_totals_match()

    def test_refresh_replaces_old_stats_and_lineups(self):
        self.run_import({"1": make_game(), "2": make_game()})
        # Player 11 no longer played in game 1 but still played in game 2.
        changed = {"1": make_game((0, 0, 3), range(12, 17)), "2": make_game()}
        self.run_import(changed, refresh=True)
        self.assert_totals_match()
        changed["2"] = make_game((0, 0, 3), range(12, 17))
        self.run_import(changed, refresh=True)
        self.assert_totals_match()
        player = nba_uuid("player", 11)
        self.assertFalse(
            LineupTotal.objects.filter(player_ids__contains=[player]).exists()
        )

    def test_refresh_moves_totals_when_the_season_changes(self):
        self.run_import({"1": make_game()}, season="2024-25")
        self.run_import({"1": make_game()}, season="2025-26", refresh=True)
        seasons = set(LineupTotal.objects.values_list("season", flat=True))
        self.assertEqual(seasons, {"2025-26"})
        self.assert_totals_match()

    def test_replace_existing_removes_the_sample_data(self):
        ingest_all()
        with self.assertRaises(CommandError):
            self.run_import({"1": make_game()})
        self.run_import({"1": make_game(), "2": make_game()}, replace_existing=True)
        self.assertEqual(Team.objects.count(), 2)
        self.assertEqual(LineupTotal.objects.filter(season="").count(), 0)
        self.assert_totals_match()

    def test_failed_replacement_changes_nothing(self):
        ingest_all()
        before = all_totals()
        with patch.object(import_nba, "rebuild_totals", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.run_import({"1": make_game()}, replace_existing=True)
        with self.assertRaises(CommandError):
            self.run_import(
                {"1": make_game(), "2": ValueError("bad game")}, replace_existing=True
            )
        self.assertEqual(all_totals(), before)
        self.assertEqual(Possession.objects.count(), 1348)

    def test_sample_ingest_replaces_nba_totals(self):
        self.run_import({"1": make_game()})
        ingest_all()
        ingest_all()
        seasons = set(LineupTotal.objects.values_list("season", flat=True))
        self.assertEqual(seasons, {""})
        self.assert_totals_match()

    def test_wrong_totals_are_reported_and_can_be_rebuilt(self):
        self.run_import({"1": make_game()})
        correct = all_totals()
        for change in (
            lambda: LineupTotal.objects.first().delete(),
            lambda: LineupTotal.objects.filter(lineup_size=5).update(off_points=99),
            lambda: LineupTotal.objects.update(season="1999-00"),
        ):
            change()
            with self.assertRaisesMessage(CommandError, "totals are wrong"):
                call_command("rebuild_lineup_totals", check=True, stdout=io.StringIO())
            call_command("rebuild_lineup_totals", stdout=io.StringIO())
            self.assertEqual(all_totals(), correct)

    def test_refresh_stops_if_totals_are_missing(self):
        self.run_import({"1": make_game()})
        LineupTotal.objects.filter(lineup_size=3).delete()
        with self.assertRaisesMessage(CommandError, "rebuild_lineup_totals"):
            self.run_import({"1": make_game((3, 3, 3))}, refresh=True)
        # The failed refresh did not change the saved game.
        self.assertEqual(sum(Possession.objects.values_list("points", flat=True)), 5)

    def test_changes_need_a_transaction(self):
        with self.assertRaises(transaction.TransactionManagementError):
            lock_totals()

    def test_removing_and_adding_a_game_changes_nothing(self):
        self.run_import({"1": make_game(), "2": make_game((3, 0, 3))})
        before = all_totals()
        with transaction.atomic():
            lock_totals()
            remove_game(nba_uuid("game", "1"))
            self.assertNotEqual(all_totals(), before)
            add_game(nba_uuid("game", "1"))
        self.assertEqual(all_totals(), before)
        with self.assertRaises(TotalsOutOfSyncError), transaction.atomic():
            LineupTotal.objects.all().delete()
            remove_game(nba_uuid("game", "1"))
        self.assertEqual(all_totals(), before)

    def test_migration_fills_totals_for_saved_games(self):
        self.run_import({"1": make_game()}, season="2024-25")
        self.run_import({"1": make_game(), "2": make_game((3, 3, 3))})
        expected = all_totals()
        LineupTotal.objects.all().delete()
        migration = import_module("app.migrations.0003_lineup_total")
        with connection.schema_editor(atomic=True) as editor:
            migration.fill_totals(apps, editor)
        self.assertEqual(all_totals(), expected)


@tag("postgres")
class SeasonTests(ImportTestMixin, TransactionTestCase):
    """Boston scored 2 points a game in 2024-25 and 3 in 2025-26."""

    def setUp(self):
        self.run_import({"1": make_game((2, 0, 0))}, season="2024-25")
        self.run_import({"2": make_game((3, 0, 0))}, season="2025-26")
        self.boston = str(nba_uuid("team", BOSTON))

    def get(self, path="", **params):
        return self.client.get(f"{URL}{path}", {"team_id": self.boston, **params})

    def test_every_endpoint_uses_one_season(self):
        for season, used, points in (
            ("", "2025-26", 3),
            ("2025-26", "2025-26", 3),
            ("2024-25", "2024-25", 2),
        ):
            with self.subTest(season):
                page = self.get(season=season).json()
                self.assertEqual((page["season"], page["count"]), (used, 1))
                self.assertEqual(page["results"][0]["offensive_points"], points)
                self.assertEqual(page["results"][0]["total_possessions"], 3)

                highlights = self.get("/highlights", season=season).json()
                self.assertEqual(highlights["season"], used)

                counter = self.get(
                    "/suggested-counter", season=season, min_possessions=1
                ).json()
                self.assertEqual(counter["offensive_points"], points)
                # Both games together have 6 possessions, but neither has 4.
                too_many = self.get(
                    "/suggested-counter", season=season, min_possessions=4
                )
                self.assertEqual(too_many.json(), {})

                export = self.get("/export", season=season)
                self.assertIn(f"{used}_5man.csv", export["Content-Disposition"])
                rows = b"".join(export.streaming_content).decode().split("\n")
                self.assertEqual(len(rows), 3)  # headers, one lineup and the credit

    def test_unknown_season_returns_400(self):
        for path in ("", "/highlights", "/suggested-counter", "/export"):
            for season in ("2023-24", "all", "2024-25,2025-26", "\x00"):
                with self.subTest(path, season=season):
                    response = self.get(path, season=season)
                    self.assertEqual(response.status_code, 400)
                    self.assertIn("2024-25, 2025-26", response.json()["detail"])

    def test_dataset_lists_each_season(self):
        data = self.client.get("/api/v1/dataset").json()
        self.assertEqual((data["source"], data["games"]), ("nba", 2))
        self.assertEqual(data["seasons"], ["2024-25", "2025-26"])
        self.assertEqual(
            [(s["season"], s["games"]) for s in data["season_details"]],
            [("2024-25", 1), ("2025-26", 1)],
        )

    def test_stats_list_matches_the_importer(self):
        self.assertEqual(
            {f"off_{stat}" for stat in STAT_FIELDS},
            {
                f.name
                for f in LineupTotal._meta.fields
                if f.name.startswith("off_") and f.name != "off_possessions"
            },
        )
