"""Pick the five-man lineup best suited to countering a type of opponent.

Each counter type is a set of weighted stats. Every type except rebounding ranks
each stat against all qualifying lineups in the league, so stats on different
scales (such as 3P% and net rating) can be combined. Rebounding adds up the
weighted stat values directly.

PostgreSQL scores the lineups and returns only the best ones, so a request reads
about the same amount of data however many lineups qualify. ``pick_counter_lineup``
does the same scoring in Python. The tests check that both give the same results.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from django.db import connection

from app.helpers.lineups import (
    LineupRecord,
    build_records,
    get_default_season,
    read_snapshot,
)
from app.models import LineupTotal

# Smaller samples produce extreme ratings (such as +300 from one possession), so
# they are not recommended by default. The full lineup table still includes them.
DEFAULT_COUNTER_MIN_POSSESSIONS = 30
DEFAULT_COUNTER_TYPE = "rebounding"

# Used when a lineup has no attempts to measure, so that missing data is neither
# rewarded nor penalized.
NEUTRAL_RANK = 0.5

# Scores that match to this many decimals are tied.
SCORE_DECIMALS = 9


@dataclass(frozen=True)
class StatValue:
    """One stat's formula, for a lineup record and for a lineup_total row.

    Both must do the same steps in the same order, or tiny differences could
    change which lineups tie.
    """

    from_record: Callable[[LineupRecord], float | None]
    sql: str
    # Records round this value to 2 decimals, so it is rounded before it is scored.
    rounded: bool = False

    def __call__(self, lineup: LineupRecord) -> float | None:
        return self.from_record(lineup)


@dataclass(frozen=True)
class CounterStat:
    label: str
    weight: float
    value: Callable[[LineupRecord], float | None]
    # "percent" (0-100), "signed" (net rating), "number" or "ratio"
    unit: str = "percent"
    lower_is_better: bool = False
    # Multiplies the value in the direct-sum formula only.
    scale: float = 1.0


@dataclass(frozen=True)
class CounterType:
    id: str
    label: str
    description: str
    stats: tuple[CounterStat, ...]
    ranked: bool = True


def _column(name: str) -> str:
    """Return the lineup_total column for a record's field, as a float."""
    side, _, stat = name.partition("_")
    return f"{side[:3]}_{stat}::float8"


def _number(value: float) -> str:
    # Without the cast, PostgreSQL would use decimal math instead of floats.
    return f"{value!r}::float8"


def _rate_sql(numerator: str, denominator: str, scale: float) -> str:
    # Dividing by NULL gives NULL, which means there is nothing to measure.
    return (
        f"{_column(numerator)} * {_number(scale)} / NULLIF({_column(denominator)}, 0)"
    )


_RATING_SQL = tuple(
    _rate_sql(f"{side}_points", f"{side}_possessions", 100.0)
    for side in ("offensive", "defensive")
)


def _field(name: str, sql: str) -> StatValue:
    """Use a record's rounded value, which is 0 when there is nothing to measure."""
    return StatValue(lambda lineup: lineup[name], sql, rounded=True)


def _rate(numerator: str, denominator: str, scale: float = 100.0) -> StatValue:
    """Return a rate, or None when there is nothing to measure."""

    def value(lineup: LineupRecord) -> float | None:
        if not lineup[denominator]:
            return None
        return lineup[numerator] * scale / lineup[denominator]

    return StatValue(value, _rate_sql(numerator, denominator, scale))


def _efg(side: str) -> StatValue:
    def value(lineup: LineupRecord) -> float | None:
        attempts = lineup[f"{side}_fg_attempted"]
        if not attempts:
            return None
        makes = lineup[f"{side}_fg_made"] + 0.5 * lineup[f"{side}_fg3_made"]
        return makes * 100.0 / attempts

    makes = (
        f"({_column(f'{side}_fg_made')}"
        f" + {_number(0.5)} * {_column(f'{side}_fg3_made')})"
    )
    attempts = _column(f"{side}_fg_attempted")
    return StatValue(value, f"{makes} * {_number(100.0)} / NULLIF({attempts}, 0)")


def _true_shooting_value(lineup: LineupRecord) -> float | None:
    attempts = (
        lineup["offensive_fg_attempted"] + 0.44 * lineup["offensive_ft_attempted"]
    )
    if not attempts:
        return None
    return lineup["offensive_points"] * 100.0 / (2.0 * attempts)


_true_shooting = StatValue(
    _true_shooting_value,
    f"{_column('offensive_points')} * {_number(100.0)}"
    f" / NULLIF({_number(2.0)} * ({_column('offensive_fg_attempted')}"
    f" + {_number(0.44)} * {_column('offensive_ft_attempted')}), 0)",
)


