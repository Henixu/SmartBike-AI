"""Demand predictions, dashboard statistics, trends and model evaluation (US-24 → US-26)."""
import json
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from fleet.models import Bike, MaintenanceLog, Station
from rentals.models import Payment, Rental, Reservation

from . import analytics, charts, services, stats
from .models import DemandPrediction

PASSWORD = "x-Strong-pass-1"


# --- Chart geometry -----------------------------------------------------------------------------------

def test_nice_scale_rounds_the_axis_to_clean_numbers():
    top, ticks = charts.nice_scale(437)
    assert top == 500 and ticks[0] == 0 and ticks[-1] == 500
    assert all(b - a == ticks[1] - ticks[0] for a, b in zip(ticks, ticks[1:]))  # evenly spaced
    assert charts.nice_scale(0) == (1.0, [0.0, 1.0])
    assert charts.nice_scale(7)[0] >= 7


def test_number_format_is_short_and_readable():
    assert charts.fmt(1234) == "1,234" and charts.fmt(4.0) == "4" and charts.fmt(4.25) == "4.25"
    assert charts.fmt(None) == "–"


def test_line_chart_breaks_the_line_at_missing_values_and_has_a_hit_area_for_every_point():
    labels = [f"{h}h" for h in range(6)]
    chart = charts.line_chart(labels, [{"name": "A", "values": [1, 2, None, 4, 5, 6], "slot": 1}], x_tick_every=2)
    assert chart["series"][0]["path"].count("M") == 2  # two segments
    assert len(chart["hits"]) == 6 and all(h["w"] > 0 for h in chart["hits"])
    assert chart["legend"] == []  # one series: the title names it
    assert chart["table"]["rows"][2] == ["2h", "–"]
    assert chart["yticks"][0]["label"] == "0"  # the axis always starts at zero


def test_line_chart_with_two_series_has_a_legend_and_a_tooltip_row_for_each():
    chart = charts.line_chart(["a", "b"], [{"name": "Actual", "values": [10, 20], "slot": 1},
                                           {"name": "Predicted", "values": [12, 18], "slot": 2}])
    assert [s["name"] for s in chart["legend"]] == ["Actual", "Predicted"]
    tip = json.loads(chart["hits"][1]["tip"])
    assert tip["label"] == "b" and [r["name"] for r in tip["rows"]] == ["Actual", "Predicted"]
    assert [r["value"] for r in tip["rows"]] == ["20", "18"]


def test_column_chart_caps_bar_width_and_labels_only_the_tallest():
    chart = charts.column_chart(["Mon", "Tue", "Wed"], [5, 20, 0], name="Rentals")
    assert chart["max_label"]["text"] == "20"
    assert chart["hits"][2]["path"] == ""  # a zero day draws nothing but can still be hovered
    path = chart["hits"][1]["path"]
    assert path.startswith("M") and path.count("Q") == 2  # rounded data end
    wide = charts.column_chart(["x"], [3])
    width = float(wide["hits"][0]["path"].split("L")[2].split(",")[0]) - float(wide["hits"][0]["path"].split("L")[0][1:].split(",")[0])
    assert width <= charts.MAX_BAR


def test_many_columns_stay_inside_the_plot():
    labels = [str(i) for i in range(90)]
    chart = charts.column_chart(labels, list(range(90)), x_tick_every=10)
    assert len(chart["hits"]) == 90 and len(chart["xticks"]) == 9
    assert all(h["x"] + h["w"] <= chart["right"] + 0.5 for h in chart["hits"])


def test_ranked_bars_are_sorted_with_a_share_of_the_largest():
    bars = charts.ranked_bars([("b", 5), ("a", 10), ("c", 0)])
    assert [b["name"] for b in bars] == ["a", "b", "c"] and [b["pct"] for b in bars] == [100, 50, 0]
    assert charts.ranked_bars([]) == []


# --- Predictions (US-24) ------------------------------------------------------------------------------

