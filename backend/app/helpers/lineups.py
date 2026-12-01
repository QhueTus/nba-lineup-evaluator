from __future__ import annotations

"""Turn stored lineup totals into lineup metrics for the analytics UI.

app.helpers.totals keeps separate offensive and defensive totals for each lineup.
PostgreSQL filters, sorts and pages them, so only the rows needed are sent to the
API. Every query covers exactly one season.
"""

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

from django.db import connection, transaction
from django.db.models import F, FloatField, QuerySet, Value
from django.db.models.functions import Cast, Coalesce, NullIf

from app.models import Game, LineupTotal, Player, Team

LineupRecord = dict[str, Any]

STAT_FIELDS = [
    "points",
    "shot_attempts",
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
    "shot_attempt_points",
    "ft_potential_points",
    "transition_take_fouls",
]

INDEX_MAP = {name: idx for idx, name in enumerate(STAT_FIELDS)}


def _normalize_lineup_size(lineup_size: Any) -> int:
    try:
        normalized_lineup_size = int(lineup_size)
    except (TypeError, ValueError):
        return 5
    return max(1, min(5, normalized_lineup_size))


def _safe_divide(numerator: float, denominator: float, default: float = 0.0) -> float:
    return (numerator / denominator) if denominator > 0 else default


DEFAULT_SORT = "total_possessions"
DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100

# Smaller samples produce extreme ratings, so highlights leave them out.
HIGHLIGHT_MIN_POSSESSIONS = 30
HIGHLIGHT_FIELDS = ("net_rating", "offensive_rating", "defensive_dreb_pct")

# Each row is [team, players, offense accumulator, defense accumulator].
_OFFENSE_FIELDS = ["off_possessions", *(f"off_{name}" for name in STAT_FIELDS)]
_DEFENSE_FIELDS = ["def_possessions", *(f"def_{name}" for name in STAT_FIELDS)]
_ROW_FIELDS = ["team_id", "player_ids", *_OFFENSE_FIELDS, *_DEFENSE_FIELDS]
_DEFENSE_START = 2 + len(_OFFENSE_FIELDS)


def _number(name: str) -> Cast:
    return Cast(F(name), FloatField())


def _divide(numerator: Any, denominator: Any) -> Coalesce:
    """The SQL version of _safe_divide."""
    return Coalesce(
        numerator / NullIf(denominator, Value(0.0)),
        Value(0.0),
        output_field=FloatField(),
    )


def _ratio(numerator: str, denominator: str, scale: float = 1.0) -> Coalesce:
    return _divide(_number(numerator) * Value(scale), _number(denominator))


def _efg_sort(side: str) -> Coalesce:
    makes = _number(f"{side}_fg_made") + Value(0.5) * _number(f"{side}_fg3_made")
    return _divide(makes, _number(f"{side}_fg_attempted"))


# The fields the API can sort by. These repeat the formulas in _build_record
# without rounding, so sorting never puts the rounded values out of order.
SORT_FIELDS: dict[str, Any] = {
    "total_possessions": F("off_possessions") + F("def_possessions"),
    "offensive_possessions": F("off_possessions"),
    "defensive_possessions": F("def_possessions"),
    "offensive_points": F("off_points"),
    "defensive_points": F("def_points"),
    "offensive_rating": _ratio("off_points", "off_possessions", 100.0),
    "defensive_rating": _ratio("def_points", "def_possessions", 100.0),
    "net_rating": _ratio("off_points", "off_possessions", 100.0)
    - _ratio("def_points", "def_possessions", 100.0),
    "offensive_efg_pct": _efg_sort("off"),
    "defensive_efg_pct": _efg_sort("def"),
    "offensive_tov_pct": _ratio("off_turnovers", "off_possessions", 100.0),
    "defensive_tov_pct": _ratio("def_turnovers", "def_possessions", 100.0),
    "offensive_oreb_pct": _ratio(
        "off_rebounds_offense", "off_rebound_opportunities", 100.0
    ),
    "defensive_dreb_pct": _ratio(
        "def_rebounds_defense", "def_rebound_opportunities", 100.0
    ),
    "offensive_ft_rate": _ratio("off_ft_attempted", "off_fg_attempted"),
    "defensive_ft_rate": _ratio("def_ft_attempted", "def_fg_attempted"),
    "offensive_ts_pct": _divide(
        _number("off_points"),
        Value(2.0)
        * (
            _number("off_fg_attempted")
            + Value(0.44) * _number("off_ft_attempted")
        ),
    ),
    "offensive_3par": _ratio("off_fg3_attempted", "off_fg_attempted"),
    "offensive_fg_pct": _ratio("off_fg_made", "off_fg_attempted"),
    "offensive_fg2_pct": _ratio("off_fg2_made", "off_fg2_attempted"),
    "offensive_fg3_pct": _ratio("off_fg3_made", "off_fg3_attempted"),
    "defensive_fg_pct": _ratio("def_fg_made", "def_fg_attempted"),
    "defensive_fg2_pct": _ratio("def_fg2_made", "def_fg2_attempted"),
    "defensive_fg3_pct": _ratio("def_fg3_made", "def_fg3_attempted"),
}


