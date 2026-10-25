"""Shared paths, column definitions and constants for the ML pipeline."""
from pathlib import Path

ML_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ML_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
SPLITS_DIR = DATA_DIR / "splits"
MODELS_DIR = ML_ROOT / "models"
REPORTS_DIR = ML_ROOT / "reports"
FIGURES_DIR = REPORTS_DIR / "figures"

RAW_FILE = RAW_DIR / "bike_original.csv"
CLEANED_FILE = PROCESSED_DIR / "bike_cleaned.csv"
TRAIN_FILE = SPLITS_DIR / "bike_train.csv"
TEST_FILE = SPLITS_DIR / "bike_test.csv"
FEATURE_SCHEMA_FILE = SPLITS_DIR / "feature_schema.json"

RANDOM_SEED = 42
# Number of whole days held out per (year, month) for the test partition.
# Each month has 19 labelled days, so 4 days is ~21% of the data.
TEST_DAYS_PER_MONTH = 4

DATETIME_COL = "datetime"
TARGET = "count"
# Components of the target: never usable as model inputs (ML-28).
LEAKAGE_COLS = ["casual", "registered"]

EXPECTED_COLUMNS = [
    "datetime", "season", "holiday", "workingday", "weather",
    "temp", "atemp", "humidity", "windspeed",
    "casual", "registered", "count",
]

# Valid domains used by the validation rules (ML-05).
CATEGORICAL_DOMAINS = {
    "season": {1, 2, 3, 4},
    "holiday": {0, 1},
    "workingday": {0, 1},
    "weather": {1, 2, 3, 4},
}
NUMERIC_RANGES = {
    "temp": (-20.0, 50.0),
    "atemp": (-25.0, 55.0),
    "humidity": (0, 100),
    "windspeed": (0.0, 100.0),
    "casual": (0, None),
    "registered": (0, None),
    "count": (0, None),
}
