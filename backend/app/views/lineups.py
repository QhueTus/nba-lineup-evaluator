# -*- coding: utf-8 -*-
import logging

from django.http import StreamingHttpResponse
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from app.helpers.counters import (
    COUNTER_TYPES_BY_ID,
    DEFAULT_COUNTER_MIN_POSSESSIONS,
    DEFAULT_COUNTER_TYPE,
    get_counter_types,
    get_suggested_counter_lineup,
)
from app.helpers.exports import get_lineups_csv
from app.helpers.lineups import (
    DEFAULT_PAGE_SIZE,
    DEFAULT_SORT,
    MAX_PAGE_SIZE,
    SORT_FIELDS,
    get_lineup_highlights,
    get_lineups_page,
    get_seasons,
)

LOGGER = logging.getLogger("django")

# The largest number PostgreSQL's integer type can hold
MAX_INT = 2**31 - 1
MAX_SEARCH_LENGTH = 100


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
            season=_parse_season(request),
        )
        return Response(counter_lineup or {})


def _parse_season(request):
    """Return the requested season, or None to use the newest one."""
    season = request.query_params.get("season")
    if not season:
        return None
    seasons = get_seasons()
    if season not in seasons:
        valid_seasons = ", ".join(s for s in seasons if s) or "none"
        raise ValidationError(
            {"detail": f"Unknown season. Available seasons: {valid_seasons}."}
        )
    return season


def _parse_int_query_param(request, key, default, minimum=None, maximum=MAX_INT):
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


def _get_filter_options(request):
    # The frontend sends all major lineup filters via the query string. Preserve
    # those values here so the backend response matches the UI state instead of
    # silently ignoring the user's selections.
    return {
        "season": _parse_season(request),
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
    }


def _get_table_options(request):
    # Every sort is highest first unless sort_dir is asc. A leading "-" has never
    # changed the order, so it is still ignored.
    sort_by = (request.query_params.get("sort_by") or DEFAULT_SORT).removeprefix("-")
    if sort_by not in SORT_FIELDS:
        raise ValidationError(
            {"detail": f"Unknown sort_by. Choose one of: {', '.join(SORT_FIELDS)}."}
        )
    sort_dir = request.query_params.get("sort_dir") or "desc"
    if sort_dir not in ("asc", "desc"):
        raise ValidationError({"detail": "Unknown sort_dir. Choose asc or desc."})

    # PostgreSQL text cannot contain NUL characters.
    search = request.query_params.get("search", "").replace("\x00", "").strip()
    return {
        **_get_filter_options(request),
        "search": search[:MAX_SEARCH_LENGTH],
        "sort_by": sort_by,
        "ascending": sort_dir == "asc",
    }


class LineupsLeagueSummary(APIView):
    logger = LOGGER

    def get(self, request):
        """Return one page of one season's lineups."""
        return Response(
            get_lineups_page(
                **_get_table_options(request),
                page=_parse_int_query_param(request, "page", default=1, minimum=1),
                page_size=_parse_int_query_param(
                    request,
                    "page_size",
                    default=DEFAULT_PAGE_SIZE,
                    minimum=1,
                    maximum=MAX_PAGE_SIZE,
                ),
            )
        )


class LineupHighlights(APIView):
    logger = LOGGER

    def get(self, request):
        """Return the top lineups from every lineup that matches the filters."""
        return Response(get_lineup_highlights(**_get_filter_options(request)))


class LineupsExport(APIView):
    logger = LOGGER

    def get(self, request):
        """Return every matching lineup as a CSV, with the data credit."""
        options = _get_table_options(request)
        season, pieces = get_lineups_csv(**options)
        name = "_".join(
            part
            for part in ("nba_lineup_scout", season, f"{options['lineup_size']}man")
            if part
        )
        response = StreamingHttpResponse(pieces, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{name}.csv"'
        return response