@contextmanager
def read_snapshot() -> Iterator[None]:
    """Make every query see the same data, even if an import finishes partway."""
    if connection.in_atomic_block:
        yield
        return
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
            )
        yield


def get_seasons() -> list[str]:
    """Return the saved seasons, oldest first. The sample data's season is blank."""
    return sorted(Game.objects.order_by().values_list("season", flat=True).distinct())


def get_default_season() -> str:
    """Return the newest season, so seasons are never combined by default."""
    return next(reversed(get_seasons()), "")


def filter_lineups(
    season: str | None = None,
    lineup_size: int = 5,
    min_possessions: int = 0,
    team_id: str | None = None,
    search: str = "",
) -> QuerySet[LineupTotal]:
    """Return one season's matching totals. With no season, use the newest."""
    lineups = LineupTotal.objects.annotate(
        sample=F("off_possessions") + F("def_possessions")
    ).filter(
        season=get_default_season() if season is None else season,
        lineup_size=_normalize_lineup_size(lineup_size),
        sample__gte=min_possessions,
    )
    if team_id:
        try:
            lineups = lineups.filter(team_id=UUID(team_id))
        except ValueError:
            return lineups.none()
    if search:
        # There are only a few hundred players, so find the matching ones first.
        matches = list(
            Player.objects.filter(name__icontains=search).values_list("id", flat=True)
        )
        if not matches:
            return lineups.none()
        lineups = lineups.filter(player_ids__overlap=matches)
    return lineups


def sort_order(ascending: bool = False) -> list[Any]:
    """Return the order for totals that have a sort_value.

    Ties go to the larger sample, then a fixed order. Without a fixed order, a
    lineup could be repeated or missing between pages.
    """
    value = F("sort_value")
    return [
        value.asc() if ascending else value.desc(),
        F("sample").desc(),
        F("team_id").asc(),
        F("player_ids").asc(),
    ]


def sort_lineups(
    lineups: QuerySet[LineupTotal],
    sort_by: str = DEFAULT_SORT,
    ascending: bool = False,
) -> QuerySet[LineupTotal]:
    return lineups.annotate(sort_value=SORT_FIELDS[sort_by]).order_by(
        *sort_order(ascending)
    )


def build_records(lineups: QuerySet[LineupTotal]) -> list[LineupRecord]:
    rows = list(lineups.values_list(*_ROW_FIELDS))
    if not rows:
        return []
    teams = {str(pk): name for pk, name in Team.objects.values_list("id", "name")}
    players = _player_names({pid for row in rows for pid in row[1]})
    return [_build_record(row, teams, players) for row in rows]


def _player_names(player_ids: Iterable[UUID]) -> dict[str, str]:
    names = Player.objects.filter(id__in=list(player_ids)).values_list("id", "name")
    return {str(pk): name for pk, name in names}


