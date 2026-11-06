"""Exploratory data analysis (ML-06, ML-07, ML-22..ML-24).

Run from the project root after ``intelligence.ml.preprocessing``:

    python -m intelligence.ml.eda

Saves charts to notebooks/reports/figures/ and a numeric summary to
notebooks/reports/eda_summary.json.
"""
from __future__ import annotations

import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
import seaborn as sns

from .config import FIGURES_DIR, REPORTS_DIR, TARGET
from .make_splits import load_cleaned

WEATHER_LABELS = {1: "Clear", 2: "Mist", 3: "Light rain/snow", 4: "Heavy rain/snow"}
SEASON_LABELS = {1: "Spring (Q1)", 2: "Summer (Q2)", 3: "Fall (Q3)", 4: "Winter (Q4)"}
WEEKDAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

NUMERIC_COLS = ["temp", "atemp", "humidity", "windspeed", "casual", "registered", "count"]
CATEGORICAL_COLS = ["season", "holiday", "workingday", "weather"]


def _save(fig, name):
    fig.tight_layout()
    fig.savefig(FIGURES_DIR / name, dpi=110)
    plt.close(fig)


def feature_inventory(df: pd.DataFrame) -> dict:
    return {
        "numerical": {c: df[c].describe().round(2).to_dict() for c in NUMERIC_COLS},
        "categorical": {c: df[c].value_counts().sort_index().to_dict() for c in CATEGORICAL_COLS},
    }


def run():
    FIGURES_DIR.mkdir(parents=True, exist_ok=True)
    sns.set_theme(style="whitegrid")
    df = load_cleaned()
    df["calendar_type"] = "Working day"
    df.loc[df["is_weekend"] == 1, "calendar_type"] = "Weekend"
    df.loc[df["holiday"] == 1, "calendar_type"] = "Holiday"

    # Target distribution: strongly right-skewed, motivating RMSLE / log target.
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    sns.histplot(df[TARGET], bins=50, ax=axes[0]).set_title("Hourly rentals (count)")
    sns.histplot(df[TARGET].pipe(lambda s: s.add(1).apply("log")), bins=50, ax=axes[1]).set_title("log(count + 1)")
    _save(fig, "01_target_distribution.png")

    # Numerical distributions
    fig, axes = plt.subplots(1, 4, figsize=(15, 3.5))
    for ax, col in zip(axes, ["temp", "atemp", "humidity", "windspeed"]):
        sns.histplot(df[col], bins=30, ax=ax).set_title(col)
    _save(fig, "02_weather_distributions.png")

    # Correlations
    fig, ax = plt.subplots(figsize=(8, 6.5))
    corr = df[NUMERIC_COLS + ["hour", "month", "year"]].corr()
    sns.heatmap(corr, annot=True, fmt=".2f", cmap="RdBu_r", center=0, ax=ax)
    ax.set_title("Correlation matrix")
    _save(fig, "03_correlations.png")

    # Hourly demand by calendar type (ML-22, ML-23)
    fig, ax = plt.subplots(figsize=(10, 4))
    sns.lineplot(data=df, x="hour", y=TARGET, hue="calendar_type", errorbar=None, ax=ax)
    ax.set_title("Average hourly demand: working days vs weekends vs holidays")
    ax.set_xticks(range(24))
    _save(fig, "04_hourly_demand_by_calendar.png")

    # Casual vs registered by hour: who drives the peaks
    hourly_users = df.groupby(["hour", "workingday"])[["casual", "registered"]].mean().reset_index()
    fig, axes = plt.subplots(1, 2, figsize=(12, 4), sharey=True)
    for ax, wd, title in zip(axes, [1, 0], ["Working days", "Non-working days"]):
        sub = hourly_users[hourly_users["workingday"] == wd]
        ax.plot(sub["hour"], sub["registered"], label="registered")
        ax.plot(sub["hour"], sub["casual"], label="casual")
        ax.set_title(title)
        ax.set_xlabel("hour")
        ax.legend()
    _save(fig, "05_casual_vs_registered_by_hour.png")

    # Daily (weekday), monthly and seasonal demand (ML-22)
    fig, axes = plt.subplots(1, 3, figsize=(16, 4))
    weekday = df.groupby("weekday")[TARGET].mean()
    axes[0].bar([WEEKDAY_LABELS[i] for i in weekday.index], weekday.values)
    axes[0].set_title("Mean hourly demand by weekday")
    monthly = df.groupby(["year", "month"])[TARGET].mean().unstack(0)
    monthly.columns = [str(2011 + y) for y in monthly.columns]
    monthly.plot(ax=axes[1], marker="o", title="Mean hourly demand by month")
    season = df.groupby("season")[TARGET].mean()
    axes[2].bar([SEASON_LABELS[s] for s in season.index], season.values)
    axes[2].set_title("Mean hourly demand by season")
    _save(fig, "06_weekday_month_season_demand.png")

    # Weather (ML-24)
    fig, axes = plt.subplots(1, 4, figsize=(17, 4))
    weather = df.groupby("weather")[TARGET].agg(["mean", "size"])
    axes[0].bar([f"{WEATHER_LABELS[w]}\n(n={n})" for w, n in weather["size"].items()], weather["mean"])
    axes[0].set_title("Mean demand by weather")
    for ax, col in zip(axes[1:], ["temp", "humidity", "windspeed"]):
        binned = df.groupby(pd.cut(df[col], bins=10), observed=True)[TARGET].mean()
        ax.plot([iv.mid for iv in binned.index], binned.values, marker="o")
        ax.set_title(f"Mean demand vs {col}")
        ax.set_xlabel(col)
    _save(fig, "07_weather_vs_demand.png")

    # Daily time series
    daily = df.set_index("datetime")[TARGET].resample("D").sum()
    daily = daily[daily > 0]
    fig, ax = plt.subplots(figsize=(14, 4))
    ax.plot(daily.index, daily.values, linewidth=0.8)
    ax.set_title("Total rentals per labelled day (days 1-19 of each month)")
    _save(fig, "08_daily_series.png")

    summary = {
        "feature_inventory": feature_inventory(df),
        "target_skew": round(float(df[TARGET].skew()), 3),
        "correlation_with_count": corr[TARGET].drop(TARGET).round(3).sort_values(ascending=False).to_dict(),
        "mean_by_hour": df.groupby("hour")[TARGET].mean().round(1).to_dict(),
        "peak_hours_workingday": df[df.workingday == 1].groupby("hour")[TARGET].mean().nlargest(3).round(1).to_dict(),
        "peak_hours_non_workingday": df[df.workingday == 0].groupby("hour")[TARGET].mean().nlargest(3).round(1).to_dict(),
        "mean_by_calendar_type": df.groupby("calendar_type")[TARGET].mean().round(1).to_dict(),
        "mean_by_weekday": {WEEKDAY_LABELS[k]: v for k, v in weekday.round(1).items()},
        "mean_by_season": {SEASON_LABELS[k]: v for k, v in season.round(1).items()},
        "mean_by_weather": {WEATHER_LABELS[k]: v for k, v in weather["mean"].round(1).items()},
        "mean_by_year": {str(2011 + k): v for k, v in df.groupby("year")[TARGET].mean().round(1).items()},
    }
    (REPORTS_DIR / "eda_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    print(json.dumps({k: v for k, v in summary.items() if k != "feature_inventory"}, indent=2, default=str))
    print(f"\nFigures saved to {FIGURES_DIR}")


if __name__ == "__main__":
    run()
