from __future__ import annotations

import json
import math
from pathlib import Path
import sys

import joblib
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    f1_score,
    mean_absolute_error,
    mean_squared_error,
    precision_score,
    recall_score,
    silhouette_score,
)
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler


BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from ml_training.train_cashly import standardize_transaction_data


DATASET_DIR = BASE_DIR / "ml_training" / "datasets"
MODEL_DIR = BASE_DIR / "ml_training" / "saved_models"
MODEL_DIR.mkdir(parents=True, exist_ok=True)


def load_transaction_data() -> pd.DataFrame | None:
    kaggle_path = DATASET_DIR / "transactions.csv"
    if not kaggle_path.is_file():
        print(
            "Transaction analytics skipped: add your labelled Kaggle data to "
            f"{kaggle_path}. The current category starter CSV has no amounts or dates."
        )
        return None

    frame = standardize_transaction_data(pd.read_csv(kaggle_path))
    frame = frame.dropna(subset=["amount", "date"]).copy()
    frame = frame[
        frame["amount"].gt(0)
        & frame["transaction_type"].isin(["income", "expense"])
        & frame["category"].ne("")
    ]
    return frame.sort_values("date").reset_index(drop=True)


def _category_rows() -> pd.DataFrame | None:
    kaggle_path = DATASET_DIR / "transactions.csv"
    starter_path = DATASET_DIR / "category_dataset.csv"
    path = kaggle_path if kaggle_path.is_file() else starter_path
    if not path.is_file():
        return None
    frame = standardize_transaction_data(pd.read_csv(path))
    frame = frame[
        frame["description"].ne("") & frame["category"].ne("")
    ].drop_duplicates(subset=["description", "category"])
    counts = frame["category"].value_counts()
    return frame[frame["category"].isin(counts[counts >= 2].index)].copy()


def train_random_forest_category() -> None:
    frame = _category_rows()
    if frame is None or frame["category"].nunique() < 2:
        print("Random Forest category model skipped: no labelled category data.")
        return
    counts = frame["category"].value_counts()
    if counts.min() < 2:
        print("Random Forest category model skipped: each class needs at least two rows.")
        return

    test_count = max(frame["category"].nunique(), math.ceil(len(frame) * 0.2))
    if test_count >= len(frame):
        print("Random Forest category model skipped: not enough rows to hold out a test set.")
        return
    x_train, x_test, y_train, y_test = train_test_split(
        frame["description"],
        frame["category"],
        test_size=test_count,
        random_state=42,
        stratify=frame["category"],
    )
    model = Pipeline([
        ("tfidf", TfidfVectorizer(
            lowercase=True,
            strip_accents="unicode",
            ngram_range=(1, 2),
            sublinear_tf=True,
        )),
        ("classifier", RandomForestClassifier(
            n_estimators=300,
            class_weight="balanced",
            random_state=42,
            n_jobs=-1,
        )),
    ])
    model.fit(x_train, y_train)
    predictions = model.predict(x_test)
    metrics = {
        "accuracy": float(accuracy_score(y_test, predictions)),
        "precision_weighted": float(precision_score(
            y_test, predictions, average="weighted", zero_division=0
        )),
        "recall_weighted": float(recall_score(
            y_test, predictions, average="weighted", zero_division=0
        )),
        "f1_weighted": float(f1_score(
            y_test, predictions, average="weighted", zero_division=0
        )),
        "classification_report": classification_report(
            y_test, predictions, output_dict=True, zero_division=0
        ),
    }
    joblib.dump(model, MODEL_DIR / "cashly_random_forest_category.joblib")
    (MODEL_DIR / "cashly_random_forest_category_metrics.json").write_text(
        json.dumps(metrics, indent=2), encoding="utf-8"
    )
    print("\nRandom Forest category classifier")
    print(f"Accuracy: {metrics['accuracy']:.4f}")
    print(f"Precision (weighted): {metrics['precision_weighted']:.4f}")
    print(f"Recall (weighted): {metrics['recall_weighted']:.4f}")
    print(f"F1-score (weighted): {metrics['f1_weighted']:.4f}")
    print(classification_report(y_test, predictions, zero_division=0))


