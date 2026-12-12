"""Toute la partie machine learning dans un seul fichier.

    python -m intelligence.ml.pipeline

Etapes : exploration -> cleaning -> features -> split -> 3 modeles (Ridge, Random Forest, XGBoost)
-> metriques -> sauvegarde. Seul data/train.csv est utilise (pas de test.csv, pas de sampleSubmission).
La cible est `count` (nombre de locations par heure).

Sorties :
    intelligence/ml_models/{ridge,random_forest,xgboost}.pkl   les 3 modeles entraines
    intelligence/ml_models/bike_demand_model.pkl / .json       le meilleur modele + les scores
    data/processed/bike_cleaned.csv                            donnees nettoyees (graphiques du site)
    data/processed/bike_test.csv                               jours de test (evaluation sur le site)
"""
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer, TransformedTargetRegressor
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, mean_squared_log_error, r2_score
from sklearn.model_selection import GroupShuffleSplit
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from xgboost import XGBRegressor

# ---------------------------------------------------------------------------
# Chemins et colonnes (importes aussi par le site Django)
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parents[2]
TRAIN_CSV = ROOT / "data" / "train.csv"
CLEANED_FILE = ROOT / "data" / "processed" / "bike_cleaned.csv"
TEST_FILE = ROOT / "data" / "processed" / "bike_test.csv"
MODELS_DIR = ROOT / "intelligence" / "ml_models"
MODEL_FILE = MODELS_DIR / "bike_demand_model.pkl"
METADATA_FILE = MODELS_DIR / "bike_demand_model.json"
FIGURE_FILE = ROOT / "notebooks" / "reports" / "target_distribution.png"

MODEL_LABELS = {"ridge": "Ridge (linear regression)", "random_forest": "Random Forest", "xgboost": "XGBoost"}

TARGET = "count"
# casual + registered = count : on ne les donne jamais au modele (fuite de la cible).
INPUT_COLUMNS = ["datetime", "season", "holiday", "workingday", "weather", "temp", "atemp", "humidity", "windspeed"]
FEATURES = ["season", "weather", "holiday", "workingday", "temp", "atemp", "humidity", "windspeed",
            "hour", "weekday", "month", "year"]


def add_features(df):
    """Ajoute hour, weekday, month, year a partir de `datetime` (utilise aussi a la prediction)."""
    out = df.copy()
    dt = pd.to_datetime(out["datetime"])
    out["hour"], out["weekday"], out["month"] = dt.dt.hour, dt.dt.dayofweek, dt.dt.month
    out["year"] = dt.dt.year - 2011
    return out


def make_model(regressor, one_hot_columns, scale):
    """Preprocessing + modele. Le modele apprend log(1 + count) et rend des locations (expm1)."""
    numeric = [c for c in FEATURES if c not in one_hot_columns]
    prep = ColumnTransformer([
        ("onehot", OneHotEncoder(handle_unknown="ignore", sparse_output=False), one_hot_columns),
        ("numeric", StandardScaler() if scale else "passthrough", numeric),
    ])
    return TransformedTargetRegressor(regressor=make_pipeline(prep, regressor), func=np.log1p, inverse_func=np.expm1)


def evaluate(y_true, y_pred):
    """MAE, MSE, RMSE, RMSLE et R2 (une prediction negative est ramenee a 0)."""
    y_pred = np.clip(y_pred, 0, None)
    mse = mean_squared_error(y_true, y_pred)
    return {"mae": round(float(mean_absolute_error(y_true, y_pred)), 2),
            "mse": round(float(mse), 2),
            "rmse": round(float(np.sqrt(mse)), 2),
            "rmsle": round(float(np.sqrt(mean_squared_log_error(y_true, y_pred))), 4),
            "r2": round(float(r2_score(y_true, y_pred)), 4)}


