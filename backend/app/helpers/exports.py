"""Build the lineup CSV, including the data credit when it is needed."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from decimal import ROUND_HALF_UP, Decimal
from itertools import islice
from typing import Any

from app.helpers.dataset import get_data_source
from app.helpers.lineups import (
    DEFAULT_SORT,
    SORT_FIELDS,
    filter_lineups,
    get_default_season,
    read_snapshot,
    sort_lineups,
)
from app.models import Player, Team

HEADERS = (
    "Team", "Personnel", "Possessions", "ORtg", "DRtg", "NetRtg", "eFG%", "DREB%", "TS%"
)
ROWS_PER_PIECE = 1000

# The metric for each column after Possessions, the decimals it is rounded to in
# the API, then the multiplier and text used to show it as a percentage
METRICS = (
    ("offensive_rating", 2, 1, ""),
    ("defensive_rating", 2, 1, ""),
    ("net_rating", 2, 1, ""),
    ("offensive_efg_pct", 4, 100, "%"),
    ("defensive_dreb_pct", 2, 1, "%"),
    ("offensive_ts_pct", 4, 100, "%"),
)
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


def _csv_rows(rows: Iterable[tuple[Any, ...]]) -> Iterator[str]:
    teams = dict(Team.objects.values_list("id", "name"))
    players = dict(Player.objects.values_list("id", "name"))
    for team_id, player_ids, possessions, *values in rows:
        names = ", ".join(players.get(pk, "Unknown Player") for pk in player_ids)
        # Round to the API's decimals first, so the file matches the dashboard.
        metrics = (
            _one_decimal(round(value, decimals) * scale) + suffix
            for value, (_, decimals, scale, suffix) in zip(values, METRICS)
        )
        yield ",".join(
            [
                _quote(teams.get(team_id, "Unknown Team")),
                _quote(names),
                str(possessions),
                *metrics,
            ]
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
    with read_snapshot():
        if season is None:
            season = get_default_season()
        lineups = sort_lineups(filter_lineups(season, **filters), sort_by, ascending)
        rows = (
            lineups.annotate(**{f"csv_{name}": SORT_FIELDS[name] for name, *_ in METRICS})
            .values_list(
                "team_id", "player_ids", "sample", *(f"csv_{m[0]}" for m in METRICS)
            )
            .iterator(chunk_size=ROWS_PER_PIECE)
        )
        pieces = [",".join(HEADERS)]
        lines = _csv_rows(rows)
        # Each piece is compressed separately, so very small ones compress poorly.
        while batch := list(islice(lines, ROWS_PER_PIECE)):
            pieces.append("".join("\n" + line for line in batch))
        source = get_data_source()

    # Leave the credit out only when all the data is known to be the sample.
    if source != "sample":
        prefix = "Statistics from" if source == "nba" else "Statistics may be from"
        pieces.append("\n" + _quote(_CREDIT.format(source=prefix)))
    return season, pieces
