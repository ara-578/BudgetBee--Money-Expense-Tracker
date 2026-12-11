from __future__ import annotations

import json
import math
import re
from pathlib import Path

import joblib
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline


BASE_DIR = Path(__file__).resolve().parent.parent
DATASET_DIR = BASE_DIR / "ml_training" / "datasets"
MODEL_DIR = BASE_DIR / "ml_training" / "saved_models"
MODEL_DIR.mkdir(parents=True, exist_ok=True)

INTENT_EXAMPLES = {
    "greeting": [
        "hi cashly", "hello", "hey there", "good morning cashly",
        "good afternoon", "good evening", "how are you doing",
        "hello personal finance assistant",
    ],
    "goodbye": [
        "bye cashly", "goodbye", "see you later", "that is all for now",
        "thanks goodbye", "talk to you later", "I am done chatting",
        "have a nice day",
    ],
    "help": [
        "what can you do", "help me use cashly", "show me your features",
        "how do I record a transaction", "what can I ask you",
        "how can you help with my money", "show available help",
        "how do I confirm an expense",
    ],
    "add_expense": [
        "I spent 500 on food", "record an expense for groceries",
        "add 250 for my bus fare", "I paid 900 for electricity",
        "log a shopping purchase of 1200", "I bought medicine for 350",
        "save an expense of 75 rupees for coffee",
        "I paid 400 for lunch using UPI",
    ],
    "add_income": [
        "add 25000 as salary", "I received 5000 from freelance work",
        "record my monthly salary", "I earned 1200 from a client",
        "log 3000 as business income", "my allowance of 800 arrived",
        "add income of 10000 rupees", "I got paid 18000 today",
    ],
    "balance": [
        "show my balance", "what is my current balance",
        "how much money do I have", "show my available balance",
        "what is my net balance from recorded transactions",
        "how much income is left after expenses", "check my balance",
        "tell me my remaining money",
    ],
    "spending_summary": [
        "how much have I spent", "show my expense summary",
        "what are my total expenses", "summarize my spending",
        "how much money went out", "show total recorded expenses",
        "give me an expense overview", "what is my spending total",
    ],
    "daily_summary": [
        "how much did I spend today", "show today's expenses",
        "give me a daily spending summary", "what did I spend today",
        "show my expenses for today", "total my spending today",
        "how much have I spent today", "daily expense report",
    ],
    "monthly_summary": [
        "show my expenses this month", "how much did I spend this month",
        "monthly spending summary", "what are this month's expenses",
        "show the current month expense total", "monthly expense report",
        "how much have I spent this month", "summarize this month",
    ],
    "yearly_summary": [
        "show my spending this year", "how much did I spend this year",
        "give me a yearly expense summary", "annual spending report",
        "what are my expenses for this year", "total expenses this year",
        "show this year's spending", "yearly expense report",
    ],
    "category_summary": [
        "how much did I spend on shopping", "show expenses by category",
        "how much did food cost me", "show my grocery spending",
        "which category did I spend the most on",
        "show my transport expenses", "give me a category-wise summary",
        "total my spending in healthcare",
    ],
    "transaction_history": [
        "show my recent transactions", "list my latest expenses",
        "show transaction history", "what did I spend money on recently",
        "display my last transactions", "show recent income entries",
        "list my recorded transactions", "what transactions did I make",
    ],
    "saving_tips": [
        "give me saving tips", "how can I save more money",
        "suggest ways to reduce my spending", "how do I build a saving habit",
        "share some practical money saving ideas",
        "help me spend less each month", "tips for saving money",
        "how can I keep more of my income",
    ],
    "budget_advice": [
        "help me plan a monthly budget", "how should I manage my salary",
        "give me a budget recommendation", "how do I divide my income",
        "suggest a household budget", "how can I plan my monthly expenses",
        "help me set a spending limit", "what is a good way to budget",
    ],
    "spending_analysis": [
        "analyze my spending pattern", "compare my spending over time",
        "what changed in my expenses", "show my spending trends",
        "which expenses are increasing", "review my spending habits",
        "analyze my monthly expense pattern", "give me spending insights",
    ],
    "anomaly_check": [
        "detect unusual expenses", "check for unusual spending",
        "did I make any unusually large transactions",
        "find spending that looks different from my history",
        "check my expenses for anomalies", "flag unusual expenses",
        "review my transactions for outliers", "anything unusual in my spending",
    ],
    "finance_question": [
        "what is compound interest", "explain an emergency fund",
        "how does debt repayment work", "what does net income mean",
        "explain the difference between needs and wants",
        "what is a sinking fund", "how do credit card interest charges work",
        "what should I know about financial planning",
    ],
    "receipt_help": [
        "how do I upload a receipt", "can I attach a receipt to an expense",
        "where can I add a bill image", "help me with receipt uploads",
        "can cashly read my receipt", "how do I store an expense receipt",
        "attach a receipt to my transaction", "receipt upload help",
    ],
}

