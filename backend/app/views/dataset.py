from rest_framework.response import Response
from rest_framework.views import APIView

from app.helpers.dataset import get_dataset_summary


class DatasetSummary(APIView):
    def get(self, request):
        """Return the loaded data's source, dates and teams."""
        return Response(get_dataset_summary())
