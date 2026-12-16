
import numpy as np
import pandas as pd
from pathlib import Path

np.random.seed(42)

total_records = 5000

data = []

for i in range(total_records):

    previous_orders = np.random.randint(0, 15)

    previous_delivered = np.random.randint(
        0, previous_orders + 1
    )

    remaining = previous_orders - previous_delivered

    previous_delivery_failures = np.random.randint(
        0, remaining + 1
    )

    previous_cancelled = (
        remaining - previous_delivery_failures
    )

    is_new_customer = int(previous_orders == 0)

    order_amount = np.random.randint(300, 10000)
    total_items = np.random.randint(1, 6)

    order_hour = np.random.randint(0, 24)
    order_day = np.random.randint(0, 7)

    pincode = np.random.choice([
        160055, 174306, 110001, 160059,
        201301, 400001, 560001, 700001
    ])

    # Synthetic probability for educational use
    risk = (
        0.12
        + 0.12 * (previous_delivery_failures > 0)
        + 0.08 * (order_amount > 7000)
        + 0.08 * is_new_customer
        + np.random.normal(0, 0.08)
    )

    probability = np.clip(risk, 0.03, 0.75)

    delivery_outcome = np.random.binomial(
        1, probability
    )

    data.append({
        "order_amount": order_amount,
        "total_items": total_items,
        "previous_orders": previous_orders,
        "previous_delivered": previous_delivered,
        "previous_delivery_failures": previous_delivery_failures,
        "previous_cancelled": previous_cancelled,
        "customer_order_number": previous_orders + 1,
        "pincode": str(pincode),
        "order_hour": order_hour,
        "order_day": order_day,
        "is_new_customer": is_new_customer,
        "delivery_outcome": delivery_outcome
    })

df = pd.DataFrame(data)

BASE_DIR = Path(__file__).resolve().parent

df.to_csv(
    BASE_DIR / "cod_training_data.csv",
    index=False
)