INTENT_ALIASES = {
    "balance_query": "balance",
    "category_query": "category_summary",
    "daily_spending": "daily_summary",
    "monthly_spending": "monthly_summary",
    "yearly_spending": "yearly_summary",
    "spending_analysis_query": "spending_analysis",
    "anomaly_detection": "anomaly_check",
    "financial_question": "finance_question",
}

COLUMN_ALIASES = {
    "description": (
        "description", "text", "transactiondescription", "transactiondetails",
        "details", "narration", "merchant", "merchantname", "purpose",
    ),
    "category": (
        "category", "categoryname", "transactioncategory", "typecategory",
        "expensecategory", "label",
    ),
    "transaction_type": (
        "transactiontype", "type", "incomexpense", "debitcredit",
        "transactionkind",
    ),
    "amount": ("amount", "transactionamount", "value", "transactionvalue"),
    "date": ("date", "transactiondate", "posteddate", "timestamp"),
}


def clean_text(value: object) -> str:
    text = str(value).casefold().strip()
    text = re.sub(r"\s+", " ", text)
    return text


def canonical_column(name: object) -> str:
    normalized = re.sub(r"[^a-z0-9]", "", str(name).casefold())
    for standard, aliases in COLUMN_ALIASES.items():
        if normalized in aliases:
            return standard
    return normalized


def standardize_transaction_data(frame: pd.DataFrame) -> pd.DataFrame:
    renamed = frame.copy()
    renamed.columns = [canonical_column(column) for column in renamed.columns]
    if "amount" not in renamed.columns and (
        "debit" in renamed.columns or "credit" in renamed.columns
    ):
        debit = pd.to_numeric(renamed.get("debit"), errors="coerce")
        credit = pd.to_numeric(renamed.get("credit"), errors="coerce")
        if not isinstance(debit, pd.Series):
            debit = pd.Series(0, index=renamed.index, dtype=float)
        if not isinstance(credit, pd.Series):
            credit = pd.Series(0, index=renamed.index, dtype=float)
        debit = debit.fillna(0).abs()
        credit = credit.fillna(0).abs()
        renamed["amount"] = debit + credit
        if "transaction_type" not in renamed.columns:
            renamed["transaction_type"] = ""
        missing_type = renamed["transaction_type"].fillna("").astype(str).str.strip().eq("")
        renamed.loc[missing_type & credit.gt(0), "transaction_type"] = "income"
        renamed.loc[missing_type & debit.gt(0), "transaction_type"] = "expense"

    for column in ("description", "category", "transaction_type", "amount", "date"):
        if column not in renamed.columns:
            renamed[column] = pd.NA

    renamed["description"] = renamed["description"].fillna("").astype(str).str.strip()
    renamed["category"] = renamed["category"].fillna("").astype(str).str.strip()
    renamed["transaction_type"] = (
        renamed["transaction_type"].fillna("").astype(str).str.strip().str.casefold()
    )
    renamed["amount"] = pd.to_numeric(renamed["amount"], errors="coerce")
    signed_amount = renamed["amount"]
    missing_type = renamed["transaction_type"].fillna("").astype(str).str.strip().eq("")
    renamed.loc[missing_type & signed_amount.lt(0), "transaction_type"] = "expense"
    renamed["amount"] = signed_amount.abs()
    renamed["date"] = pd.to_datetime(renamed["date"], errors="coerce")

    category_type = {
        "salary": "income", "freelance": "income", "business": "income",
        "investments": "income", "allowance": "income", "other income": "income",
    }
    missing_type = renamed["transaction_type"].eq("")
    renamed.loc[missing_type, "transaction_type"] = (
        renamed.loc[missing_type, "category"].str.casefold()
        .map(category_type).fillna("expense")
    )
    renamed["transaction_type"] = renamed["transaction_type"].replace({
        "debit": "expense", "withdrawal": "expense", "credit": "income",
        "deposit": "income",
    })
    return renamed[["description", "category", "transaction_type", "amount", "date"]]


def intent_training_data() -> tuple[list[str], list[str]]:
    texts: list[str] = []
    labels: list[str] = []
    for intent, examples in INTENT_EXAMPLES.items():
        texts.extend(clean_text(example) for example in examples)
        labels.extend([intent] * len(examples))

    csv_path = DATASET_DIR / "intent_dataset.csv"
    if csv_path.is_file():
        labelled = pd.read_csv(csv_path)
        if not {"text", "intent"}.issubset(labelled.columns):
            raise ValueError(
                f"{csv_path} must contain columns named text and intent."
            )
        for text, intent in labelled[["text", "intent"]].dropna().itertuples(index=False):
            canonical_intent = INTENT_ALIASES.get(str(intent), str(intent))
            if canonical_intent in INTENT_EXAMPLES and str(text).strip():
                texts.append(clean_text(text))
                labels.append(canonical_intent)
    return texts, labels


