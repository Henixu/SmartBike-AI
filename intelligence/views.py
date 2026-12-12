"""Administrator pages: demand predictions (US-24), dashboard (US-25), demand trends and model evaluation (US-26)."""
from datetime import date, datetime

from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from accounts.permissions import PlatformAdminRequiredMixin

from . import analytics, charts, services, stats
from .forms import PredictionForm
from .ml.pipeline import MODEL_LABELS
from .models import DemandPrediction

HOURS = [f"{h:02d}h" for h in range(24)]
HISTORY_PAGE_SIZE = 10


def _parse_day(value) -> date | None:
    try:
        return datetime.strptime(value or "", "%Y-%m-%d").date()
    except ValueError:
        return None


def _model_info() -> dict:
    meta = services.model_metadata()
    trained = meta.get("trained_at")
    try:
        trained = datetime.fromisoformat(trained) if trained else None
    except ValueError:
        trained = None
    return {"name": MODEL_LABELS.get(meta.get("model"), (meta.get("model") or "Unknown model").replace("_", " ").title()),
            "trained_at": trained, "scores": (meta.get("scores") or {}).get("test") or {}}


# --- US-24: generate and consult predictions -----------------------------------------------------------

class PredictionsView(PlatformAdminRequiredMixin, View):
    template_name = "intelligence/predictions.html"

    def get(self, request):
        return self.render(request, PredictionForm(initial=PredictionForm.default_initial()))

    def post(self, request):
        form = PredictionForm(request.POST)
        if not form.is_valid():
            return self.render(request, form, status=400)
        data = form.cleaned_data
        try:
            saved = services.generate_predictions(
                request.user, day=data["date"], hours=form.hours(), weather=data["weather"], temp=data["temp"],
                atemp=data["atemp"], humidity=data["humidity"], windspeed=data["windspeed"], holiday=data["holiday"],
                model_key=data["model"] or None)
        except services.PredictionUnavailable:
            form.add_error(None, "The trained model is not available. Train it first (python -m intelligence.ml.pipeline).")
            return self.render(request, form, status=503)
        what = "24 hourly forecasts" if len(saved) > 1 else f"The {data['hour']:02d}:00 forecast"
        model_name = MODEL_LABELS.get(saved[0].model_name, saved[0].model_name)
        messages.success(request, f"{what} for {data['date']:%A %d %B %Y} {'were' if len(saved) > 1 else 'was'} "
                                  f"saved ({model_name}).")
        return redirect(f"{reverse('intelligence:predictions')}?date={data['date'].isoformat()}")

    def render(self, request, form, status=200):
        latest = DemandPrediction.objects.order_by("-created_at").first()
        day = _parse_day(request.GET.get("date"))
        if day is None and latest is not None:
            day = timezone.localtime(latest.target_datetime).date()
        context = {"form": form, "model": _model_info(), "model_scores": services.model_scores_table(),
                   "day": day, "forecast": None}
        if day is not None:
            by_hour = services.forecast_for_day(day)
            if by_hour:
                values = [by_hour[h].predicted_count if h in by_hour else None for h in range(24)]
                known = [v for v in values if v is not None]
                peak_hour = max(by_hour, key=lambda h: by_hour[h].predicted_count)
                sample = by_hour[peak_hour]
                context["forecast"] = {
                    "chart": charts.line_chart(HOURS, [{"name": "Predicted rentals", "values": values, "slot": 2}],
                                               width=720, unit="rentals"),
                    "total": round(sum(known)), "hours": len(known), "peak_hour": peak_hour,
                    "peak_value": round(max(known)), "quietest_hour": min(by_hour, key=lambda h: by_hour[h].predicted_count),
                    "sample": sample, "complete": len(known) == 24,
                    "model_label": MODEL_LABELS.get(sample.model_name, sample.model_name),
                    "summary": f"Predicted rentals per hour on {day:%A %d %B %Y}; busiest at {peak_hour:02d}:00 with "
                               f"about {round(max(known))} rentals.",
                }
        page = Paginator(DemandPrediction.objects.select_related("requested_by"), HISTORY_PAGE_SIZE)
        context["page"] = page.get_page(request.GET.get("page"))
        return render(request, self.template_name, context, status=status)


