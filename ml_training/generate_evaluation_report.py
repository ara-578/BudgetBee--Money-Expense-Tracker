from __future__ import annotations

import json
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
MODEL_DIR = BASE_DIR / "ml_training" / "saved_models"


def load_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"error": "Invalid JSON metrics file."}


def main() -> None:
    artifact_status = {
        "cashly_intent_model.joblib": load_json(
            MODEL_DIR / "cashly_intent_model_metrics.json"
        ),
        "cashly_category_model.joblib": load_json(
            MODEL_DIR / "cashly_category_model_metrics.json"
        ),
        "cashly_random_forest_category.joblib": load_json(
            MODEL_DIR / "cashly_random_forest_category_metrics.json"
        ),
    }

    report = {
        "evaluation_status": "completed_where_artifacts_exist",
        "classification_models": [],
        "forecasting_models": [],
        "not_integrated_or_not_trained": [
            "Isolation Forest: no sufficient real dataset artifact is currently saved.",
            "K-Means: no sufficient real dataset artifact is currently saved.",
            "XGBoost: not implemented or trained in the current project.",
            "BiLSTM: no .keras artifact is currently saved.",
            "LSTM: no .keras artifact is currently saved.",
            "Autoencoder: no .keras artifact is currently saved.",
        ],
    }

    for artifact_name, metrics in artifact_status.items():
        artifact_path = MODEL_DIR / artifact_name
        report["classification_models"].append({
            "artifact": artifact_name,
            "exists": artifact_path.is_file(),
            "metrics": metrics,
        })

    report_path = MODEL_DIR / "model_evaluation_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    lines = [
        "# Model Evaluation Report",
        "",
        "All values below come from saved, reproducible metric files or explicit missing-artifact status.",
        "",
        "## Trained classification models",
        "",
    ]
    for model in report["classification_models"]:
        metrics = model["metrics"]
        lines.append(f"### {model['artifact']}")
        if not model["exists"]:
            lines.append("- Status: artifact missing.")
        elif not metrics:
            lines.append("- Status: metrics unavailable.")
        else:
            lines.append(f"- Accuracy: {metrics.get('accuracy', 'N/A')}")
            lines.append(
                "- Weighted precision: "
                f"{metrics.get('precision_weighted', 'N/A')}"
            )
            lines.append(
                "- Weighted recall: "
                f"{metrics.get('recall_weighted', 'N/A')}"
            )
            lines.append(
                "- Weighted F1: "
                f"{metrics.get('f1_weighted', 'N/A')}"
            )
            if "training_rows" in metrics:
                lines.append(f"- Training rows: {metrics['training_rows']}")
                lines.append(f"- Test rows: {metrics['test_rows']}")
        lines.append("")

    lines.extend([
        "## Forecasting",
        "",
        "- No forecasting MAE/RMSE result is available because no real dated transaction dataset or .keras forecast artifact is present.",
        "",
        "## Not implemented or untrained",
        "",
    ])
    lines.extend(f"- {item}" for item in report["not_integrated_or_not_trained"])
    (BASE_DIR / "MODEL_EVALUATION_REPORT.md").write_text(
        "\n".join(lines), encoding="utf-8"
    )
    print(f"Saved JSON report: {report_path}")
    print(f"Saved Markdown report: {BASE_DIR / 'MODEL_EVALUATION_REPORT.md'}")


if __name__ == "__main__":
    main()