@pytest.fixture
def admin(db):
    return User.objects.create_user(username="ops", email="ops@example.com", password=PASSWORD, role=User.Role.ADMIN)


@pytest.fixture
def customer(db):
    return User.objects.create_user(username="amira", email="amira@example.com", password=PASSWORD)


def test_season_and_working_day_follow_the_date():
    assert [services.season_of(date(2026, m, 1)) for m in (1, 3, 4, 6, 7, 9, 10, 12)] == [1, 1, 2, 2, 3, 3, 4, 4]
    assert services.is_working_day(date(2026, 12, 2), holiday=False)  # Wednesday
    assert not services.is_working_day(date(2026, 12, 5), holiday=False)  # Saturday
    assert not services.is_working_day(date(2026, 12, 2), holiday=True)


@pytest.mark.django_db
def test_generating_a_day_stores_24_hourly_forecasts(admin):
    day = date(2026, 12, 2)
    saved = services.generate_predictions(admin, day=day, hours=range(24), weather=1, temp=22, atemp=24,
                                          humidity=50, windspeed=10)
    assert len(saved) == 24 and DemandPrediction.objects.count() == 24
    values = {timezone.localtime(p.target_datetime).hour: p.predicted_count for p in saved}
    assert sorted(values) == list(range(24)) and all(v >= 0 for v in values.values())
    assert values[17] > values[3] and values[8] > values[3]  # commute hours are busier than 3 am
    first = saved[0]
    assert first.requested_by == admin and first.season == 4 and first.workingday is True
    assert first.model_name == services.model_metadata()["model"]


@pytest.mark.django_db
def test_bad_weather_lowers_the_forecast(admin):
    def rush_hour(weather, temp):
        return services.generate_predictions(admin, day=date(2026, 12, 2), hours=[17], weather=weather, temp=temp,
                                             atemp=temp, humidity=90, windspeed=30)[0].predicted_count
    assert rush_hour(weather=3, temp=5) < rush_hour(weather=1, temp=22)


@pytest.mark.django_db
def test_the_latest_forecast_of_each_hour_wins(admin):
    day = date(2026, 12, 2)
    old = services.generate_predictions(admin, day=day, hours=[8], weather=1, temp=20, atemp=20, humidity=50, windspeed=10)[0]
    new = services.generate_predictions(admin, day=day, hours=[8, 9], weather=3, temp=5, atemp=5, humidity=90, windspeed=30)
    forecast = services.forecast_for_day(day)
    assert set(forecast) == {8, 9} and forecast[8].pk == new[0].pk != old.pk


@pytest.mark.django_db
def test_an_unreadable_model_is_reported_not_crashed(admin, monkeypatch):
    def broken(records, model_key=None):
        raise FileNotFoundError("no model")
    monkeypatch.setattr(services, "predict_hourly_rentals", broken)
    with pytest.raises(services.PredictionUnavailable):
        services.generate_predictions(admin, day=date(2026, 12, 2), hours=[8], weather=1, temp=20, atemp=20,
                                      humidity=50, windspeed=10)
    assert not DemandPrediction.objects.exists()


# --- Model evaluation (US-26) -------------------------------------------------------------------------

def test_metrics_are_computed_like_the_training_metrics():
    perfect = analytics.metrics([10, 20, 30], [10, 20, 30])
    assert perfect["mae"] == 0 and perfect["rmse"] == 0 and perfect["rmsle"] == 0 and perfect["r2"] == 1
    off = analytics.metrics([10, 20], [12, 16])
    assert off["mae"] == 3 and off["rmse"] == pytest.approx(3.2, abs=0.1)
    assert analytics.metrics([], [])["n"] == 0


def test_the_model_is_good_on_days_it_never_saw():
    overall = analytics.overall_metrics()
    assert overall["n"] > 2000 and overall["r2"] > 0.9 and overall["rmsle"] < 0.4


