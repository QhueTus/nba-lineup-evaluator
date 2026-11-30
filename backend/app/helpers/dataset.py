"""Describe the loaded data so the dashboard can list its teams and credit its source."""

from __future__ import annotations

from typing import Any

from django.db.models import Count, Max, Min

from app.models import Game, Team


def get_data_source() -> str:
    """Return 'nba', 'sample' or, if a game has any other source, 'unknown'."""
    sources = set(Game.objects.order_by().values_list("source", flat=True).distinct())
    # Credit NBA.com if any of the loaded games came from it.
    if "nba" in sources:
        return "nba"
    return "sample" if sources <= {"sample"} else "unknown"


def get_dataset_summary() -> dict[str, Any]:
    dates = {"games": Count("id"), "first_date": Min("date"), "last_date": Max("date")}
    season_details = list(
        Game.objects.values("season").annotate(**dates).order_by("season")
    )
    return {
        "source": get_data_source(),
        "seasons": [s["season"] for s in season_details if s["season"]],
        # Lets the dashboard show each season's own number of games.
        "season_details": [s for s in season_details if s["season"]],
        **Game.objects.aggregate(**dates),
        "teams": [
            {"id": str(team_id), "name": name}
            for team_id, name in Team.objects.order_by("name").values_list("id", "name")
        ],
    }
