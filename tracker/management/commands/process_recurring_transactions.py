from django.core.management.base import BaseCommand
from django.db import transaction as db_transaction
from django.utils import timezone

from tracker.models import RecurringExpense, Transaction
from tracker.services.recurring import next_occurrence


class Command(BaseCommand):
    help = "Create due transactions from active recurring templates without duplicates."

    def handle(self, *args, **options):
        today = timezone.localdate()
        created_count = 0
        due_count = 0

        due_ids = list(
            RecurringExpense.objects.filter(
                active=True,
                next_date__lte=today,
            ).values_list("pk", flat=True)
        )

        for recurring_id in due_ids:
            with db_transaction.atomic():
                recurring = (
                    RecurringExpense.objects.select_related("category")
                    .get(pk=recurring_id, active=True)
                )
                while recurring.next_date <= today:
                    due_date = recurring.next_date
                    _, created = Transaction.objects.get_or_create(
                        recurring_source=recurring,
                        date=due_date,
                        defaults={
                            "user_id": recurring.user_id,
                            "transaction_type": recurring.transaction_type,
                            "amount": recurring.amount,
                            "category": recurring.category,
                            "description": recurring.title,
                            "payment_method": recurring.payment_method,
                            "notes": (
                                "Automatically generated from recurring "
                                f"transaction #{recurring.pk}."
                            ),
                        },
                    )
                    due_count += 1
                    created_count += int(created)
                    recurring.next_date = next_occurrence(
                        due_date,
                        recurring.frequency,
                        recurring.anchor_day,
                    )

                recurring.save(update_fields=["next_date", "updated_at"])

        self.stdout.write(
            self.style.SUCCESS(
                f"Processed {due_count} due occurrence(s); "
                f"created {created_count} transaction(s)."
            )
        )
