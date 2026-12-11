from django.core.management.base import BaseCommand

from tracker.models import Category


DEFAULT_CATEGORIES = (
    ("Salary", "income", "banknote", "#D6FF3F"),
    ("Freelance", "income", "laptop", "#F7B1C2"),
    ("Business", "income", "briefcase", "#FF4D6D"),
    ("Investments", "income", "chart-line", "#C2185B"),
    ("Allowance", "income", "gift", "#8B1E3F"),
    ("Other Income", "income", "wallet", "#D6FF3F"),
    ("Food & Dining", "expense", "utensils", "#FF4D6D"),
    ("Groceries", "expense", "basket-shopping", "#C2185B"),
    ("Transportation", "expense", "car", "#8B1E3F"),
    ("Shopping", "expense", "bag-shopping", "#FF4D6D"),
    ("Bills & Utilities", "expense", "receipt", "#C2185B"),
    ("Rent", "expense", "house", "#8B1E3F"),
    ("Healthcare", "expense", "heart-pulse", "#FF4D6D"),
    ("Education", "expense", "book", "#C2185B"),
    ("Entertainment", "expense", "film", "#8B1E3F"),
    ("Travel", "expense", "plane", "#FF4D6D"),
    ("Personal Care", "expense", "sparkles", "#C2185B"),
    ("Subscriptions", "expense", "repeat", "#8B1E3F"),
    ("Other Expenses", "expense", "ellipsis", "#FF4D6D"),
)


class Command(BaseCommand):
    help = "Create any missing BudgetBee default categories."

    def handle(self, *args, **options):
        created_count = 0
        for name, category_type, icon, color in DEFAULT_CATEGORIES:
            _, created = Category.objects.get_or_create(
                name=name,
                category_type=category_type,
                defaults={"icon": icon, "color": color},
            )
            created_count += int(created)

        self.stdout.write(
            self.style.SUCCESS(
                f"Created {created_count} missing default categories."
            )
        )
