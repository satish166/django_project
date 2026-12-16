from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image
import tensorflow as tf


# ==========================================
# 1. DIRECTORY CONFIGURATION
# ==========================================

BASE_DIR = Path(__file__).resolve().parent
DATASET_DIR = BASE_DIR / "dataset"


# ==========================================
# 2. IMAGE CONFIGURATION
# ==========================================

IMAGE_SIZE = (128, 128)
BATCH_SIZE = 32
SEED = 42

CLASS_NAMES = [
    "headphones",
    "keyboard",
    "mug",
    "wallet",
]

SUPPORTED_EXTENSIONS = {".bmp", ".gif", ".jpeg", ".jpg", ".png", ".webp"}


def _decode_image_file(file_path):
    """Decode any supported image file (including WEBP) into normalized RGB float32 tensor."""
    path_str = file_path.numpy().decode("utf-8")
    p = Path(path_str)
    if p.suffix.lower() == ".webp":
        with Image.open(p) as img:
            rgb = img.convert("RGB")
            arr = np.asarray(rgb, dtype=np.float32)
        tensor = tf.convert_to_tensor(arr, dtype=tf.float32)
    else:
        raw = tf.io.read_file(path_str)
        tensor = tf.image.decode_image(raw, channels=3, expand_animations=False)
        tensor = tf.cast(tensor, tf.float32)
    tensor = tf.image.resize(tensor, IMAGE_SIZE, method="bilinear")
    return tensor / 255.0


def _load_image_and_label(file_path, label):
    image = tf.py_function(func=_decode_image_file, inp=[file_path], Tout=tf.float32)
    image.set_shape((*IMAGE_SIZE, 3))
    return image, tf.cast(label, tf.int32)


def _collect_split_files(split_dir):
    file_paths = []
    labels = []
    for class_idx, class_name in enumerate(CLASS_NAMES):
        cls_dir = split_dir / class_name
        if not cls_dir.exists():
            continue
        for p in sorted(cls_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS:
                file_paths.append(str(p))
                labels.append(class_idx)
    return file_paths, labels


def build_split_dataset(split_name, shuffle=False):
    """Build normalized, cached, prefetched tf.data.Dataset for train/validation/test."""
    split_dir = DATASET_DIR / split_name
    file_paths, labels = _collect_split_files(split_dir)

    ds = tf.data.Dataset.from_tensor_slices((file_paths, labels))
    if shuffle:
        ds = ds.shuffle(buffer_size=max(1, len(file_paths)), seed=SEED, reshuffle_each_iteration=False)
    ds = ds.map(_load_image_and_label, num_parallel_calls=tf.data.AUTOTUNE)
    ds = ds.cache()
    if shuffle:
        ds = ds.shuffle(buffer_size=max(1, len(file_paths)), seed=SEED, reshuffle_each_iteration=True)
    ds = ds.batch(BATCH_SIZE).prefetch(tf.data.AUTOTUNE)
    ds.file_paths = file_paths
    return ds


# ==========================================
# 3. LOAD TRAIN / VALIDATION / TEST DATASETS
# ==========================================

train_dataset = build_split_dataset("train", shuffle=True)
validation_dataset = build_split_dataset("validation", shuffle=False)
test_dataset = build_split_dataset("test", shuffle=False)


if __name__ == "__main__":
    print("\nCLASS NAMES:")
    print(CLASS_NAMES)
    print("\nDATASET LOADED SUCCESSFULLY")
    print("Train files:", len(train_dataset.file_paths), "| batches:", tf.data.experimental.cardinality(train_dataset).numpy())
    print("Validation files:", len(validation_dataset.file_paths), "| batches:", tf.data.experimental.cardinality(validation_dataset).numpy())
    print("Test files:", len(test_dataset.file_paths), "| batches:", tf.data.experimental.cardinality(test_dataset).numpy())

    for images, labels in train_dataset.take(1):
        print("\nIMAGE BATCH SHAPE:", images.shape)
        print("LABEL BATCH SHAPE:", labels.shape)
        print("PIXEL VALUE MIN:", tf.reduce_min(images).numpy())
        print("PIXEL VALUE MAX:", tf.reduce_max(images).numpy())

    class_mapping = {index: class_name for index, class_name in enumerate(CLASS_NAMES)}
    print("\nCLASS LABEL MAPPING:", class_mapping)

    for split_name, ds in [("TRAIN", train_dataset), ("VALIDATION", validation_dataset), ("TEST", test_dataset)]:
        counts = Counter()
        for _, batch_labels in ds:
            counts.update(batch_labels.numpy().tolist())
        print(f"\n{split_name} CLASS DISTRIBUTION (Total={sum(counts.values())}):")
        for class_id, count in sorted(counts.items()):
            print(f"  {CLASS_NAMES[class_id]}: {count}")

    print("\nDATASET CHECK COMPLETED!")