def _net_rating_value(lineup: LineupRecord) -> float | None:
    # With no possessions on one side, the other side alone is not a net rating.
    if not lineup["offensive_possessions"] or not lineup["defensive_possessions"]:
        return None
    return lineup["net_rating"]


_net_rating = StatValue(
    _net_rating_value, f"{_RATING_SQL[0]} - {_RATING_SQL[1]}", rounded=True
)


_OWN_TOV = _rate("offensive_turnovers", "offensive_possessions")
_FORCED_TOV = _rate("defensive_turnovers", "defensive_possessions")
_OREB = _rate("offensive_rebounds_offense", "offensive_rebound_opportunities")
_DREB = _rate("defensive_rebounds_defense", "defensive_rebound_opportunities")

COUNTER_TYPES: tuple[CounterType, ...] = (
    CounterType(
        id="rebounding",
        label="Rebound-heavy teams",
        description=(
            "Favors lineups that rebound well at both ends, outscore opponents "
            "and force turnovers."
        ),
        stats=(
            CounterStat("DREB%", 0.40, _field("defensive_dreb_pct", _DREB.sql)),
            CounterStat("OREB%", 0.25, _field("offensive_oreb_pct", _OREB.sql)),
            CounterStat(
                "Net Rating",
                0.20,
                # Unlike _net_rating, a side with no possessions counts as 0.
                _field(
                    "net_rating",
                    f"COALESCE({_RATING_SQL[0]}, 0) - COALESCE({_RATING_SQL[1]}, 0)",
                ),
                unit="signed",
                scale=0.5,
            ),
            CounterStat(
                "Forced TOV%", 0.15, _field("defensive_tov_pct", _FORCED_TOV.sql)
            ),
        ),
        ranked=False,
    ),
    CounterType(
        id="perimeter_shooting",
        label="Perimeter shooting teams",
        description=(
            "Favors lineups that limit opponents' 3-point attempts and makes, "
            "shoot 3s well themselves and are strong overall."
        ),
        stats=(
            CounterStat(
                "Opp 3PAr",
                0.25,
                _rate("defensive_fg3_attempted", "defensive_fg_attempted"),
                lower_is_better=True,
            ),
            CounterStat(
                "Opp 3P%",
                0.25,
                _rate("defensive_fg3_made", "defensive_fg3_attempted"),
                lower_is_better=True,
            ),
            CounterStat(
                "Own 3P%", 0.15, _rate("offensive_fg3_made", "offensive_fg3_attempted")
            ),
            CounterStat(
                "Own 3PAr", 0.15, _rate("offensive_fg3_attempted", "offensive_fg_attempted")
            ),
            CounterStat("Opp eFG%", 0.10, _efg("defensive"), lower_is_better=True),
            CounterStat("Net Rating", 0.10, _net_rating, unit="signed"),
        ),
    ),
    CounterType(
        id="inside_scoring",
        label="Inside scoring teams",
        description=(
            "Favors lineups that hold opponents to a low 2-point percentage, "
            "rebound well on defense and block shots. The data has no shot "
            "locations, so this includes all 2-point shots."
        ),
        stats=(
            CounterStat(
                "Opp 2P%",
                0.40,
                _rate("defensive_fg2_made", "defensive_fg2_attempted"),
                lower_is_better=True,
            ),
            CounterStat("DREB%", 0.35, _DREB),
            CounterStat(
                "Blocks / 100",
                0.25,
                _rate("defensive_blocks", "defensive_possessions"),
                unit="number",
            ),
        ),
    ),
    CounterType(
        id="ball_pressure",
        label="Ball pressure teams",
        description=(
            "Favors lineups that rarely turn the ball over and still score "
            "efficiently."
        ),
        stats=(
            CounterStat("Own TOV%", 0.60, _OWN_TOV, lower_is_better=True),
            CounterStat("TS%", 0.40, _true_shooting),
        ),
    ),
    CounterType(
        id="foul_drawing",
        label="Foul-drawing teams",
        description=(
            "Favors lineups that give up few free throws and commit few fouls "
            "on defense."
        ),
        stats=(
            CounterStat(
                "Opp FT Rate",
                0.50,
                _rate("defensive_ft_attempted", "defensive_fg_attempted", scale=1.0),
                unit="ratio",
                lower_is_better=True,
            ),
            CounterStat(
                "Fouls / 100",
                0.50,
                _rate("defensive_defensive_fouls", "defensive_possessions"),
                unit="number",
                lower_is_better=True,
            ),
        ),
    ),
    CounterType(
        id="elite_defense",
        label="Elite defensive teams",
        description=(
            "Favors lineups that shoot efficiently, rebound their own misses and "
            "rarely turn the ball over."
        ),
        stats=(
            CounterStat("Own eFG%", 0.40, _efg("offensive")),
            CounterStat("OREB%", 0.30, _OREB),
            CounterStat("Own TOV%", 0.30, _OWN_TOV, lower_is_better=True),
        ),
    ),
)

