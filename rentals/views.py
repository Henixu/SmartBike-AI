"""Search, book and manage reservations (US-15 → US-17)."""
from itertools import groupby
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from fleet.models import Bike

from . import services
from .forms import BikeSearchForm
from .models import Reservation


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
        local_start = timezone.localtime(reservation.start_at)
        messages.success(request, f"Booked! {reservation.bike.code} is yours on {local_start:%a %d %b} "
                                  f"from {local_start:%H:%M} at {reservation.station.name}.")
        return redirect(f"{reverse('rentals:reservation_list')}?{urlencode({'new': reservation.pk})}")


class ReservationListView(LoginRequiredMixin, TemplateView):
    """US-17: the customer's upcoming and past reservations."""

    template_name = "rentals/reservation_list.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        now = timezone.now()
        mine = Reservation.objects.filter(user=self.request.user).select_related("bike", "station")
        upcoming = mine.filter(status=Reservation.Status.ACTIVE, end_at__gt=now).order_by("start_at")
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
