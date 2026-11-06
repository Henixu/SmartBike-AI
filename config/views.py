"""Site-wide views: home page and health check."""
import logging

from django.db import connection
from django.db.utils import DatabaseError
from django.views.generic import TemplateView
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

logger = logging.getLogger(__name__)


class HomeView(TemplateView):
    template_name = "dashboard/home.html"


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
