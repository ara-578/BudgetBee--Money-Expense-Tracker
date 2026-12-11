from decimal import Decimal, ROUND_HALF_UP

from django import template


register = template.Library()


@register.filter
def indian_format(value):
    amount = Decimal(str(value)).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )
    sign = "-" if amount < 0 else ""
    whole, fraction = format(abs(amount), ".2f").split(".")

    if len(whole) > 3:
        final_group = whole[-3:]
        leading_digits = whole[:-3]
        groups = []
        while leading_digits:
            groups.append(leading_digits[-2:])
            leading_digits = leading_digits[:-2]
        whole = ",".join(reversed(groups)) + "," + final_group

    return f"{sign}{whole}.{fraction}"
