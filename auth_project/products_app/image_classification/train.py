import json
from pathlib import Path
import tensorflow as tf

# pyrefly: ignore[missing-import]
from preprocess import train_dataset, validation_dataset
# pyrefly: ignore[missing-import]
from model import build_cnn_model


BASE_DIR = Path(__file__).resolve().parent
MODEL_DIR = BASE_DIR / "models"
REPORT_DIR = BASE_DIR / "dataset_reports"
MODEL_DIR.mkdir(parents=True, exist_ok=True)
REPORT_DIR.mkdir(parents=True, exist_ok=True)

EPOCHS = 22
LEARNING_RATE = 0.001

model = build_cnn_model()

model.compile(
    optimizer=tf.keras.optimizers.Adam(learning_rate=LEARNING_RATE),
    loss=tf.keras.losses.SparseCategoricalCrossentropy(),
    metrics=["accuracy"],
)

checkpoint = tf.keras.callbacks.ModelCheckpoint(
    filepath=str(MODEL_DIR / "improved_cnn_model.keras"),
    monitor="val_accuracy",
    save_best_only=True,
    mode="max",
    verbose=1,
)

early_stopping = tf.keras.callbacks.EarlyStopping(
    monitor="val_loss",
    patience=7,
    restore_best_weights=True,
    verbose=1,
)

reduce_lr = tf.keras.callbacks.ReduceLROnPlateau(
    monitor="val_loss",
    factor=0.5,
    patience=3,
    min_lr=1e-5,
    verbose=1,
)

history = model.fit(
    train_dataset,
    validation_data=validation_dataset,
    epochs=EPOCHS,
    callbacks=[
        checkpoint,
        early_stopping,
        reduce_lr,
    ],
)

model.save(str(MODEL_DIR / "improved_final_cnn_model.keras"))

history_data = {
    key: [float(v) for v in values]
    for key, values in history.history.items()
}
(REPORT_DIR / "improved_training_history.json").write_text(
    json.dumps(history_data, indent=2),
    encoding="utf-8",
)

print("\nImproved Training Completed!")
print("Saved best checkpoint:", MODEL_DIR / "improved_cnn_model.keras")
print("Saved final model:", MODEL_DIR / "improved_final_cnn_model.keras")
print("Saved history JSON:", REPORT_DIR / "improved_training_history.json")
