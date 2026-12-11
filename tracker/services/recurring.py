import calendar
from datetime import date, timedelta


def next_occurrence(current_date: date, frequency: str, anchor_day: int) -> date:
    if frequency == "daily":
        return current_date + timedelta(days=1)
    if frequency == "weekly":
        return current_date + timedelta(days=7)
    if frequency == "monthly":
        month_index = current_date.year * 12 + current_date.month
        year, month_zero_based = divmod(month_index, 12)
        month = month_zero_based + 1
        day = min(anchor_day, calendar.monthrange(year, month)[1])
        return date(year, month, day)
    if frequency == "yearly":
        year = current_date.year + 1
        day = min(
            anchor_day,
            calendar.monthrange(year, current_date.month)[1],
        )
        return date(year, current_date.month, day)
    raise ValueError(f"Unsupported recurring frequency: {frequency}")
