"""Build possessions, with all ten players on court, from NBA.com game data.

NBA.com has no possession table, so this combines two sources:

- PlayByPlayV3: what happened, in order.
- GameRotation: when each player was on court, in tenths of a second of game time.

This module has no database, network or nba_api dependency.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

Action = dict[str, Any]
# (player ID, time in, time out), in tenths of a second of game time
Stint = tuple[int, float, float]

STAT_FIELDS = (
    "fg2_made",
    "fg2_attempted",
    "fg3_made",
    "fg3_attempted",
    "fg_made",
    "fg_attempted",
    "ft_made",
    "ft_attempted",
    "rebounds_offense",
    "rebounds_defense",
    "rebound_opportunities",
    "assists",
    "steals",
    "turnovers",
    "blocks",
    "offensive_fouls",
    "defensive_fouls",
    "shooting_fouls",
    "points",
    "shot_attempts",
    "shot_attempt_points",
    "ft_potential_points",
    "transition_take_fouls",
)

REGULATION_PERIODS = 4
PERIOD_TENTHS = 12 * 60 * 10
OVERTIME_TENTHS = 5 * 60 * 10

_CLOCK = re.compile(r"PT(\d+)M([\d.]+)S")
_FREE_THROW = re.compile(r"(\d) of (\d)")

# After these fouls, the fouled team shoots and then keeps the ball.
_RETAINED_POSSESSION_FOULS = ("away from play", "transition take", "clear path", "flagrant")
# These are not personal fouls, so they do not count in the foul columns.
_NON_PERSONAL_FOULS = ("technical", "3 second", "three second", "delay", "taunting", "flopping")


class LineupError(ValueError):
    """The rotation data does not show exactly five players for a team."""


@dataclass
class BuiltPossession:
    offense: int
    defense: int
    period: int
    start: float
    end: float = 0.0
    # When this possession's points were last scored, if any
    scored_at: float | None = None
    offensive_players: tuple[int, ...] = ()
    defensive_players: tuple[int, ...] = ()
    stats: dict[str, int] = field(default_factory=lambda: dict.fromkeys(STAT_FIELDS, 0))

    @property
    def seconds(self) -> float:
        return round(max(0.0, self.end - self.start) / 10, 1)

    @property
    def has_activity(self) -> bool:
        s = self.stats
        return bool(
            s["fg_attempted"]
            or s["ft_attempted"]
            or s["turnovers"]
            or s["rebound_opportunities"]
        )


def game_time(period: int, clock: str) -> float:
    """Convert a period and countdown clock to elapsed tenths of a second."""
    match = _CLOCK.fullmatch(clock)
    if not match:
        raise ValueError(f"Unrecognized game clock: {clock!r}")
    remaining = round((int(match[1]) * 60 + float(match[2])) * 10, 1)
    if period <= REGULATION_PERIODS:
        return period * PERIOD_TENTHS - remaining
    overtimes = period - REGULATION_PERIODS
    return REGULATION_PERIODS * PERIOD_TENTHS + overtimes * OVERTIME_TENTHS - remaining


def players_on_court(stints: Iterable[Stint], time: float) -> tuple[int, ...]:
    """Return the five players on court for a play at this time.

    Substitutions share a clock time with the play that stopped the game, so use
    the players from just before that time. This credits free throws to the
    players on court for the foul, as NBA.com does for plus/minus. At the start
    of a period nobody was on court just before, so use the players from just
    after it.
    """
    stints = list(stints)
    before = {pid for pid, time_in, time_out in stints if time_in < time <= time_out}
    after = {pid for pid, time_in, time_out in stints if time_in <= time < time_out}
    for players in (before, after):
        if len(players) == 5:
            return tuple(sorted(players))
    raise LineupError(f"Found {len(before)} or {len(after)} players at {time / 10:.1f}s, not 5")


class _Builder:
    def __init__(self, actions: list[Action], rotations: dict[int, list[Stint]]):
        if len(rotations) != 2:
            raise ValueError("Rotation data must cover exactly two teams")
        # actionNumber is not always chronological, but actionId is.
        self.actions = sorted(actions, key=lambda a: a["actionId"])
        self.rotations = rotations
        first, second = rotations
        self.opponent = {first: second, second: first}
        self.done: list[BuiltPossession] = []
        self.current: BuiltPossession | None = None
        # Team that missed the last shot, if the rebound is live
        self.live_miss: int | None = None
        # Technical free throws are not part of a possession. Add them to the
        # shooting team's next one so the team totals still match.
        self.technicals = {first: [0, 0], second: [0, 0]}
        self.period = 1
        # When the last possession ended, or when the period started
        self.last_end = 0.0
        # Team heaves identify the team only by location ("h" or "v").
        self.team_by_location = {
            action["location"]: action["teamId"]
            for action in self.actions
            if action["teamId"] in self.opponent and action["location"]
        }

    # Possession state

    def open(self, team: int, time: float) -> BuiltPossession:
        self.live_miss = None
        self.current = BuiltPossession(team, self.opponent[team], self.period, time)
        return self.current

    def close(self, time: float, next_team: int | None = None) -> None:
        possession = self.current
        if possession is not None:
            possession.end = time
            # Players can change before a possession ends, such as between a made
            # free throw and a rebound. Credit the players on court for the points.
            lineup_time = time if possession.scored_at is None else possession.scored_at
            possession.offensive_players = players_on_court(
                self.rotations[possession.offense], lineup_time
            )
            possession.defensive_players = players_on_court(
                self.rotations[possession.defense], lineup_time
            )
            self.add_technicals(possession)
            self.done.append(possession)
            self.last_end = time
        self.current = None
        self.live_miss = None
        if next_team is not None:
            self.open(next_team, time)

    def on_offense(self, team: int, time: float) -> BuiltPossession:
        """Return the team's current possession, correcting who has the ball."""
        if self.current is None:
            return self.open(team, self.last_end)
        if self.current.offense == team:
            return self.current
        if self.current.has_activity:
            self.close(time, team)
            return self.current
        # Nothing has happened yet, so the wrong team was assumed to have the
        # ball (after a jump ball, for example).
        possession = self.current
        possession.offense, possession.defense = possession.defense, possession.offense
        stats = possession.stats
        stats["offensive_fouls"], stats["defensive_fouls"] = (
            stats["defensive_fouls"],
            stats["offensive_fouls"],
        )
        return possession

    def add_technicals(self, possession: BuiltPossession) -> None:
        made, attempted = self.technicals[possession.offense]
        for name, value in (
            ("ft_made", made),
            ("points", made),
            ("ft_attempted", attempted),
            ("ft_potential_points", attempted),
        ):
            possession.stats[name] += value
        self.technicals[possession.offense] = [0, 0]

    # Looking at other events at the same stoppage

    def at_same_time(self, index: int, step: int) -> Iterable[Action]:
        action = self.actions[index]
        position = index + step
        while 0 <= position < len(self.actions):
            other = self.actions[position]
            if (other["period"], other["clock"]) != (action["period"], action["clock"]):
                return
            yield other
            position += step

    def foul_before(self, index: int, shooting_team: int) -> str:
        """Return the type of foul that led to a free throw, in lowercase."""
        for other in self.at_same_time(index, -1):
            subtype = other["subType"].lower()
            if (
                other["actionType"] == "Foul"
                and other["teamId"] == self.opponent[shooting_team]
                and not any(name in subtype for name in _NON_PERSONAL_FOULS)
            ):
                return subtype
        return ""

    def has_and_one(self, index: int, team: int) -> bool:
        return any(
            other["actionType"] == "Free Throw"
            and other["subType"] == "Free Throw 1 of 1"
            and other["teamId"] == team
            for other in self.at_same_time(index, 1)
        )

    # Event handlers

    def shot(self, index: int, action: Action, team: int, time: float) -> None:
        possession = self.on_offense(team, time)
        stats = possession.stats
        made = action["actionType"] == "Made Shot"
        value = 3 if action["shotValue"] == 3 else 2
        stats["fg_attempted"] += 1
        stats[f"fg{value}_attempted"] += 1
        stats["shot_attempts"] += 1
        if not made:
            self.live_miss = team
            return
        self.live_miss = None
        possession.scored_at = time
        stats["fg_made"] += 1
        stats[f"fg{value}_made"] += 1
        stats["points"] += value
        stats["shot_attempt_points"] += value
        if re.search(r"\d AST\)", action["description"]):
            stats["assists"] += 1
        if not self.has_and_one(index, team):
            self.close(time, self.opponent[team])

    def free_throw(self, index: int, action: Action, team: int, time: float) -> None:
        subtype = action["subType"].lower()
        made = not action["description"].startswith("MISS")
        if "technical" in subtype:
            self.technicals[team][0] += made
            self.technicals[team][1] += 1
            return

        match = _FREE_THROW.search(subtype)
        number, total = (int(match[1]), int(match[2])) if match else (1, 1)
        foul = self.foul_before(index, team)
        keeps_ball = any(
            name in subtype or name in foul for name in _RETAINED_POSSESSION_FOULS
        )

        possession = self.on_offense(team, time)
        stats = possession.stats
        if made:
            possession.scored_at = time
        stats["ft_attempted"] += 1
        stats["ft_potential_points"] += 1
        stats["ft_made"] += made
        stats["points"] += made
        if foul == "shooting":
            stats["shot_attempt_points"] += made
            # A one-shot trip follows a made basket, which is already counted.
            if number == 1 and total > 1:
                stats["shot_attempts"] += 1

        self.live_miss = None
        if number == total and not keeps_ball:
            if made:
                self.close(time, self.opponent[team])
            else:
                self.live_miss = team

    def rebound(self, team: int, time: float) -> None:
        # NBA.com also logs team rebounds when play is stopped, such as after a
        # missed first free throw. Only live rebounds count.
        if self.live_miss is None or self.current is None:
            return
        stats = self.current.stats
        stats["rebound_opportunities"] += 1
        if team == self.live_miss:
            stats["rebounds_offense"] += 1
            self.live_miss = None
        else:
            stats["rebounds_defense"] += 1
            self.close(time, team)

    def foul(self, action: Action, team: int, time: float) -> None:
        subtype = action["subType"].lower()
        if any(name in subtype for name in _NON_PERSONAL_FOULS):
            return
        if subtype.startswith("offensive"):
            possession = self.on_offense(team, time)
        elif self.current is None:
            possession = self.open(self.opponent[team], self.last_end)
        else:
            possession = self.current
        if possession.offense == team:
            possession.stats["offensive_fouls"] += 1
            return
        possession.stats["defensive_fouls"] += 1
        possession.stats["shooting_fouls"] += subtype == "shooting"
        possession.stats["transition_take_fouls"] += "transition take" in subtype

    def steal_or_block(self, description: str, team: int) -> None:
        # These are listed after the turnover or miss, which may have already
        # ended the possession.
        last = self.done[-1] if self.done else None
        if re.search(r"\bSTEAL\b", description):
            if last is not None and last.defense == team and last.stats["turnovers"]:
                last.stats["steals"] += 1
        elif re.search(r"\bBLOCK\b", description):
            for possession in (self.current, last):
                if (
                    possession is not None
                    and possession.defense == team
                    and possession.stats["fg_attempted"]
                ):
                    possession.stats["blocks"] += 1
                    return

    def run(self) -> list[BuiltPossession]:
        for index, action in enumerate(self.actions):
            kind = action["actionType"]
            time = game_time(action["period"], action["clock"])

            if kind == "period":
                if action["subType"] == "start":
                    self.period = action["period"]
                    self.last_end = time
                    self.current = None
                    self.live_miss = None
                elif self.current is not None:
                    # NBA.com counts a possession cut off by the end of a period,
                    # but not one that had no time to start.
                    if self.current.has_activity or time > self.current.start:
                        self.close(time)
                    self.current = None
                continue

            if kind == "Heave":
                # A missed end-of-period heave is charged to the team. It is not a
                # shot attempt, but it can be rebounded.
                heaving_team = self.team_by_location.get(action["location"])
                if heaving_team is not None:
                    self.on_offense(heaving_team, time)
                    self.live_miss = heaving_team
                continue

            # For team events, teamId is 0 and personId is the team's ID.
            team = action["teamId"] or action["personId"]
            if team not in self.opponent:
                continue
            if kind in ("Made Shot", "Missed Shot"):
                self.shot(index, action, team, time)
            elif kind == "Free Throw":
                self.free_throw(index, action, team, time)
            elif kind == "Rebound":
                self.rebound(team, time)
            elif kind == "Turnover" and action["subType"] != "No Turnover":
                self.on_offense(team, time).stats["turnovers"] += 1
                self.close(time, self.opponent[team])
            elif kind == "Foul":
                self.foul(action, team, time)
            elif kind == "":
                self.steal_or_block(action["description"], team)

        if self.current is not None and self.current.has_activity:
            self.close(game_time(self.actions[-1]["period"], self.actions[-1]["clock"]))
        for possession in reversed(self.done):
            if self.technicals[possession.offense] != [0, 0]:
                self.add_technicals(possession)
        return self.done


def build_possessions(
    actions: list[Action], rotations: dict[int, list[Stint]]
) -> list[BuiltPossession]:
    """Return one game's possessions in order.

    ``rotations`` maps each team's ID to its players' stints. Raises LineupError
    if the rotation data does not show five players for a possession.
    """
    return _Builder(actions, rotations).run()
