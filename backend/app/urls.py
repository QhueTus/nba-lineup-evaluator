"""backend URL Configuration

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/3.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.urls import path
from app.views.dataset import DatasetSummary
from app.views.lineups import (
    CounterTypes,
    LineupHighlights,
    LineupsExport,
    LineupsLeagueSummary,
    SuggestedCounterLineup,
)

urlpatterns = [
    path("api/v1/dataset", DatasetSummary.as_view(), name="dataset-summary"),
    path(
        "api/v1/lineups", LineupsLeagueSummary.as_view(), name="lineups-league-summary"
    ),
    path(
        "api/v1/lineups/highlights",
        LineupHighlights.as_view(),
        name="lineup-highlights",
    ),
    path("api/v1/lineups/export", LineupsExport.as_view(), name="lineups-export"),
    path(
        "api/v1/lineups/counter-types", CounterTypes.as_view(), name="counter-types"
    ),
    path(
        "api/v1/lineups/suggested-counter",
        SuggestedCounterLineup.as_view(),
        name="suggested-counter-lineup",
    ),
]