COUNTER_TYPES_BY_ID = {counter.id: counter for counter in COUNTER_TYPES}


def get_counter_types() -> list[dict[str, str]]:
    return [
        {"id": c.id, "label": c.label, "description": c.description}
        for c in COUNTER_TYPES
    ]


def _ranks(values: list[float | None], lower_is_better: bool) -> list[float]:
    """Rank each value from 0 (worst) to 1 (best). Ties share the middle rank."""
    known = sorted(v for v in values if v is not None)
    ranks = []
    for value in values:
        if value is None:
            ranks.append(NEUTRAL_RANK)
            continue
        below = bisect_left(known, value)
        tied = bisect_right(known, value) - below
        rank = (below + 0.5 * tied) / len(known)
        ranks.append(1.0 - rank if lower_is_better else rank)
    return ranks


def _score_lineups(lineups: list[LineupRecord], counter: CounterType) -> list[float]:
    scores = [0.0] * len(lineups)
    for stat in counter.stats:
        values = [stat.value(lineup) for lineup in lineups]
        if counter.ranked:
            points = _ranks(values, stat.lower_is_better)
        else:
            points = [(v or 0.0) * stat.scale for v in values]
        for i, point in enumerate(points):
            scores[i] += point * stat.weight
    return scores


def pick_counter_lineup(
    lineups: list[LineupRecord], counter: CounterType, team_id: str | None = None
) -> LineupRecord | None:
    """Return the top lineup for one counter type, optionally from one team.

    ``lineups`` must hold the whole league's qualifying lineups. They are all
    scored before filtering by team, so choosing a team never changes a score.
    """
    candidates = [
        (score, lineup)
        for score, lineup in zip(_score_lineups(lineups, counter), lineups)
        if not team_id or lineup["team_id"] == team_id
    ]
    if not candidates:
        return None

    # Break ties by sample size, then by player IDs so the result is repeatable.
    _, best = max(
        candidates,
        key=lambda c: (
            round(c[0], SCORE_DECIMALS),
            c[1]["total_possessions"],
            c[1]["player_ids"],
        ),
    )
    return _add_counter(best, counter)


def _add_counter(best: LineupRecord, counter: CounterType) -> LineupRecord:
    """Add the stats and weights used to choose a lineup to its record."""
    stats = []
    for stat in counter.stats:
        value = stat.value(best)
        stats.append(
            {
                "label": stat.label,
                "value": None if value is None else round(value, 2),
                "unit": stat.unit,
                "weight": stat.weight,
                "lower_is_better": stat.lower_is_better,
            }
        )

    return {
        **best,
        "counter": {
            "type": counter.id,
            "label": counter.label,
            "description": counter.description,
            "ranked": counter.ranked,
            "stats": stats,
        },
    }


def _round_sql(x: str) -> str:
    """Round to 2 decimals exactly like Python's round(x, 2).

    PostgreSQL's own decimal rounding drops digits first and rounds ties
    differently. Here, x * 100 can be inexact, but that only matters when it
    lands exactly on a tie (such as 12.5). In that case, each step of
    x * 64 - tie + x * 32 + x * 4 is exact, so its sign shows the right side.
    """
    tie = f"(floor({x} * 100) + 0.5)"
    side = f"((({x} * 64 - {tie}) + {x} * 32) + {x} * 4)"
    return (
        f"CASE WHEN {x} * 100 <> {tie} OR {side} = 0 THEN round({x} * 100)"
        f" WHEN {side} > 0 THEN floor({x} * 100) + 1"
        f" ELSE floor({x} * 100) END / 100"
    )


