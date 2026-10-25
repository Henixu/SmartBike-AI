# SmartBike AI: Machine Learning

Hourly bike demand forecasting trained on the Kaggle **Bike Sharing Demand** dataset
(Capital Bikeshare, Washington D.C., 2011–2012).

## Pipeline

Run from this directory with the project virtualenv:

```bash
python -m src.data_preparation   # ML-01: validate + clean      -> data/processed/bike_cleaned.csv
python -m src.make_splits        # ML-02: our own train/test     -> data/splits/bike_{train,test}.csv
python -m src.eda                # ML-03: charts + EDA summary   -> reports/figures/, reports/eda_summary.json
python -m pytest                 # QA-01 / QA-02
```

| File | Content |
|---|---|
| `data/raw/bike_original.csv` | Kaggle `train.csv`, unchanged (labelled) |
| `data/raw/kaggle_unlabeled_test.csv` | Kaggle `test.csv`, no target. Used only for inference demos |
| `data/processed/bike_cleaned.csv` | Cleaned data + temporal features + quality flags |
| `data/splits/bike_train.csv`, `bike_test.csv` | Model-ready features + `count` |
| `data/splits/feature_schema.json` | Feature list, exclusions, preprocessing config |
| `reports/data_quality_report.json` | Inspection, validation rules, cleaning log |
| `reports/split_validation_report.json` | Split checks, target distribution, leakage checks |

## 1. Dataset documentation (ML-01)

Source: <https://www.kaggle.com/c/bike-sharing-demand/data>. The labelled file has 10,886 hourly rows covering
days 1–19 of every month from 2011-01-01 to 2012-12-19 (456 days). Kaggle's test set (days 20–31)
has no target and cannot be used for evaluation.

| Column | Type | Meaning |
|---|---|---|
| `datetime` | timestamp | Hour of the observation |
| `season` | categorical 1–4 | 1 spring, 2 summer, 3 fall, 4 winter. In this data it follows **calendar quarters** (Jan–Mar = 1 … Oct–Dec = 4) |
| `holiday` | binary | Day is a public holiday |
| `workingday` | binary | Neither weekend nor holiday |
| `weather` | categorical 1–4 | 1 clear … 4 heavy rain/snow (4 occurs once) |
| `temp` | float, °C | Temperature |
| `atemp` | float, °C | "Feels like" temperature |
| `humidity` | int, % | Relative humidity |
| `windspeed` | float | Wind speed |
| `casual` | int | Rentals by non-registered users. **Leakage, never a feature** |
| `registered` | int | Rentals by registered users. **Leakage, never a feature** |
| `count` | int | **Target**: total rentals = casual + registered |

The dataset is **city-wide aggregate demand**. It contains no station information, so any station-level
figure in the application is a documented simulation, not an observation.

## 2. Data quality findings (ML-03 → ML-05)

| Check | Result |
|---|---|
| Missing values / duplicated rows / duplicated timestamps | 0 / 0 / 0 |
| Values outside valid domains or ranges | 0 |
| `count ≠ casual + registered` | 0 |
| `workingday` vs calendar, `season` vs month | consistent |
| Missing hours inside labelled days | 58: 41 between 02:00 and 05:00 (most likely hours with no rentals that were never recorded) and 12 on 2011-01-18 (outage) |
| `humidity == 0` | 22 rows, all on 2011-03-10. Physically impossible, so a sensor fault |
| `|atemp − temp| > 10 °C` | 24 rows, all on 2012-08-17 (`atemp` stuck at 12.12 while `temp` ≈ 27). Sensor fault |
| `windspeed == 0` | 1,313 rows (12%). Ambiguous: calm air or missing reading |
| `weather == 4` | 1 row |

## 3. Cleaning and transformation decisions (ML-08 → ML-12)

1. **No row is dropped and the target is never modified.** Duplicates would be removed, but there are none.
2. **Sensor faults** (`humidity == 0`, stuck `atemp`) are set to missing and filled by time interpolation from
   neighbouring hours. `humidity_imputed` / `atemp_imputed` flag every changed value (46 values in total).
3. **`windspeed == 0` is kept.** Zero is a valid reading and we can't tell genuine calm from missing data.
   Imputing it would invent information. Tree models can learn the zero as its own case.
4. **`weather == 4` is kept** as a real category. The one-hot encoder uses `handle_unknown='ignore'`, so rare or
   unseen categories never crash inference.
5. **Missing hours are not fabricated.** An unrecorded hour has no observed demand to learn from.
6. **Temporal features** (`feature_engineering.add_temporal_features`, shared by training and the Django API):
   `hour`, `day`, `month`, `year` (offset from 2011), `weekday`, `is_weekend`, and cyclical
   `hour_sin/cos`, `month_sin/cos` (23h sits next to 0h, December next to January).
7. **Encoding**: `season` and `weather` are one-hot encoded inside the sklearn `ColumnTransformer`
   (`build_preprocessor`). Numeric features are standardised for linear models only.
8. **Excluded from model inputs**: `casual`, `registered` (target components), `day` (labelled data covers only
   days 1–19, so the model would have to extrapolate to days 20–31), and the imputation flags.

## 4. Our own training/testing split (ML-13 → ML-21)

- Target `y = count`. Features `X` = the 17 columns listed in `feature_schema.json`.
- **Whole days are held out, never single hours.** Adjacent hours are highly correlated, so a random row split would
  leak information and overstate accuracy.
- For each of the 24 (year, month) groups, 4 of the 19 days are drawn with `numpy.random.default_rng(42)`.
  This keeps every month and season in both partitions.

| | Train | Test |
|---|---|---|
| Rows | 8,594 | 2,292 (21.1%) |
| Days | 360 | 96 |
| Mean / median `count` | 190.6 / 144 | 195.4 / 150 |

Validation (all passed): rows preserved, no timestamp or day overlap, no leakage columns, no missing values,
every month represented. A two-sample KS test finds no significant difference between the train and test target
distributions (D = 0.017, p = 0.69).

## 5. EDA highlights (ML-07, ML-22 → ML-24)

- `count` is right-skewed (skew 1.24), so we use RMSLE as the main metric and consider a log-target model.
- Working days have two commute peaks (08:00 ≈ 480, 17:00 ≈ 529 rentals/h). Weekends and holidays have a
  single midday plateau (12:00–14:00 ≈ 380). Hour × working day interaction is the dominant signal.
- Demand grows strongly from 2011 to 2012 (mean 144 → 239/h), so `year` is a needed trend feature.
- Q1 has the lowest demand (116/h) and Q3 the highest (234/h). Demand rises with temperature and falls with
  humidity and rain.
- `temp` and `atemp` are almost collinear (r ≈ 0.98). Keep both for trees and watch for this in linear models.
