import json
from pathlib import Path
import numpy as np
from sklearn.metrics import classification_report, confusion_matrix
import tensorflow as tf

# pyrefly: ignore[missing-import]
from preprocess import CLASS_NAMES, test_dataset


BASE_DIR = Path(__file__).resolve().parent
MODEL_PATH = BASE_DIR / "models" / "best_cnn_model.keras"
REPORT_DIR = BASE_DIR / "dataset_reports"
REPORT_DIR.mkdir(parents=True, exist_ok=True)


def evaluate_model(model_path=MODEL_PATH):
    model = tf.keras.models.load_model(model_path)
    test_loss, test_accuracy = model.evaluate(test_dataset, verbose=0)

    y_true = np.concatenate([y.numpy() for _, y in test_dataset], axis=0)
    y_probs = model.predict(test_dataset, verbose=0)
    y_pred = np.argmax(y_probs, axis=1)

    cm = confusion_matrix(y_true, y_pred)
    report_text = classification_report(y_true, y_pred, target_names=CLASS_NAMES, digits=4)
    report_dict = classification_report(y_true, y_pred, target_names=CLASS_NAMES, output_dict=True)

    print(f"\n========== TEST RESULTS ({Path(model_path).name}) ==========")
    print(f"Parameters   : {model.count_params():,}")
    print(f"Test Loss    : {test_loss:.4f}")
    print(f"Test Accuracy: {test_accuracy * 100:.2f}%")
    print("\nConfusion Matrix (rows=True, cols=Pred):")
    print("Classes:", CLASS_NAMES)
    print(cm)
    print("\nClassification Report:")
    print(report_text)
    print("==========================================")

    return {
        "model_path": str(model_path),
        "params": int(model.count_params()),
        "test_loss": round(float(test_loss), 4),
        "test_accuracy": round(float(test_accuracy), 4),
        "confusion_matrix": cm.tolist(),
        "classification_report": report_dict,
    }


if __name__ == "__main__":
    result = evaluate_model()
    (REPORT_DIR / "latest_evaluation.json").write_text(
        json.dumps(result, indent=2),
        encoding="utf-8",
    )
