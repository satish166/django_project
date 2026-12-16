"""Lightweight pure-Pillow visual similarity search used when PyTorch/CLIP is unavailable."""

from io import BytesIO
import logging
import math
import urllib.request

from PIL import Image, ImageOps

from products_app.models import Product

logger = logging.getLogger(__name__)

_FEATURE_CACHE = {}
_HIST_BINS = 16


def _l2_normalize(vec):
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        return vec
    return [v / norm for v in vec]


def _cosine(vec_a, vec_b):
    return sum(a * b for a, b in zip(vec_a, vec_b))


def _color_histogram(rgb_img, bins=_HIST_BINS):
    """Build normalized RGB + HSV binned histogram vector."""
    small = rgb_img.resize((96, 96), Image.Resampling.BILINEAR)
    raw_rgb = small.histogram()
    hsv_img = small.convert("HSV")
    raw_hsv = hsv_img.histogram()

    bin_size = 256 // bins
    features = []
    for raw in (raw_rgb, raw_hsv):
        for ch in range(3):
            channel = raw[ch * 256 : (ch + 1) * 256]
            binned = [
                float(sum(channel[i : i + bin_size]))
                for i in range(0, 256, bin_size)
            ]
            features.extend(_l2_normalize(binned))
    return _l2_normalize(features)


def _structural_vector(rgb_img):
    """Build normalized 16x16 grayscale + low-res RGB layout vector."""
    thumb = rgb_img.resize((16, 16), Image.Resampling.BILINEAR)
    pixels = list(thumb.get_flattened_data())
    vec = []
    for r, g, b in pixels:
        vec.extend((float(r), float(g), float(b)))
    mean = sum(vec) / len(vec) if vec else 0.0
    centered = [v - mean for v in vec]
    return _l2_normalize(centered)


def _dhash_bits(rgb_img, size=8):
    """Compute 64-bit difference hash for coarse edge/shape similarity."""
    gray = rgb_img.convert("L").resize((size + 1, size), Image.Resampling.BILINEAR)
    px = list(gray.get_flattened_data())
    bits = []
    stride = size + 1
    for row in range(size):
        offset = row * stride
        for col in range(size):
            bits.append(1 if px[offset + col] > px[offset + col + 1] else 0)
    return bits


def extract_visual_features(image):
    """Extract lightweight color, layout, and edge features from a PIL image."""
    rgb = ImageOps.exif_transpose(image).convert("RGB")
    return {
        "color": _color_histogram(rgb),
        "struct": _structural_vector(rgb),
        "dhash": _dhash_bits(rgb),
    }


def compute_visual_similarity(feat_a, feat_b):
    """Return bounded [0.0, 1.0] similarity score between two extracted feature dicts."""
    color_sim = max(0.0, _cosine(feat_a["color"], feat_b["color"]))
    struct_sim = (1.0 + _cosine(feat_a["struct"], feat_b["struct"])) * 0.5
    dhash_matches = sum(1 for a, b in zip(feat_a["dhash"], feat_b["dhash"]) if a == b)
    dhash_sim = dhash_matches / len(feat_a["dhash"]) if feat_a["dhash"] else 0.0
    score = (0.50 * color_sim) + (0.30 * struct_sim) + (0.20 * dhash_sim)
    return max(0.0, min(1.0, score))


def _fetch_product_features(image_url):
    cached = _FEATURE_CACHE.get(image_url)
    if cached is not None:
        return cached

    req = urllib.request.Request(
        image_url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; VerveStoreVisualSearch/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=10) as response:
        content = response.read()

    with Image.open(BytesIO(content)) as img:
        features = extract_visual_features(img)

    _FEATURE_CACHE[image_url] = features
    return features


def search_products_by_image_lightweight(query_image, top_k=5):
    """Return top matching available products using pure-Pillow visual similarity."""
    query_features = extract_visual_features(query_image)
    products = (
        Product.objects.filter(available=True)
        .exclude(image__isnull=True)
        .exclude(image="")
    )

    results = []
    for product in products:
        try:
            product_features = _fetch_product_features(product.image)
            similarity = compute_visual_similarity(query_features, product_features)
            results.append({
                "product_id": product.id,
                "product_name": product.name,
                "similarity": similarity,
            })
        except Exception as exc:
            logger.warning("Lightweight image processing failed for %s: %s", product.name, exc)

    results.sort(key=lambda item: item["similarity"], reverse=True)
    return results[:top_k]
