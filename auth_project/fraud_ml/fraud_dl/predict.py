
from pathlib import Path

import joblib
import pandas as pd

from fraud_ml.fraud_dl.utils.preprocessing import CATEGORICAL_FEATURES, NUMERIC_FEATURES


# 1. Get current directory
BASE_DIR = Path(__file__).resolve().parent

# 2. Model and preprocessor paths
MODEL_PATH = BASE_DIR / "dl_models" / "cod_fraud_model.keras"
PREPROCESSOR_PATH = BASE_DIR / "dl_models" / "preprocessor.pkl"

# 3. Load model and preprocessor
_model = None
_preprocessor = None

def _load_artifacts():
    global _model, _preprocessor
    if _model is None or _preprocessor is None:
        import tensorflow as tf
        _model = tf.keras.models.load_model(MODEL_PATH)
        _preprocessor = joblib.load(PREPROCESSOR_PATH)
    return _model, _preprocessor

# 4. Prediction threshold
THRESHOLD = 0.4


# 5. Reusable prediction function
def predict_delivery_failure(order_data):
    model, preprocessor = _load_artifacts()

    ordered_columns = NUMERIC_FEATURES + CATEGORICAL_FEATURES
    # Convert dictionary into DataFrame with consistent column order and string pincode
    new_order = pd.DataFrame([order_data])[ordered_columns].copy()
    new_order["pincode"] = new_order["pincode"].astype(str).str.strip()

    # Apply preprocessing
    processed_order = preprocessor.transform(new_order)

    # Get prediction
    prediction = model.predict(processed_order, verbose=0)

    failure_probability = float(prediction[0][0])

    success_probability = 1 - failure_probability

    # Apply threshold
    if failure_probability >= THRESHOLD:
        result = "Delivery Failure"
    else:
        result = "Delivered"

    # Return prediction result
    return {
        "failure_probability": round(failure_probability * 100, 2),
        "success_probability": round(success_probability * 100, 2),
        "prediction": result,
        "threshold": THRESHOLD
    }
