"""Site-wide views: home page and health check."""
import json
import logging
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.db.utils import DatabaseError
from django.views.generic import TemplateView
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from fleet.models import Bike, Station
from intelligence.ml.config import REPORTS_DIR

logger = logging.getLogger(__name__)


class HomeView(TemplateView):
    template_name = "dashboard/home.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["active_stations"] = Station.objects.filter(is_active=True).count()
        context["available_bikes"] = Bike.objects.filter(status=Bike.Status.AVAILABLE).count()
        context["model_scores"] = _read_json(settings.ML_MODEL_PATH.with_suffix(".json")).get("scores", {}).get("test")
        context["hourly_demand"] = _hourly_demand()
        return context


def _read_json(path: Path) -> dict:
    """Small report files written by the ML pipeline. Missing or broken files just hide that section."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _hourly_demand() -> list[dict]:
    """Average rentals for each hour of the day (EDA summary), scaled to 0-100 % for the bar chart."""
    by_hour = _read_json(REPORTS_DIR / "eda_summary.json").get("mean_by_hour", {})
    if len(by_hour) != 24:
        return []
    values = [float(by_hour[str(h)]) for h in range(24)]
    top = max(values)
    # Commute peaks: busiest morning hour and busiest afternoon/evening hour.
    peaks = {max(range(12), key=values.__getitem__), max(range(12, 24), key=values.__getitem__)}
    return [{"hour": h, "value": round(v), "height": max(4, round(100 * v / top)), "peak": h in peaks}
            for h, v in enumerate(values)]


@api_view(["GET"])
@permission_classes([AllowAny])
def health(request):
    """Liveness/readiness check used by deployment platforms (QA-26)."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        database = "ok"
    except DatabaseError:
        logger.exception("Health check: database unavailable")
        database = "unavailable"
    status_code = 200 if database == "ok" else 503
    return Response({"status": "ok" if status_code == 200 else "degraded", "database": database}, status=status_code)
