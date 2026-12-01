"""Check that the CSV's numbered players and teams get the right names and order."""

import csv
import io

from django.test import tag

from app.helpers.exports import HEADERS
from app.helpers.lineups import SORT_FIELDS
from app.models import Game, Player, Team
from app.tests.test_totals_db import URL, SampleDataTestCase


@tag("postgres")
class ExportNamesAndOrderTests(SampleDataTestCase):
    def export(self, **params):
        response = self.client.get(f"{URL}/export", params)
        self.assertEqual(response.status_code, 200)
        text = b"".join(response.streaming_content).decode()
        return list(csv.reader(io.StringIO(text)))

    def assert_same_order(self, **params):
        expected = [
            [
                r["team_name"],
                ", ".join(p["name"] for p in r["players"]),
                str(r["total_possessions"]),
            ]
            for r in self.get_all_pages(**params)
        ]
        self.assertEqual([row[:3] for row in self.export(**params)[1:]], expected)

    def test_every_size_and_sort_matches_the_table(self):
        for size in range(1, 6):
            for sort_by in SORT_FIELDS:
                for sort_dir in ("asc", "desc"):
                    with self.subTest(size=size, sort_by=sort_by, sort_dir=sort_dir):
                        self.assert_same_order(
                            lineup_size=size,
                            sort_by=sort_by,
                            sort_dir=sort_dir,
                            min_possessions=25,
                        )

    def test_filters_match_the_table(self):
        for team in Team.objects.all():
            self.assert_same_order(lineup_size=3, team_id=str(team.id), search="a")

    def test_missing_players_keep_their_place(self):
        Player.objects.filter(id=Player.objects.order_by("id")[3].id).delete()
        for size in range(1, 6):
            with self.subTest(size=size):
                self.assert_same_order(lineup_size=size)
        self.assertIn("Unknown Player", str(self.export(lineup_size=5)))

    def test_no_matches_still_returns_the_headers_and_credit(self):
        Game.objects.update(source="nba")
        for params in (
            {"team_id": "not-a-team"},
            {"search": "no one has this name"},
            {"min_possessions": 10**9},
        ):
            with self.subTest(params):
                rows = self.export(**params)
                self.assertEqual((rows[0], len(rows)), (list(HEADERS), 2))
                self.assertIn("NBA.com", rows[1][0])
                self.assertIn("nba_api", rows[1][0])
