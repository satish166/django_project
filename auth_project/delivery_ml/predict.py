from datetime import date, timedelta
from math import ceil, floor
from pathlib import Path
import joblib
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
MODEL_PATH = BASE_DIR / "delivery_model.pkl"
_artifact = None


def _load_artifact():
    global _artifact
    if _artifact is None:
        _artifact = joblib.load(MODEL_PATH)
    return _artifact


def _add_delivery_days(start_date, num_days):
    current = start_date
    added = 0
    while added < num_days:
        current += timedelta(days=1)
        if current.weekday() != 6:  # Sunday skip
            added += 1
    return current


def predict_delivery_eta(order_data, order_date=None):
    artifact = _load_artifact()
    features = artifact["features"]
    df = pd.DataFrame([order_data])[features].copy()
    df["pincode"] = df["pincode"].astype(str).str.strip()

    predicted_days = max(1.0, float(artifact["pipeline"].predict(df)[0]))
    min_days = max(1, int(floor(predicted_days)))
    max_days = max(min_days + 1, int(ceil(predicted_days)))

    start = order_date or date.today()
    date_from = _add_delivery_days(start, min_days)
    date_to = _add_delivery_days(start, max_days)

    return {
        "predicted_days": round(predicted_days, 2),
        "min_days": min_days,
        "max_days": max_days,
        "estimated_date_from": date_from.isoformat(),
        "estimated_date_to": date_to.isoformat(),
        "display_text": f"Expected delivery: {date_from.strftime('%d %b')} - {date_to.strftime('%d %b')} ({min_days}-{max_days} days)",
    }