def make_pipeline(classifier: object) -> Pipeline:
    return Pipeline([
        (
            "tfidf",
            TfidfVectorizer(
                lowercase=False,
                ngram_range=(1, 2),
                strip_accents="unicode",
                sublinear_tf=True,
                token_pattern=r"(?u)\b\w+\b",
            ),
        ),
        ("classifier", classifier),
    ])


def evaluate_and_save(
    model: Pipeline,
    x_train: pd.Series | list[str],
    x_test: pd.Series | list[str],
    y_train: pd.Series | list[str],
    y_test: pd.Series | list[str],
    model_name: str,
    output_name: str,
) -> None:
    model.fit(x_train, y_train)
    predictions = model.predict(x_test)
    report = classification_report(
        y_test,
        predictions,
        output_dict=True,
        zero_division=0,
    )
    metrics = {
        "accuracy": float(accuracy_score(y_test, predictions)),
        "precision_weighted": float(
            precision_score(y_test, predictions, average="weighted", zero_division=0)
        ),
        "recall_weighted": float(
            recall_score(y_test, predictions, average="weighted", zero_division=0)
        ),
        "f1_weighted": float(
            f1_score(y_test, predictions, average="weighted", zero_division=0)
        ),
        "classification_report": report,
        "training_rows": len(x_train),
        "test_rows": len(x_test),
    }
    model_path = MODEL_DIR / output_name
    joblib.dump(model, model_path)
    metrics_path = MODEL_DIR / output_name.replace(".joblib", "_metrics.json")
    metrics_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    print(f"\n{model_name}")
    print("-" * len(model_name))
    print(f"Accuracy: {metrics['accuracy']:.4f}")
    print(f"Precision (weighted): {metrics['precision_weighted']:.4f}")
    print(f"Recall (weighted): {metrics['recall_weighted']:.4f}")
    print(f"F1-score (weighted): {metrics['f1_weighted']:.4f}")
    print(classification_report(y_test, predictions, zero_division=0))
    print(f"Saved model: {model_path}")
    print(f"Saved metrics: {metrics_path}")


def train_intent_model() -> None:
    texts, labels = intent_training_data()
    label_counts = pd.Series(labels).value_counts()
    if len(label_counts) != len(INTENT_EXAMPLES) or label_counts.min() < 2:
        raise ValueError(
            "Each supported intent needs at least two labelled examples."
        )

    x_train, x_test, y_train, y_test = train_test_split(
        texts,
        labels,
        test_size=max(0.25, len(INTENT_EXAMPLES) / len(texts)),
        random_state=42,
        stratify=labels,
    )
    model = make_pipeline(
        LogisticRegression(max_iter=2000, class_weight="balanced", random_state=42)
    )
    evaluate_and_save(
        model, x_train, x_test, y_train, y_test,
        "CASHLY INTENT MODEL", "cashly_intent_model.joblib",
    )


def train_category_model() -> None:
    kaggle_path = DATASET_DIR / "transactions.csv"
    starter_path = DATASET_DIR / "category_dataset.csv"
    dataset_path = kaggle_path if kaggle_path.is_file() else starter_path
    if not dataset_path.is_file():
        print(
            "\nCategory model skipped: place labelled transaction data at "
            f"{kaggle_path}."
        )
        return

    frame = pd.read_csv(dataset_path)
    standardized = standardize_transaction_data(frame)
    standardized = standardized[
        standardized["description"].ne("") & standardized["category"].ne("")
    ].drop_duplicates(subset=["description", "category"])
    if standardized["category"].nunique() < 2:
        print(
            f"Category model skipped: {dataset_path} needs at least two "
            "labelled categories."
        )
        return

    counts = standardized["category"].value_counts()
    standardized = standardized[
        standardized["category"].isin(counts[counts >= 2].index)
    ].copy()
    counts = standardized["category"].value_counts()
    if len(counts) < 2:
        print(
            f"Category model skipped: {dataset_path} needs at least two "
            "categories with two or more examples each."
        )
        return

    x = standardized["description"].map(clean_text)
    y = standardized["category"]
    test_count = max(len(counts), math.ceil(len(standardized) * 0.2))
    if test_count >= len(standardized):
        raise ValueError("Not enough category rows for a stratified test split.")
    x_train, x_test, y_train, y_test = train_test_split(
        x,
        y,
        test_size=test_count,
        random_state=42,
        stratify=y,
    )
    model = make_pipeline(
        LogisticRegression(max_iter=2000, class_weight="balanced", random_state=42)
    )
    evaluate_and_save(
        model, x_train, x_test, y_train, y_test,
        f"CASHLY CATEGORY MODEL ({dataset_path.name})",
        "cashly_category_model.joblib",
    )


if __name__ == "__main__":
    train_intent_model()
    train_category_model()
