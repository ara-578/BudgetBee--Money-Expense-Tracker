from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import re

import joblib


BASE_DIR = Path(__file__).resolve().parents[2]
MODEL_DIR = BASE_DIR / "ml_training" / "saved_models"
INTENT_MODEL_PATH = MODEL_DIR / "cashly_intent_model.joblib"
CATEGORY_MODEL_PATH = MODEL_DIR / "cashly_category_model.joblib"

_INTENT_RULES = (
    ("greeting", r"^(?:hi|hello|hey|good morning|good afternoon|good evening)(?: cashly)?[.! ]*$"),
    ("goodbye", r"^(?:bye|goodbye|see you|thank you,? bye)[.! ]*$"),
    ("delete_budget", r"\b(?:delete|remove)\b.*\bbudgets?\b"),
    ("delete_savings_goal", r"\b(?:delete|remove)\b.*\b(?:savings? goals?|goals?)\b"),
    ("delete_recurring_expense", r"\b(?:delete|remove|cancel|stop)\b.*\b(?:recurring|subscription|repeating)\b"),
    ("edit_budget", r"\b(?:edit|change|update|modify)\b.*\bbudgets?\b"),
    ("edit_savings_goal", r"\b(?:edit|change|update|modify)\b.*\b(?:savings? goals?|goals?)\b"),
    ("edit_recurring_expense", r"\b(?:edit|change|update|modify)\b.*\b(?:recurring|subscription|repeating)\b"),
    ("delete_transaction", r"\b(?:delete|remove)\b.*\b(?:transaction|expense|income|entry|record)\b"),
    ("edit_transaction", r"\b(?:edit|update|change)\b.*\b(?:transaction|expense|income|entry|record)\b"),
    ("add_recurring_expense", r"\b(?:add|create|set up|record)\b.*\b(?:recurring|repeating)\b|\brecurring\b.*\b(?:expense|bill|payment)\b"),
    ("goal_contribution", r"\b(?:add|save|put|contribute)\b.*\b(?:toward|towards|to|into)\b.*\b(?:savings? goal|goal)\b|\b(?:update|increase)\b.*\b(?:saved amount|goal progress)\b"),
    ("recurring_expenses", r"\b(?:recurring|recurring expenses|subscriptions|repeat(?:ing)? bills)\b"),
    ("add_savings_goal", r"\b(?:add|create|set|start)\b.*\b(?:savings? goal|goal)\b|\bset a savings goal\b"),
    ("add_budget", r"\b(?:add|create|set|update)\b.*\bbudget\b|\bbudget\b.*\b(?:for|of)\b"),
    ("payment_culture", r"\b(?:spending|expenditure|expending)\b.*\b(?:culture|habit|behavior|behaviour|pattern|style)\b|\b(?:culture|habit|behavior|behaviour|pattern|style)\b.*\b(?:spending|expenditure|expending)\b|\b(?:based on|from)\b.*\b(?:payment|payments)\b.*\b(?:spending|expenditure|expending)\b"),
    ("payment_analysis", r"\b(?:payment methods?|payment types?|paid by|spend by payment|payment method analysis)\b"),
    ("view_receipts", r"^(?:view|show|list|display)\s+(?:my\s+)?(?:all\s+)?(?:uploaded\s+)?receipts?[.! ]*$"),
    ("view_receipts", r"^(?:view|show|list|display)\s+(?:my\s+)?(?:all\s+)?(?:uploaded\s+)?bills?[.! ]*$"),
    ("receipt_upload_date", r"\b(?:when|on which date|which date)\b.*\b(?:upload(?:ed)?|add(?:ed)?|record(?:ed)?|put)\b.*\b(?:bill|receipt)\b|\b(?:when|on which date)\b.*\b(?:bill|receipt)\b.*\b(?:upload(?:ed)?|add(?:ed)?|record(?:ed)?|put)\b"),
    ("receipt_bill_date", r"\b(?:bill date|date printed|printed date)\b"),
    ("receipt_due_date", r"\b(?:due date|payment deadline|deadline)\b"),
    ("receipt_request", r"\b(?:what is|what's|show|find|tell me)\b.*\b(?:amount|cost|price)\b.*\b(?:bill|receipt)\b"),
    ("receipt_request", r"\b(?:show|find|display|view|open|list|retrieve|download)\b.*\b(?:bill|bills|receipt|receipts)\b"),
    ("receipt_request", r"\b(?:download|open|show|view)\b.*\b(?:it|that|the same|previous|latest)\b.*\b(?:bill|receipt)\b|\b(?:download|open|show|view)\s+(?:it|that|the bill|the receipt)\b"),
    ("receipt_help", r"\b(?:receipt|bill image|upload a bill|attach a bill)\b"),
    ("anomaly_check", r"\b(?:unusual|anomal(?:y|ies)|outlier)\b"),
    ("saving_tips", r"\b(?:future|next month|upcoming)\b.*\b(?:savings?|budget|spending plan)\b|\b(?:savings?|budget|spending plan)\b.*\b(?:future|next month|upcoming)\b"),
    ("expense_forecast", r"\b(?:forecast|predict|projection|estimate)\b.*\b(?:expenses?|spending|next month)\b|\bnext month(?:'s)?\s+(?:expenses?|spending)\b"),
    ("spending_analysis", r"\bcompare\b.*\b(?:this month|last month|previous month)\b"),
    ("spending_analysis", r"\b(?:analy[sz]e|analysis|trend|pattern|increasing expenses)\b"),
    ("spending_analysis", r"\b(?:am i spending too much|spending too much|over budget|overspending)\b"),
    ("net_savings_summary", r"\b(?:how much|what(?:'s| is)|show|calculate|get).*\b(?:save|saved|savings)\b.*\b(?:this month|last month|this year|last year)\b|\b(?:savings?|saved)\b.*\b(?:this month|last month|this year|last year)\b"),
    ("savings_summary", r"\b(?:my savings goals?|how much have i saved|saved toward|savings progress)\b"),
    ("budgets_summary", r"\b(?:my budgets?|what(?:'s| is) my budget|show.*budgets?|budget status|budget progress|budget remaining|budget left)\b|\bbudget\b.*\b(?:left|remaining|used|spent)\b|\b(?:left|remaining|used|spent)\b.*\bbudget\b"),
    ("income_summary", r"\b(?:income|earnings?)\b.*\b(?:this month|monthly|today|this year|total|summary|how much|show|recorded)\b|\b(?:this month|monthly|today|this year|total|summary|how much|show|recorded)\b.*\b(?:income|earnings?)\b"),
    ("income_summary", r"\b(?:income|earnings?|salary)\b.*\b(?:this week|last week|weekly)\b|\b(?:this week|last week|weekly)\b.*\b(?:income|earnings?|salary)\b"),
    ("transaction_history", r"\b(?:recent|latest|last|history)\b.*\b(?:transactions?|entries|expenses|income)\b|\b(?:show|list|display|view|see)\b.*\b(?:transactions?|history|income records?|expense records?)\b"),
    ("last_transaction", r"\b(?:what was|show|find)\b.*\b(?:my\s+)?(?:last|latest|most recent)\s+transaction\b"),
    ("last_transaction", r"\b(?:what was|show|find)\b.*\b(?:my\s+)?(?:last|latest|most recent)\b.*\b(?:payment|purchase|electricity|grocery|groceries)\b"),
    ("transaction_date_search", r"\b(?:when|which date)\b.*\b(?:purchase(?:d)?|buy|bought|spend(?:t)?|pay(?:ed)?|payment)\b|\b(?:purchase(?:d)?|buy|bought|spend(?:t)?|pay(?:ed)?|payment)\b.*\b(?:date|when)\b"),
    ("transaction_history", r"^\s*(?:did i|when did i|which|show|find|list|display|view)\b.*\b(?:supermarket|grocery|groceries|shopping|purchase|purchases|electricity|utility|utilities|money received|money spent)\b"),
    ("search_by_merchant", r"\b(?:show|find|list|display|view|which|what|where|when)\b.*\b(?:from|at)\s+(?:the\s+)?(?:shop|store|merchant|supermarket|market|restaurant|[a-z][a-z0-9 '&-]*)\b"),
    ("search_by_category", r"\b(?:grocery|groceries|shopping|food|electricity|internet|rent|travel)\b.*\b(?:purchase|purchases|expense|expenses|spending|transaction)\b"),
    ("search_by_amount", r"\b(?:show|find|list|display|view|what|which|how)\b.*\b(?:receipt|transaction|purchase|expense|amount)\b.*(?:₹|rs\.?|inr|amount)\b|\b(?:show|find|list|display|view)\b.*(?:₹|rs\.?|inr)\s*[0-9]"),
    ("saving_tips", r"\b(?:saving tips|save more|save money|saving habit|reduce (?:my )?spending|improve my (?:finances|balance|savings)|how can i save|savings plan|which categor(?:y|ies).*reduce)\b"),
    ("saving_tips", r"\b(?:reduce|cut(?: down on)?|lower|trim)\b.*\b(?:expenses?|expenditure|spending|costs?|outgoings?)\b|\bhow\b.*\bsave\b.*\b(?:expenses?|expenditure|spending|costs?|money)\b"),
    ("budget_advice", r"\b(?:budget|spending limit|divide my income|plan my salary)\b"),
    ("help", r"\b(?:help|what can you do|what can i ask|your features)\b"),
    ("balance", r"\b(?:balance|how much money do i have|income minus expenses|remaining money)\b"),
    ("add_expense", r"\b(?:i\s+)?(?:spend|spent|paid|bought|purchased)\b|\b(?:add|record|log|save)\s+(?:(?:my|an?|the)\s+)?expense\b"),
    ("add_income", r"\b(?:i\s+)?(?:received|earned|got paid)\b|\b(?:add|record|log|save)\b.*\b(?:income|salary|allowance)\b|\b(?:salary|income|allowance)\b.*\b(?:credited|received|add|record|got)\b"),
    ("category_summary", r"\b(?:category-wise|by category|on shopping|on food|on groceries|on travel|on transport|on healthcare|on education|on rent|on bills|on entertainment|on subscriptions|on personal care)\b"),
    ("category_summary", r"\bwhere\b.*\b(?:my )?(?:money|cash|income)\b.*\bgoing\b"),
    ("weekly_summary", r"\b(?:this week|current week|last week|previous week|past week|weekly)\b.*\b(?:spend|spent|expense|expenses|summary|total)\b|\b(?:spend|spent|expense|expenses|summary|total)\b.*\b(?:this week|current week|last week|previous week|past week|weekly)\b"),
    ("daily_summary", r"\b(?:today|yesterday|daily)\b.*\b(?:spend|spent|expense|expenses|summary)\b|\b(?:spend|spent|expense|expenses)\b.*\b(?:today|yesterday|daily)\b"),
    ("monthly_summary", r"\b(?:this month|last month|previous month|monthly|current month)\b.*\b(?:spend|spent|expense|expenses|summary|total)\b|\b(?:spend|spent|expense|expenses|summary|total)\b.*\b(?:this month|last month|previous month|monthly|current month)\b"),
    ("yearly_summary", r"\b(?:this year|yearly|annual|annually)\b.*\b(?:spend|spent|expense|expenses|summary|total)\b|\b(?:spend|spent|expense|expenses|summary|total)\b.*\b(?:this year|yearly|annual|annually)\b"),
    ("spending_summary", r"\b(?:spend|spent|spending|expense|expenses)\b"),
    ("finance_question", r"\b(?:what is|what are|explain|how does|how do|meaning of)\b"),
)

