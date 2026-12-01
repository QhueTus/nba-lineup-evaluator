from unittest.mock import patch

from django.test import SimpleTestCase

from app.helpers.counters import (
    COUNTER_TYPES,
    COUNTER_TYPES_BY_ID,
    CounterStat,
    CounterType,
    _ranks,
    pick_counter_lineup,
)

URL = "/api/v1/lineups/suggested-counter"
# The part that uses the database. test_counters_db.py tests which lineup it picks.
FIND_BEST = "app.helpers.counters._find_best_lineup"


def make_lineup(name, team="team-a", **overrides):
    """Return an average lineup, with any fields overridden."""
    lineup = {
        "team_id": team,
        "team_name": team,
        "player_ids": [name],
        "players": [{"player_id": name, "name": name}],
        "total_possessions": 40,
        "offensive_possessions": 20,
        "defensive_possessions": 20,
        "net_rating": 0.0,
        "defensive_dreb_pct": 70.0,
        "offensive_oreb_pct": 30.0,
        "defensive_tov_pct": 10.0,
    }
    for side in ("offensive", "defensive"):
        lineup.update(
            {
                f"{side}_points": 20,
                f"{side}_fg_attempted": 20,
                f"{side}_fg_made": 9,
                f"{side}_fg2_attempted": 12,
                f"{side}_fg2_made": 6,
                f"{side}_fg3_attempted": 8,
                f"{side}_fg3_made": 3,
                f"{side}_ft_attempted": 4,
                f"{side}_turnovers": 3,
                f"{side}_blocks": 1,
                f"{side}_defensive_fouls": 3,
                f"{side}_rebounds_offense": 3,
                f"{side}_rebounds_defense": 7,
                f"{side}_rebound_opportunities": 10,
            }
        )
    lineup.update(overrides)
    return lineup


def pick(lineups, counter_type, team_id=None):
    result = pick_counter_lineup(lineups, COUNTER_TYPES_BY_ID[counter_type], team_id)
    return result["player_ids"][0] if result else None


class RankTests(SimpleTestCase):
    def test_direction_ties_and_missing_values(self):
        self.assertEqual(_ranks([1, 2], False), [0.25, 0.75])
        self.assertEqual(_ranks([1, 2], True), [0.75, 0.25])
        self.assertEqual(_ranks([5, 5], True), [0.5, 0.5])
        self.assertEqual(_ranks([None, 1, 2], True), [0.5, 0.75, 0.25])
        self.assertEqual(_ranks([None, None], False), [0.5, 0.5])


class CounterTypeTests(SimpleTestCase):
    def test_weights_add_up_to_one(self):
        for counter in COUNTER_TYPES:
            with self.subTest(counter.id):
                self.assertAlmostEqual(sum(s.weight for s in counter.stats), 1.0)

    def test_each_stat_rewards_the_right_side_and_direction(self):
        # Each case changes only the given fields from an average lineup.
        better = {
            "rebounding": [
                {"defensive_dreb_pct": 90.0},
                {"offensive_oreb_pct": 50.0},
                {"net_rating": 20.0},
                {"defensive_tov_pct": 30.0},
            ],
            "perimeter_shooting": [
                {"defensive_fg3_attempted": 4, "defensive_fg3_made": 1},
                {"defensive_fg3_made": 1},
                {"offensive_fg3_made": 6},
                {"net_rating": 20.0},
            ],
            "inside_scoring": [
                {"defensive_fg2_made": 2},
                {"defensive_rebounds_defense": 9},
                {"defensive_blocks": 5},
            ],
            "ball_pressure": [{"offensive_turnovers": 0}, {"offensive_points": 30}],
            "foul_drawing": [
                {"defensive_ft_attempted": 0},
                {"defensive_defensive_fouls": 0},
            ],
            "elite_defense": [
                {"offensive_fg_made": 14},
                {"offensive_rebounds_offense": 6},
                {"offensive_turnovers": 0},
            ],
        }
        self.assertEqual(set(better), set(COUNTER_TYPES_BY_ID))
        for counter_type, cases in better.items():
            for change in cases:
                with self.subTest(counter_type, change=change):
                    # "z" would win a tie, so "a" must win on score.
                    lineups = [make_lineup("z"), make_lineup("a", **change)]
                    self.assertEqual(pick(lineups, counter_type), "a")

    def test_rebounding_keeps_its_original_formula(self):
        lineups = [
            make_lineup("a", net_rating=40.0, defensive_dreb_pct=60.0),
            make_lineup("b", net_rating=-10.0, defensive_dreb_pct=75.0),
        ]

        def original(lineup):
            return (
                lineup["defensive_dreb_pct"] * 0.40
                + lineup["offensive_oreb_pct"] * 0.25
                + (lineup["net_rating"] / 2.0) * 0.20
                + lineup["defensive_tov_pct"] * 0.15
            )

        expected = max(lineups, key=original)["player_ids"][0]
        self.assertEqual(pick(lineups, "rebounding"), expected)
        # b leads by 6 on DREB%. A 50-point net rating gap adds 5 to a when halved
        # or 10 when not, so b wins only if net rating is halved.
        lineups[0]["net_rating"], lineups[1]["net_rating"] = 50.0, 0.0
        expected = max(lineups, key=original)["player_ids"][0]
        self.assertEqual(expected, "b")
        self.assertEqual(pick(lineups, "rebounding"), expected)


