import os
import random
import shutil
import hashlib
import json

from pathlib import Path
from PIL import Image



BASE_DIR = Path(__file__).resolve().parent

RAW_DIR = BASE_DIR / "raw_dataset"
DATASET_DIR = BASE_DIR / "dataset"
REPORT_DIR = BASE_DIR / "dataset_reports"


CLASSES = [
    "keyboard",
    "mug",
    "headphones",
    "wallet"
]

SPLIT_COUNTS = {
    "train": 350,
    "validation": 75,
    "test": 75
}

RANDOM_SEED = 42

IMAGE_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp"
}
random.seed(RANDOM_SEED)


### calculating hash of an image ###
def calculate_hash(image_path):

    sha256 = hashlib.sha256()

    with open(image_path, "rb") as file:
        for chunk in iter(lambda: file.read(4096), b""):
            sha256.update(chunk)

    return sha256.hexdigest()


def validate_image(image_path):

    try:
        with Image.open(image_path) as img:
            img.verify()

        return True

    except Exception:
        return False
    
    
### getting all images from a class folder ###
def get_class_images(class_name):

    class_path = RAW_DIR / class_name

    images = []

    for image_path in class_path.iterdir():

        if image_path.suffix.lower() in IMAGE_EXTENSIONS:
            images.append(image_path)

    return images


### Checking duplicate images ###

def clean_images(image_paths):

    valid_images = []
    seen_hashes = set()

    for image_path in image_paths:

        if not validate_image(image_path):
            print("Corrupt:", image_path.name)
            continue

        image_hash = calculate_hash(image_path)

        if image_hash in seen_hashes:
            print("Duplicate:", image_path.name)
            continue

        seen_hashes.add(image_hash)
        valid_images.append(image_path)

    return valid_images



def prepare_dataset():

    print("Dataset preparation started...")

    # 1. Create report
    report = {}

    # 2. Create train, validation and test folders
    for split_name in SPLIT_COUNTS:

        for class_name in CLASSES:

            folder_path = DATASET_DIR / split_name / class_name

            folder_path.mkdir(
                parents=True,
                exist_ok=True
            )

    # 3. Shared hash set for all classes
    seen_hashes = set()

    # 4. Process each class
    for class_name in CLASSES:

        print(f"\nProcessing: {class_name}")

        images = get_class_images(class_name)

        valid_images = []
        corrupt_count = 0
        duplicate_count = 0

        # Validate and check duplicates
        for image_path in images:

            if not validate_image(image_path):
                corrupt_count += 1
                print("Corrupt:", image_path.name)
                continue

            image_hash = calculate_hash(image_path)

            if image_hash in seen_hashes:
                duplicate_count += 1
                print("Duplicate:", image_path.name)
                continue

            seen_hashes.add(image_hash)
            valid_images.append(image_path)

        print("Total images:", len(images))
        print("Valid unique images:", len(valid_images))
        print("Corrupt images:", corrupt_count)
        print("Duplicate images:", duplicate_count)

        # 5. Check minimum required images
        required_images = sum(SPLIT_COUNTS.values())

        if len(valid_images) < required_images:
            raise ValueError(
                f"{class_name} has only {len(valid_images)} valid images. "
                f"Required: {required_images}"
            )

        # 6. Randomly shuffle images
        random.shuffle(valid_images)

        # 7. Split images
        start_index = 0
        split_report = {}

        for split_name, image_count in SPLIT_COUNTS.items():

            end_index = start_index + image_count

            selected_images = valid_images[start_index:end_index]

            destination_folder = (
                DATASET_DIR / split_name / class_name
            )

            # Copy selected images
            for image_path in selected_images:

                destination_path = destination_folder / image_path.name

                shutil.copy2(
                    image_path,
                    destination_path
                )

            split_report[split_name] = len(selected_images)

            print(f"{split_name}: {len(selected_images)} images copied")

            start_index = end_index

        # 8. Save class report
        report[class_name] = {
            "total_images": len(images),
            "valid_unique_images": len(valid_images),
            "corrupt_images": corrupt_count,
            "duplicate_images": duplicate_count,
            "unused_images": len(valid_images) - required_images,
            "splits": split_report
        }

    # 9. Create report folder
    REPORT_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    # 10. Save JSON report
    report_path = REPORT_DIR / "dataset_report.json"

    with open(report_path, "w") as file:

        json.dump(
            report,
            file,
            indent=4
        )

    print("\nDataset preparation completed!")
    print("Report saved at:", report_path)

    return report


if __name__ == "__main__":
    prepare_dataset()