from django.urls import path

from . import views

app_name = "intelligence"

urlpatterns = [
    path("dashboard/", views.DashboardView.as_view(), name="dashboard"),
    path("predictions/", views.PredictionsView.as_view(), name="predictions"),
    path("analysis/", views.AnalysisView.as_view(), name="analysis"),
]
