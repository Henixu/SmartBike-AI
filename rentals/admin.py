from django.contrib import admin

from .models import Notification, Payment, Rental, Reservation


@admin.register(Reservation)
class ReservationAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "bike", "station", "start_at", "end_at", "estimated_price", "status", "expires_at", "created_at")
    list_filter = ("status", "station")
    search_fields = ("user__username", "user__email", "bike__code")
    autocomplete_fields = ("user", "bike", "station")
    list_select_related = ("user", "bike", "station")
    readonly_fields = ("created_at", "cancelled_at")
    date_hierarchy = "start_at"


class PaymentInline(admin.StackedInline):
    model = Payment
    extra = 0
    readonly_fields = ("created_at",)


@admin.register(Rental)
class RentalAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "bike", "start_station", "end_station", "status",
                    "started_at", "ended_at", "total_price")
    list_filter = ("status", "start_station")
    search_fields = ("user__username", "user__email", "bike__code")
    autocomplete_fields = ("user", "bike", "start_station", "end_station", "reservation")
    list_select_related = ("user", "bike", "start_station", "end_station")
    date_hierarchy = "started_at"
    inlines = [PaymentInline]


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("user", "kind", "title", "created_at", "read_at")
    list_filter = ("kind", ("read_at", admin.EmptyFieldListFilter))
    search_fields = ("user__username", "user__email", "title", "body")
    autocomplete_fields = ("user", "reservation", "rental")
    list_select_related = ("user",)


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("id", "reservation", "rental", "amount", "method", "status", "created_at", "paid_at")
    list_filter = ("status", "method")
    search_fields = (
        "transaction_reference",
        "reservation__user__username",
        "reservation__bike__code",
        "rental__user__username",
        "rental__bike__code",
    )
    autocomplete_fields = ("reservation", "rental")
    list_select_related = ("reservation__user", "reservation__bike", "rental")
    readonly_fields = ("created_at",)
    date_hierarchy = "created_at"
