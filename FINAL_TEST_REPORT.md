# Final Test Report

## Baseline

- Python: 3.12.10
- Django system check: passed with no issues.
- Migration check: no changes detected.
- Automated tests: 53 tests passed.
- Test suite command:
  `python manage.py test tracker --verbosity 1`

## Health command

Run:

```powershell
python manage.py project_health
python manage.py project_health --json
```

The command is read-only: it does not modify SQLite records or migrations.

## Model status

Saved classification metrics are present for:

- Cashly intent model: accuracy 0.6731
- Cashly category model: accuracy 0.7059
- Random Forest category model: accuracy 0.5882

These are measured holdout results, not guarantees of production accuracy.
No MAE/RMSE, deep-learning, or supervised anomaly result is claimed without
saved artifacts and sufficient real data.

## Demonstration checklist

1. Homepage
2. Registration/login
3. Dashboard
4. Add income
5. Add expense
6. Transaction history
7. Analytics
8. Budget alerts
9. Receipt upload
10. Cashly chat
11. Trained classification results
12. Local RAG results
