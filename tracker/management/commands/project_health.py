from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.checks import run_checks
from django.core.management import BaseCommand
from django.db import connection


class Command(BaseCommand):
    help = "Checks local Django, database, Cashly, model, RAG, OCR, and file health."

    def add_arguments(self, parser):
        parser.add_argument(
            "--json",
            action="store_true",
            help="Print machine-readable JSON instead of formatted output.",
        )

    def handle(self, *args, **options):
        import json

        results: list[dict[str, str]] = []

        def add(status: str, name: str, detail: str) -> None:
            results.append({"status": status, "name": name, "detail": detail})

        try:
            django_checks = run_checks()
            if django_checks:
                add("ERROR", "Django checks", "; ".join(str(item) for item in django_checks))
            else:
                add("PASS", "Django checks", "No Django system-check errors.")
        except Exception as error:
            add("ERROR", "Django checks", f"{type(error).__name__}: {error}")

        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
            add("PASS", "SQLite connection", str(settings.DATABASES["default"]["NAME"]))
        except Exception as error:
            add("ERROR", "SQLite connection", f"{type(error).__name__}: {error}")

        try:
            from django.db.migrations.executor import MigrationExecutor

            executor = MigrationExecutor(connection)
            plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
            if plan:
                add("WARNING", "Migrations", f"{len(plan)} unapplied migration(s).")
            else:
                add("PASS", "Migrations", "Database schema is fully migrated.")
        except Exception as error:
            add("ERROR", "Migrations", f"{type(error).__name__}: {error}")

        model_count = sum(
            1
            for app_config in apps.get_app_configs()
            for _model in app_config.get_models()
        )
        add("PASS", "Django models", f"{model_count} model(s) loaded.")

        base_dir = Path(settings.BASE_DIR)
        template_dir = base_dir / "templates"
        static_dir = base_dir / "static"
        media_dir = base_dir / "media"
        add(
            "PASS" if template_dir.is_dir() else "ERROR",
            "Templates",
            str(template_dir),
        )
        add(
            "PASS" if static_dir.is_dir() else "WARNING",
            "Static files",
            str(static_dir),
        )
        if media_dir.is_dir():
            add("PASS", "Media directory", str(media_dir))
        else:
            add("WARNING", "Media directory", f"Directory missing: {media_dir}")

        knowledge_dir = base_dir / "knowledge_base"
        knowledge_files = (
            list(knowledge_dir.rglob("*.txt")) + list(knowledge_dir.rglob("*.md"))
            if knowledge_dir.is_dir()
            else []
        )
        add(
            "PASS" if knowledge_files else "WARNING",
            "RAG knowledge files",
            f"{len(knowledge_files)} readable document file(s).",
        )

        rag_index = base_dir / "chroma_db" / "cashly_tfidf_index.joblib"
        add(
            "PASS" if rag_index.is_file() else "WARNING",
            "Local RAG index",
            str(rag_index),
        )

        model_dir = base_dir / "ml_training" / "saved_models"
        model_files = sorted(model_dir.glob("*.joblib")) if model_dir.is_dir() else []
        add(
            "PASS" if model_files else "WARNING",
            "ML joblib artifacts",
            f"{len(model_files)} artifact(s) found.",
        )

        keras_files = sorted(model_dir.glob("*.keras")) if model_dir.is_dir() else []
        add(
            "PASS" if keras_files else "WARNING",
            "DL Keras artifacts",
            f"{len(keras_files)} .keras artifact(s) found.",
        )

        cashly_modules = [
            "tracker.cashly.entity_extractor",
            "tracker.cashly.ml_engine",
            "tracker.cashly.rag_engine",
            "tracker.cashly.response_engine",
            "tracker.cashly.views",
        ]
        missing_cashly = []
        for module_name in cashly_modules:
            if importlib.util.find_spec(module_name) is None:
                missing_cashly.append(module_name)
        add(
            "PASS" if not missing_cashly else "ERROR",
            "Cashly imports",
            "All core modules importable." if not missing_cashly else "Missing: " + ", ".join(missing_cashly),
        )

        optional = {
            "pytesseract": "Receipt OCR Python package",
            "PIL": "Pillow",
            "fitz": "PyMuPDF",
            "tensorflow": "TensorFlow",
            "sentence_transformers": "Sentence Transformers",
            "chromadb": "ChromaDB",
        }
        for module_name, label in optional.items():
            available = importlib.util.find_spec(module_name) is not None
            add(
                "PASS" if available else "WARNING",
                label,
                "Installed." if available else "Not installed.",
            )

        tesseract = shutil.which("tesseract")
        add(
            "PASS" if tesseract else "WARNING",
            "Tesseract executable",
            tesseract or "Not found on PATH.",
        )

        if options["json"]:
            self.stdout.write(json.dumps(results, indent=2))
        else:
            for item in results:
                status = item["status"]
                color = {"PASS": "green", "WARNING": "yellow", "ERROR": "red"}[status]
                self.stdout.write(
                    self.style.SUCCESS(f"[{status}]") if status == "PASS"
                    else self.style.WARNING(f"[{status}]") if status == "WARNING"
                    else self.style.ERROR(f"[{status}]"),
                    ending=" ",
                )
                self.stdout.write(f"{item['name']}: {item['detail']}")