# --- US-25: dashboard ---------------------------------------------------------------------------------

class DashboardView(PlatformAdminRequiredMixin, TemplateView):
    template_name = "intelligence/dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        days = stats.parse_range(self.request.GET.get("range"))
        fleet, rentals = stats.fleet(), stats.rentals(days)
        labels = [f"{day:%d %b}" for day, _ in rentals["daily"]]
        counts = [n for _, n in rentals["daily"]]
        busiest = max(rentals["daily"], key=lambda item: item[1])
        context.update(
            days=days, ranges=stats.RANGES, fleet=fleet, rentals=rentals,
            daily_chart=charts.column_chart(labels, counts, name="Rentals started", unit="rentals", table_label="Day",
                                            x_tick_every=1 if days <= 7 else 5 if days <= 30 else 10),
            daily_summary=(f"Rentals started per day over the last {days} days; {rentals['started']} in total"
                           + (f", busiest on {busiest[0]:%d %B} with {busiest[1]}." if busiest[1] else ".")),
            status_bars=charts.ranked_bars(fleet["by_status"]),
            station_bars=charts.ranked_bars(rentals["top_stations"]),
            type_bars=charts.ranked_bars(fleet["by_type"]),
        )
        return context


# --- US-26: trends and model evaluation ---------------------------------------------------------------

class AnalysisView(PlatformAdminRequiredMixin, TemplateView):
    template_name = "intelligence/analysis.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(model=_model_info(), platform=stats.forecast_vs_platform(), unavailable=None)
        try:
            trends = analytics.trends()
            overall = analytics.overall_metrics()
            typical = analytics.typical_day()
            days = analytics.heldout_days()
        except analytics.DatasetUnavailable as error:
            context["unavailable"] = str(error)
            return context

        day = _parse_day(self.request.GET.get("day"))
        day = day if day in days else days[-1]
        index = days.index(day)
        comparison = analytics.day_comparison(day)
        context.update(
            trends=trends, overall=overall, typical=typical, day=day, days=days, comparison=comparison,
            previous_day=days[index - 1] if index else None, next_day=days[index + 1] if index + 1 < len(days) else None,
            trend_chart=charts.line_chart(
                HOURS, [{"name": "Working days", "values": trends["hour_working"], "slot": 1},
                        {"name": "Weekends and holidays", "values": trends["hour_off"], "slot": 2}], unit="rentals/h"),
            weekday_chart=charts.column_chart(analytics.WEEKDAYS, trends["weekday"], name="Average rentals per hour",
                                              width=480, unit="rentals/h", table_label="Weekday"),
            month_chart=charts.column_chart(analytics.MONTHS, trends["month"], name="Average rentals per hour",
                                            width=480, unit="rentals/h", table_label="Month"),
            typical_chart=charts.line_chart(
                HOURS, [{"name": "Actual", "values": typical["actual"], "slot": 1},
                        {"name": "Predicted", "values": typical["predicted"], "slot": 2}], unit="rentals/h"),
            day_chart=charts.line_chart(
                HOURS, [{"name": "Actual", "values": comparison["actual"], "slot": 1},
                        {"name": "Predicted", "values": comparison["predicted"], "slot": 2}], unit="rentals"),
            hour_gap=_largest_gap(comparison),
        )
        return context


def _largest_gap(comparison: dict) -> dict | None:
    """The hour where the prediction is furthest from reality, so the reader knows where to look first."""
    gaps = [(abs(a - p), h, a, p) for h, (a, p) in enumerate(zip(comparison["actual"], comparison["predicted"]))
            if a is not None and p is not None]
    if not gaps:
        return None
    _, hour, actual, predicted = max(gaps)
    return {"hour": hour, "actual": round(actual), "predicted": round(predicted)}
