### ANN create aur train
import tensorflow as tf

from pathlib import Path
import numpy as np

from sklearn.metrics import (
    classification_report,
    confusion_matrix,
    roc_auc_score,
    precision_score,
    recall_score,
    f1_score
)
from sklearn.utils.class_weight import compute_class_weight


from fraud_ml.fraud_dl.utils.data_loader import load_data
from fraud_ml.fraud_dl.utils.preprocessing import prepare_data

# 1. Load dataset
df = load_data()


# 2. Preprocess dataset
X_train, X_test, y_train, y_test = prepare_data(df)



## Create ANN model

model = tf.keras.Sequential([
    tf.keras.layers.Input(
        shape= (X_train.shape[1],)
    ),
    
    tf.keras.layers.Dense(
        64,
        activation='relu'
    ),
    
    tf.keras.layers.Dense(
        32,
        activation='relu'
    ),
    tf.keras.layers.Dense(
        1,
        activation='sigmoid'
    ),
    
])


### compile model

model.compile(
    loss='binary_crossentropy',
    optimizer='adam',
    metrics=['accuracy']
)


### Early Stopping callback

early_stopping = tf.keras.callbacks.EarlyStopping(
    monitor='val_loss',
    patience=5,
    restore_best_weights=True
)


### Class weights calculate
classes = np.unique(y_train)

weights = compute_class_weight(
    class_weight="balanced",
    classes=classes,
    y=y_train
)

class_weights = dict(zip(classes, weights))

print("Class Weights:", class_weights)


### Train Model

history = model.fit(
    X_train,
    y_train,
    epochs=50,
    batch_size=32,
    validation_split=0.2,
    callbacks=[early_stopping],
    class_weight=class_weights
)

### Evaluate model

loss, acc = model.evaluate(X_test, y_test)
print(f"Test Loss: {loss:.4f}")
print(f"Test Accuracy: {acc:.4f}")


### prediction model

predictions = model.predict(X_test, verbose=0)
print(f"ROC-AUC: {roc_auc_score(y_test, predictions):.4f}")
print("\nClassification Report (threshold=0.4):")
print(classification_report(y_test, (predictions >= 0.4).astype(int), zero_division=0))

# Different thresholds
thresholds = [0.3, 0.4, 0.5, 0.6, 0.7]


for threshold in thresholds:

    predicted_classes = (predictions >= threshold).astype(int)

    print("\n-----------------------------")
    print("Threshold:", threshold)

    print("Confusion Matrix:")
    print(confusion_matrix(y_test, predicted_classes))

    print("Precision:", precision_score(
        y_test, predicted_classes, zero_division=0
    ))

    print("Recall:", recall_score(
        y_test, predicted_classes, zero_division=0
    ))

    print("F1 Score:", f1_score(
        y_test, predicted_classes, zero_division=0
    ))

# 11. Save model
BASE_DIR = Path(__file__).resolve().parent.parent

MODEL_DIR = BASE_DIR / "dl_models"
MODEL_DIR.mkdir(parents=True, exist_ok=True)

model.save(MODEL_DIR / "cod_fraud_model.keras")

print("Model saved successfully!")
