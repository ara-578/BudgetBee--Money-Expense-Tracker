# BudgetBee Project Documentation

## Overview

BudgetBee is a local, authenticated personal finance application built with
Django 5, SQLite, HTML/CSS/JavaScript, Bootstrap, Chart.js, scikit-learn, and
optional local OCR and TensorFlow components.

## Objectives

- Record and analyze income and expenses accurately.
- Protect each user's financial records.
- Provide budgets, savings goals, recurring transactions, analytics, and receipts.
- Provide user-confirmed natural-language transaction workflows in Cashly.
- Keep all embeddings and model inference local.

## Architecture

Browser -> Django views/templates -> Django ORM -> SQLite

Cashly -> intent/category extraction -> user-scoped ORM calculations -> optional
local RAG retrieval -> confirmed database workflow

## Database models

- `Category`: shared category metadata, constrained by income/expense type.
- `Transaction`: user-owned financial transaction, amount, date, category, notes, receipt.
- `Budget`: overall or category budget for a user and month.
- `SavingsGoal`: target, saved amount, description, and target date.
- `RecurringExpense`: future recurring transaction template.
- `ChatMessage`: role and content for per-user chat history.

## Cashly workflow

Cashly requires authentication and resolves every financial query against the
current user. New or edited transactions use a pending session state and require
explicit confirmation. Delete workflows also require confirmation. Duplicate
transactions are detected before saving.

## RAG workflow

The active implementation loads `.txt` and `.md` documents, creates 120-word
chunks with overlap, generates a local TF-IDF representation, and retrieves
ranked chunks. It does not use hosted AI APIs or invent personal financial values.

## ML status

Classification artifacts include Cashly intent, category, and Random Forest
category models. Isolation Forest, K-Means, XGBoost, LSTM, BiLSTM, and an
autoencoder require real datasets and/or artifacts before they can be honestly
presented as completed. The project training scripts do not fabricate scores.

## Testing

Run `python manage.py test tracker --verbosity 1`. Tests cover database
validation, user isolation, transactions, forms, budgets, recurring processing,
analytics, receipts, RAG, and Cashly workflows.

## Known limitations

- OCR requires optional Python packages and a local Tesseract executable.
- The active RAG engine is TF-IDF, not Sentence Transformers/ChromaDB.
- Deep-learning model artifacts are absent until sufficient real data is supplied.
- The source OJT PDF was not present in the workspace, so PDF page-level comparison
  cannot be verified from this environment.
