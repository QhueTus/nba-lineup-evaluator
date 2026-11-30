"""Test possession rules with made-up plays. No NBA data or database is needed."""

from django.test import SimpleTestCase

from app.management.commands.import_nba import find_mismatches, nba_uuid
from app.nba.possessions import LineupError, build_possessions, game_time

HOME, AWAY = 1, 2
PERIOD_END = 7200.0
HOME_FIVE = (11, 12, 13, 14, 15)
AWAY_FIVE = (21, 22, 23, 24, 25)


def full_game(players):
    return [(player, 0.0, PERIOD_END) for player in players]


def play(clock, kind, subtype="", team=0, description="", **extra):
    return {
        "period": 1,
        "clock": f"PT{clock[:2]}M{clock[3:]}.00S",
        "actionType": kind,
        "subType": subtype,
        "teamId": team,
        "personId": 0,
        "description": description,
        "location": {HOME: "h", AWAY: "v"}.get(team, ""),
        "shotValue": 0,
        **extra,
    }


def shot(clock, team, made, value=2, description=""):
    kind = "Made Shot" if made else "Missed Shot"
    return play(clock, kind, "Jump Shot", team, description, shotValue=value)


def free_throw(clock, team, subtype, made=True):
    description = "Player Free Throw" if made else "MISS Player Free Throw"
    return play(clock, "Free Throw", f"Free Throw {subtype}", team, description)


def build(*plays, rotations=None):
    actions = [play("12:00", "period", "start"), *plays]
    if not any(a["actionType"] == "period" and a["subType"] == "end" for a in plays):
        # End the period at the last play so no unfinished possession is added.
        actions.append({**play("12:00", "period", "end"), "clock": plays[-1]["clock"]})
    for number, action in enumerate(actions, 1):
        action["actionId"] = number
    return build_possessions(
        actions, rotations or {HOME: full_game(HOME_FIVE), AWAY: full_game(AWAY_FIVE)}
    )


