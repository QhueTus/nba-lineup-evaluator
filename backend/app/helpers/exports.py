"""Build the lineup CSV, including the data credit when it is needed."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from decimal import ROUND_HALF_UP, Decimal
from itertools import islice
from typing import Any

from django.core.exceptions import EmptyResultSet
from django.db import connection
from django.db.models import QuerySet, Window
from django.db.models.functions import RowNumber

from app.helpers.dataset import get_data_source
from app.helpers.lineups import (
    DEFAULT_SORT,
    SORT_FIELDS,
    _normalize_lineup_size,
    _safe_divide,
    filter_lineups,
    get_default_season,
    read_snapshot,
    sort_order,
)
from app.models import LineupTotal, Player, Team

HEADERS = (
    "Team", "Personnel", "Possessions", "ORtg", "DRtg", "NetRtg", "eFG%", "DREB%", "TS%"
)
ROWS_PER_PIECE = 1000

# The totals needed for the columns after Personnel
COUNTS = (
    "off_possessions", "def_possessions", "off_points", "def_points",
    "off_fg_made", "off_fg3_made", "off_fg_attempted", "off_ft_attempted",
    "def_rebounds_defense", "def_rebound_opportunities",
)
# For each column after Possessions: the decimals it is rounded to in the API,
# then the multiplier and text used to show it as a percentage
FORMATS = ((2, 1, ""), (2, 1, ""), (2, 1, ""), (4, 100, "%"), (2, 1, "%"), (4, 100, "%"))
_CREDIT = (
    "{source} NBA.com (https://www.nba.com/), retrieved with nba_api "
    "(https://github.com/swar/nba_api). Lineup metrics are calculated by this "
    "project and are not official NBA statistics."
)


def _quote(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


def _one_decimal(value: float) -> str:
    # Round halves up like the dashboard's earlier export did. Python's own
    # formatting would round 112.25 to 112.2. "or 0.0" turns -0.0 into 0.0.
    return str(Decimal(value or 0.0).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _metrics(counts: list[int]) -> tuple[float, ...]:
    """Return the unrounded metrics, using the same formulas as _build_record."""
    off_poss, def_poss, points, def_points, fgm, fg3m, fga, fta, dreb, chances = counts
    ortg = _safe_divide(points * 100.0, off_poss)
    drtg = _safe_divide(def_points * 100.0, def_poss)
    return (
        ortg,
        drtg,
        ortg - drtg,
        _safe_divide(fgm + 0.5 * fg3m, fga),
        _safe_divide(dreb * 100.0, chances),
        _safe_divide(points, 2.0 * (fga + 0.44 * fta)),
    )


def _read_rows(lineups: QuerySet[LineupTotal], size: int) -> Iterator[list[int]]:
    """Read each lineup's team number, player numbers and COUNTS, in table order.

    Sending each row as one short text uses far less data than sending team and
    player IDs. Numbers start at 1, in ID order. A missing player or team is 0.
    """
    try:
        lineups_sql, params = (
            lineups.values_list("position", "team_id", "player_ids", *COUNTS)
            .query.sql_with_params()
        )
    except EmptyResultSet:
        # Django already knows that nothing can match.
        return
    spots = range(1, size + 1)
    joins = " ".join(
        f"LEFT JOIN players p{i} ON p{i}.id = l.player_ids[{i}]" for i in spots
    )
    numbers = ", ".join(f"COALESCE(p{i}.number, 0)" for i in spots)
    sql = f"""
        WITH lineups AS ({lineups_sql}),
        players AS (SELECT id, ROW_NUMBER() OVER (ORDER BY id) AS number FROM player),
        teams AS (SELECT id, ROW_NUMBER() OVER (ORDER BY id) AS number FROM team)
        SELECT CONCAT_WS(',', COALESCE(t.number, 0), {numbers},
                         {", ".join(f"l.{name}" for name in COUNTS)})
        FROM lineups l LEFT JOIN teams t ON t.id = l.team_id {joins}
        ORDER BY l.position
    """
    with connection.chunked_cursor() as cursor:
        cursor.execute(sql, params)
        while rows := cursor.fetchmany(ROWS_PER_PIECE):
            for (text,) in rows:
                yield [int(number) for number in text.split(",")]


def _csv_rows(rows: Iterable[list[int]], size: int) -> Iterator[str]:
    # These must be in the same order as the numbers from _read_rows.
    teams = ["Unknown Team", *Team.objects.order_by("id").values_list("name", flat=True)]
    players = [
        "Unknown Player",
        *Player.objects.order_by("id").values_list("name", flat=True),
    ]
    for team, *numbers in rows:
        names = ", ".join(players[number] for number in numbers[:size])
        counts = numbers[size:]
        # Round to the API's decimals first, so the file matches the dashboard.
        metrics = (
            _one_decimal(round(value, decimals) * scale) + suffix
            for value, (decimals, scale, suffix) in zip(_metrics(counts), FORMATS)
        )
        yield ",".join(
            [_quote(teams[team]), _quote(names), str(counts[0] + counts[1]), *metrics]
        )


def get_lineups_csv(
    season: str | None = None,
    sort_by: str = DEFAULT_SORT,
    ascending: bool = False,
    **filters: Any,
) -> tuple[str, list[str]]:
    """Return the season used and a CSV of every matching lineup, in pieces.

    The whole file is built before any of it is sent, so a database error returns
    an error response instead of a CSV with rows or the credit missing. Only the
    finished text is kept in memory, and only the needed columns are read.
    """
    size = _normalize_lineup_size(filters.get("lineup_size", 5))
    # Every query must see the same data, or numbers could match the wrong names.
    with read_snapshot():
        if season is None:
            season = get_default_season()
        lineups = (
            filter_lineups(season, **filters)
            .annotate(sort_value=SORT_FIELDS[sort_by])
            .annotate(position=Window(RowNumber(), order_by=sort_order(ascending)))
        )
        pieces = [",".join(HEADERS)]
        lines = _csv_rows(_read_rows(lineups, size), size)
        # Each piece is compressed separately, so very small ones compress poorly.
        while batch := list(islice(lines, ROWS_PER_PIECE)):
            pieces.append("".join("\n" + line for line in batch))
        source = get_data_source()

    # Leave the credit out only when all the data is known to be the sample.
    if source != "sample":
        prefix = "Statistics from" if source == "nba" else "Statistics may be from"
        pieces.append("\n" + _quote(_CREDIT.format(source=prefix)))
    return season, pieces
