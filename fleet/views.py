"""Stations and bikes.

- Customers (US-14): map and list of stations, station page with the bikes available now.
- Administrators (US-12, US-13): fleet overview, create/update/delete stations and bikes, change bike statuses.
"""
from collections import Counter, defaultdict
from datetime import timedelta

from django.contrib import messages
from django.contrib.messages.views import SuccessMessageMixin
from django.db.models import Count, ProtectedError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, DeleteView, DetailView, ListView, TemplateView, UpdateView

from accounts.permissions import PlatformAdminRequiredMixin
from rentals.models import Rental
from rentals.services import AVAILABLE_NOW_WINDOW, available_now

from . import services, simulation
from .forms import BikeFilterForm, BikeForm, BikeStatusForm, StationForm, TransferForm
from .models import Bike, BikeTransfer, Station
from .qr import qr_svg, scan_url

LOW_BATTERY = 20


def _availability_by_station():
    """{station_id: Counter({"CLASSIC": n, "ELECTRIC": m})} for bikes free right now."""
    counts = defaultdict(Counter)
    for station_id, bike_type in available_now().values_list("station_id", "bike_type"):
        counts[station_id][bike_type] += 1
    return counts


# --- Customers (US-14) ---------------------------------------------------------------------------

class StationListView(ListView):
    template_name = "fleet/station_list.html"
    context_object_name = "stations"

    def get_queryset(self):
        return Station.objects.filter(is_active=True).annotate(docked=Count("bikes")).order_by("name")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        availability = _availability_by_station()
        for station in context["stations"]:
            station.available_classic = availability[station.pk][Bike.BikeType.CLASSIC]
            station.available_electric = availability[station.pk][Bike.BikeType.ELECTRIC]
            station.available = station.available_classic + station.available_electric
        context["map_points"] = [
            {"name": s.name, "lat": float(s.latitude), "lng": float(s.longitude), "available": s.available,
             "classic": s.available_classic, "electric": s.available_electric,
             "url": reverse("fleet:station_detail", args=[s.pk])}
            for s in context["stations"]
        ]
        context["total_available"] = sum(s.available for s in context["stations"])
        context["window_minutes"] = int(AVAILABLE_NOW_WINDOW.total_seconds() // 60)
        return context


class StationDetailView(DetailView):
    template_name = "fleet/station_detail.html"
    context_object_name = "station"

    def get_queryset(self):
        stations = Station.objects.all()
        user = self.request.user
        if not (user.is_authenticated and user.is_platform_admin):
            stations = stations.filter(is_active=True)
        return stations

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        station = self.object
        bikes = list(available_now(station=station))
        docked = station.bikes.count()
        context.update(
            available_bikes=bikes,
            available_classic=sum(b.bike_type == Bike.BikeType.CLASSIC for b in bikes),
            available_electric=sum(b.bike_type == Bike.BikeType.ELECTRIC for b in bikes),
            docked=docked,
            free_docks=max(0, station.capacity - docked),
            window_minutes=int(AVAILABLE_NOW_WINDOW.total_seconds() // 60),
            map_points=[{"name": station.name, "lat": float(station.latitude), "lng": float(station.longitude),
                         "available": len(bikes), "classic": None, "electric": None, "url": ""}],
        )
        return context


# --- Administrators (US-12, US-13) --------------------------------------------------------------

class FleetDashboardView(PlatformAdminRequiredMixin, TemplateView):
    template_name = "fleet/manage/dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        status_counts = dict(Bike.objects.values_list("status").annotate(n=Count("id")))
        availability = _availability_by_station()
        stations = list(Station.objects.annotate(docked=Count("bikes")).order_by("-is_active", "name"))
        for station in stations:
            station.available = sum(availability[station.pk].values())
            station.free_docks = max(0, station.capacity - station.docked)
        context.update(
            stations=stations,
            station_total=len(stations),
            station_active=sum(s.is_active for s in stations),
            bike_total=sum(status_counts.values()),
            status_cards=[(status, status_counts.get(status.value, 0)) for status in Bike.Status],
            low_battery=Bike.objects.filter(bike_type=Bike.BikeType.ELECTRIC, battery_level__lt=LOW_BATTERY)
                                    .exclude(status=Bike.Status.RETIRED).count(),
            low_battery_threshold=LOW_BATTERY,
            undocked_idle=Bike.objects.filter(station__isnull=True, status=Bike.Status.AVAILABLE).count(),
        )
        return context


class StationCreateView(PlatformAdminRequiredMixin, SuccessMessageMixin, CreateView):
    model = Station
    form_class = StationForm
    template_name = "fleet/manage/station_form.html"
    success_url = reverse_lazy("fleet:manage")
    success_message = "Station “%(name)s” created."


class StationUpdateView(PlatformAdminRequiredMixin, SuccessMessageMixin, UpdateView):
    model = Station
    form_class = StationForm
    template_name = "fleet/manage/station_form.html"
    success_url = reverse_lazy("fleet:manage")
    success_message = "Station “%(name)s” updated."

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["docked_bikes"] = self.object.bikes.order_by("code")
        return context


class StationDeleteView(PlatformAdminRequiredMixin, DeleteView):
    model = Station
    template_name = "fleet/manage/confirm_delete.html"
    success_url = reverse_lazy("fleet:manage")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(kind="station", cancel_url=reverse("fleet:station_edit", args=[self.object.pk]),
                       consequence=f"{self.object.bikes.count()} docked bike(s) will be left without a station.")
        return context

    def form_valid(self, form):
        name = self.object.name
        try:
            self.object.delete()
        except ProtectedError:
            messages.error(self.request, f"“{name}” has reservations or rentals, so it can't be deleted. "
                                         "Untick “Open to customers” to close it instead.")
            return redirect("fleet:station_edit", pk=self.object.pk)
        messages.success(self.request, f"Station “{name}” deleted.")
        return redirect(self.success_url)


class BikeListView(PlatformAdminRequiredMixin, ListView):
    template_name = "fleet/manage/bike_list.html"
    context_object_name = "bikes"
    paginate_by = 25

    def get_queryset(self):
        bikes = Bike.objects.select_related("station").order_by("code")
        self.filter_form = BikeFilterForm(self.request.GET or None)
        if self.filter_form.is_valid():
            data = self.filter_form.cleaned_data
            if data["q"]:
                bikes = bikes.filter(code__icontains=data["q"].strip())
            if data["status"]:
                bikes = bikes.filter(status=data["status"])
            if data["bike_type"]:
                bikes = bikes.filter(bike_type=data["bike_type"])
            if data["station"]:
                bikes = bikes.filter(station=data["station"])
        return bikes

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        query = self.request.GET.copy()
        query.pop("page", None)
        context.update(filter_form=self.filter_form, querystring=query.urlencode(),
                       quick_statuses=BikeStatusForm.QUICK_STATUSES, low_battery_threshold=LOW_BATTERY,
                       is_filtered=any(v for k, v in self.request.GET.items() if k != "page"))
        return context


class BikeCreateView(PlatformAdminRequiredMixin, SuccessMessageMixin, CreateView):
    model = Bike
    form_class = BikeForm
    template_name = "fleet/manage/bike_form.html"
    success_url = reverse_lazy("fleet:bike_list")
    success_message = "Bike %(code)s added to the fleet."

    def get_initial(self):
        initial = super().get_initial()
        if station_id := self.request.GET.get("station"):
            initial["station"] = station_id
        last = Bike.objects.filter(code__startswith="SB-").order_by("-code").values_list("code", flat=True).first()
        if last and last[3:].isdigit():
            initial["code"] = f"SB-{int(last[3:]) + 1:04d}"
        return initial


class BikeUpdateView(PlatformAdminRequiredMixin, SuccessMessageMixin, UpdateView):
    model = Bike
    form_class = BikeForm
    template_name = "fleet/manage/bike_form.html"
    success_url = reverse_lazy("fleet:bike_list")
    success_message = "Bike %(code)s updated."

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["scan_url"] = scan_url(self.request, self.object)
        context["qr"] = qr_svg(context["scan_url"])
        return context


class BikeDeleteView(PlatformAdminRequiredMixin, DeleteView):
    model = Bike
    template_name = "fleet/manage/confirm_delete.html"
    success_url = reverse_lazy("fleet:bike_list")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(kind="bike", cancel_url=reverse("fleet:bike_edit", args=[self.object.pk]),
                       consequence="Its maintenance history will be deleted too.")
        return context

    def form_valid(self, form):
        code = self.object.code
        try:
            self.object.delete()
        except ProtectedError:
            messages.error(self.request, f"{code} has reservations or rentals, so it can't be deleted. "
                                         "Set its status to “Retired” instead.")
            return redirect("fleet:bike_edit", pk=self.object.pk)
        messages.success(self.request, f"Bike {code} deleted.")
        return redirect(self.success_url)


class BikeStatusUpdateView(PlatformAdminRequiredMixin, View):
    """POST from the bike list: change one bike's status and come back to the same filtered page."""

    def post(self, request, pk):
        bike = get_object_or_404(Bike, pk=pk)
        form = BikeStatusForm(request.POST, instance=bike)
        if form.is_valid():
            form.save()
            messages.success(request, f"{bike.code} is now “{bike.get_status_display()}”.")
        else:
            messages.error(request, " ".join(form.errors["status"]))
        next_url = request.POST.get("next", "")
        if not next_url.startswith(reverse("fleet:bike_list")):
            next_url = reverse("fleet:bike_list")
        return redirect(next_url)


class BikeLabelsView(PlatformAdminRequiredMixin, TemplateView):
    """QR labels to print and stick on the bikes, for one station (?station=) or the whole fleet."""

    template_name = "fleet/manage/bike_labels.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        bikes = Bike.objects.exclude(status=Bike.Status.RETIRED).order_by("code")
        station_id = self.request.GET.get("station", "")
        if station_id.isdigit():
            bikes = bikes.filter(station_id=station_id)
        bikes = list(bikes)
        for bike in bikes:
            bike.qr = qr_svg(scan_url(self.request, bike))
        context.update(bikes=bikes, stations=Station.objects.order_by("name"), station_id=station_id)
        return context


# --- Live map: rides in progress, at a simulated position ----------------------------------------------

def _point(station) -> tuple[float, float]:
    return float(station.latitude), float(station.longitude)


SIMULATED_CHOICES = [0, 10, 20, 40]
DEFAULT_SIMULATED = 20


def _simulated_rides(count, now, stations) -> list[dict]:
    """Invented rides on bikes that are really docked. Nothing is saved: bookings and statistics don't see them."""
    docked = Bike.objects.filter(status=Bike.Status.AVAILABLE, station__is_active=True).select_related("station")
    rides = []
    for bike in simulation.pick_bikes(docked, count):
        number, elapsed = simulation.current_ride(bike.pk, now.timestamp())
        path = simulation.route(f"{bike.pk}-{number}", _point(bike.station), stations)
        lat, lng = simulation.position(path, elapsed)
        rides.append({
            "id": f"sim-{bike.pk}-{number}", "bike": bike.code, "electric": bike.bike_type == Bike.BikeType.ELECTRIC,
            "battery": bike.battery_level, "rider": "Simulated rider", "station": bike.station.name,
            "started_at": (now - timedelta(seconds=elapsed)).isoformat(), "minutes": int(elapsed // 60),
            "late": False, "simulated": True, "lat": round(lat, 6), "lng": round(lng, 6),
        })
    return rides


class LiveMapView(PlatformAdminRequiredMixin, TemplateView):
    template_name = "fleet/manage/live_map.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["live_config"] = {
            "url": reverse("fleet:live_data"),
            "stations": [{"name": s.name, "lat": float(s.latitude), "lng": float(s.longitude), "docked": s.docked,
                          "capacity": s.capacity}
                         for s in Station.objects.filter(is_active=True).annotate(docked=Count("bikes"))],
        }
        context.update(simulated_choices=SIMULATED_CHOICES, default_simulated=DEFAULT_SIMULATED,
                       speed_kmh=simulation.SPEED_KMH, speedup=simulation.SPEEDUP)
        return context


class LiveDataView(PlatformAdminRequiredMixin, View):
    """JSON polled by the live map: every ride in progress and where its bike is.

    ``?simulate=20`` adds that many simulated rides, marked as such.
    """

    def get(self, request):
        now = timezone.now()
        stations = [_point(s) for s in Station.objects.filter(is_active=True)]
        rides = []
        for rental in (Rental.objects.filter(status=Rental.Status.ACTIVE).order_by("started_at")
                       .select_related("bike", "user", "start_station", "reservation")):
            path = simulation.route(rental.pk, _point(rental.start_station), stations)
            lat, lng = simulation.position(path, (now - rental.started_at).total_seconds())
            due = rental.reservation.end_at if rental.reservation else None
            rides.append({
                "id": rental.pk, "bike": rental.bike.code, "electric": rental.bike.bike_type == Bike.BikeType.ELECTRIC,
                "battery": rental.bike.battery_level, "rider": rental.user.get_full_name() or rental.user.username,
                "station": rental.start_station.name, "started_at": rental.started_at.isoformat(),
                "minutes": max(0, int((now - rental.started_at).total_seconds() // 60)),
                "late": due is not None and due < now, "simulated": False,
                "lat": round(lat, 6), "lng": round(lng, 6),
            })
        simulate = request.GET.get("simulate", "")
        if simulate in map(str, SIMULATED_CHOICES):
            rides += _simulated_rides(int(simulate), now, stations)
        return JsonResponse({"rides": rides})


# --- Transfers between stations ---------------------------------------------------------------------------

class TransferView(PlatformAdminRequiredMixin, View):
    """Move bikes to the stations that run short: the form, suggestions, station balance and history."""

    template_name = "fleet/manage/transfers.html"
    HISTORY = 10

    def render_page(self, request, form):
        stations = services.station_balance()
        return render(request, self.template_name, {
            "form": form, "stations": stations, "suggestions": services.suggest_transfers(stations),
            "demand_days": services.DEMAND_DAYS,
            "history": BikeTransfer.objects.select_related("source", "destination", "moved_by")
                                           .prefetch_related("bikes")[:self.HISTORY],
        })

    def get(self, request):
        initial = {name: request.GET[name] for name in ("source", "destination", "quantity") if name in request.GET}
        return self.render_page(request, TransferForm(initial={"quantity": 1, **initial}))

    def post(self, request):
        form = TransferForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            try:
                transfer = services.transfer_bikes(data["source"], data["destination"], data["quantity"],
                                                   request.user, data["bike_type"])
            except services.TransferError as error:
                form.add_error(None, str(error))
            else:
                plural = "" if transfer.quantity == 1 else "s"
                messages.success(request, f"{transfer.quantity} bike{plural} moved from {transfer.source.name} "
                                          f"to {transfer.destination.name}.")
                return redirect("fleet:transfers")
        return self.render_page(request, form)