def _points_sql(i: int, stat: CounterStat, ranked: bool) -> str:
    """The SQL version of one stat's points in _score_lineups."""
    if not ranked:
        return f"COALESCE(v{i}, 0) * {_number(stat.scale)}"
    # The window sorts by this stat with missing values last. RANK() - 1 counts the
    # lower values, and COUNT(*) also includes the tied ones.
    below = f"(RANK() OVER w{i} - 1)"
    tied = f"(COUNT(*) OVER w{i} - {below})::float8"
    rank = f"({below}::float8 + {_number(0.5)} * {tied}) / COUNT(v{i}) OVER ()"
    if stat.lower_is_better:
        rank = f"{_number(1.0)} - {rank}"
    return f"CASE WHEN v{i} IS NULL THEN {_number(NEUTRAL_RANK)} ELSE {rank} END"


def _scoring_sql(counter: CounterType, one_team: bool) -> str:
    """Return the SQL that scores the whole league and returns the top lineups.

    Only code from this file is added to the SQL. Values from the request are
    always passed as parameters.
    """
    stats = list(enumerate(counter.stats))
    values = ", ".join(f"{stat.value.sql} AS x{i}" for i, stat in stats)
    rounded = ", ".join(
        f"{_round_sql(f'x{i}') if stat.value.rounded else f'x{i}'} AS v{i}"
        for i, stat in stats
    )
    points = ", ".join(
        f"{_points_sql(i, stat, counter.ranked)} AS p{i}" for i, stat in stats
    )
    windows = ", ".join(f"w{i} AS (ORDER BY v{i} NULLS LAST)" for i, _ in stats)
    # Add in the same order as _score_lineups.
    score = " + ".join(f"p{i} * {_number(stat.weight)}" for i, stat in stats)
    # Scores within this range could be tied after Python rounds them.
    margin = _number(2 * 10**-SCORE_DECIMALS)
    return f"""
        WITH league AS (
            SELECT id, team_id, player_ids,
                   off_possessions + def_possessions AS sample, {values}
            FROM lineup_total
            WHERE season = %s AND lineup_size = 5
              AND off_possessions + def_possessions >= %s
        ), measured AS (
            SELECT id, team_id, player_ids, sample, {rounded} FROM league
        ), pointed AS (
            SELECT id, team_id, player_ids, sample, {points} FROM measured
            {f"WINDOW {windows}" if counter.ranked else ""}
        ), scored AS (
            SELECT id, team_id, player_ids, sample, {score} AS score FROM pointed
        ), candidates AS (
            SELECT *, MAX(score) OVER () AS best FROM scored
            {"WHERE team_id = %s" if one_team else ""}
        )
        SELECT DISTINCT ON (score) score, sample, player_ids::text[], team_id::text, id
        FROM candidates WHERE score >= best - {margin}
        ORDER BY score, sample DESC, player_ids DESC, team_id
    """


def _find_best_total(
    counter: CounterType, season: str, min_possessions: int, team_id: str | None
) -> int | None:
    """Return the ID of the top lineup's total."""
    params: list[Any] = [season, min_possessions]
    if team_id:
        params.append(team_id)
    with connection.cursor() as cursor:
        cursor.execute(_scoring_sql(counter, bool(team_id)), params)
        rows = cursor.fetchall()
    if not rows:
        return None
    # PostgreSQL already chose one lineup for each exact score. Round the scores
    # and break ties the same way as pick_counter_lineup. If everything else is
    # tied, its first lineup is the one with the lowest team ID.
    rows.sort(key=lambda row: row[3])
    return max(rows, key=lambda row: (round(row[0], SCORE_DECIMALS), *row[1:3]))[4]


def _is_team_id(team_id: str) -> bool:
    # Other ways to write the same UUID have never matched a team here.
    try:
        return str(UUID(team_id)) == team_id
    except ValueError:
        return False


def _find_best_lineup(
    counter: CounterType,
    min_possessions: int,
    team_id: str | None = None,
    season: str | None = None,
) -> LineupRecord | None:
    """Return the lineup that pick_counter_lineup would choose."""
    if team_id and not _is_team_id(team_id):
        return None
    # Both queries must see the same totals, even if an import finishes partway.
    with read_snapshot():
        # With no season, this uses the newest one. It never combines seasons.
        if season is None:
            season = get_default_season()
        best_id = _find_best_total(counter, season, min_possessions, team_id)
        if best_id is None:
            return None
        return build_records(LineupTotal.objects.filter(id=best_id))[0]


def get_suggested_counter_lineup(
    counter_type: str = DEFAULT_COUNTER_TYPE,
    min_possessions: int = DEFAULT_COUNTER_MIN_POSSESSIONS,
    team_id: str | None = None,
    season: str | None = None,
) -> LineupRecord | None:
    counter = COUNTER_TYPES_BY_ID[counter_type]
    best = _find_best_lineup(counter, min_possessions, team_id, season)
    return _add_counter(best, counter) if best else None