def test_trends_cover_every_hour_weekday_and_month():
    trends = analytics.trends()
    assert len(trends["hour_working"]) == 24 and len(trends["hour_off"]) == 24
    assert len(trends["weekday"]) == 7 and len(trends["month"]) == 12
    working = trends["hour_working"]
    assert working[8] > working[3] and working[17] > working[3]  # commute peaks
    assert trends["hour_off"][14] > trends["hour_off"][3]


def test_a_held_out_day_compares_actual_and_predicted_per_hour():
    days = analytics.heldout_days()
    assert 80 <= len(days) <= 100  # ~20 % of the 456 labelled days
    comparison = analytics.day_comparison(days[-1])
    assert len(comparison["actual"]) == len(comparison["predicted"]) == 24
    assert comparison["metrics"]["n"] >= 22 and comparison["metrics"]["r2"] is not None
    typical = analytics.typical_day()
    assert len(typical["actual"]) == 24 and typical["days"] == len(days)


# --- Dashboard statistics (US-25) ---------------------------------------------------------------------

@pytest.fixture
def network(db, customer):
    central = Station.objects.create(name="Central", latitude=Decimal("36.8"), longitude=Decimal("10.18"), capacity=10)
    Station.objects.create(name="Closed", latitude=0, longitude=0, capacity=5, is_active=False)
    bikes = [Bike.objects.create(code="SB-0001", station=central),
             Bike.objects.create(code="SB-0002", station=central, bike_type=Bike.BikeType.ELECTRIC, battery_level=10),
             Bike.objects.create(code="SB-0003", station=central, status=Bike.Status.MAINTENANCE),
             Bike.objects.create(code="SB-0004", station=None, status=Bike.Status.IN_USE),
             Bike.objects.create(code="SB-0005", station=central, status=Bike.Status.RETIRED)]
    return central, bikes


def finished_ride(user, bike, station, started, minutes=60, price="2.00"):
    return Rental.objects.create(user=user, bike=bike, start_station=station, end_station=station,
                                 status=Rental.Status.COMPLETED, started_at=started,
                                 ended_at=started + timedelta(minutes=minutes), total_price=Decimal(price))


@pytest.mark.django_db
def test_fleet_statistics(network):
    central, _ = network
    MaintenanceLog.objects.create(bike=Bike.objects.get(code="SB-0003"), issue="Brakes")
    fleet = stats.fleet()
    assert fleet["total"] == 5 and fleet["available"] == 2 and fleet["in_use"] == 1
    assert dict(fleet["by_status"])["Maintenance"] == 1
    assert fleet["utilisation"] == 33  # 1 of the 3 bikes in service
    assert fleet["low_battery"] == 1 and fleet["open_maintenance"] == 1
    assert fleet["stations"] == 1 and fleet["stations_total"] == 2
    assert fleet["capacity"] == 10 and fleet["docked"] == 4 and fleet["dock_usage"] == 40


@pytest.mark.django_db
def test_rental_statistics_are_scoped_to_the_period(network, customer):
    central, bikes = network
    now = timezone.now()
    finished_ride(customer, bikes[0], central, now - timedelta(days=2), minutes=60, price="2.00")
    finished_ride(customer, bikes[0], central, now - timedelta(days=3), minutes=30, price="1.00")
    finished_ride(customer, bikes[0], central, now - timedelta(days=40), minutes=60, price="9.00")  # outside 30 days
    Payment.objects.create(rental=Rental.objects.first(), amount=Decimal("2.00"), status=Payment.Status.PAID, paid_at=now)
    Payment.objects.create(rental=Rental.objects.last(), amount=Decimal("5.00"), status=Payment.Status.FAILED)

    month = stats.rentals(30, now)
    assert month["started"] == 2 and month["completed"] == 2
    assert month["avg_duration"] == timedelta(minutes=45) and month["avg_price"] == Decimal("1.50")
    assert month["revenue"] == Decimal("2.00") and month["payments"]["FAILED"] == 1 and month["payments"]["PAID"] == 1
    assert month["top_stations"] == [("Central", 2)]
    assert len(month["daily"]) == 30 and sum(n for _, n in month["daily"]) == 2
    assert stats.rentals(90, now)["started"] == 3
    assert stats.rentals(7, now)["started"] == 2


