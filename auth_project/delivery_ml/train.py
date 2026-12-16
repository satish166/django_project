from pathlib import Path
import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

BASE_DIR = Path(__file__).resolve().parent
DATA_PATH = BASE_DIR / "dataset" / "delivery_training_data.csv"
MODEL_PATH = BASE_DIR / "delivery_model.pkl"

NUMERIC_FEATURES = ["zone_tier", "order_hour", "order_day", "total_items", "is_festival_season"]
CATEGORICAL_FEATURES = ["pincode", "state", "payment_method"]
TARGET = "delivery_days"

df = pd.read_csv(DATA_PATH)
X = df[NUMERIC_FEATURES + CATEGORICAL_FEATURES].copy()
X["pincode"] = X["pincode"].astype(str).str.strip()
y = df[TARGET]

X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)

preprocessor = ColumnTransformer([
    ("num", StandardScaler(), NUMERIC_FEATURES),
    ("cat", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL_FEATURES),
])

pipeline = Pipeline([
    ("preprocessor", preprocessor),
    ("regressor", RandomForestRegressor(n_estimators=200, max_depth=12, random_state=42, n_jobs=-1)),
])

pipeline.fit(X_train, y_train)
preds = pipeline.predict(X_test)

print(f"MAE : {mean_absolute_error(y_test, preds):.3f} days")
print(f"RMSE: {np.sqrt(mean_squared_error(y_test, preds)):.3f} days")
print(f"R2  : {r2_score(y_test, preds):.4f}")

joblib.dump({
    "pipeline": pipeline,
    "features": NUMERIC_FEATURES + CATEGORICAL_FEATURES,
}, MODEL_PATH)
print("Saved model to:", MODEL_PATH)