
import pandas as pd
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent


def load_data():

    file_path = BASE_DIR / "dataset" / "cod_training_data.csv"

    df = pd.read_csv(file_path)

    print("Data loaded successfully!")
    print("Dataset shape:", df.shape)

    return df