_CATEGORY_RULES = (
    ("Food & Dining", r"\b(?:food|lunch|dinner|breakfast|restaurant|snacks?|coffee|pizza|meal)\b"),
    ("Groceries", r"\b(?:grocer(?:y|ies)|supermarket|vegetables?|provisions?|rice|fruits?)\b"),
    ("Shopping", r"\b(?:shopping|clothes|shoes|mall|bag|dress)\b"),
    ("Transportation", r"\b(?:transport|taxi|bus|train|petrol|fuel|auto rickshaw|fare)\b"),
    ("Bills & Utilities", r"\b(?:electricity|water bill|utility|internet|mobile recharge|phone bill)\b"),
    ("Rent", r"\b(?:rent|rental)\b"),
    ("Healthcare", r"\b(?:medicine|hospital|doctor|medical|healthcare)\b"),
    ("Education", r"\b(?:education|school|college|books?|tuition|course fee)\b"),
    ("Entertainment", r"\b(?:movie|cinema|gaming|concert|entertainment)\b"),
    ("Personal Care", r"\b(?:salon|haircut|grooming|personal care|beauty)\b"),
    ("Subscriptions", r"\b(?:subscription|netflix|spotify|streaming)\b"),
    ("Travel", r"\b(?:travel|holiday|vacation|hotel|trip|tour package)\b"),
    ("Salary", r"\b(?:salary|payroll)\b"),
    ("Freelance", r"\b(?:freelance|freelancing|client payment|project payment)\b"),
    ("Business", r"\b(?:business|sales revenue|shop earnings)\b"),
    ("Investments", r"\b(?:investment|dividend|mutual fund|stock returns)\b"),
    ("Allowance", r"\b(?:allowance|pocket money)\b"),
)


