from pathlib import Path
import numpy as np
import pandas as pd

np.random.seed(42)

BASE_DIR = Path(__file__).resolve().parent
PINCODE_INFO = [
    ("160055", "Punjab", 0),        # Local / same region
    ("160059", "Punjab", 0),
    ("110001", "Delhi", 1),         # Metro / nearby
    ("201301", "Uttar Pradesh", 1),
    ("400001", "Maharashtra", 2),   # Far metro
    ("560001", "Karnataka", 2),
    ("700001", "West Bengal", 2),
    ("174306", "Himachal Pradesh", 3),  # Hilly / remote
]

rows = []
for _ in range(5000):
    pincode, state, zone_tier = PINCODE_INFO[np.random.randint(0, len(PINCODE_INFO))]
    order_hour = int(np.random.randint(0, 24))
    order_day = int(np.random.randint(0, 7))      # 0=Mon ... 6=Sun
    total_items = int(np.random.randint(1, 7))
    payment_method = str(np.random.choice(["cod", "online"]))
    is_festival_season = int(np.random.choice([0, 1], p=[0.8, 0.2]))

    base_days = 1.5 + zone_tier * 1.3
    cutoff_delay = 0.8 if order_hour >= 14 else 0.0
    weekend_delay = 1.0 if order_day in (5, 6) else (0.5 if order_day == 4 and order_hour >= 14 else 0.0)
    bulk_delay = 0.6 if total_items >= 4 else 0.0
    festival_delay = 1.5 if is_festival_season else 0.0
    cod_delay = 0.2 if payment_method == "cod" else 0.0
    noise = np.random.normal(0, 0.4)

    delivery_days = round(float(np.clip(
        base_days + cutoff_delay + weekend_delay + bulk_delay + festival_delay + cod_delay + noise,
        1.0,
        12.0,
    )), 1)

    rows.append({
        "pincode": str(pincode),
        "state": state,
        "zone_tier": zone_tier,
        "order_hour": order_hour,
        "order_day": order_day,
        "total_items": total_items,
        "payment_method": payment_method,
        "is_festival_season": is_festival_season,
        "delivery_days": delivery_days,
    })

df = pd.DataFrame(rows)
df.to_csv(BASE_DIR / "delivery_training_data.csv", index=False)
print("Saved:", df.shape)