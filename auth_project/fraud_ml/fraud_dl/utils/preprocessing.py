
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import StandardScaler, OneHotEncoder
from sklearn.model_selection import train_test_split
from pathlib import Path
from joblib import dump

TARGET = "delivery_outcome"

NUMERIC_FEATURES = [
    "order_amount",
    "total_items",
    "previous_orders",
    "previous_delivered",
    "previous_delivery_failures",
    "previous_cancelled",
    "customer_order_number",
    "order_hour",
    "order_day",
    "is_new_customer"
]

CATEGORICAL_FEATURES = ["pincode"]


def prepare_data(df):

    X = df[NUMERIC_FEATURES + CATEGORICAL_FEATURES].copy()
    X["pincode"] = X["pincode"].astype(str).str.strip()
    y = df[TARGET]

    X_train, X_test, y_train, y_test = train_test_split(
        X,
        y,
        test_size=0.20,
        random_state=42,
        stratify=y
    )

    preprocessor = ColumnTransformer(
        transformers=[
            ("num", StandardScaler(), NUMERIC_FEATURES),
            ("cat", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL_FEATURES)
        ]
    )

    X_train = preprocessor.fit_transform(X_train)
    X_test = preprocessor.transform(X_test)

    BASE_DIR = Path(__file__).resolve().parent.parent

    model_dir = BASE_DIR / "dl_models"
    model_dir.mkdir(parents=True, exist_ok=True)

    dump(
        preprocessor,
        model_dir / "preprocessor.pkl"
    )

    return X_train, X_test, y_train, y_test