def _build_record(
    row: tuple[Any, ...],
    teams_by_id: dict[str, str],
    players_by_id: dict[str, str],
) -> LineupRecord:
    t_id = str(row[0])
    combo = [str(pid) for pid in row[1]]
    o = row[2:_DEFENSE_START]
    d = row[_DEFENSE_START:]
    off_poss = o[0]
    def_poss = d[0]
    total_poss = off_poss + def_poss

    # The accumulator layout is [possession_count, stat_1, stat_2, ...].
    # Keeping the count in slot 0 allows the same helper to retrieve per-stat
    # totals by offset without additional data structures.
    def get_stat(acc_list: tuple[int, ...], name: str) -> int:
        return acc_list[INDEX_MAP[name] + 1]

    o_pts = get_stat(o, "points")
    o_fga = get_stat(o, "fg_attempted")
    o_fgm = get_stat(o, "fg_made")
    o_fg2a = get_stat(o, "fg2_attempted")
    o_fg2m = get_stat(o, "fg2_made")
    o_fg3a = get_stat(o, "fg3_attempted")
    o_fg3m = get_stat(o, "fg3_made")
    o_fta = get_stat(o, "ft_attempted")
    o_ftm = get_stat(o, "ft_made")
    o_tov = get_stat(o, "turnovers")
    o_oreb = get_stat(o, "rebounds_offense")
    o_dreb = get_stat(o, "rebounds_defense")

    d_pts = get_stat(d, "points")
    d_fga = get_stat(d, "fg_attempted")
    d_fgm = get_stat(d, "fg_made")
    d_fg2a = get_stat(d, "fg2_attempted")
    d_fg2m = get_stat(d, "fg2_made")
    d_fg3a = get_stat(d, "fg3_attempted")
    d_fg3m = get_stat(d, "fg3_made")
    d_fta = get_stat(d, "ft_attempted")
    d_ftm = get_stat(d, "ft_made")
    d_tov = get_stat(d, "turnovers")
    d_oreb = get_stat(d, "rebounds_offense")
    d_dreb = get_stat(d, "rebounds_defense")

    ortg = _safe_divide(o_pts * 100.0, off_poss)
    drtg = _safe_divide(d_pts * 100.0, def_poss)
    net_rtg = ortg - drtg

    off_efg = _safe_divide(o_fgm + 0.5 * o_fg3m, o_fga)
    def_efg = _safe_divide(d_fgm + 0.5 * d_fg3m, d_fga)

    off_tov_pct = _safe_divide(o_tov * 100.0, off_poss)
    def_tov_pct = _safe_divide(d_tov * 100.0, def_poss)

    oreb_opps = get_stat(o, "rebound_opportunities")
    dreb_opps = get_stat(d, "rebound_opportunities")
    off_oreb_pct = _safe_divide(o_oreb * 100.0, oreb_opps)
    def_dreb_pct = _safe_divide(d_dreb * 100.0, dreb_opps)

    off_ftr = _safe_divide(o_fta, o_fga)
    def_ftr = _safe_divide(d_fta, d_fga)

    off_ts_pct = _safe_divide(o_pts, 2.0 * (o_fga + 0.44 * o_fta))
    off_3par = _safe_divide(o_fg3a, o_fga)

    return {
        "team_id": t_id,
        "team_name": teams_by_id.get(t_id, "Unknown Team"),
        "player_ids": list(combo),
        "players": [
            {"player_id": pid, "name": players_by_id.get(pid, "Unknown Player")}
            for pid in combo
        ],
        "offensive_rating": round(ortg, 2),
        "defensive_rating": round(drtg, 2),
        "net_rating": round(net_rtg, 2),
        "offensive_efg_pct": round(off_efg, 4),
        "offensive_tov_pct": round(off_tov_pct, 2),
        "offensive_oreb_pct": round(off_oreb_pct, 2),
        "offensive_ft_rate": round(off_ftr, 4),
        "defensive_efg_pct": round(def_efg, 4),
        "defensive_tov_pct": round(def_tov_pct, 2),
        "defensive_dreb_pct": round(def_dreb_pct, 2),
        "defensive_ft_rate": round(def_ftr, 4),
        "offensive_ts_pct": round(off_ts_pct, 4),
        "offensive_3par": round(off_3par, 4),
        "total_possessions": total_poss,
        "offensive_possessions": off_poss,
        "defensive_possessions": def_poss,
        "offensive_points": o_pts,
        "offensive_shot_attempts": get_stat(o, "shot_attempts"),
        "offensive_fg2_made": o_fg2m,
        "offensive_fg2_attempted": o_fg2a,
        "offensive_fg3_made": o_fg3m,
        "offensive_fg3_attempted": o_fg3a,
        "offensive_fg_made": o_fgm,
        "offensive_fg_attempted": o_fga,
        "offensive_ft_made": o_ftm,
        "offensive_ft_attempted": o_fta,
        "offensive_rebounds_offense": o_oreb,
        "offensive_rebounds_defense": o_dreb,
        "offensive_rebound_opportunities": oreb_opps,
        "offensive_assists": get_stat(o, "assists"),
        "offensive_steals": get_stat(o, "steals"),
        "offensive_turnovers": o_tov,
        "offensive_blocks": get_stat(o, "blocks"),
        "offensive_offensive_fouls": get_stat(o, "offensive_fouls"),
        "offensive_defensive_fouls": get_stat(o, "defensive_fouls"),
        "offensive_shooting_fouls": get_stat(o, "shooting_fouls"),
        "offensive_shot_attempt_points": get_stat(o, "shot_attempt_points"),
        "offensive_ft_potential_points": get_stat(o, "ft_potential_points"),
        "offensive_transition_take_fouls": get_stat(o, "transition_take_fouls"),
        "defensive_points": d_pts,
        "defensive_shot_attempts": get_stat(d, "shot_attempts"),
        "defensive_fg2_made": d_fg2m,
        "defensive_fg2_attempted": d_fg2a,
        "defensive_fg3_made": d_fg3m,
        "defensive_fg3_attempted": d_fg3a,
        "defensive_fg_made": d_fgm,
        "defensive_fg_attempted": d_fga,
        "defensive_ft_made": d_ftm,
        "defensive_ft_attempted": d_fta,
        "defensive_rebounds_offense": d_oreb,
        "defensive_rebounds_defense": d_dreb,
        "defensive_rebound_opportunities": dreb_opps,
        "defensive_assists": get_stat(d, "assists"),
        "defensive_steals": get_stat(d, "steals"),
        "defensive_turnovers": d_tov,
        "defensive_blocks": get_stat(d, "blocks"),
        "defensive_offensive_fouls": get_stat(d, "offensive_fouls"),
        "defensive_defensive_fouls": get_stat(d, "defensive_fouls"),
        "defensive_shooting_fouls": get_stat(d, "shooting_fouls"),
        "defensive_shot_attempt_points": get_stat(d, "shot_attempt_points"),
        "defensive_ft_potential_points": get_stat(d, "ft_potential_points"),
        "defensive_transition_take_fouls": get_stat(d, "transition_take_fouls"),
        "offensive_fg_pct": round(_safe_divide(o_fgm, o_fga), 4),
        "offensive_fg2_pct": round(_safe_divide(o_fg2m, o_fg2a), 4),
        "offensive_fg3_pct": round(_safe_divide(o_fg3m, o_fg3a), 4),
        "defensive_fg_pct": round(_safe_divide(d_fgm, d_fga), 4),
        "defensive_fg2_pct": round(_safe_divide(d_fg2m, d_fg2a), 4),
        "defensive_fg3_pct": round(_safe_divide(d_fg3m, d_fg3a), 4),
    }


