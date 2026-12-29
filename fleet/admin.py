from django.contrib import admin
from django.db.models import Count, Q

from .models import Bike, BikeTransfer, MaintenanceLog, Station


class BikeInline(admin.TabularInline):
    model = Bike
    fields = ("code", "bike_type", "status", "battery_level")
    readonly_fields = fields
    extra = 0
    show_change_link = True
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Station)
class StationAdmin(admin.ModelAdmin):
    list_display = ("name", "capacity", "available_bikes", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name", "address")
    inlines = [BikeInline]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            _available=Count("bikes", filter=Q(bikes__status=Bike.Status.AVAILABLE))
        )

    @admin.display(description="Available bikes", ordering="_available")
    def available_bikes(self, obj):
        return obj._available


class MaintenanceLogInline(admin.TabularInline):
    model = MaintenanceLog
    fields = ("issue", "reported_by", "reported_at", "resolved_at", "cost")
    readonly_fields = ("reported_at",)
    autocomplete_fields = ("reported_by",)
    extra = 0


@admin.register(Bike)
class BikeAdmin(admin.ModelAdmin):
    list_display = ("code", "bike_type", "status", "station", "battery_level", "hourly_rate", "updated_at")
    list_filter = ("status", "bike_type", "station")
    search_fields = ("code", "station__name")
    autocomplete_fields = ("station",)
    list_select_related = ("station",)
    inlines = [MaintenanceLogInline]
    actions = ["mark_available", "mark_maintenance"]

    @admin.action(description="Mark selected bikes as available")
    def mark_available(self, request, queryset):
        updated = queryset.update(status=Bike.Status.AVAILABLE)
        self.message_user(request, f"{updated} bike(s) marked as available.")

    @admin.action(description="Send selected bikes to maintenance")
    def mark_maintenance(self, request, queryset):
        updated = queryset.update(status=Bike.Status.MAINTENANCE)
        self.message_user(request, f"{updated} bike(s) sent to maintenance.")


@admin.register(BikeTransfer)
class BikeTransferAdmin(admin.ModelAdmin):
    """History only: bikes are moved from the Transfers page, which checks docks and bookings."""

    list_display = ("created_at", "source", "destination", "quantity", "moved_by")
    list_filter = ("source", "destination")
    list_select_related = ("source", "destination", "moved_by")
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(MaintenanceLog)
class MaintenanceLogAdmin(admin.ModelAdmin):
    list_display = ("bike", "short_issue", "reported_by", "reported_at", "resolved_at", "cost")
    list_filter = (("resolved_at", admin.EmptyFieldListFilter), "reported_at")
    search_fields = ("bike__code", "issue")
    autocomplete_fields = ("bike", "reported_by")
    list_select_related = ("bike", "reported_by")
    date_hierarchy = "reported_at"

    @admin.display(description="Issue")
    def short_issue(self, obj):
        return obj.issue[:60]
