# BudgetBee - Personalized Money Expense Tracker

BudgetBee is a Django and SQLite finance tracker with authenticated transactions,
budgets, savings goals, recurring expenses, analytics, receipt uploads, and the
local Cashly assistant.

## Requirements

- Python 3.12
- Django 5.2
- SQLite
- Local package dependencies in `requirements.txt`

## Installation

```powershell
python -m venv venv
venv\Scripts\activate
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py seed_default_categories
python manage.py runserver
```

Open `http://127.0.0.1:8000/`.

## Verification

```powershell
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py project_health
python manage.py test tracker --verbosity 1
python ml_training/train_cashly.py
python ml_training/train_deep_models.py
python ml_training/build_rag_index.py
python ml_training/generate_evaluation_report.py
```

## Core modules

- `tracker/` - Django models, forms, views, templates, tests, and management commands.
- `tracker/cashly/` - local intent/category rules, entity extraction, RAG, receipt OCR, and confirmation workflows.
- `knowledge_base/` - local finance reference documents.
- `ml_training/` - training datasets and scripts.
- `ml_training/saved_models/` - trained and evaluated artifacts.
- `chroma_db/` - local TF-IDF RAG index.

## Current honest status

The local TF-IDF RAG implementation is active. A separate Sentence Transformers
or ChromaDB service is not required by the current code. Trained Cashly intent
and category classification artifacts are present. Deep learning `.keras`
artifacts are not currently saved, and no fake forecasting or anomaly metrics
are claimed.
