"""Describe the loaded data so the dashboard can list its teams and credit its source."""

from __future__ import annotations

from typing import Any

from django.db.models import Count, Max, Min

from app.models import Game, Team


def get_dataset_summary() -> dict[str, Any]:
    games = Game.objects.aggregate(
        games=Count("id"), first_date=Min("date"), last_date=Max("date")
    )
    sources = set(Game.objects.values_list("source", flat=True).distinct())
    seasons = Game.objects.exclude(season="").values_list("season", flat=True)
    return {
        # Credit NBA.com if any of the loaded games came from it.
        "source": "nba" if "nba" in sources else "sample",
        "seasons": sorted(set(seasons.distinct())),
        **games,
        "teams": [
            {"id": str(team_id), "name": name}
            for team_id, name in Team.objects.order_by("name").values_list("id", "name")
        ],
    }
