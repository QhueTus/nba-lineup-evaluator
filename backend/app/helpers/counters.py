"""Pick the five-man lineup best suited to countering a type of opponent.

Each counter type is a set of weighted stats. Every type except rebounding ranks
each stat against all qualifying lineups in the league, so stats on different
scales (such as 3P% and net rating) can be combined. Rebounding adds up the
weighted stat values directly.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable
from dataclasses import dataclass

from app.helpers.lineups import LineupRecord, get_lineup_league_summary_stats

# Smaller samples produce extreme ratings (such as +300 from one possession), so
# they are not recommended by default. The full lineup table still includes them.
DEFAULT_COUNTER_MIN_POSSESSIONS = 30
DEFAULT_COUNTER_TYPE = "rebounding"

# Used when a lineup has no attempts to measure, so that missing data is neither
# rewarded nor penalized.
NEUTRAL_RANK = 0.5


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


def _field(name: str) -> Callable[[LineupRecord], float | None]:
    return lambda lineup: lineup[name]


def _rate(
    numerator: str, denominator: str, scale: float = 100.0
) -> Callable[[LineupRecord], float | None]:
    """Return a rate, or None when there is nothing to measure."""

    def value(lineup: LineupRecord) -> float | None:
        if not lineup[denominator]:
            return None
        return lineup[numerator] * scale / lineup[denominator]

    return value


def _efg(side: str) -> Callable[[LineupRecord], float | None]:
    def value(lineup: LineupRecord) -> float | None:
        attempts = lineup[f"{side}_fg_attempted"]
        if not attempts:
            return None
        makes = lineup[f"{side}_fg_made"] + 0.5 * lineup[f"{side}_fg3_made"]
        return makes * 100.0 / attempts

    return value


def _true_shooting(lineup: LineupRecord) -> float | None:
    attempts = (
        lineup["offensive_fg_attempted"] + 0.44 * lineup["offensive_ft_attempted"]
    )
    if not attempts:
        return None
    return lineup["offensive_points"] * 100.0 / (2.0 * attempts)


def _net_rating(lineup: LineupRecord) -> float | None:
    # With no possessions on one side, the other side alone is not a net rating.
    if not lineup["offensive_possessions"] or not lineup["defensive_possessions"]:
        return None
    return lineup["net_rating"]


_OWN_TOV = _rate("offensive_turnovers", "offensive_possessions")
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
            CounterStat("DREB%", 0.40, _field("defensive_dreb_pct")),
            CounterStat("OREB%", 0.25, _field("offensive_oreb_pct")),
            CounterStat(
                "Net Rating", 0.20, _field("net_rating"), unit="signed", scale=0.5
            ),
            CounterStat("Forced TOV%", 0.15, _field("defensive_tov_pct")),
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
        key=lambda c: (round(c[0], 9), c[1]["total_possessions"], c[1]["player_ids"]),
    )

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


def get_suggested_counter_lineup(
    counter_type: str = DEFAULT_COUNTER_TYPE,
    min_possessions: int = DEFAULT_COUNTER_MIN_POSSESSIONS,
    team_id: str | None = None,
    season: str | None = None,
) -> LineupRecord | None:
    # With no season, this uses the newest one. It never combines seasons.
    season_filter = {} if season is None else {"season": season}
    lineups = get_lineup_league_summary_stats(
        lineup_size=5, min_possessions=min_possessions, **season_filter
    )
    return pick_counter_lineup(lineups, COUNTER_TYPES_BY_ID[counter_type], team_id)