@pytest.mark.django_db
def test_reservation_and_customer_counts(network, customer):
    central, bikes = network
    now = timezone.now()
    Reservation.objects.create(user=customer, bike=bikes[0], station=central, start_at=now + timedelta(hours=3),
                               end_at=now + timedelta(hours=4), estimated_price=Decimal("2"), status=Reservation.Status.ACTIVE)
    held = Reservation.objects.create(user=customer, bike=bikes[1], station=central, start_at=now + timedelta(hours=6),
                                      end_at=now + timedelta(hours=7), estimated_price=Decimal("2"),
                                      status=Reservation.Status.PENDING, expires_at=now + timedelta(minutes=10))
    rentals = stats.rentals(30, now)
    assert rentals["confirmed_upcoming"] == 1 and rentals["awaiting_payment"] == 1 and held.pk
    assert rentals["customers"] == 1 and rentals["new_customers"] == 1


def test_the_period_filter_only_accepts_known_ranges():
    assert [stats.parse_range(v) for v in ("7", "30", "90", "5", "abc", None)] == [7, 30, 90, 30, 30, 30]


@pytest.mark.django_db
def test_forecasts_are_compared_with_rentals_started_in_the_same_hour(network, customer, admin):
    central, bikes = network
    hour = (timezone.now() - timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
    DemandPrediction.objects.create(target_datetime=hour, season=4, weather=1, temp=20, atemp=20, humidity=50, windspeed=10,
                                    predicted_count=300, model_name="m", requested_by=admin)
    DemandPrediction.objects.create(target_datetime=timezone.now() + timedelta(days=1), season=4, weather=1, temp=20,
                                    atemp=20, humidity=50, windspeed=10, predicted_count=99, model_name="m")  # future
    finished_ride(customer, bikes[0], central, hour + timedelta(minutes=10))
    finished_ride(customer, bikes[0], central, hour + timedelta(minutes=50))
    rows = stats.forecast_vs_platform()
    assert rows == [{"hour": hour, "predicted": 300, "actual": 2}]


# --- Pages: access ------------------------------------------------------------------------------------

PAGES = ["intelligence:dashboard", "intelligence:predictions", "intelligence:analysis"]


@pytest.mark.django_db
@pytest.mark.parametrize("name", PAGES)
def test_insight_pages_are_for_administrators_only(client, customer, admin, name):
    url = reverse(name)
    visitor = client.get(url)
    assert visitor.status_code == 302 and visitor.url.startswith(reverse("accounts:login"))
    client.force_login(customer)
    assert client.get(url).status_code == 403
    client.force_login(admin)
    assert client.get(url).status_code == 200


@pytest.mark.django_db
def test_generating_a_forecast_is_for_administrators_only(client, customer):
    client.force_login(customer)
    assert client.post(reverse("intelligence:predictions"), {"date": "2026-12-02"}).status_code == 403
    assert not DemandPrediction.objects.exists()


@pytest.mark.django_db
def test_navbar_shows_the_dashboard_to_administrators_only(client, customer, admin):
    client.force_login(customer)
    assert reverse("intelligence:dashboard") not in client.get(reverse("home")).content.decode()
    client.force_login(admin)
    assert reverse("intelligence:dashboard") in client.get(reverse("home")).content.decode()


# --- Pages: predictions -------------------------------------------------------------------------------

def forecast_data(**overrides):
    data = {"date": (timezone.localdate() + timedelta(days=1)).isoformat(), "scope": "day", "hour": "8", "weather": "1",
            "temp": "22", "atemp": "", "humidity": "50", "windspeed": "10"}
    data.update(overrides)
    return data


@pytest.mark.django_db
def test_an_administrator_generates_and_consults_a_day_forecast(client, admin):
    client.force_login(admin)
    wednesday = timezone.localdate() + timedelta(days=1)
    while wednesday.weekday() != 2:  # a working day, so the commute peaks below are expected whatever today is
        wednesday += timedelta(days=1)
    data = forecast_data(date=wednesday.isoformat())
    response = client.post(reverse("intelligence:predictions"), data)
    assert response.status_code == 302 and response.url.endswith(f"?date={data['date']}")
    assert DemandPrediction.objects.count() == 24
    assert DemandPrediction.objects.first().atemp == 22.0  # empty feels-like defaults to the temperature

    page = client.get(response.url)
    assert page.status_code == 200 and page.context["forecast"]["complete"]
    html = page.content.decode()
    assert "24 hourly forecasts" in html and "<svg" in html and "View as table" in html
    assert page.context["forecast"]["peak_hour"] in (7, 8, 9, 16, 17, 18, 19)
    assert len(page.context["page"]) == 10  # history is paginated


@pytest.mark.django_db
def test_one_hour_forecast_needs_an_hour(client, admin):
    client.force_login(admin)
    ok = client.post(reverse("intelligence:predictions"), forecast_data(scope="hour", hour="17"))
    assert ok.status_code == 302 and DemandPrediction.objects.count() == 1
    missing = client.post(reverse("intelligence:predictions"), forecast_data(scope="hour", hour=""))
    assert missing.status_code == 400 and missing.context["form"].errors["hour"]
    assert DemandPrediction.objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("override, field", [
    ({"date": "2020-01-01"}, "date"), ({"date": "2030-01-01"}, "date"), ({"humidity": "150"}, "humidity"),
    ({"temp": "80"}, "temp"), ({"weather": "9"}, "weather"), ({"temp": "10", "atemp": "30"}, "atemp"),
    ({"windspeed": "-1"}, "windspeed")])
def test_invalid_forecast_requests_are_refused(client, admin, override, field):
    client.force_login(admin)
    response = client.post(reverse("intelligence:predictions"), forecast_data(**override))
    assert response.status_code == 400 and field in response.context["form"].errors
    assert not DemandPrediction.objects.exists()


@pytest.mark.django_db
def test_a_missing_model_shows_a_message(client, admin, monkeypatch):
    def broken(records, model_key=None):
        raise FileNotFoundError("no model")
    monkeypatch.setattr(services, "predict_hourly_rentals", broken)
    client.force_login(admin)
    response = client.post(reverse("intelligence:predictions"), forecast_data())
    assert response.status_code == 503 and "not available" in response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("model_key", ["ridge", "random_forest", "xgboost"])
def test_the_administrator_chooses_the_model(client, admin, model_key):
    client.force_login(admin)
    response = client.post(reverse("intelligence:predictions"), forecast_data(model=model_key))
    assert response.status_code == 302
    assert {p.model_name for p in DemandPrediction.objects.all()} == {model_key}


@pytest.mark.django_db
def test_without_a_choice_the_best_model_is_used(client, admin):
    client.force_login(admin)
    client.post(reverse("intelligence:predictions"), forecast_data(model=""))
    assert {p.model_name for p in DemandPrediction.objects.all()} == {services.best_model_key()}


@pytest.mark.django_db
def test_an_unknown_model_is_refused(client, admin):
    client.force_login(admin)
    response = client.post(reverse("intelligence:predictions"), forecast_data(model="neural_network"))
    assert response.status_code == 400 and "model" in response.context["form"].errors
    assert not DemandPrediction.objects.exists()


@pytest.mark.django_db
def test_the_page_compares_mae_mse_rmse_and_r2_of_the_three_models(client, admin):
    client.force_login(admin)
    page = client.get(reverse("intelligence:predictions"))
    rows = page.context["model_scores"]
    assert [r["key"] for r in rows] == ["ridge", "random_forest", "xgboost"]
    assert all({"mae", "mse", "rmse", "r2"} <= set(r) for r in rows) and sum(r["is_best"] for r in rows) == 1
    html = page.content.decode()
    assert all(label in html for label in ("MAE", "MSE", "RMSE", "R²", "Ridge", "Random Forest", "XGBoost"))


@pytest.mark.django_db
def test_the_forecast_page_without_history_invites_the_first_forecast(client, admin):
    client.force_login(admin)
    page = client.get(reverse("intelligence:predictions"))
    assert page.context["forecast"] is None and "No forecast yet" in page.content.decode()


@pytest.mark.django_db
def test_a_bad_date_in_the_url_is_ignored(client, admin):
    client.force_login(admin)
    assert client.get(reverse("intelligence:predictions"), {"date": "nonsense"}).status_code == 200


# --- Pages: dashboard and analysis --------------------------------------------------------------------

@pytest.mark.django_db
def test_dashboard_shows_the_period_the_fleet_and_the_chart(client, admin, network, customer):
    central, bikes = network
    finished_ride(customer, bikes[0], central, timezone.now() - timedelta(days=1))
    client.force_login(admin)
    page = client.get(reverse("intelligence:dashboard"), {"range": "7"})
    assert page.status_code == 200 and page.context["days"] == 7
    assert page.context["rentals"]["started"] == 1 and page.context["fleet"]["total"] == 5
    html = page.content.decode()
    assert "Rentals started per day" in html and "Fleet by status" in html and "Central" in html
    assert 'aria-current="true"' in html  # the selected period is marked
    assert client.get(reverse("intelligence:dashboard"), {"range": "bogus"}).context["days"] == 30


@pytest.mark.django_db
def test_dashboard_works_on_an_empty_platform(client, admin):
    client.force_login(admin)
    page = client.get(reverse("intelligence:dashboard"))
    assert page.status_code == 200 and "No rental in this period." in page.content.decode()


@pytest.mark.django_db
def test_analysis_page_compares_predicted_and_actual_demand(client, admin):
    client.force_login(admin)
    page = client.get(reverse("intelligence:analysis"))
    assert page.status_code == 200 and page.context["unavailable"] is None
    html = page.content.decode()
    assert "How accurate is the model?" in html and "Predicted vs actual: the typical day" in html
    assert html.count("<svg") == 5 and "By weekday" in html and "By month" in html
    assert page.context["day"] == analytics.heldout_days()[-1]
    first = analytics.heldout_days()[0]
    chosen = client.get(reverse("intelligence:analysis"), {"day": first.isoformat()})
    assert chosen.context["day"] == first and chosen.context["previous_day"] is None and chosen.context["next_day"]
    assert client.get(reverse("intelligence:analysis"), {"day": "2000-01-01"}).context["day"] == analytics.heldout_days()[-1]


@pytest.mark.django_db
def test_analysis_page_survives_missing_data_files(client, admin, monkeypatch):
    def missing():
        raise analytics.DatasetUnavailable("bike_cleaned.csv is missing. Run the ML pipeline first.")
    monkeypatch.setattr(analytics, "trends", missing)
    client.force_login(admin)
    page = client.get(reverse("intelligence:analysis"))
    assert page.status_code == 200 and "Run the ML pipeline first" in page.content.decode()


@pytest.mark.django_db
def test_stored_forecasts_show_up_next_to_platform_rentals(client, admin, network, customer):
    central, bikes = network
    hour = (timezone.now() - timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
    DemandPrediction.objects.create(target_datetime=hour, season=4, weather=1, temp=20, atemp=20, humidity=50, windspeed=10,
                                    predicted_count=300, model_name="m", requested_by=admin)
    finished_ride(customer, bikes[0], central, hour + timedelta(minutes=5))
    client.force_login(admin)
    page = client.get(reverse("intelligence:analysis"))
    assert page.context["platform"] == [{"hour": hour, "predicted": 300, "actual": 1}]
    assert "Started on SmartBike" in page.content.decode()