@lru_cache(maxsize=2)
def _load_model(path: Path):
    if not path.is_file():
        raise FileNotFoundError(
            f"Cashly model is missing: {path}. "
            "Train local models with `python ml_training/train_cashly.py`."
        )
    return joblib.load(path)


def _rule_prediction(text: str, rules: tuple[tuple[str, str], ...]):
    normalized = text.casefold().strip()
    if rules is not _INTENT_RULES:
        for label, pattern in rules:
            if re.search(pattern, normalized):
                return {"label": label, "confidence": 1.0}
        return None

    workflow_intents = {
        "delete_budget",
        "delete_savings_goal",
        "delete_recurring_expense",
        "edit_budget",
        "edit_savings_goal",
        "edit_recurring_expense",
        "delete_transaction",
        "edit_transaction",
        "add_recurring_expense",
        "goal_contribution",
        "add_savings_goal",
        "add_budget",
        "payment_analysis",
        "payment_culture",
        "transaction_history",
        "view_receipts",
        "receipt_upload_date",
        "receipt_bill_date",
        "receipt_due_date",
        "receipt_request",
        "transaction_date_search",
        "last_transaction",
        "search_by_merchant",
        "search_by_category",
        "search_by_amount",
    }
    for label, pattern in rules:
        if label in workflow_intents and re.search(pattern, normalized):
            return {"label": label, "confidence": 1.0}

    asks_about_transactions = re.search(
        r"\b(?:transactions?|history|entries|records|income records?|expense records?)\b",
        normalized,
    )
    if asks_about_transactions and re.search(
        r"\b(?:show|list|display|view|see|recent|latest|last)\b",
        normalized,
    ):
        return {"label": "transaction_history", "confidence": 1.0}
    if re.search(
        r"(?!.*\b(?:bills?|receipts?)\b)(?:"
        r"\b(?:show|list|display|view|see|find|retrieve|what was|which shop|how did)\b"
        r".*\b(?:grocery|groceries|shopping|purchase|purchases|shop|merchant|upi|cash|card)\b|"
        r"\b(?:how much|how many|total|compare)\b.*"
        r"\b(?:grocery|groceries|purchase|purchases|shop|merchant)\b|"
        r"\b(?:last|latest|recent)\s+(?:grocery|groceries|shopping|purchase)\b"
        r")",
        normalized,
    ):
        return {"label": "transaction_history", "confidence": 1.0}
    if re.search(
        r"\b(?:show|list|display|view|see)\b.*\b(?:all\s+(?:my\s+)?(?:expenses?|income)|"
        r"(?:food|groceries|shopping|travel|transport|healthcare|education|rent|"
        r"bills|entertainment|subscriptions|personal care|salary|freelance|"
        r"business|investments|allowance)\s+(?:expenses?|income))\b",
        normalized,
    ):
        return {"label": "transaction_history", "confidence": 1.0}
    if re.search(
        r"\b(?:today|yesterday|this week|last week|this month|last month|"
        r"this year|last year)\b.*\btransactions?\b|"
        r"\b(?:upi|cash|card|bank transfer)\b.*\b(?:transactions?|expenses?|income)\b",
        normalized,
    ):
        return {"label": "transaction_history", "confidence": 1.0}

    asks_about_income = re.search(
        r"\b(?:how much|show|what is|what's|tell me|total|summary|view|list)\b"
        r".*\b(?:income|salary|earnings?|earned|paid)\b|"
        r"\b(?:income|salary|earnings?)\b.*"
        r"\b(?:how much|show|what is|what's|tell me|total|summary|view|list)\b",
        normalized,
    )
    if asks_about_income:
        return {"label": "income_summary", "confidence": 1.0}

    asks_about_savings = re.search(
        r"\b(?:how much.*(?:saved|savings)|show.*savings|"
        r"savings.*(?:goal|progress|total)|my saved amount)\b",
        normalized,
    )
    if asks_about_savings:
        return {"label": "savings_summary", "confidence": 1.0}

    if re.search(
        r"\b(?:how much|show|view|list|analy[sz]e|compare)\b.*"
        r"\b(?:payment methods?|paid by|payment types?)\b|"
        r"\b(?:payment methods?|payment types?)\b.*\b(?:spend|expenses?|total)\b",
        normalized,
    ):
        return {"label": "payment_analysis", "confidence": 1.0}

    asks_for_category_ranking = re.search(
        r"\bwhere\b.*\b(?:spend|spending|money)\b.*\bmost\b|"
        r"\b(?:highest|biggest|top)\b.*\bcategor(?:y|ies)\b|"
        r"\bwhich categor(?:y|ies)\b.*\b(?:most|highest|costs?)\b|"
        r"\bcompare\b.*\b(?:spending )?categories\b",
        normalized,
    )
    if asks_for_category_ranking:
        return {"label": "category_summary", "confidence": 1.0}
    if re.search(
        r"\b(?:am i spending too much|spending too much|overspending)\b"
        r".*\b(?:on|in)\b",
        normalized,
    ):
        return {"label": "category_summary", "confidence": 1.0}

    asks_about_spending = re.search(
        r"\b(?:how much|show|what are|what is|give me|tell me|total)\b"
        r".*\b(?:spend|spent|spending|expenses?)\b",
        normalized,
    )
    if asks_about_spending:
        if re.search(
            r"\b(?:category|categories|by category|on shopping|on food|"
            r"on groceries|on travel|on transport|on healthcare|on education|"
            r"on rent|on bills|on entertainment|on subscriptions|"
            r"on personal care)\b",
            normalized,
        ):
            return {"label": "category_summary", "confidence": 1.0}
        if re.search(r"\b(?:today|yesterday|daily)\b", normalized):
            return {"label": "daily_summary", "confidence": 1.0}
        if re.search(
            r"\b(?:this month|last month|previous month|monthly|current month)\b",
            normalized,
        ):
            return {"label": "monthly_summary", "confidence": 1.0}
        if re.search(r"\b(?:this year|yearly|annual)\b", normalized):
            return {"label": "yearly_summary", "confidence": 1.0}
        return {"label": "spending_summary", "confidence": 1.0}
    for label, pattern in rules:
        if re.search(pattern, normalized):
            return {"label": label, "confidence": 1.0}
    return None


def predict_intent(text: str) -> dict[str, object]:
    result = _rule_prediction(text, _INTENT_RULES)
    if result:
        return result

    model = _load_model(INTENT_MODEL_PATH)
    probabilities = model.predict_proba([text])[0]
    index = int(probabilities.argmax())
    label = str(model.classes_[index])
    label = {
        "balance_query": "balance",
        "category_query": "category_summary",
        "spending_summary": "spending_summary",
    }.get(label, label)
    return {
        "label": label,
        "confidence": float(probabilities[index]),
    }


def predict_category(text: str) -> dict[str, object]:
    result = _rule_prediction(text, _CATEGORY_RULES)
    if result:
        return result

    model = _load_model(CATEGORY_MODEL_PATH)
    probabilities = model.predict_proba([text])[0]
    index = int(probabilities.argmax())
    return {
        "label": str(model.classes_[index]),
        "confidence": float(probabilities[index]),
    }