def main():
    # 1. Exploration de donnees (train.csv uniquement)
    df = pd.read_csv(TRAIN_CSV, parse_dates=["datetime"])
    df.info()
    print(df.describe())
    print(df.shape)

    # 2. Cleaning
    df = df.sort_values("datetime").drop_duplicates(subset="datetime").reset_index(drop=True)
    # Capteurs en panne : humidity == 0 et atemp tres loin de temp sont impossibles -> NaN puis interpolation.
    df.loc[df["humidity"] == 0, "humidity"] = np.nan
    df.loc[(df["atemp"] - df["temp"]).abs() > 10, "atemp"] = np.nan
    df = df.set_index("datetime")
    df[["humidity", "atemp"]] = df[["humidity", "atemp"]].interpolate(method="time", limit_direction="both")
    df = df.reset_index()
    print("Valeurs manquantes apres cleaning :", int(df.isna().sum().sum()))  # doit etre 0

    # Distribution de la cible
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    FIGURE_FILE.parent.mkdir(parents=True, exist_ok=True)
    plt.figure(figsize=(7, 4))
    plt.hist(df[TARGET], bins=50, color="steelblue")
    plt.title("Distribution de count (locations par heure)")
    plt.savefig(FIGURE_FILE, dpi=110, bbox_inches="tight")
    plt.close()

    # 3. X (features) et y (count)
    df = add_features(df)
    X = df[FEATURES]
    y = df[TARGET]

    # 4. Split train/test : des jours entiers (les heures d'un meme jour se ressemblent trop pour les separer)
    days = df["datetime"].dt.normalize()
    train_rows, test_rows = next(GroupShuffleSplit(test_size=0.2, random_state=42).split(X, y, groups=days))
    X_train, X_test = X.iloc[train_rows], X.iloc[test_rows]
    y_train, y_test = y.iloc[train_rows], y.iloc[test_rows]
    print("Train :", X_train.shape, "Test :", X_test.shape)

    # 5. Les 3 modeles
    models = {
        # Ridge : regression lineaire penalisee, l'heure/jour/mois sont encodes en categories
        "ridge": make_model(Ridge(alpha=1.0), ["season", "weather", "hour", "weekday", "month"], scale=True),
        "random_forest": make_model(
            RandomForestRegressor(n_estimators=200, n_jobs=-1, random_state=42),
            ["season", "weather"], scale=False),
        "xgboost": make_model(
            XGBRegressor(n_estimators=600, learning_rate=0.05, max_depth=6, subsample=0.8, colsample_bytree=0.8,
                         n_jobs=-1, random_state=42),
            ["season", "weather"], scale=False),
    }

    # 6. Entrainement + metriques
    scores = {}
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for key, model in models.items():
        model.fit(X_train, y_train)
        scores[key] = {"name": MODEL_LABELS[key],
                       "test": evaluate(y_test, model.predict(X_test)),
                       "train": evaluate(y_train, model.predict(X_train))}
        joblib.dump(model, MODELS_DIR / f"{key}.pkl", compress=3)
        print(f"=== {MODEL_LABELS[key]} ===")
        print(scores[key]["test"])

    comparison = pd.DataFrame({MODEL_LABELS[k]: s["test"] for k, s in scores.items()}).T.sort_values("rmse")
    print("\nComparaison sur le test (triee par RMSE) :")
    print(comparison.to_string())
    best = min(scores, key=lambda key: scores[key]["test"]["rmse"])
    print("\nMeilleur modele (RMSE) :", MODEL_LABELS[best])

    # 7. Sauvegarde : meilleur modele + scores + donnees utilisees par les pages du site
    shutil.copyfile(MODELS_DIR / f"{best}.pkl", MODEL_FILE)
    mean_by_hour = df.groupby("hour")[TARGET].mean().round(1)
    METADATA_FILE.write_text(json.dumps({
        "model": best,
        "scores": {"test": scores[best]["test"]},
        "models": scores,
        "selection": "lowest RMSE on the held-out days",
        "train_rows": len(X_train), "test_rows": len(X_test),
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "trained_on": TRAIN_CSV.name,
        "input_columns": INPUT_COLUMNS, "model_features": FEATURES,
        "mean_by_hour": {str(h): float(v) for h, v in mean_by_hour.items()},
    }, indent=2))
    CLEANED_FILE.parent.mkdir(parents=True, exist_ok=True)
    kept = INPUT_COLUMNS + [TARGET]
    df[kept].to_csv(CLEANED_FILE, index=False)
    df.iloc[test_rows][kept].to_csv(TEST_FILE, index=False)
    print(f"Sauvegarde dans {MODELS_DIR}, {CLEANED_FILE.name} et {TEST_FILE.name}")


if __name__ == "__main__":
    main()