def _transaction_features(frame: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({
        "amount": frame["amount"].astype(float),
        "month": frame["date"].dt.month.astype(int),
        "weekday": frame["date"].dt.dayofweek.astype(int),
        "category": frame["category"].astype(str),
        "transaction_type": frame["transaction_type"].astype(str),
    })


def train_kmeans(frame: pd.DataFrame) -> None:
    if len(frame) < 3:
        print("K-Means skipped: at least three dated transactions are needed.")
        return
    features = _transaction_features(frame)
    prepared = pd.get_dummies(
        features,
        columns=["category", "transaction_type"],
        dtype=float,
    )
    prepared["amount"] = np.log1p(prepared["amount"].clip(lower=0))
    scaler = StandardScaler()
    matrix = scaler.fit_transform(prepared)
    cluster_count = min(3, len(frame) - 1)
    model = KMeans(n_clusters=cluster_count, n_init=10, random_state=42)
    labels = model.fit_predict(matrix)
    score = None
    if len(set(labels)) > 1 and len(set(labels)) < len(labels):
        score = float(silhouette_score(matrix, labels))
    joblib.dump(
        {"scaler": scaler, "model": model, "features": list(prepared.columns)},
        MODEL_DIR / "cashly_kmeans.joblib",
    )
    (MODEL_DIR / "cashly_kmeans_metrics.json").write_text(
        json.dumps({
            "silhouette_score": score,
            "transaction_rows": len(frame),
            "clusters": cluster_count,
        }, indent=2),
        encoding="utf-8",
    )
    print(f"\nK-Means trained on {len(frame)} dated transactions.")
    if score is None:
        print("Silhouette score unavailable for this clustering result.")
    else:
        print(f"Silhouette score: {score:.4f}")


def train_isolation_forest(frame: pd.DataFrame) -> None:
    expenses = frame[frame["transaction_type"].eq("expense")].copy()
    if len(expenses) < 8:
        print(
            f"Isolation Forest skipped: at least 8 expense rows are required; "
            f"found {len(expenses)}."
        )
        return
    features = np.log1p(expenses[["amount"]].astype(float).clip(lower=0))
    model = IsolationForest(random_state=42, contamination="auto")
    labels = model.fit_predict(features)
    joblib.dump(
        {"model": model, "feature_names": ["log_amount"], "training_rows": len(expenses)},
        MODEL_DIR / "cashly_isolation_forest.joblib",
    )
    (MODEL_DIR / "cashly_isolation_forest_metrics.json").write_text(
        json.dumps({
            "training_expense_rows": len(expenses),
            "training_outlier_count": int(np.count_nonzero(labels == -1)),
            "training_outlier_fraction": float(np.mean(labels == -1)),
            "supervised_accuracy_available": False,
        }, indent=2),
        encoding="utf-8",
    )
    print(
        f"\nIsolation Forest fit on {len(expenses)} expenses and flagged "
        f"{int(np.count_nonzero(labels == -1))} training outliers. "
        "Outliers are not evidence of fraud."
    )


def monthly_expense_series(frame: pd.DataFrame) -> pd.Series:
    expenses = frame[frame["transaction_type"].eq("expense")].copy()
    if expenses.empty:
        return pd.Series(dtype=float)
    expenses["month"] = expenses["date"].dt.to_period("M")
    series = expenses.groupby("month")["amount"].sum().sort_index()
    full_months = pd.period_range(series.index.min(), series.index.max(), freq="M")
    return series.reindex(full_months, fill_value=0).astype(float)


def train_sequence_models(frame: pd.DataFrame) -> None:
    monthly = monthly_expense_series(frame)
    if len(monthly) < 24:
        print(
            "LSTM and BiLSTM skipped: at least 24 consecutive monthly expense "
            f"periods are required; found {len(monthly)}."
        )
        return
    try:
        import tensorflow as tf
    except ImportError:
        print(
            "LSTM and BiLSTM skipped: optional TensorFlow is not installed. "
            "The main Cashly application does not require TensorFlow."
        )
        return

    tf.keras.utils.set_random_seed(42)
    values = monthly.to_numpy(dtype=np.float32)
    split_at = max(12, int(len(values) * 0.8))
    if split_at >= len(values):
        print("Sequence models skipped: not enough held-out future months.")
        return
    scale = max(float(np.max(values[:split_at])), 1.0)
    normalized = values / scale
    window = 6
    sequences = []
    targets = []
    target_month_indices = []
    for index in range(window, len(normalized)):
        sequences.append(normalized[index - window:index])
        targets.append(normalized[index])
        target_month_indices.append(index)
    x = np.asarray(sequences, dtype=np.float32)[..., np.newaxis]
    y = np.asarray(targets, dtype=np.float32)
    target_month_indices = np.asarray(target_month_indices)
    train_mask = target_month_indices < split_at
    test_mask = ~train_mask
    if train_mask.sum() < 6 or not test_mask.any():
        print("Sequence models skipped: insufficient chronological train/test windows.")
        return

    models = {
        "lstm": tf.keras.Sequential([
            tf.keras.layers.Input(shape=(window, 1)),
            tf.keras.layers.LSTM(16),
            tf.keras.layers.Dense(1),
        ]),
        "bilstm": tf.keras.Sequential([
            tf.keras.layers.Input(shape=(window, 1)),
            tf.keras.layers.Bidirectional(tf.keras.layers.LSTM(16)),
            tf.keras.layers.Dense(1),
        ]),
    }
    for name, model in models.items():
        model.compile(optimizer="adam", loss="mse")
        model.fit(
            x[train_mask],
            y[train_mask],
            epochs=35,
            batch_size=8,
            verbose=0,
            shuffle=False,
        )
        predictions = model.predict(x[test_mask], verbose=0).ravel() * scale
        actual = y[test_mask] * scale
        metrics = {
            "mae": float(mean_absolute_error(actual, predictions)),
            "rmse": float(math.sqrt(mean_squared_error(actual, predictions))),
            "train_months": int(train_mask.sum()),
            "test_months": int(test_mask.sum()),
            "sequence_window_months": window,
        }
        model.save(MODEL_DIR / f"cashly_{name}.keras")
        joblib.dump(
            {"scale": scale, "window_months": window},
            MODEL_DIR / f"cashly_{name}_preprocessor.joblib",
        )
        (MODEL_DIR / f"cashly_{name}_metrics.json").write_text(
            json.dumps(metrics, indent=2), encoding="utf-8"
        )
        print(
            f"\n{name.upper()} next-month spending experiment: "
            f"MAE {metrics['mae']:.2f}, RMSE {metrics['rmse']:.2f}. "
            f"Train/test target months: {metrics['train_months']}/{metrics['test_months']}."
        )
    print(
        "BiLSTM uses both directions only within the observed six-month input "
        "window. It must not be given future target values; this setup remains "
        "experimental and is not used for Cashly's account summaries."
    )


def train_autoencoder(frame: pd.DataFrame) -> None:
    if len(frame) < 30:
        print(
            f"Autoencoder skipped: at least 30 dated transaction rows are "
            f"required; found {len(frame)}."
        )
        return
    try:
        import tensorflow as tf
    except ImportError:
        print(
            "Autoencoder skipped: optional TensorFlow is not installed. "
            "The main Cashly application does not require TensorFlow."
        )
        return

    tf.keras.utils.set_random_seed(42)
    features = pd.DataFrame({
        "log_amount": np.log1p(frame["amount"].astype(float).clip(lower=0)),
        "month": frame["date"].dt.month.astype(float),
        "weekday": frame["date"].dt.dayofweek.astype(float),
        "is_income": frame["transaction_type"].eq("income").astype(float),
    })
    split_at = max(20, int(len(features) * 0.8))
    if split_at >= len(features):
        print("Autoencoder skipped: insufficient chronological test rows.")
        return
    scaler = StandardScaler()
    train_values = scaler.fit_transform(features.iloc[:split_at]).astype(np.float32)
    test_values = scaler.transform(features.iloc[split_at:]).astype(np.float32)
    model = tf.keras.Sequential([
        tf.keras.layers.Input(shape=(train_values.shape[1],)),
        tf.keras.layers.Dense(8, activation="relu"),
        tf.keras.layers.Dense(3, activation="relu"),
        tf.keras.layers.Dense(8, activation="relu"),
        tf.keras.layers.Dense(train_values.shape[1]),
    ])
    model.compile(optimizer="adam", loss="mse")
    model.fit(train_values, train_values, epochs=40, batch_size=16, verbose=0, shuffle=False)
    train_reconstruction = model.predict(train_values, verbose=0)
    test_reconstruction = model.predict(test_values, verbose=0)
    train_errors = np.mean(np.square(train_values - train_reconstruction), axis=1)
    test_errors = np.mean(np.square(test_values - test_reconstruction), axis=1)
    threshold = float(np.quantile(train_errors, 0.95))
    metrics = {
        "mean_test_reconstruction_error": float(np.mean(test_errors)),
        "p95_train_reconstruction_threshold": threshold,
        "flagged_test_rows": int(np.count_nonzero(test_errors > threshold)),
        "train_rows": len(train_values),
        "test_rows": len(test_values),
    }
    model.save(MODEL_DIR / "cashly_autoencoder.keras")
    joblib.dump(scaler, MODEL_DIR / "cashly_autoencoder_scaler.joblib")
    (MODEL_DIR / "cashly_autoencoder_metrics.json").write_text(
        json.dumps(metrics, indent=2), encoding="utf-8"
    )
    print(
        "\nAutoencoder evaluation: mean test reconstruction error "
        f"{metrics['mean_test_reconstruction_error']:.6f}; "
        f"training 95th-percentile threshold {threshold:.6f}; "
        f"flagged test rows {metrics['flagged_test_rows']}."
    )


def main() -> None:
    train_random_forest_category()
    frame = load_transaction_data()
    if frame is None or frame.empty:
        print(
            "No usable dated transaction rows found. Add a real transaction "
            "dataset to train spending analytics; no sample metrics were generated."
        )
        return
    train_kmeans(frame)
    train_isolation_forest(frame)
    train_sequence_models(frame)
    train_autoencoder(frame)


if __name__ == "__main__":
    main()
