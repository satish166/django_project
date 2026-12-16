from io import BytesIO
import logging

from PIL import Image
import requests
import torch
import torch.nn.functional as F
from transformers import CLIPModel, CLIPProcessor

from products_app.models import Product

logger = logging.getLogger(__name__)

MODEL_NAME = "openai/clip-vit-base-patch32"

processor = None
model = None
_product_embedding_cache = {}


def load_clip_model():
    """Lazy-load and cache the CLIP processor and model on first use."""
    global processor, model

    if processor is None or model is None:
        try:
            processor = CLIPProcessor.from_pretrained(MODEL_NAME, local_files_only=True)
            model = CLIPModel.from_pretrained(MODEL_NAME, local_files_only=True)
        except Exception:
            processor = CLIPProcessor.from_pretrained(MODEL_NAME)
            model = CLIPModel.from_pretrained(MODEL_NAME)

        model.eval()

    return processor, model


def get_image_embedding(image):
    """Return a L2-normalized CLIP image embedding tensor for a PIL image."""
    active_processor, active_model = load_clip_model()

    inputs = active_processor(
        images=image,
        return_tensors="pt",
    )

    with torch.no_grad():
        features = active_model.get_image_features(**inputs)

    embedding = features.pooler_output if hasattr(features, "pooler_output") else features
    embedding = F.normalize(embedding, p=2, dim=1)
    return embedding


def calculate_similarity(embedding1, embedding2):
    """Compute scalar cosine similarity between two normalized embeddings."""
    similarity = F.cosine_similarity(
        embedding1,
        embedding2,
        dim=1,
    )
    return similarity.item()


def search_similar_image(query_image, product_image):
    """Return cosine similarity between two PIL images."""
    query_embedding = get_image_embedding(query_image)
    product_embedding = get_image_embedding(product_image)
    return calculate_similarity(query_embedding, product_embedding)


def _get_product_embedding(image_url):
    """Download, embed, and cache a catalog product image embedding."""
    cached = _product_embedding_cache.get(image_url)
    if cached is not None:
        return cached

    response = requests.get(
        image_url,
        timeout=15,
        headers={"User-Agent": "Mozilla/5.0"},
    )
    response.raise_for_status()

    product_image = Image.open(BytesIO(response.content)).convert("RGB")
    embedding = get_image_embedding(product_image)
    _product_embedding_cache[image_url] = embedding
    return embedding


def search_products_by_image(query_image, top_k=5, similarity_threshold=0.7):
    """Return top matching available products sorted by CLIP cosine similarity."""
    query_embedding = get_image_embedding(query_image)

    products = (
        Product.objects.filter(available=True)
        .exclude(image__isnull=True)
        .exclude(image="")
    )

    results = []
    for product in products:
        try:
            product_embedding = _get_product_embedding(product.image)
            similarity = calculate_similarity(query_embedding, product_embedding)
            results.append({
                "product_id": product.id,
                "product_name": product.name,
                "similarity": similarity,
            })
        except Exception as exc:
            logger.warning("Image processing failed for %s: %s", product.name, exc)

    results.sort(key=lambda item: item["similarity"], reverse=True)
    return results[:top_k]
