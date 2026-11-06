from django.contrib import admin

from .models import DemandPrediction


@admin.register(DemandPrediction)
class DemandPredictionAdmin(admin.ModelAdmin):
    """Predictions are a log of what the model answered, so they are read-only here."""

    list_display = ("target_datetime", "predicted_count", "season", "weather", "temp",
                    "workingday", "model_name", "requested_by", "created_at")
    list_filter = ("model_name", "season", "weather", "workingday")
    search_fields = ("model_name", "requested_by__username")
    date_hierarchy = "target_datetime"
    list_select_related = ("requested_by",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