class PickTests(SimpleTestCase):
    def test_no_three_point_attempts_is_not_treated_as_perfect_defense(self):
        counter = CounterType(
            "t",
            "t",
            "t",
            (
                next(
                    s
                    for s in COUNTER_TYPES_BY_ID["perimeter_shooting"].stats
                    if s.label == "Opp 3P%"
                ),
            ),
        )
        lineups = [
            make_lineup("none", defensive_fg3_attempted=0, defensive_fg3_made=0),
            make_lineup("good", defensive_fg3_made=1),
            make_lineup("bad", defensive_fg3_made=6),
        ]
        result = pick_counter_lineup(lineups, counter)
        self.assertEqual(result["player_ids"], ["good"])
        only_missing = pick_counter_lineup(lineups[:1], counter)
        self.assertIsNone(only_missing["counter"]["stats"][0]["value"])

    def test_team_filter_uses_league_wide_ranks(self):
        # x is better at the first stat and y at the second. Within team-a, each
        # wins one stat, so they tie and y would win the tie-break. The other
        # teams' lineups sit between them on the first stat only, so league-wide
        # ranks put x ahead.
        counter = CounterType(
            "t",
            "t",
            "t",
            (
                CounterStat("one", 0.5, lambda lineup: lineup["one"]),
                CounterStat("two", 0.5, lambda lineup: lineup["two"]),
            ),
        )
        team_a = [
            make_lineup("x", one=10, two=1),
            make_lineup("y", one=1, two=2),
        ]
        others = [make_lineup(f"o{i}", "team-b", one=5, two=9) for i in range(4)]
        alone = pick_counter_lineup(team_a, counter, "team-a")
        in_league = pick_counter_lineup(team_a + others, counter, "team-a")
        self.assertEqual(alone["player_ids"], ["y"])
        self.assertEqual(in_league["player_ids"], ["x"])

    def test_ties_go_to_the_larger_sample_in_any_order(self):
        lineups = [make_lineup("z"), make_lineup("a", total_possessions=60)]
        for order in (lineups, lineups[::-1]):
            self.assertEqual(pick(order, "elite_defense"), "a")

    def test_no_match_returns_none(self):
        self.assertIsNone(pick([], "rebounding"))
        self.assertIsNone(pick([make_lineup("a")], "rebounding", "team-b"))


class CounterApiTests(SimpleTestCase):
    def test_lists_every_type(self):
        data = self.client.get("/api/v1/lineups/counter-types").json()
        self.assertEqual([c["id"] for c in data], [c.id for c in COUNTER_TYPES])
        self.assertEqual(data[0]["id"], "rebounding")

    def test_defaults_to_rebounding_and_thirty_possessions(self):
        with patch(FIND_BEST, return_value=make_lineup("a")) as find_best:
            data = self.client.get(URL).json()
        rebounding = COUNTER_TYPES_BY_ID["rebounding"]
        find_best.assert_called_once_with(rebounding, 30, None, None)
        self.assertEqual(data["counter"]["type"], "rebounding")

    def test_type_and_team_are_applied(self):
        lineup = make_lineup("b", "team-b", offensive_turnovers=9)
        params = {"counter_type": "ball_pressure", "team_id": "team-b"}
        with patch(FIND_BEST, return_value=lineup) as find_best:
            data = self.client.get(URL, params).json()
        ball_pressure = COUNTER_TYPES_BY_ID["ball_pressure"]
        find_best.assert_called_once_with(ball_pressure, 30, "team-b", None)
        self.assertEqual(data["player_ids"], ["b"])
        self.assertEqual(
            [s["label"] for s in data["counter"]["stats"]], ["Own TOV%", "TS%"]
        )

    def test_unknown_type_returns_400_without_querying(self):
        with patch(FIND_BEST) as find_best:
            response = self.client.get(URL, {"counter_type": "nope"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("perimeter_shooting", response.json()["detail"])
        find_best.assert_not_called()

    def test_empty_result_returns_empty_object(self):
        with patch(FIND_BEST, return_value=None):
            response = self.client.get(URL)
        self.assertEqual((response.status_code, response.json()), (200, {}))
