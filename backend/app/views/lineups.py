# -*- coding: utf-8 -*-
import logging

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from app.helpers.counters import (
    COUNTER_TYPES_BY_ID,
    DEFAULT_COUNTER_MIN_POSSESSIONS,
    DEFAULT_COUNTER_TYPE,
    get_counter_types,
    get_suggested_counter_lineup,
)
from app.helpers.lineups import get_lineup_league_summary_stats

LOGGER = logging.getLogger("django")


class CounterTypes(APIView):
    logger = LOGGER

    def get(self, request):
        """Return the opponent types a lineup can be picked to counter."""
        return Response(get_counter_types())


class SuggestedCounterLineup(APIView):
    logger = LOGGER

    def get(self, request):
        """Return the best lineup for countering one type of opponent."""
        counter_type = request.query_params.get("counter_type") or DEFAULT_COUNTER_TYPE
        if counter_type not in COUNTER_TYPES_BY_ID:
            valid_types = ", ".join(COUNTER_TYPES_BY_ID)
            return Response(
                {"detail": f"Unknown counter_type. Choose one of: {valid_types}."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        counter_lineup = get_suggested_counter_lineup(
            counter_type=counter_type,
            team_id=request.query_params.get("team_id") or None,
            min_possessions=_parse_int_query_param(
                request,
                key="min_possessions",
                default=DEFAULT_COUNTER_MIN_POSSESSIONS,
                minimum=1,
            ),
        )
        return Response(counter_lineup or {})


def _parse_int_query_param(request, key, default, minimum=None, maximum=None):
    """Parse an int query param with optional bounds."""
    # Django query params arrive as strings, so the filter layer normalizes them
    # here before they are passed to the aggregation helper.
    raw_value = request.query_params.get(key, default)
    try:
        value = int(raw_value)
    except (TypeError, ValueError):
        value = default

    if minimum is not None:
        value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return value


def _get_lineup_query_options(request):
    # The frontend sends all major lineup filters via the query string. Preserve
    # those values here so the backend response matches the UI state instead of
    # silently ignoring the user's selections.
    return {
        "lineup_size": _parse_int_query_param(
            request,
            key="lineup_size",
            default=5,
            minimum=1,
            maximum=5,
        ),
        "min_possessions": _parse_int_query_param(
            request,
            key="min_possessions",
            default=0,
            minimum=0,
        ),
        "team_id": request.query_params.get("team_id") or None,
        "sort_by": request.query_params.get("sort_by", "total_possessions"),
    }


class LineupsLeagueSummary(APIView):
    logger = LOGGER

    def get(self, request):
        """Return the league-wide lineup summary."""
        query_options = _get_lineup_query_options(request)
        return Response(get_lineup_league_summary_stats(**query_options))
