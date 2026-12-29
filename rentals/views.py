"""Search, book, pay and manage reservations (US-15 → US-19), payment records for admins (US-20),
start and return rides, ride history (US-21 → US-23)."""
from itertools import groupby

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, DurationField, ExpressionWrapper, F, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from fleet.models import Bike

from . import services
from .forms import BikeSearchForm, PaymentForm, PaymentRecordFilterForm, ReturnBikeForm
from .models import Notification, Payment, Rental, Reservation


PREVIEW_PER_STATION = 4


def _preview(bikes, size=PREVIEW_PER_STATION):
    """A few bikes of each type, so a station's preview shows both classic and electric when it has them."""
    picked = []
    for bike_type in Bike.BikeType.values:
        picked += [b for b in bikes if b.bike_type == bike_type][: size // 2]
    picked += [b for b in bikes if b not in picked][: size - len(picked)]
    return sorted(picked, key=bikes.index)


class BikeSearchView(TemplateView):
    """US-15: bikes free for a whole slot, at one station or everywhere. Open to visitors."""

    template_name = "rentals/search.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        params = self.request.GET
        initial = BikeSearchForm.default_initial()
        if "date" in params:
            form = BikeSearchForm(params)
        elif params.get("station") or params.get("bike_type"):
            # Coming from a station page: search right away with the next free slot.
            data = {"date": initial["date"].isoformat(), "time": initial["time"].strftime("%H:%M"),
                    "duration": initial["duration"], **params.dict()}
            form = BikeSearchForm(data)
        else:
            form = BikeSearchForm(initial=initial)
        searched = form.is_bound
        context.update(form=form, searched=searched, results=None)
        if searched and form.is_valid():
            data = form.cleaned_data
            start, end = data["start"], data["end"]
            bikes = list(services.available_bikes(start, end, station=data["station"], bike_type=data["bike_type"]))
            for bike in bikes:
                bike.estimated_price = services.estimate_price(bike.hourly_rate, start, end)
            one_station = data["station"] is not None
            groups = []
            for station, items in groupby(bikes, key=lambda b: b.station):
                items = list(items)
                shown = items if one_station else _preview(items)
                groups.append({"station": station, "bikes": shown, "total": len(items), "hidden": len(items) - len(shown)})
            context.update(results=bikes, groups=groups, start=start, end=end, duration=end - start, slot_query=form.slot_query(),
                           station_count=len({b.station_id for b in bikes}))
        return context


class ReserveView(LoginRequiredMixin, View):
    """US-16: confirmation page with the estimated price (GET), then the booking itself (POST)."""

    template_name = "rentals/reserve_confirm.html"

    def _slot(self, request, data):
        form = BikeSearchForm(data)
        if not form.is_valid():
            messages.error(request, "This time slot isn't valid any more. Please search again.")
            return None, None
        return form, form.cleaned_data

    def get(self, request, bike_pk):
        bike = get_object_or_404(Bike.objects.select_related("station"), pk=bike_pk)
        form, slot = self._slot(request, request.GET)
        if slot is None:
            return redirect("rentals:search")
        start, end = slot["start"], slot["end"]
        if not services.available_bikes(start, end).filter(pk=bike.pk).exists():
            messages.warning(request, f"Bike {bike.code} isn't free for this time any more. Here are the other bikes.")
            return redirect(f"{reverse('rentals:search')}?{form.slot_query()}&station={bike.station_id or ''}")
        return render(request, self.template_name, {
            "bike": bike, "start": start, "end": end, "slot_query": form.slot_query(),
            "duration": end - start, "duration_minutes": slot["duration"],
            "price": services.estimate_price(bike.hourly_rate, start, end),
            "cancel_deadline": start - Reservation.CANCELLATION_DEADLINE,
            "hold_minutes": int(services.PAYMENT_HOLD.total_seconds() // 60),
            "back_url": f"{reverse('rentals:search')}?{form.slot_query()}&station={bike.station_id}",
        })

    def post(self, request, bike_pk):
        bike = get_object_or_404(Bike, pk=bike_pk)
        form, slot = self._slot(request, request.POST)
        if slot is None:
            return redirect("rentals:search")
        try:
            reservation = services.reserve(request.user, bike, slot["start"], slot["end"])
        except services.BookingError as error:
            messages.error(request, str(error))
            return redirect(f"{reverse('rentals:search')}?{form.slot_query()}&station={bike.station_id or ''}")
        messages.info(request, f"{reservation.bike.code} is held for you. Pay within "
                               f"{int(services.PAYMENT_HOLD.total_seconds() // 60)} minutes to confirm your reservation.")
        return redirect("rentals:pay_reservation", pk=reservation.pk)


class ReservationListView(LoginRequiredMixin, TemplateView):
    """US-17: the customer's upcoming and past reservations."""

    template_name = "rentals/reservation_list.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        now = timezone.now()
        services.refresh_statuses(now)
        mine = Reservation.objects.filter(user=self.request.user).select_related(
            "bike", "station", "payment", "rental")
        upcoming = mine.filter(Q(status=Reservation.Status.ACTIVE, end_at__gt=now)
                               | Q(status=Reservation.Status.PENDING, expires_at__gt=now)).order_by("start_at")
        past = mine.exclude(pk__in=upcoming.values("pk")).order_by("-start_at")[:50]
        tab = "past" if self.request.GET.get("tab") == "past" else "upcoming"
        context.update(upcoming=upcoming, past=past, tab=tab, new_id=self.request.GET.get("new"),
                       cancel_minutes=int(Reservation.CANCELLATION_DEADLINE.total_seconds() // 60))
        return context


class ReservationCancelView(LoginRequiredMixin, View):
    """US-17: confirm (GET) and cancel (POST) one of your own reservations."""

    template_name = "rentals/reservation_cancel.html"

    def get_reservation(self, request, pk):
        # Someone else's reservation is a 404: we don't even confirm that it exists.
        return get_object_or_404(Reservation.objects.select_related("bike", "station"), pk=pk, user=request.user)

    def get(self, request, pk):
        reservation = self.get_reservation(request, pk)
        if not reservation.can_be_cancelled:
            messages.warning(request, "This reservation can't be cancelled any more.")
            return redirect("rentals:reservation_list")
        return render(request, self.template_name, {"reservation": reservation})

    def post(self, request, pk):
        reservation = self.get_reservation(request, pk)
        try:
            services.cancel(reservation)
        except services.BookingError as error:
            messages.error(request, str(error))
        else:
            messages.success(request, f"Reservation of {reservation.bike.code} on "
                                      f"{timezone.localtime(reservation.start_at):%a %d %b, %H:%M} cancelled.")
        return redirect("rentals:reservation_list")


class PayReservationView(LoginRequiredMixin, View):
    """US-18 / US-19: pay a held reservation with the sandbox card. Only a successful payment confirms it."""

    template_name = "rentals/pay_reservation.html"

    def get_reservation(self, request, pk):
        services.expire_unpaid_reservations()
        # Someone else's reservation is a 404: we don't even confirm that it exists.
        return get_object_or_404(Reservation.objects.select_related("bike", "station"), pk=pk, user=request.user)

    def render_page(self, request, reservation, form, status=200):
        payment = Payment.objects.filter(reservation=reservation).first()
        return render(request, self.template_name, {
            "reservation": reservation, "payment": payment, "form": form,
            "hold_minutes": int(services.PAYMENT_HOLD.total_seconds() // 60),
            "cancel_deadline": reservation.start_at - Reservation.CANCELLATION_DEADLINE,
        }, status=status)

    def get(self, request, pk):
        reservation = self.get_reservation(request, pk)
        if not (reservation.is_awaiting_payment or reservation.is_confirmed):
            messages.error(request, "This reservation can no longer be paid.")
            return redirect("rentals:reservation_list")
        return self.render_page(request, reservation, PaymentForm())

    def post(self, request, pk):
        reservation = self.get_reservation(request, pk)
        form = PaymentForm(request.POST)
        if not form.is_valid():
            return self.render_page(request, reservation, form)
        try:
            _payment, succeeded = services.pay_reservation(reservation.pk, form.cleaned_data["card_number"])
        except services.BookingError as error:
            messages.error(request, str(error))
            reservation.refresh_from_db()
            if reservation.is_confirmed:
                return redirect("rentals:pay_reservation", pk=reservation.pk)
            return redirect("rentals:reservation_list")
        if succeeded:
            messages.success(request, "Payment successful. Your reservation is confirmed.")
        else:
            messages.error(request, "Payment declined, nothing was charged. Try the sandbox card 4242 4242 4242 4242.")
        return redirect("rentals:pay_reservation", pk=reservation.pk)


# --- Rides (US-21 → US-23) ---------------------------------------------------------------------------

HISTORY_PAGE_SIZE = 10


class StartRideView(LoginRequiredMixin, View):
    """US-21: start the ride of a paid reservation (POST only: it takes the bike off its station)."""

    http_method_names = ["post", "options"]

    def post(self, request, pk):
        get_object_or_404(Reservation, pk=pk, user=request.user)  # someone else's reservation is a 404
        try:
            rental = services.start_rental(request.user, pk)
        except services.BookingError as error:
            messages.error(request, str(error))
            return redirect("rentals:reservation_list")
        messages.success(request, f"Enjoy your ride! Bike {rental.bike.code} is yours. "
                                  "When you're done, return it to any station with a free dock.")
        return redirect("rentals:rental_list")


class RentalListView(LoginRequiredMixin, TemplateView):
    """US-23: the ride in progress, the rides ready to start and the history of past rentals."""

    template_name = "rentals/rental_list.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user, now = self.request.user, timezone.now()
        services.refresh_statuses(now)

        current = services.active_rental(user)
        if current is not None:
            cost = services.ride_cost(current, now)
            prepaid = services.prepaid_amount(current)
            current.elapsed = now - current.started_at
            current.cost_so_far = max(cost, prepaid)
            current.extra_so_far = max(cost - prepaid, 0)
        ready = (Reservation.objects.filter(user=user, status=Reservation.Status.ACTIVE, end_at__gt=now,
                                            start_at__lte=now + Reservation.START_EARLY)
                 .select_related("bike", "station").order_by("start_at"))

        history = (Rental.objects.filter(user=user).exclude(status=Rental.Status.ACTIVE)
                   .select_related("bike", "start_station", "end_station").order_by("-started_at"))
        totals = history.filter(status=Rental.Status.COMPLETED).aggregate(
            rides=Count("pk"), spent=Sum("total_price"),
            time=Sum(ExpressionWrapper(F("ended_at") - F("started_at"), output_field=DurationField())))
        page = Paginator(history, HISTORY_PAGE_SIZE).get_page(self.request.GET.get("page"))
        context.update(current=current, ready=ready, page=page, totals=totals, now=now,
                       start_early_minutes=int(Reservation.START_EARLY.total_seconds() // 60))
        return context


class RentalDetailView(LoginRequiredMixin, View):
    """US-23: the receipt of one ride."""

    template_name = "rentals/rental_detail.html"

    def get(self, request, pk):
        rental = get_object_or_404(
            Rental.objects.select_related("bike", "start_station", "end_station", "reservation__payment", "payment"),
            pk=pk, user=request.user)  # someone else's ride is a 404
        payments = [p for p in (getattr(rental.reservation, "payment", None), getattr(rental, "payment", None)) if p]
        booked = rental.reservation.estimated_price if rental.reservation else None
        extra = rental.total_price - booked if booked is not None and rental.total_price is not None else None
        return render(request, self.template_name, {
            "rental": rental, "payments": payments, "booked_price": booked, "extra_price": extra,
        })


class ReturnRideView(LoginRequiredMixin, View):
    """US-21: choose the station where the bike is docked (GET), then finish the ride (POST)."""

    template_name = "rentals/rental_return.html"

    def get_rental(self, request, pk):
        rental = get_object_or_404(Rental.objects.select_related("bike", "start_station", "reservation"),
                                   pk=pk, user=request.user)
        return rental

    def render_page(self, request, rental, form):
        now = timezone.now()
        cost = services.ride_cost(rental, now)
        prepaid = services.prepaid_amount(rental)
        return render(request, self.template_name, {
            "rental": rental, "form": form, "elapsed": now - rental.started_at,
            "prepaid": prepaid, "cost_so_far": max(cost, prepaid), "extra_so_far": max(cost - prepaid, 0),
        })

    def get(self, request, pk):
        rental = self.get_rental(request, pk)
        if rental.status != Rental.Status.ACTIVE:
            return redirect("rentals:rental_detail", pk=rental.pk)
        form = ReturnBikeForm(initial={"station": rental.start_station_id})
        return self.render_page(request, rental, form)

    def post(self, request, pk):
        rental = self.get_rental(request, pk)
        if rental.status != Rental.Status.ACTIVE:
            return redirect("rentals:rental_detail", pk=rental.pk)
        form = ReturnBikeForm(request.POST)
        if not form.is_valid():
            return self.render_page(request, rental, form)
        try:
            rental = services.return_rental(request.user, rental.pk, form.cleaned_data["station"].pk)
        except services.BookingError as error:
            messages.error(request, str(error))
            return self.render_page(request, rental, ReturnBikeForm(initial={"station": rental.start_station_id}))
        messages.success(request, f"Ride finished. Bike {rental.bike.code} is back at {rental.end_station.name}. "
                                  "Thank you for riding with SmartBike!")
        return redirect("rentals:rental_detail", pk=rental.pk)


# --- QR codes ---------------------------------------------------------------------------------------------

class ScanView(LoginRequiredMixin, View):
    """Scan a bike with the camera, or type the code painted on its frame (?code=SB-0001)."""

    def get(self, request):
        code = request.GET.get("code", "").strip()
        if code:
            bike = Bike.objects.filter(code__iexact=code).first()
            if bike is not None:
                return redirect("rentals:scan_bike", pk=bike.pk)
            messages.error(request, f"No bike has the code “{code[:20]}”. Check the label on the frame.")
        return render(request, "rentals/scan.html", {"code": code})


class ScanBikeView(LoginRequiredMixin, View):
    """The page a bike's QR code opens: start, return, pay or book, whatever fits this customer now."""

    def get(self, request, pk):
        bike = get_object_or_404(Bike.objects.select_related("station"), pk=pk)
        services.refresh_statuses()
        return render(request, "rentals/scan_bike.html", {"bike": bike, **services.scan_actions(request.user, bike)})


# --- Notifications ----------------------------------------------------------------------------------------

NOTIFICATIONS_PAGE_SIZE = 20


class NotificationListView(LoginRequiredMixin, View):
    """All notifications of the customer, newest first. POST marks them all as read."""

    def get(self, request):
        page = Paginator(request.user.notifications.all(), NOTIFICATIONS_PAGE_SIZE).get_page(request.GET.get("page"))
        return render(request, "rentals/notification_list.html", {"page": page})

    def post(self, request):
        request.user.notifications.filter(read_at__isnull=True).update(read_at=timezone.now())
        return redirect("rentals:notification_list")


class NotificationOpenView(LoginRequiredMixin, View):
    """Mark one notification as read and go to its reservation or ride."""

    def get(self, request, pk):
        notification = get_object_or_404(Notification.objects.select_related("reservation"), pk=pk, user=request.user)
        if notification.read_at is None:
            notification.read_at = timezone.now()
            notification.save(update_fields=["read_at"])
        return redirect(notification.get_absolute_url())


@login_required
def manage_payments(request):
    """US-20: payment records for administrators, with filters and totals."""
    if not request.user.is_platform_admin:
        raise PermissionDenied

    filter_form = PaymentRecordFilterForm(request.GET or None)
    payments = Payment.objects.select_related("reservation__user", "reservation__bike", "rental__user")
    if filter_form.is_valid():
        filters = filter_form.cleaned_data
        if filters["status"]:
            payments = payments.filter(status=filters["status"])
        if filters["date_from"]:
            payments = payments.filter(created_at__date__gte=filters["date_from"])
        if filters["date_to"]:
            payments = payments.filter(created_at__date__lte=filters["date_to"])
        if filters["customer"]:
            customer = filters["customer"].strip()
            payments = payments.filter(
                Q(reservation__user__username__icontains=customer)
                | Q(reservation__user__email__icontains=customer)
                | Q(reservation__user__first_name__icontains=customer)
                | Q(reservation__user__last_name__icontains=customer)
                | Q(rental__user__username__icontains=customer)
                | Q(rental__user__email__icontains=customer)
                | Q(rental__user__first_name__icontains=customer)
                | Q(rental__user__last_name__icontains=customer)
            )

    revenue = Payment.objects.filter(status=Payment.Status.PAID).aggregate(total=Sum("amount"))["total"] or 0
    failed_count = Payment.objects.filter(status=Payment.Status.FAILED).count()
    return render(request, "rentals/manage_payments.html", {
        "filter_form": filter_form, "payments": payments, "revenue": revenue, "failed_count": failed_count,
    })
