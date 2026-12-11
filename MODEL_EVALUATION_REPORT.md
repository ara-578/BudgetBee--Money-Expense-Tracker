# Model Evaluation Report

All values below come from saved, reproducible metric files or explicit missing-artifact status.

## Trained classification models

### cashly_intent_model.joblib
- Accuracy: 0.6730769230769231
- Weighted precision: 0.6897435897435897
- Weighted recall: 0.6730769230769231
- Weighted F1: 0.6679154179154179
- Training rows: 156
- Test rows: 52

### cashly_category_model.joblib
- Accuracy: 0.7058823529411765
- Weighted precision: 0.6372549019607844
- Weighted recall: 0.7058823529411765
- Weighted F1: 0.6568627450980392
- Training rows: 68
- Test rows: 17

### cashly_random_forest_category.joblib
- Accuracy: 0.5882352941176471
- Weighted precision: 0.5294117647058824
- Weighted recall: 0.5882352941176471
- Weighted F1: 0.5490196078431372

## Forecasting

- No forecasting MAE/RMSE result is available because no real dated transaction dataset or .keras forecast artifact is present.

## Not implemented or untrained

- Isolation Forest: no sufficient real dataset artifact is currently saved.
- K-Means: no sufficient real dataset artifact is currently saved.
- XGBoost: not implemented or trained in the current project.
- BiLSTM: no .keras artifact is currently saved.
- LSTM: no .keras artifact is currently saved.
- Autoencoder: no .keras artifact is currently saved.