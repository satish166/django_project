import tensorflow as tf
# pyrefly: ignore[missing-import]
from tensorflow.keras import layers, models, regularizers


IMAGE_HEIGHT = 128
IMAGE_WIDTH = 128
CHANNELS = 3

NUM_CLASSES = 4


def build_cnn_model():
    """Build a compact spatial-preserving from-scratch CNN (no pretrained weights)."""
    weight_decay = regularizers.l2(1e-4)

    data_augmentation = models.Sequential(
        [
            layers.RandomFlip("horizontal"),
            layers.RandomTranslation(0.08, 0.08),
            layers.RandomZoom(0.10),
        ],
        name="data_augmentation",
    )

    model = models.Sequential([
        layers.Input(shape=(IMAGE_HEIGHT, IMAGE_WIDTH, CHANNELS)),
        data_augmentation,

        # Block 1: 128x128 -> 64x64
        layers.Conv2D(32, (3, 3), padding="same", use_bias=False, kernel_regularizer=weight_decay),
        layers.BatchNormalization(momentum=0.9),
        layers.Activation("relu"),
        layers.MaxPooling2D((2, 2)),

        # Block 2: 64x64 -> 32x32
        layers.Conv2D(64, (3, 3), padding="same", use_bias=False, kernel_regularizer=weight_decay),
        layers.BatchNormalization(momentum=0.9),
        layers.Activation("relu"),
        layers.MaxPooling2D((2, 2)),

        # Block 3: 32x32 -> 16x16
        layers.Conv2D(128, (3, 3), padding="same", use_bias=False, kernel_regularizer=weight_decay),
        layers.BatchNormalization(momentum=0.9),
        layers.Activation("relu"),
        layers.MaxPooling2D((2, 2)),

        # Block 4: 16x16 -> 8x8 -> 4x4 spatial grid (preserves 2D object geometry cleanly)
        layers.Conv2D(192, (3, 3), padding="same", use_bias=False, kernel_regularizer=weight_decay),
        layers.BatchNormalization(momentum=0.9),
        layers.Activation("relu"),
        layers.MaxPooling2D((2, 2)),
        layers.AveragePooling2D((2, 2)),

        layers.Flatten(),
        layers.Dropout(0.4),
        layers.Dense(128, activation="relu", kernel_regularizer=weight_decay),
        layers.Dropout(0.35),
        layers.Dense(NUM_CLASSES, activation="softmax"),
    ])

    return model


if __name__ == "__main__":
    model = build_cnn_model()
    model.summary()
    print("\nTotal Parameters:")
    print(model.count_params())