def get_lineup_league_summary_stats(
    lineup_size: int = 5,
    min_possessions: int = 0,
    team_id: str | None = None,
    sort_by: str = DEFAULT_SORT,
    season: str | None = None,
) -> list[LineupRecord]:
    """Return every matching lineup. Use get_lineups_page for the lineup table."""
    with read_snapshot():
        lineups = filter_lineups(season, lineup_size, min_possessions, team_id)
        return build_records(sort_lineups(lineups, sort_by))


def get_lineups_page(
    season: str | None = None,
    lineup_size: int = 5,
    min_possessions: int = 0,
    team_id: str | None = None,
    search: str = "",
    sort_by: str = DEFAULT_SORT,
    ascending: bool = False,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    with read_snapshot():
        if season is None:
            season = get_default_season()
        lineups = filter_lineups(
            season, lineup_size, min_possessions, team_id, search
        )
        count = lineups.count()
        total_pages = max(1, -(-count // page_size))
        # The results may have changed since this page number was chosen.
        page = min(page, total_pages)
        start = (page - 1) * page_size
        results = build_records(
            sort_lineups(lineups, sort_by, ascending)[start : start + page_size]
        )
    return {
        "season": season,
        "count": count,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "results": results,
    }


def get_lineup_highlights(
    season: str | None = None,
    lineup_size: int = 5,
    min_possessions: int = 0,
    team_id: str | None = None,
) -> dict[str, Any]:
    """Return the top lineups out of every one that matches, not just one page."""
    # Use the table's minimum when it is higher than the highlight minimum.
    cutoff = max(HIGHLIGHT_MIN_POSSESSIONS, min_possessions)
    with read_snapshot():
        if season is None:
            season = get_default_season()
        lineups = filter_lineups(season, lineup_size, min_possessions, team_id)
        eligible = lineups.filter(sample__gte=cutoff)
        highlights = {
            field: next(iter(build_records(sort_lineups(eligible, field)[:1])), None)
            for field in HIGHLIGHT_FIELDS
        }
        return {
            "season": season,
            "min_possessions": cutoff,
            # Tells the dashboard whether the filters matched any lineups at all.
            "has_lineups": lineups.exists(),
            **highlights,
        }