class PossessionTests(SimpleTestCase):
    def test_game_time_includes_overtime(self):
        self.assertEqual(game_time(1, "PT12M00.00S"), 0)
        self.assertEqual(game_time(4, "PT00M00.00S"), 28800)
        self.assertEqual(game_time(6, "PT00M00.00S"), 34800)

    def test_made_shot_ends_possession_and_counts_assist(self):
        first, second = build(
            shot("11:40", HOME, True, 3, "Player 3PT Jump Shot (3 PTS) (Passer 1 AST)"),
            shot("11:20", AWAY, True),
        )
        self.assertEqual((first.offense, second.offense), (HOME, AWAY))
        self.assertEqual(first.stats["points"], 3)
        self.assertEqual(first.stats["assists"], 1)
        self.assertEqual(first.seconds, 20)
        self.assertEqual(first.offensive_players, HOME_FIVE)
        self.assertEqual(first.defensive_players, AWAY_FIVE)

    def test_offensive_rebound_keeps_possession(self):
        possessions = build(
            shot("11:40", HOME, False),
            play("11:38", "Rebound", "Unknown", HOME),
            shot("11:35", HOME, False),
            play("11:33", "Rebound", "Unknown", AWAY),
        )
        self.assertEqual(len(possessions), 1)
        stats = possessions[0].stats
        self.assertEqual(stats["rebounds_offense"], 1)
        self.assertEqual(stats["rebounds_defense"], 1)
        self.assertEqual(stats["rebound_opportunities"], 2)

    def test_and_one_is_one_possession(self):
        possessions = build(
            shot("11:40", HOME, True),
            play("11:40", "Foul", "Shooting", AWAY),
            free_throw("11:40", HOME, "1 of 1"),
        )
        self.assertEqual(len(possessions), 1)
        stats = possessions[0].stats
        self.assertEqual(stats["points"], 3)
        self.assertEqual(stats["shot_attempts"], 1)
        self.assertEqual(stats["shot_attempt_points"], 3)
        self.assertEqual(stats["shooting_fouls"], 1)

    def test_rebound_after_missed_first_free_throw_is_ignored(self):
        possessions = build(
            play("11:40", "Foul", "Shooting", AWAY),
            free_throw("11:40", HOME, "1 of 2", made=False),
            play("11:40", "Rebound", "Normal Rebound", personId=HOME),
            free_throw("11:40", HOME, "2 of 2"),
        )
        self.assertEqual(len(possessions), 1)
        stats = possessions[0].stats
        self.assertEqual(stats["rebound_opportunities"], 0)
        self.assertEqual((stats["ft_made"], stats["ft_attempted"]), (1, 2))
        self.assertEqual(stats["shot_attempts"], 1)

    def test_points_go_to_players_on_court_when_scored(self):
        # 16 replaces 15 during the free throws, before the rebound.
        foul_time = game_time(1, "PT11M40.00S")
        home = full_game(HOME_FIVE[:4]) + [
            (15, 0.0, foul_time),
            (16, foul_time, PERIOD_END),
        ]
        possessions = build(
            play("11:40", "Foul", "Shooting", AWAY),
            free_throw("11:40", HOME, "1 of 2"),
            free_throw("11:40", HOME, "2 of 2", made=False),
            play("11:38", "Rebound", "Unknown", AWAY),
            rotations={HOME: home, AWAY: full_game(AWAY_FIVE)},
        )
        self.assertEqual(possessions[0].offensive_players, HOME_FIVE)

    def test_flagrant_free_throws_keep_possession(self):
        possessions = build(
            play("11:40", "Foul", "Flagrant Type 1", AWAY),
            free_throw("11:40", HOME, "Flagrant 1 of 2"),
            free_throw("11:40", HOME, "Flagrant 2 of 2"),
            shot("11:30", HOME, True),
        )
        self.assertEqual(len(possessions), 1)
        self.assertEqual(possessions[0].stats["points"], 4)

    def test_technical_free_throw_does_not_add_a_possession(self):
        possessions = build(
            shot("11:40", HOME, True),
            play("11:30", "Foul", "Technical", AWAY),
            free_throw("11:30", HOME, "Technical"),
            shot("11:20", AWAY, True),
        )
        self.assertEqual([p.offense for p in possessions], [HOME, AWAY])
        self.assertEqual([p.stats["points"] for p in possessions], [3, 2])
        self.assertEqual(sum(p.stats["defensive_fouls"] for p in possessions), 0)

    def test_steal_after_turnover_goes_to_finished_possession(self):
        possessions = build(
            play("11:40", "Turnover", "Bad Pass", HOME),
            play("11:40", "", "", AWAY, "Player STEAL (1 STL)"),
        )
        self.assertEqual(len(possessions), 1)
        self.assertEqual(possessions[0].stats["turnovers"], 1)
        self.assertEqual(possessions[0].stats["steals"], 1)

    def test_heave_is_a_rebound_chance_but_not_a_shot(self):
        # The first shot links each team to its location.
        possessions = build(
            shot("00:05", AWAY, True),
            play("00:01", "Heave", "Team Field Goal Attempt", location="h"),
            play("00:00", "Rebound", "Unknown", HOME),
            play("00:00", "period", "end"),
        )
        heave = possessions[-1]
        # HOME has no located event except its rebound, which is also used.
        self.assertEqual(heave.offense, HOME)
        self.assertEqual(heave.stats["fg_attempted"], 0)
        self.assertEqual(heave.stats["rebounds_offense"], 1)

    def test_unfinished_possession_counts_only_if_time_passed(self):
        with_time = build(shot("00:05", AWAY, True), play("00:00", "period", "end"))
        self.assertEqual([p.offense for p in with_time], [AWAY, HOME])
        no_time = build(shot("00:00", AWAY, True), play("00:00", "period", "end"))
        self.assertEqual([p.offense for p in no_time], [AWAY])

    def test_missing_player_is_an_error(self):
        with self.assertRaises(LineupError):
            build(
                shot("11:40", HOME, True),
                rotations={HOME: full_game(HOME_FIVE[:4]), AWAY: full_game(AWAY_FIVE)},
            )


class ImportCheckTests(SimpleTestCase):
    def test_ids_do_not_change_or_overlap(self):
        self.assertEqual(nba_uuid("player", 5), nba_uuid("player", 5))
        self.assertNotEqual(nba_uuid("player", 5), nba_uuid("team", 5))

    def test_different_totals_are_reported(self):
        possessions = build(shot("11:40", HOME, True))
        row = {
            "TEAM_ID": HOME, "TEAM_ABBREVIATION": "HOM", "PTS": 2, "FGM": 1, "FGA": 1,
            "FG3M": 0, "FG3A": 0, "FTM": 0, "FTA": 0, "AST": 0, "STL": 0, "BLK": 0,
        }
        self.assertEqual(find_mismatches(possessions, [row]), [])
        mismatches = find_mismatches(possessions, [{**row, "PTS": 3}])
        self.assertEqual(mismatches, ["HOM PTS: built 2, NBA.com has 3"])
